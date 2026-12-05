from __future__ import annotations

import asyncio
import datetime as dt
import json
import math
import re
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pc2_bridge import SubmissionSpec, extension_to_pc2_language, run_solutions_in_pc2

from .config import load_config
from .dumper import PipelineStep, ProblemContext, SkipStep

SUPPORTED_PC2_EXTENSIONS = {".cpp", ".cc", ".cxx", ".c++", ".c", ".py", ".java"}


def parse_epsilon(raw: Any) -> float | None:
    """Parse epsilon tolerance from numeric or LaTeX/caret string forms."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if math.isfinite(val) and val > 0 else None

    text = str(raw).strip()
    if not text:
        return None

    pow_match = re.search(r"10\s*\^\s*\{?\s*(-?\d+)\s*\}?", text)
    if pow_match:
        return float(10.0 ** int(pow_match.group(1)))

    sci_match = re.search(r"(\d+(?:\.\d+)?)\s*[eE]\s*([+-]?\d+)", text)
    if sci_match:
        return float(f"{sci_match.group(1)}e{sci_match.group(2)}")

    dec_match = re.search(r"\b(0\.\d+)\b", text)
    if dec_match:
        val = float(dec_match.group(1))
        return val if val > 0 else None

    return None


def parse_time_limit_seconds(problem_dir: Path, default_sec: int = 5) -> int:
    """Read time limit from problem.json (returns ceiling seconds + 1s safety margin)."""
    prob_json = problem_dir / "problem.json"
    if not prob_json.is_file():
        return default_sec
    try:
        data = json.loads(prob_json.read_text(encoding="utf-8"))
        raw_tl = str(data.get("time_limit") or "")
        m = re.search(r"([\d.]+)", raw_tl)
        if m:
            sec = float(m.group(1))
            if "ms" in raw_tl.lower() or "millisecond" in raw_tl.lower():
                sec /= 1000.0
            return max(2, math.ceil(sec) + 1)
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    return default_sec


def resolve_problem_verification_mode(
    problem_dir: Path,
) -> tuple[str, float | None, bool]:
    """Return (mode, eps, case_insensitive_yes_no) from problem_type.json / statement.md."""
    pt_path = problem_dir / "problem_type.json"
    if pt_path.is_file():
        try:
            pt = json.loads(pt_path.read_text(encoding="utf-8"))
            ptype = str(pt.get("problem_type") or "standard").lower()
            checker = str(pt.get("checker_type") or "").lower()
            eps = parse_epsilon(pt.get("float_epsilon"))
            if ptype == "float_tolerance" or checker == "float_tolerance" or eps is not None:
                return ("float_tolerance", eps or 1e-6, False)
            if checker == "yes_no_case_insensitive":
                return ("standard", None, True)
            return (ptype, None, False)
        except (OSError, json.JSONDecodeError):
            pass

    stmt_path = problem_dir / "statement.md"
    if stmt_path.is_file():
        text = stmt_path.read_text(encoding="utf-8")
        if re.search(r"absolute\s+or\s+relative\s+error", text, re.IGNORECASE):
            eps = parse_epsilon(text) or 1e-6
            return ("float_tolerance", eps, False)

    return ("standard", None, False)


def find_ac_solutions(problem_dir: Path, max_solutions: int = 4) -> list[Path]:
    """Pick 1..4 runnable AC solution files from `<problem_dir>/solutions/AC/`."""
    limit = max(1, min(4, int(max_solutions)))
    ac_dir = problem_dir / "solutions" / "AC"
    if not ac_dir.is_dir():
        return []

    ordered: list[Path] = []
    seen: set[Path] = set()

    manifest = problem_dir / "solutions" / "manifest.json"
    if manifest.is_file():
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            for item in data.get("solutions") or []:
                if str(item.get("bucket") or "").upper() != "AC":
                    continue
                rel = str(item.get("file") or "")
                candidate = (problem_dir / "solutions" / rel).resolve()
                if (
                    candidate.is_file()
                    and candidate.suffix.lower() in SUPPORTED_PC2_EXTENSIONS
                    and candidate not in seen
                ):
                    seen.add(candidate)
                    ordered.append(candidate)
        except (OSError, json.JSONDecodeError):
            pass

    for path in sorted(ac_dir.iterdir()):
        resolved = path.resolve()
        if (
            resolved.is_file()
            and resolved.suffix.lower() in SUPPORTED_PC2_EXTENSIONS
            and resolved not in seen
        ):
            seen.add(resolved)
            ordered.append(resolved)

    return ordered[:limit]


async def run_ac_solutions_in_pc2_for_problem(
    problem_dir: Path,
    *,
    max_ac: int = 4,
    pc2_dir: Path | None = None,
    on_log: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run 1..4 AC solutions on `inputs/*.in` inside PC^2 and save outputs to `ac_outputs/`."""
    inputs_dir = problem_dir / "inputs"
    in_files = sorted(inputs_dir.glob("*.in")) if inputs_dir.is_dir() else []
    if not in_files:
        raise SkipStep("No generated inputs in inputs/")

    ac_files = find_ac_solutions(problem_dir, max_solutions=max_ac)
    if not ac_files:
        raise SkipStep("No runnable AC solutions in solutions/AC/")

    cfg = load_config()
    effective_pc2 = pc2_dir or (Path(cfg.pc2_dir) if cfg.pc2_dir else None)
    timeout_sec = parse_time_limit_seconds(problem_dir, default_sec=5)

    specs = [
        SubmissionSpec(path=p, language=extension_to_pc2_language(p))
        for p in ac_files
    ]
    ac_out_dir = problem_dir / "ac_outputs"

    results = await asyncio.to_thread(
        run_solutions_in_pc2,
        inputs_dir,
        specs,
        output_dir=ac_out_dir,
        pc2_dir=effective_pc2,
        timeout_sec=timeout_sec,
        allow_missing_ans=True,
        on_log=on_log,
    )

    summary_items: list[dict[str, Any]] = []
    saved_files: list[str] = []
    for res in results:
        sol_name = res.solution_path.stem
        outputs_rel = {
            tc_stem: f"ac_outputs/{sol_name}/{tc_stem}.out"
            for tc_stem in sorted(res.testcase_outputs.keys())
        }
        saved_files.extend(outputs_rel.values())
        summary_items.append(
            {
                "solution": res.solution_path.name,
                "stem": sol_name,
                "language": res.language,
                "run_id": res.run_id,
                "verdict_line": res.verdict_line,
                "compile_error": res.compile_error,
                "outputs": outputs_rel,
            }
        )

    summary_payload = {
        "updated_at": dt.datetime.now().astimezone().isoformat(),
        "input_count": len(in_files),
        "ac_count": len(results),
        "solutions": summary_items,
    }
    summary_path = ac_out_dir / "summary.json"
    summary_path.write_text(
        json.dumps(summary_payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    saved_files.append("ac_outputs/summary.json")

    return {
        "summary_path": str(summary_path),
        "ac_count": len(results),
        "input_count": len(in_files),
        "solutions": summary_items,
        "saved_files": saved_files,
    }


def _try_parse_float(tok: str) -> float | None:
    try:
        val = float(tok)
        return val if math.isfinite(val) else None
    except ValueError:
        return None


def _preview_text(text: str, limit: int = 180) -> str:
    clean = text.strip().replace("\r\n", "\n")
    return clean if len(clean) <= limit else clean[:limit] + "..."


def _collect_ac_outputs_by_solution(problem_dir: Path) -> dict[str, dict[str, str]]:
    """Return {solution_name: {testcase_stem: raw_output_text}} from `ac_outputs/`."""
    ac_out_dir = problem_dir / "ac_outputs"
    if not ac_out_dir.is_dir():
        return {}

    collected: dict[str, dict[str, str]] = {}
    summary_path = ac_out_dir / "summary.json"
    sol_dirs: list[tuple[str, Path]] = []

    if summary_path.is_file():
        try:
            data = json.loads(summary_path.read_text(encoding="utf-8"))
            for item in data.get("solutions") or []:
                stem = str(item.get("stem") or "")
                name = str(item.get("solution") or stem)
                if stem and (ac_out_dir / stem).is_dir():
                    sol_dirs.append((name, ac_out_dir / stem))
        except (OSError, json.JSONDecodeError):
            pass

    if not sol_dirs:
        for d in sorted(ac_out_dir.iterdir()):
            if d.is_dir():
                sol_dirs.append((d.name, d))

    for sol_name, s_dir in sol_dirs:
        tc_map: dict[str, str] = {}
        for out_file in sorted(s_dir.glob("*.out")):
            tc_map[out_file.stem] = out_file.read_text(
                encoding="utf-8", errors="replace"
            )
        if tc_map:
            collected[sol_name] = tc_map

    return collected


def verify_ac_outputs_for_problem(
    problem_dir: Path,
    *,
    eps_override: float | None = None,
    on_warning: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Compare 1..4 AC outputs per testcase, average floats, and warn if diff > EPS."""
    inputs_dir = problem_dir / "inputs"
    in_files = sorted(inputs_dir.glob("*.in")) if inputs_dir.is_dir() else []
    if not in_files:
        raise SkipStep("No generated inputs in inputs/")

    sol_outputs = _collect_ac_outputs_by_solution(problem_dir)
    if not sol_outputs:
        raise SkipStep("No AC solution outputs found in ac_outputs/")

    mode, detected_eps, case_insensitive = resolve_problem_verification_mode(problem_dir)
    eps = eps_override if eps_override is not None else detected_eps
    is_float = mode == "float_tolerance" or eps is not None
    if is_float and eps is None:
        eps = 1e-6

    outputs_dir = problem_dir / "outputs"
    outputs_dir.mkdir(parents=True, exist_ok=True)

    sol_names = list(sol_outputs.keys())
    warnings: list[dict[str, Any]] = []
    per_test: list[dict[str, Any]] = []
    saved_files: list[str] = []

    def warn(msg: str) -> None:
        if on_warning:
            on_warning(msg)

    for in_file in in_files:
        stem = in_file.stem
        present: list[tuple[str, str]] = [
            (name, sol_outputs[name][stem])
            for name in sol_names
            if stem in sol_outputs[name]
        ]

        if not present:
            w = {
                "testcase": in_file.name,
                "reason": "missing_all_outputs",
                "message": f"No AC solution produced output for {in_file.name}",
            }
            warnings.append(w)
            warn(f"[WARNING] {in_file.name}: {w['message']}")
            per_test.append({"testcase": in_file.name, "status": "missing"})
            continue

        if len(present) < len(sol_names):
            missing_sols = [n for n in sol_names if stem not in sol_outputs[n]]
            msg = (
                f"{in_file.name}: missing output from {', '.join(missing_sols)}"
            )
            warnings.append(
                {
                    "testcase": in_file.name,
                    "reason": "missing_solution_output",
                    "missing_solutions": missing_sols,
                    "message": msg,
                }
            )
            warn(f"[WARNING] {msg}")

        canonical_text = present[0][1]
        test_status = "match"
        test_max_diff: float | None = None

        if is_float:
            assert eps is not None
            tokenized = [(name, txt.split()) for name, txt in present]
            lengths = {len(toks) for _, toks in tokenized}
            if len(lengths) != 1:
                test_status = "warning_mismatch"
                diff_entries = [
                    {
                        "solution": name,
                        "token_count": len(toks),
                        "output": _preview_text(txt),
                    }
                    for name, txt in present
                    for toks in [txt.split()]
                ]
                msg = (
                    f"{in_file.name}: float token count mismatch across AC solutions: "
                    + " | ".join(
                        f"{d['solution']}={d['output']!r}" for d in diff_entries
                    )
                )
                warnings.append(
                    {
                        "testcase": in_file.name,
                        "reason": "token_count_mismatch",
                        "solutions": diff_entries,
                        "message": msg,
                    }
                )
                warn(f"[WARNING] {msg}")
            else:
                num_tokens = len(tokenized[0][1])
                averaged_tokens: list[str] = []
                tc_max_diff = 0.0
                tc_differing: list[dict[str, Any]] = []

                for tok_idx in range(num_tokens):
                    raw_col = [(name, toks[tok_idx]) for name, toks in tokenized]
                    parsed_col = [
                        (name, tok, _try_parse_float(tok))
                        for name, tok in raw_col
                    ]
                    if all(val is not None for _, _, val in parsed_col):
                        vals = [float(val) for _, _, val in parsed_col if val is not None]
                        avg = sum(vals) / len(vals)
                        denom = max(1.0, abs(avg))
                        for name, raw_tok, val in parsed_col:
                            assert val is not None
                            err = abs(val - avg) / denom
                            tc_max_diff = max(tc_max_diff, err)
                            if err > eps:
                                tc_differing.append(
                                    {
                                        "token_index": tok_idx,
                                        "solution": name,
                                        "value": raw_tok,
                                        "avg": avg,
                                        "diff": err,
                                        "eps": eps,
                                        "output": _preview_text(sol_outputs[name][stem]),
                                    }
                                )
                        averaged_tokens.append(f"{avg:.15g}")
                    else:
                        first_tok = raw_col[0][1]
                        for name, raw_tok in raw_col[1:]:
                            cmp_a = first_tok.upper() if case_insensitive else first_tok
                            cmp_b = raw_tok.upper() if case_insensitive else raw_tok
                            if cmp_a != cmp_b:
                                tc_differing.append(
                                    {
                                        "token_index": tok_idx,
                                        "solution": name,
                                        "value": raw_tok,
                                        "expected_token": first_tok,
                                        "output": _preview_text(sol_outputs[name][stem]),
                                    }
                                )
                        averaged_tokens.append(first_tok)

                canonical_text = " ".join(averaged_tokens) + ("\n" if averaged_tokens else "")
                test_max_diff = tc_max_diff
                if tc_differing:
                    test_status = "warning_eps_exceeded"
                    details_str = " | ".join(
                        f"{d['solution']}={d['output']!r} "
                        f"(tok#{d['token_index']}={d['value']!r}, diff={d['diff']:.3g})"
                        if isinstance(d.get("diff"), float)
                        else f"{d['solution']}={d['output']!r} (tok#{d['token_index']}={d['value']!r})"
                        for d in tc_differing
                    )
                    msg = (
                        f"{in_file.name}: float diff > EPS ({eps:g}): {details_str}"
                    )
                    warnings.append(
                        {
                            "testcase": in_file.name,
                            "reason": "eps_exceeded",
                            "eps": eps,
                            "max_diff": tc_max_diff,
                            "differing_solutions": tc_differing,
                            "message": msg,
                        }
                    )
                    warn(f"[WARNING] {msg}")
        else:
            # Standard exact-token (or case-insensitive YES/NO) comparison.
            normalized_lists = [
                (
                    name,
                    [t.upper() if case_insensitive else t for t in txt.split()],
                    txt,
                )
                for name, txt in present
            ]
            signatures = [tuple(toks) for _, toks, _ in normalized_lists]
            counts = Counter(signatures)
            majority_sig, _ = counts.most_common(1)[0]
            # Pick canonical text from a solution matching the majority signature.
            for _name, toks, raw_txt in normalized_lists:
                if tuple(toks) == majority_sig:
                    norm_txt = raw_txt.replace("\r\n", "\n")
                    canonical_text = norm_txt if norm_txt.endswith("\n") else norm_txt + "\n"
                    break

            if len(counts) > 1:
                test_status = "warning_mismatch"
                diff_entries = [
                    {
                        "solution": name,
                        "matches_majority": tuple(toks) == majority_sig,
                        "output": _preview_text(raw_txt),
                    }
                    for name, toks, raw_txt in normalized_lists
                    if tuple(toks) != majority_sig
                ]
                if not diff_entries:
                    diff_entries = [
                        {"solution": name, "output": _preview_text(raw_txt)}
                        for name, _, raw_txt in normalized_lists
                    ]
                ref_preview = _preview_text(canonical_text)
                msg = (
                    f"{in_file.name}: differing AC output vs {ref_preview!r}: "
                    + " | ".join(
                        f"{d['solution']}={d['output']!r}" for d in diff_entries
                    )
                )
                warnings.append(
                    {
                        "testcase": in_file.name,
                        "reason": "standard_output_mismatch",
                        "expected_preview": ref_preview,
                        "differing_solutions": diff_entries,
                        "message": msg,
                    }
                )
                warn(f"[WARNING] {msg}")

        out_ans_path = outputs_dir / f"{stem}.ans"
        out_ans_path.write_text(canonical_text, encoding="utf-8")
        saved_files.append(f"outputs/{stem}.ans")

        in_ans_path = inputs_dir / f"{stem}.ans"
        in_ans_path.write_text(canonical_text, encoding="utf-8")
        saved_files.append(f"inputs/{stem}.ans")

        per_test.append(
            {
                "testcase": in_file.name,
                "status": test_status,
                "solutions_checked": len(present),
                "max_diff": test_max_diff,
            }
        )

    matched_count = sum(1 for t in per_test if t["status"] == "match")
    report = {
        "updated_at": dt.datetime.now().astimezone().isoformat(),
        "mode": "float_tolerance" if is_float else mode,
        "eps": eps,
        "solutions_used": sol_names,
        "total_tests": len(in_files),
        "matched_tests": matched_count,
        "warning_count": len(warnings),
        "warnings": warnings,
        "per_test": per_test,
    }
    report_path = problem_dir / "verification_report.json"
    report_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    saved_files.append("verification_report.json")

    return {
        "mode": report["mode"],
        "eps": eps,
        "solutions_used": sol_names,
        "total_tests": len(in_files),
        "matched_tests": matched_count,
        "warning_count": len(warnings),
        "warnings": warnings,
        "report_path": str(report_path),
        "saved_files": saved_files,
    }


def make_run_ac_pc2_pipeline_step(
    *,
    max_ac: int = 4,
    pc2_dir: Path | None = None,
) -> PipelineStep:
    """Create a PipelineStep that runs 1..4 AC solutions on `inputs/*.in` using PC^2."""

    async def _step_run_ac_pc2(ctx: ProblemContext) -> str:
        res = await run_ac_solutions_in_pc2_for_problem(
            ctx.problem_dir,
            max_ac=max_ac,
            pc2_dir=pc2_dir,
            on_log=lambda m: ctx.emit_chat("tool", m, step_label="Run AC (PC^2)"),
        )
        for rel in res["saved_files"]:
            if rel not in ctx.flow.saved_files:
                ctx.flow.saved_files.append(rel)

        summary = f"Ran {res['ac_count']} AC on {res['input_count']} input(s)"
        ctx.emit_chat("step", summary, step_label="Run AC (PC^2)", force_emit=True)
        return summary

    return PipelineStep("run_ac_pc2", "Run AC (PC^2)", _step_run_ac_pc2)


def make_verify_outputs_pipeline_step(
    *,
    eps_override: float | None = None,
) -> PipelineStep:
    """Create a PipelineStep comparing AC outputs (averaging floats + EPS warnings)."""

    async def _step_verify_outputs(ctx: ProblemContext) -> str:
        res = verify_ac_outputs_for_problem(
            ctx.problem_dir,
            eps_override=eps_override,
            on_warning=lambda w: ctx.emit_chat(
                "retry", w, step_label="Verify Outputs", force_emit=True
            ),
        )
        for rel in res["saved_files"]:
            if rel not in ctx.flow.saved_files:
                ctx.flow.saved_files.append(rel)

        warn_cnt = int(res["warning_count"])
        total = int(res["total_tests"])
        matched = int(res["matched_tests"])
        mode_tag = f"float(eps={res['eps']:g})" if res["eps"] is not None else res["mode"]
        summary = (
            f"{matched}/{total} matched, {warn_cnt} warning(s) [{mode_tag}]"
            if warn_cnt
            else f"{matched}/{total} matched [{mode_tag}]"
        )
        ctx.emit_chat("step", summary, step_label="Verify Outputs", force_emit=True)
        return summary

    return PipelineStep("verify_outputs", "Verify Outputs", _step_verify_outputs)
