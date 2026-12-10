from __future__ import annotations

import asyncio
import datetime as dt
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pc2_bridge import (
    SubmissionSpec,
    extension_to_pc2_language,
    run_communication_in_pc2,
    run_custom_checker_in_pc2,
    run_interactive_in_pc2,
)

from ..core.config import load_config
from ..core.errors import SkipStep
from .specs import (
    NON_AC_REJECTION_VERDICTS,
    classify_pc2_verdict,
    find_solutions_by_bucket,
    parse_time_limit_seconds,
    preview_text,
)


async def run_scripted_bucket_check(
    problem_dir: Path,
    buckets: tuple[str, ...],
    *,
    expect_ac: bool,
    out_subdir: str,
    summary_filename: str,
    subdir_name: str,
    script_filename: str,
    pc2_runner: Callable[..., list[Any]],
    log_ext: str,
    mode_label: str,
    setup_step_hint: str,
    max_per_bucket: int | None = None,
    pc2_dir: Path | None = None,
    on_log: Callable[[str], None] | None = None,
    on_warning: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run AC or Wrong/TLE/RE submissions against a CLICS judge script and save `<subdir_name>/<summary_filename>`."""
    inputs_dir = problem_dir / "inputs"
    in_files = sorted(inputs_dir.glob("*.in")) if inputs_dir.is_dir() else []
    if not in_files:
        raise SkipStep("No generated inputs in inputs/")

    judge_path = problem_dir / subdir_name / script_filename
    if not judge_path.is_file():
        raise SkipStep(
            f"Missing {subdir_name}/{script_filename} (run {setup_step_hint} first)"
        )

    tagged_files: list[tuple[str, Path]] = []
    for bucket in buckets:
        for path in find_solutions_by_bucket(
            problem_dir, bucket, max_solutions=max_per_bucket
        ):
            tagged_files.append((bucket, path))
    if not tagged_files:
        b_str = "/".join(buckets)
        raise SkipStep(f"No runnable solutions found in solutions/{{{b_str}}}/")

    cfg = load_config()
    effective_pc2 = pc2_dir or (Path(cfg.pc2_dir) if cfg.pc2_dir else None)
    timeout_sec = parse_time_limit_seconds(problem_dir, default_sec=5)

    specs = [
        SubmissionSpec(path=p, language=extension_to_pc2_language(p))
        for _bucket, p in tagged_files
    ]
    mode_dir = problem_dir / subdir_name
    run_out_dir = mode_dir / out_subdir
    cdp_dir = mode_dir / "cdp" / "config"

    results = await asyncio.to_thread(
        pc2_runner,
        inputs_dir,
        specs,
        judge_path,
        output_dir=run_out_dir,
        pc2_dir=effective_pc2,
        cdp_dir=cdp_dir,
        timeout_sec=timeout_sec,
        on_log=on_log,
    )

    warnings: list[dict[str, Any]] = []
    summary_items: list[dict[str, Any]] = []
    saved_files: list[str] = []
    matched_count = 0
    unexpected_ac_count = 0

    def warn(msg: str) -> None:
        if on_warning:
            on_warning(msg)

    for (bucket, sol_path), res in zip(tagged_files, results, strict=True):
        sol_name = sol_path.name
        sol_stem = sol_path.stem
        rel_sub = f"solutions/{bucket}/{sol_name}"
        verdict_line = res.verdict_line
        actual = classify_pc2_verdict(verdict_line)
        j_msg = str(getattr(res, "judge_message", "") or "").strip()

        if res.output_dir is not None:
            for tc_stem in sorted(res.testcase_outputs.keys()):
                saved_files.append(
                    f"{subdir_name}/{out_subdir}/{sol_stem}/{tc_stem}{log_ext}"
                )
            if (res.output_dir / "verdict.txt").is_file():
                saved_files.append(
                    f"{subdir_name}/{out_subdir}/{sol_stem}/verdict.txt"
                )
            if (res.output_dir / "judgemessage.txt").is_file():
                saved_files.append(
                    f"{subdir_name}/{out_subdir}/{sol_stem}/judgemessage.txt"
                )

        if expect_ac:
            matched = actual == "AC"
            status = "matched" if matched else "ac_failed"
            if matched:
                matched_count += 1
                # Persist reference `.ans` outputs from the first passing AC solution
                # for custom_checker / output_only problems so PC^2 CDP has judge answers.
                if (
                    matched_count == 1
                    and subdir_name in {"custom_checker", "output_only"}
                    and getattr(res, "testcase_outputs", None)
                ):
                    outputs_dir = problem_dir / "outputs"
                    outputs_dir.mkdir(parents=True, exist_ok=True)
                    for tc_stem, raw_out in sorted(res.testcase_outputs.items()):
                        ans_text: str | None = None
                        if isinstance(raw_out, Path) and raw_out.is_file():
                            ans_text = raw_out.read_text(
                                encoding="utf-8", errors="replace"
                            )
                        elif isinstance(raw_out, str):
                            ans_text = raw_out
                        if ans_text is not None:
                            (outputs_dir / f"{tc_stem}.ans").write_text(
                                ans_text, encoding="utf-8"
                            )
                            (inputs_dir / f"{tc_stem}.ans").write_text(
                                ans_text, encoding="utf-8"
                            )
                            for rel_ans in (
                                f"outputs/{tc_stem}.ans",
                                f"inputs/{tc_stem}.ans",
                            ):
                                if rel_ans not in saved_files:
                                    saved_files.append(rel_ans)
            else:
                msg = (
                    f"[WARNING] {mode_label} AC solution {sol_name} failed ({actual}: {verdict_line})"
                    + (f" | {j_msg}" if j_msg else "")
                )
                warnings.append(
                    {
                        "bucket": bucket,
                        "solution": sol_name,
                        "actual_verdict": actual,
                        "verdict_line": verdict_line,
                        "judge_message": j_msg,
                        "message": msg,
                    }
                )
                warn(msg)
        else:
            matched = actual in NON_AC_REJECTION_VERDICTS
            if matched:
                matched_count += 1
                status = "matched" if actual == bucket else "rejected_non_ac"
                if actual != bucket and on_log:
                    on_log(
                        f"[OK] {mode_label} {bucket} solution {sol_name}: rejected as {actual} (non-AC is valid)"
                    )
            elif actual == "AC":
                unexpected_ac_count += 1
                status = "unexpected_ac"
                msg = (
                    f"[WARNING] {mode_label} {bucket} solution {sol_name} passed judge with exit 42 (Yes)!"
                    + (f" | {j_msg}" if j_msg else "")
                )
                warnings.append(
                    {
                        "bucket": bucket,
                        "solution": sol_name,
                        "reason": "unexpected_ac",
                        "actual_verdict": actual,
                        "verdict_line": verdict_line,
                        "judge_message": j_msg,
                        "message": msg,
                    }
                )
                warn(msg)
            else:
                status = "verdict_mismatch"
                ce = str(res.compile_error or "").strip()
                note = j_msg or (preview_text(ce, 120) if ce else "")
                msg = (
                    f"[WARNING] {mode_label} {bucket} solution {sol_name} finished with {actual} "
                    f"({verdict_line})" + (f" | {note}" if note else "")
                )
                warnings.append(
                    {
                        "bucket": bucket,
                        "solution": sol_name,
                        "reason": "verdict_mismatch",
                        "actual_verdict": actual,
                        "verdict_line": verdict_line,
                        "judge_message": j_msg,
                        "message": msg,
                    }
                )
                warn(msg)

        summary_items.append(
            {
                "bucket": bucket,
                "solution": sol_name,
                "stem": sol_stem,
                "rel_path": rel_sub,
                "language": res.language,
                "run_id": res.run_id,
                "verdict_line": verdict_line,
                "actual_verdict": actual,
                "matched": matched,
                "status": status,
                "judge_message": j_msg,
                "compile_error": res.compile_error,
            }
        )

    payload: dict[str, Any] = {
        "updated_at": dt.datetime.now().astimezone().isoformat(),
        "expect_ac": expect_ac,
        "input_count": len(in_files),
        "checked_count": len(summary_items),
        "matched_count": matched_count,
        "unexpected_ac_count": unexpected_ac_count,
        "warning_count": len(warnings),
        "warnings": warnings,
        "solutions": summary_items,
    }
    summary_path = mode_dir / summary_filename
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    saved_files.append(f"{subdir_name}/{summary_filename}")
    payload["summary_path"] = str(summary_path)
    payload["saved_files"] = saved_files
    return payload


async def run_interactive_bucket_check(
    problem_dir: Path,
    buckets: tuple[str, ...],
    *,
    expect_ac: bool,
    out_subdir: str,
    summary_filename: str,
    max_per_bucket: int | None = None,
    pc2_dir: Path | None = None,
    on_log: Callable[[str], None] | None = None,
    on_warning: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run interactive AC or Wrong/TLE/RE submissions against `interactive/validator.py`."""
    return await run_scripted_bucket_check(
        problem_dir,
        buckets,
        expect_ac=expect_ac,
        out_subdir=out_subdir,
        summary_filename=summary_filename,
        subdir_name="interactive",
        script_filename="validator.py",
        pc2_runner=run_interactive_in_pc2,
        log_ext=".interaction.log",
        mode_label="Interactive",
        setup_step_hint="Interactive Setup",
        max_per_bucket=max_per_bucket,
        pc2_dir=pc2_dir,
        on_log=on_log,
        on_warning=on_warning,
    )


async def test_interactive_ac_for_problem(
    problem_dir: Path,
    *,
    max_ac: int = 4,
    pc2_dir: Path | None = None,
    on_log: Callable[[str], None] | None = None,
    on_warning: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run dumped AC solutions against `interactive/validator.py` (expect exit 42)."""
    return await run_interactive_bucket_check(
        problem_dir,
        ("AC",),
        expect_ac=True,
        out_subdir="ac_runs",
        summary_filename="ac_summary.json",
        max_per_bucket=max(1, min(4, int(max_ac))),
        pc2_dir=pc2_dir,
        on_log=on_log,
        on_warning=on_warning,
    )


async def test_interactive_wrong_for_problem(
    problem_dir: Path,
    *,
    max_per_bucket: int | None = None,
    pc2_dir: Path | None = None,
    on_log: Callable[[str], None] | None = None,
    on_warning: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run dumped WA/TLE/RE solutions against `interactive/validator.py` (expect non-AC)."""
    return await run_interactive_bucket_check(
        problem_dir,
        ("WA", "TLE", "RE"),
        expect_ac=False,
        out_subdir="wrong_runs",
        summary_filename="wrong_summary.json",
        max_per_bucket=max_per_bucket,
        pc2_dir=pc2_dir,
        on_log=on_log,
        on_warning=on_warning,
    )


async def test_custom_checker_ac_for_problem(
    problem_dir: Path,
    *,
    max_ac: int = 4,
    pc2_dir: Path | None = None,
    on_log: Callable[[str], None] | None = None,
    on_warning: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run dumped AC solutions against `custom_checker/checker.py` (expect exit 42)."""
    return await run_scripted_bucket_check(
        problem_dir,
        ("AC",),
        expect_ac=True,
        out_subdir="ac_runs",
        summary_filename="ac_summary.json",
        subdir_name="custom_checker",
        script_filename="checker.py",
        pc2_runner=run_custom_checker_in_pc2,
        log_ext=".out",
        mode_label="Custom Checker",
        setup_step_hint="Checker Setup",
        max_per_bucket=max(1, min(4, int(max_ac))),
        pc2_dir=pc2_dir,
        on_log=on_log,
        on_warning=on_warning,
    )


async def test_custom_checker_wrong_for_problem(
    problem_dir: Path,
    *,
    max_per_bucket: int | None = None,
    pc2_dir: Path | None = None,
    on_log: Callable[[str], None] | None = None,
    on_warning: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run dumped WA/TLE/RE solutions against `custom_checker/checker.py` (expect non-AC)."""
    return await run_scripted_bucket_check(
        problem_dir,
        ("WA", "TLE", "RE"),
        expect_ac=False,
        out_subdir="wrong_runs",
        summary_filename="wrong_summary.json",
        subdir_name="custom_checker",
        script_filename="checker.py",
        pc2_runner=run_custom_checker_in_pc2,
        log_ext=".out",
        mode_label="Custom Checker",
        setup_step_hint="Checker Setup",
        max_per_bucket=max_per_bucket,
        pc2_dir=pc2_dir,
        on_log=on_log,
        on_warning=on_warning,
    )


async def test_communication_ac_for_problem(
    problem_dir: Path,
    *,
    max_ac: int = 4,
    pc2_dir: Path | None = None,
    on_log: Callable[[str], None] | None = None,
    on_warning: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run dumped AC solutions against two-pass `communication/harness.py` (expect exit 42)."""
    return await run_scripted_bucket_check(
        problem_dir,
        ("AC",),
        expect_ac=True,
        out_subdir="ac_runs",
        summary_filename="ac_summary.json",
        subdir_name="communication",
        script_filename="harness.py",
        pc2_runner=run_communication_in_pc2,
        log_ext=".comm.log",
        mode_label="Communication",
        setup_step_hint="Comm Setup",
        max_per_bucket=max(1, min(4, int(max_ac))),
        pc2_dir=pc2_dir,
        on_log=on_log,
        on_warning=on_warning,
    )


async def test_communication_wrong_for_problem(
    problem_dir: Path,
    *,
    max_per_bucket: int | None = None,
    pc2_dir: Path | None = None,
    on_log: Callable[[str], None] | None = None,
    on_warning: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run dumped WA/TLE/RE solutions against `communication/harness.py` (expect non-AC)."""
    return await run_scripted_bucket_check(
        problem_dir,
        ("WA", "TLE", "RE"),
        expect_ac=False,
        out_subdir="wrong_runs",
        summary_filename="wrong_summary.json",
        subdir_name="communication",
        script_filename="harness.py",
        pc2_runner=run_communication_in_pc2,
        log_ext=".comm.log",
        mode_label="Communication",
        setup_step_hint="Comm Setup",
        max_per_bucket=max_per_bucket,
        pc2_dir=pc2_dir,
        on_log=on_log,
        on_warning=on_warning,
    )


async def test_output_only_ac_for_problem(
    problem_dir: Path,
    *,
    max_ac: int = 4,
    pc2_dir: Path | None = None,
    on_log: Callable[[str], None] | None = None,
    on_warning: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run dumped AC solutions against `output_only/checker.py` (expect exit 42)."""
    return await run_scripted_bucket_check(
        problem_dir,
        ("AC",),
        expect_ac=True,
        out_subdir="ac_runs",
        summary_filename="ac_summary.json",
        subdir_name="output_only",
        script_filename="checker.py",
        pc2_runner=run_custom_checker_in_pc2,
        log_ext=".out",
        mode_label="Output-Only",
        setup_step_hint="Output-Only Setup",
        max_per_bucket=max(1, min(4, int(max_ac))),
        pc2_dir=pc2_dir,
        on_log=on_log,
        on_warning=on_warning,
    )


async def test_output_only_wrong_for_problem(
    problem_dir: Path,
    *,
    max_per_bucket: int | None = None,
    pc2_dir: Path | None = None,
    on_log: Callable[[str], None] | None = None,
    on_warning: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run dumped WA/TLE/RE solutions against `output_only/checker.py` (expect non-AC)."""
    return await run_scripted_bucket_check(
        problem_dir,
        ("WA", "TLE", "RE"),
        expect_ac=False,
        out_subdir="wrong_runs",
        summary_filename="wrong_summary.json",
        subdir_name="output_only",
        script_filename="checker.py",
        pc2_runner=run_custom_checker_in_pc2,
        log_ext=".out",
        mode_label="Output-Only",
        setup_step_hint="Output-Only Setup",
        max_per_bucket=max_per_bucket,
        pc2_dir=pc2_dir,
        on_log=on_log,
        on_warning=on_warning,
    )
