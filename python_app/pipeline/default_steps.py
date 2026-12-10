from __future__ import annotations

import html
import json
import re
from urllib.parse import unquote, urlparse

from ..bridge import CodeforcesBridgeServer
from ..cf import (
    DetectedProblem,
    SolutionDumpConfig,
    SolutionFetcher,
    is_cloudflare_or_login_wall,
    parse_problems_statements_html,
    sanitize_filename,
)
from ..core.errors import BridgeError
from .models import PipelineStep, ProblemContext, SkipStep

HTML_WRAPPER_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <title>{title}</title>
  <style>
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      max-width: 900px;
      margin: 32px auto;
      padding: 0 20px;
      line-height: 1.6;
      color: #111827;
    }}
    .problem-statement .header {{
      text-align: center;
      margin-bottom: 24px;
    }}
    .problem-statement .header .title {{
      font-size: 1.5rem;
      font-weight: 700;
      margin-bottom: 6px;
    }}
    .problem-statement .section-title {{
      font-size: 1.15rem;
      font-weight: 700;
      margin-top: 20px;
      margin-bottom: 8px;
    }}
    .problem-statement .sample-test {{
      border: 1px solid #cbd5e1;
      border-radius: 6px;
      margin-top: 12px;
      overflow: hidden;
    }}
    .problem-statement .sample-test .title {{
      background: #f1f5f9;
      padding: 4px 10px;
      font-weight: 600;
      font-size: 0.9rem;
      border-bottom: 1px solid #cbd5e1;
    }}
    .problem-statement pre {{
      background: #f8fafc;
      margin: 0;
      padding: 10px 12px;
      overflow-x: auto;
      font-family: Consolas, ui-monospace, monospace;
      font-size: 0.9rem;
    }}
  </style>
</head>
<body>
{body}
</body>
</html>
"""


def is_cf_host_url(url: str) -> bool:
    """Return True if URL belongs to `https://codeforces.com` or a subdomain."""
    try:
        parsed = urlparse(url)
        host = parsed.hostname or ""
        return parsed.scheme == "https" and (
            host == "codeforces.com" or host.endswith(".codeforces.com")
        )
    except ValueError:
        return False


def filename_from_response(
    url: str, headers: dict[str, str], fallback_title: str
) -> str:
    """Derive a clean filename from response headers, URL path, or title fallback."""
    cd = headers.get("content-disposition", "")
    match = re.search(
        r'filename\*?=(?:UTF-8\'\')?"?([^";\r\n]+)"?', cd, re.IGNORECASE
    )
    if match and match.group(1):
        return sanitize_filename(unquote(match.group(1)))

    path_name = unquote(urlparse(url).path.rstrip("/").rsplit("/", 1)[-1])
    if path_name and "." in path_name and not path_name.isdigit():
        return sanitize_filename(path_name)

    base = sanitize_filename(fallback_title, fallback="attachment")
    ct = headers.get("content-type", "").lower()
    if "pdf" in ct and not base.lower().endswith(".pdf"):
        return f"{base}.pdf"
    if "zip" in ct and not base.lower().endswith(".zip"):
        return f"{base}.zip"
    return base


def merge_statement(target_prob: DetectedProblem, parsed: DetectedProblem) -> None:
    """Merge rich statement fields from HTML into an API/table problem summary."""
    if parsed.name and (not target_prob.name or target_prob.name == target_prob.index):
        target_prob.name = parsed.name
    if parsed.time_limit:
        target_prob.time_limit = parsed.time_limit
    if parsed.memory_limit:
        target_prob.memory_limit = parsed.memory_limit
    if parsed.input_output:
        target_prob.input_output = parsed.input_output
    if parsed.samples:
        target_prob.samples = parsed.samples
    if parsed.statement_html:
        target_prob.statement_html = parsed.statement_html
    if parsed.statement_text:
        target_prob.statement_text = parsed.statement_text
    if parsed.image_urls:
        target_prob.image_urls = parsed.image_urls


async def _step_fetch_statement(ctx: ProblemContext) -> str:
    prob = ctx.problem
    if prob.has_statement:
        if ctx.contest.kind == "local_pdf":
            return f"Loaded from PDF ({len(prob.samples)} sample(s))"
        return f"Loaded ({len(prob.samples)} sample(s))"
    if ctx.contest.kind == "local_pdf":
        raise SkipStep("Local PDF problem (extracted by Extract PDF step)")

    resp = await ctx.server.get(f"{ctx.contest.base_path}/problem/{prob.index}")
    wall = is_cloudflare_or_login_wall(resp.body, resp.status)
    if wall:
        raise BridgeError(wall)
    if not resp.ok:
        raise BridgeError(
            f"HTTP {resp.status} while fetching problem {prob.index}: {resp.error or resp.status_text}"
        )

    parsed_map = parse_problems_statements_html(
        resp.body, ctx.target, fallback_index=prob.index
    )
    if prob.index in parsed_map:
        merge_statement(prob, parsed_map[prob.index])
        return f"Fetched statement ({len(prob.samples)} sample(s))"

    raise SkipStep("No HTML statement (PDF-only or empty)")


async def _step_save_files(ctx: ProblemContext) -> str:
    prob = ctx.problem
    ctx.problem_dir.mkdir(parents=True, exist_ok=True)
    saved: list[str] = []

    prob_json = ctx.problem_dir / "problem.json"
    prob_json.write_text(
        json.dumps(prob.to_dict(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    saved.append("problem.json")

    if ctx.options.save_html and prob.statement_html:
        wrapped = HTML_WRAPPER_TEMPLATE.format(
            title=html.escape(f"{prob.index}. {prob.name}"),
            body=prob.statement_html,
        )
        (ctx.problem_dir / "statement.html").write_text(wrapped, encoding="utf-8")
        saved.append("statement.html")

    if ctx.options.save_markdown and prob.statement_text:
        (ctx.problem_dir / "statement.md").write_text(
            prob.statement_text, encoding="utf-8"
        )
        saved.append("statement.md")

    ctx.flow.saved_files.extend(saved)
    return f"Saved {', '.join(saved)}"


async def _step_save_samples(ctx: ProblemContext) -> str:
    if not ctx.options.save_samples:
        raise SkipStep("Disabled in options")
    if not ctx.problem.samples:
        raise SkipStep("No sample tests")

    samples_dir = ctx.problem_dir / "samples"
    samples_dir.mkdir(parents=True, exist_ok=True)
    for sample in ctx.problem.samples:
        in_name = f"samples/{sample.index}.in"
        ans_name = f"samples/{sample.index}.ans"
        (ctx.problem_dir / in_name).write_text(sample.input_text, encoding="utf-8")
        (ctx.problem_dir / ans_name).write_text(sample.output_text, encoding="utf-8")
        ctx.flow.saved_files.extend([in_name, ans_name])

    return f"Saved {len(ctx.problem.samples)} sample pair(s)"


async def _step_download_images(ctx: ProblemContext) -> str:
    if not ctx.options.download_images:
        raise SkipStep("Disabled in options")
    cf_images = [u for u in ctx.problem.image_urls if is_cf_host_url(u)]
    if not cf_images:
        raise SkipStep("No images")

    images_dir = ctx.problem_dir / "images"
    downloaded = 0
    for img_idx, img_url in enumerate(cf_images, start=1):
        img_resp = await ctx.server.get(
            img_url,
            response_type="base64",
            context="background",
            timeout_ms=8000,
        )
        if img_resp.ok and img_resp.body:
            images_dir.mkdir(parents=True, exist_ok=True)
            fname = filename_from_response(
                img_url, img_resp.headers, f"image_{img_idx}.png"
            )
            (images_dir / fname).write_bytes(img_resp.decoded_bytes())
            ctx.flow.saved_files.append(f"images/{fname}")
            downloaded += 1

    if downloaded == 0:
        raise SkipStep("No images downloaded")
    return f"Downloaded {downloaded} image(s)"


DEFAULT_STEPS: tuple[PipelineStep, ...] = (
    PipelineStep("fetch_statement", "Fetch Statement", _step_fetch_statement),
    PipelineStep("save_files", "Save Files", _step_save_files),
    PipelineStep("save_samples", "Save Samples", _step_save_samples),
    PipelineStep("download_images", "Download Images", _step_download_images),
)


def make_dump_solutions_pipeline_step(
    server: CodeforcesBridgeServer,
    *,
    config: SolutionDumpConfig | None = None,
    fetcher: SolutionFetcher | None = None,
) -> PipelineStep:
    """Create a PipelineStep that dumps AC/WA/TLE/RE solutions into `<problem_dir>/solutions/`."""
    shared_fetcher = fetcher or SolutionFetcher(server)

    async def _step_dump_solutions(ctx: ProblemContext) -> str:
        if ctx.contest.kind == "local_pdf":
            raise SkipStep("Local PDF contest (add reference solutions in solutions/AC/)")
        def _log(msg: str) -> None:
            ctx.emit_chat("tool", msg, step_label="Dump Solutions")

        res = await shared_fetcher.dump_solutions_for_problem(
            ctx.contest,
            ctx.target,
            ctx.problem.index,
            ctx.problem_dir,
            config=config,
            on_log=_log,
        )
        for rel in res["saved_files"]:
            if rel not in ctx.flow.saved_files:
                ctx.flow.saved_files.append(rel)

        total = int(res["total"])
        c = res["counts"]
        summary = f"AC:{c['AC']} WA:{c['WA']} TLE:{c['TLE']} RE:{c['RE']}"
        if total == 0:
            raise SkipStep(
                "No viewable AC/WA/TLE/RE sources found (enable Coach Mode on Gym if hidden)"
            )

        ctx.emit_chat(
            "step",
            f"Saved {total} solution(s) ({summary}) in solutions/",
            step_label="Dump Solutions",
            force_emit=True,
        )
        return summary

    return PipelineStep("dump_solutions", "Dump Solutions", _step_dump_solutions)
