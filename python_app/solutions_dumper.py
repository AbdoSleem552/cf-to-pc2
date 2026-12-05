from __future__ import annotations

import asyncio
import datetime as dt
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .cf_parser import (
    VERDICT_TO_BUCKET,
    DetectedContest,
    ParsedTarget,
    SubmissionCandidate,
    is_valid_submission_source,
    language_to_extension,
    parse_status_page_html,
    parse_submission_source_html,
)
from .dumper import PipelineStep, ProblemContext, SkipStep
from .server import CodeforcesBridgeServer

TARGET_BUCKETS: tuple[str, ...] = ("AC", "WA", "TLE", "RE")


@dataclass
class SolutionDumpConfig:
    """How many solutions to dump per verdict bucket and optional language filter."""

    ac_count: int = 2
    wa_count: int = 2
    tle_count: int = 2
    re_count: int = 2
    languages: list[str] | None = None
    max_status_pages: int = 6
    request_delay_s: float = 0.35

    def target_counts(self) -> dict[str, int]:
        return {
            "AC": max(0, self.ac_count),
            "WA": max(0, self.wa_count),
            "TLE": max(0, self.tle_count),
            "RE": max(0, self.re_count),
        }


def _matches_language_filter(language: str, filters: list[str] | None) -> bool:
    if not filters:
        return True
    ext = language_to_extension(language).lstrip(".").lower()
    low = language.lower()
    for token in filters:
        clean = token.strip().lower().lstrip(".")
        if not clean or clean in {"any", "all", "*"}:
            return True
        if clean == ext or clean in low:
            return True
        if clean in {"cpp", "c++"} and ext == "cpp":
            return True
        if clean in {"py", "python"} and ext == "py":
            return True
    return False


def _candidate_priority(cand: SubmissionCandidate) -> tuple[int, int, int]:
    ext = language_to_extension(cand.language)
    lang_rank = 0 if ext == ".cpp" else 1 if ext == ".py" else 2
    # Prefer WA/TLE/RE submissions that passed at least 1 test (e.g. failed after samples).
    passed_rank = 0 if cand.passed_test_count >= 1 else 1
    return (passed_rank, lang_rank, -cand.passed_test_count)


class SolutionFetcher:
    """Fetches and dumps AC/WA/TLE/RE submissions for a contest or gym."""

    def __init__(self, server: CodeforcesBridgeServer) -> None:
        self.server = server
        self._contest_pool_cache: dict[tuple[str, int], list[SubmissionCandidate]] = {}

    async def get_contest_candidates(
        self,
        contest: DetectedContest,
        target: ParsedTarget,
        *,
        max_status_pages: int = 6,
        on_log: Callable[[str], None] | None = None,
    ) -> list[SubmissionCandidate]:
        cache_key = (contest.base_path, contest.contest_id)
        if cache_key in self._contest_pool_cache:
            return self._contest_pool_cache[cache_key]

        def log(msg: str) -> None:
            if on_log:
                on_log(msg)

        candidates: list[SubmissionCandidate] = []
        seen_ids: set[int] = set()

        # 1. Fast Codeforces API lookup (works for public contests and many gyms).
        log(f"Querying /api/contest.status for {contest.kind} #{contest.contest_id}...")
        api_resp = await self.server.get(
            "/api/contest.status",
            params={
                "contestId": str(contest.contest_id),
                "from": "1",
                "count": "5000",
            },
        )
        if (
            api_resp.ok
            and isinstance(api_resp.json, dict)
            and api_resp.json.get("status") == "OK"
        ):
            rows = api_resp.json.get("result") or []
            for item in rows:
                verdict = str(item.get("verdict") or "")
                bucket = VERDICT_TO_BUCKET.get(verdict)
                if bucket is None:
                    continue
                sub_id = int(item.get("id") or 0)
                if sub_id <= 0 or sub_id in seen_ids:
                    continue
                prob_obj = item.get("problem") or {}
                prob_idx = str(prob_obj.get("index") or "").strip()
                if not prob_idx:
                    continue
                members = (item.get("author") or {}).get("members") or []
                author = str(members[0].get("handle") or "") if members else ""
                seen_ids.add(sub_id)
                candidates.append(
                    SubmissionCandidate(
                        submission_id=sub_id,
                        problem_index=prob_idx,
                        verdict=verdict,
                        bucket=bucket,
                        language=str(item.get("programmingLanguage") or ""),
                        author=author,
                        time_ms=item.get("timeConsumedMillis"),
                        memory_bytes=item.get("memoryConsumedBytes"),
                        passed_test_count=int(item.get("passedTestCount") or 0),
                        url=f"{contest.url}/submission/{sub_id}",
                    )
                )
            log(f"Found {len(candidates)} candidate submission(s) via CF API.")

        # 2. HTML status fallback / supplement (essential for private gyms or group contests).
        if not candidates:
            for page in range(1, max(1, max_status_pages) + 1):
                status_path = (
                    f"{contest.base_path}/status"
                    if page == 1
                    else f"{contest.base_path}/status/page/{page}"
                )
                log(f"Scanning HTML status page {page}: {status_path}...")
                page_resp = await self.server.get(status_path)
                if not page_resp.ok or not page_resp.body:
                    break
                parsed = parse_status_page_html(page_resp.body, target)
                new_count = 0
                for cand in parsed:
                    if cand.submission_id not in seen_ids:
                        seen_ids.add(cand.submission_id)
                        candidates.append(cand)
                        new_count += 1
                if new_count == 0:
                    break

        self._contest_pool_cache[cache_key] = candidates
        return candidates

    def select_problem_candidates(
        self,
        pool: list[SubmissionCandidate],
        problem_index: str,
        config: SolutionDumpConfig,
    ) -> dict[str, list[SubmissionCandidate]]:
        idx_norm = problem_index.strip().upper()
        grouped: dict[str, list[SubmissionCandidate]] = {b: [] for b in TARGET_BUCKETS}

        for cand in pool:
            if cand.problem_index.strip().upper() != idx_norm:
                continue
            if not _matches_language_filter(cand.language, config.languages):
                continue
            if cand.bucket in grouped:
                grouped[cand.bucket].append(cand)

        for bucket in TARGET_BUCKETS:
            grouped[bucket].sort(key=_candidate_priority)

        return grouped

    async def fetch_submission_source(
        self,
        base_path: str,
        candidate: SubmissionCandidate,
    ) -> str | None:
        # 1. Try fast AJAX endpoint with CSRF token.
        ajax_resp = await self.server.post(
            "/data/submitSource",
            data={"submissionId": str(candidate.submission_id)},
            data_type="form",
            include_csrf=True,
            timeout_ms=15000,
        )
        if ajax_resp.status in {429, 503}:
            await asyncio.sleep(1.5)
            ajax_resp = await self.server.post(
                "/data/submitSource",
                data={"submissionId": str(candidate.submission_id)},
                data_type="form",
                include_csrf=True,
                timeout_ms=15000,
            )
        if (
            ajax_resp.ok
            and isinstance(ajax_resp.json, dict)
            and isinstance(ajax_resp.json.get("source"), str)
        ):
            normalized = (
                ajax_resp.json["source"].replace("\r\n", "\n").replace("\r", "\n")
            )
            if is_valid_submission_source(normalized):
                return normalized

        # 2. Fallback to full submission HTML page.
        sub_path = f"{base_path}/submission/{candidate.submission_id}"
        html_resp = await self.server.get(sub_path, timeout_ms=15000)
        if html_resp.status in {429, 503}:
            await asyncio.sleep(1.5)
            html_resp = await self.server.get(sub_path, timeout_ms=15000)
        if html_resp.ok and html_resp.body:
            return parse_submission_source_html(html_resp.body)
        return None

    async def dump_solutions_for_problem(
        self,
        contest: DetectedContest,
        target: ParsedTarget,
        problem_index: str,
        problem_dir: Path,
        *,
        config: SolutionDumpConfig | None = None,
        on_log: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        cfg = config or SolutionDumpConfig()

        def log(msg: str) -> None:
            if on_log:
                on_log(msg)

        pool = await self.get_contest_candidates(
            contest,
            target,
            max_status_pages=cfg.max_status_pages,
            on_log=log,
        )
        grouped = self.select_problem_candidates(pool, problem_index, cfg)
        targets = cfg.target_counts()

        solutions_dir = problem_dir / "solutions"
        solutions_dir.mkdir(parents=True, exist_ok=True)

        dumped_records: list[dict[str, Any]] = []
        saved_files: list[str] = []
        counts: dict[str, int] = {b: 0 for b in TARGET_BUCKETS}

        for bucket in TARGET_BUCKETS:
            needed = targets[bucket]
            if needed <= 0:
                continue
            bucket_candidates = grouped[bucket]
            if not bucket_candidates:
                log(f"No {bucket} candidates found for problem {problem_index}.")
                continue

            bucket_dir = solutions_dir / bucket
            bucket_dir.mkdir(parents=True, exist_ok=True)
            for existing in bucket_dir.iterdir():
                if existing.is_file():
                    try:
                        txt = existing.read_text(encoding="utf-8", errors="replace")
                        if not is_valid_submission_source(txt):
                            existing.unlink(missing_ok=True)
                    except OSError:
                        pass

            # Try plenty of candidates in case multiple gym submissions return 'N/A' / hidden source.
            max_tries = max(needed * 25, needed + 40)
            for cand in bucket_candidates[:max_tries]:
                if counts[bucket] >= needed:
                    break
                source = await self.fetch_submission_source(contest.base_path, cand)
                if cfg.request_delay_s > 0:
                    await asyncio.sleep(cfg.request_delay_s)
                if not is_valid_submission_source(source):
                    log(
                        f"Skipped {bucket} submission {cand.submission_id} "
                        "(source unavailable / N/A); trying another..."
                    )
                    continue
                assert source is not None

                ext = language_to_extension(cand.language)
                filename = f"{cand.submission_id}{ext}"
                out_path = bucket_dir / filename
                out_path.write_text(
                    source if source.endswith("\n") else source + "\n",
                    encoding="utf-8",
                )

                rel_file = f"{bucket}/{filename}"
                rel_problem_file = f"solutions/{rel_file}"
                saved_files.append(rel_problem_file)
                counts[bucket] += 1
                dumped_records.append(
                    {
                        "submission_id": cand.submission_id,
                        "verdict": cand.verdict,
                        "bucket": bucket,
                        "language": cand.language,
                        "file": rel_file,
                        "author": cand.author,
                        "time_ms": cand.time_ms,
                        "memory_bytes": cand.memory_bytes,
                        "passed_test_count": cand.passed_test_count,
                        "url": cand.url,
                    }
                )
                log(
                    f"Saved {rel_problem_file} ({cand.language}, passed {cand.passed_test_count})"
                )

        manifest = {
            "contest_id": contest.contest_id,
            "kind": contest.kind,
            "problem_index": problem_index,
            "updated_at": dt.datetime.now().astimezone().isoformat(),
            "counts": counts,
            "solutions": dumped_records,
        }
        manifest_path = solutions_dir / "manifest.json"
        manifest_path.write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        saved_files.append("solutions/manifest.json")

        return {
            "counts": counts,
            "total": len(dumped_records),
            "manifest_path": str(manifest_path),
            "saved_files": saved_files,
        }


def make_dump_solutions_pipeline_step(
    server: CodeforcesBridgeServer,
    *,
    config: SolutionDumpConfig | None = None,
    fetcher: SolutionFetcher | None = None,
) -> PipelineStep:
    """Create a PipelineStep that dumps AC/WA/TLE/RE solutions into `<problem_dir>/solutions/`."""
    shared_fetcher = fetcher or SolutionFetcher(server)

    async def _step_dump_solutions(ctx: ProblemContext) -> str:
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
