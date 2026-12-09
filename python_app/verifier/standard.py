from __future__ import annotations

import datetime as dt
import json
import math
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..core.errors import SkipStep
from .specs import preview_text, resolve_problem_verification_mode


def _try_parse_float(tok: str) -> float | None:
    try:
        val = float(tok)
        return val if math.isfinite(val) else None
    except ValueError:
        return None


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
            msg = f"{in_file.name}: missing output from {', '.join(missing_sols)}"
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
                        "output": preview_text(txt),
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
                                        "output": preview_text(sol_outputs[name][stem]),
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
                                        "output": preview_text(sol_outputs[name][stem]),
                                    }
                                )
                        averaged_tokens.append(first_tok)

                canonical_text = (
                    " ".join(averaged_tokens) + ("\n" if averaged_tokens else "")
                )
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
                    msg = f"{in_file.name}: float diff > EPS ({eps:g}): {details_str}"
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
            for _name, toks, raw_txt in normalized_lists:
                if tuple(toks) == majority_sig:
                    norm_txt = raw_txt.replace("\r\n", "\n")
                    canonical_text = (
                        norm_txt if norm_txt.endswith("\n") else norm_txt + "\n"
                    )
                    break

            if len(counts) > 1:
                test_status = "warning_mismatch"
                diff_entries = [
                    {
                        "solution": name,
                        "matches_majority": tuple(toks) == majority_sig,
                        "output": preview_text(raw_txt),
                    }
                    for name, toks, raw_txt in normalized_lists
                    if tuple(toks) != majority_sig
                ]
                if not diff_entries:
                    diff_entries = [
                        {"solution": name, "output": preview_text(raw_txt)}
                        for name, _, raw_txt in normalized_lists
                    ]
                ref_preview = preview_text(canonical_text)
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

        (outputs_dir / f"{stem}.ans").write_text(canonical_text, encoding="utf-8")
        saved_files.append(f"outputs/{stem}.ans")

        (inputs_dir / f"{stem}.ans").write_text(canonical_text, encoding="utf-8")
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
