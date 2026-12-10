from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

from ..cf import DetectedProblem, is_valid_submission_source, sanitize_filename
from .models import (
    STEP_CACHE_FILENAME,
    DumpOptions,
    ProblemFlowState,
    resolve_active_branch,
)


def _has_required_polygon_testlib(prob_dir: Path) -> bool:
    """Return True if the problem already has all required Polygon `testlib.h` C++ files."""
    poly_dir = prob_dir / "polygon"
    has_val = (poly_dir / "validator.cpp").is_file() or (
        prob_dir / "validator.cpp"
    ).is_file()
    if not has_val:
        return False
    branch = resolve_active_branch(prob_dir)
    if branch == "interactive":
        return any(
            p.is_file()
            for p in (
                poly_dir / "interactor.cpp",
                prob_dir / "interactive" / "interactor.cpp",
                prob_dir / "interactor.cpp",
            )
        )
    if branch in {"custom_checker", "output_only"}:
        return any(
            p.is_file()
            for p in (
                poly_dir / "checker.cpp",
                prob_dir / "custom_checker" / "checker.cpp",
                prob_dir / "output_only" / "checker.cpp",
                prob_dir / "checker.cpp",
            )
        )
    return True


def _manifest_solutions_valid(prob_dir: Path) -> bool:
    """Return False if manifest is missing or any dumped solution file contains 'N/A'/invalid source."""
    manifest_file = prob_dir / "solutions" / "manifest.json"
    if not manifest_file.is_file():
        return False
    try:
        data = json.loads(manifest_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    for item in data.get("solutions") or []:
        rel = str(item.get("file") or "")
        if not rel:
            return False
        sol_path = prob_dir / "solutions" / rel
        if not sol_path.is_file():
            return False
        try:
            if not is_valid_submission_source(
                sol_path.read_text(encoding="utf-8", errors="replace")
            ):
                return False
        except OSError:
            return False
    return True


def _infer_disk_cache(prob_dir: Path, _prob: DetectedProblem) -> dict[str, Any]:
    """Infer completed step records from pre-existing files on disk when no step_cache.json exists."""
    if not prob_dir.is_dir():
        return {}
    steps: dict[str, dict[str, Any]] = {}
    saved_files: list[str] = []

    if (prob_dir / "problem.json").is_file():
        saved_files.append("problem.json")
        steps["fetch_statement"] = {
            "status": "done",
            "detail": "Cached on disk (problem.json)",
            "duration_ms": 0,
        }
        if (prob_dir / "statement.html").is_file():
            saved_files.append("statement.html")
        if (prob_dir / "statement.md").is_file():
            saved_files.append("statement.md")
        steps["save_files"] = {
            "status": "done",
            "detail": "Cached on disk",
            "duration_ms": 0,
        }

    samples_dir = prob_dir / "samples"
    if samples_dir.is_dir():
        sample_files = sorted(p.name for p in samples_dir.iterdir() if p.is_file())
        if any(name.endswith(".in") for name in sample_files):
            saved_files.extend(f"samples/{name}" for name in sample_files)
            steps["save_samples"] = {
                "status": "done",
                "detail": "Cached on disk (samples/)",
                "duration_ms": 0,
            }

    images_dir = prob_dir / "images"
    if images_dir.is_dir():
        img_files = sorted(p.name for p in images_dir.iterdir() if p.is_file())
        if img_files:
            saved_files.extend(f"images/{name}" for name in img_files)
            steps["download_images"] = {
                "status": "done",
                "detail": f"Cached on disk ({len(img_files)} image(s))",
                "duration_ms": 0,
            }

    pt_file = prob_dir / "problem_type.json"
    if pt_file.is_file():
        saved_files.append("problem_type.json")
        detail = "Cached on disk"
        is_unextracted_pdf_stub = False
        try:
            pt_data = json.loads(pt_file.read_text(encoding="utf-8"))
            ptype = str(pt_data.get("problem_type") or "unknown")
            tag = " [INTERACTIVE]" if pt_data.get("is_interactive") else ""
            detail = f"{ptype}{tag}"
            if pt_data.get("extracted_from_pdf") and (prob_dir / "statement.md").is_file():
                steps["pdf_extract"] = {
                    "status": "done",
                    "detail": f"Extracted {ptype} statement from PDF",
                    "duration_ms": 0,
                }
            elif ptype == "pdf_only" and not pt_data.get("extracted_from_pdf") and not (
                prob_dir / "statement.md"
            ).is_file():
                is_unextracted_pdf_stub = True
        except (OSError, json.JSONDecodeError):
            pass
        if not is_unextracted_pdf_stub:
            steps["detect_type"] = {"status": "done", "detail": detail, "duration_ms": 0}

    inputs_dir = prob_dir / "inputs"
    if (prob_dir / "generator.py").is_file() and inputs_dir.is_dir():
        in_files = sorted(p.name for p in inputs_dir.glob("*.in") if p.is_file())
        if in_files:
            saved_files.append("generator.py")
            saved_files.extend(f"inputs/{name}" for name in in_files)
            steps["generate_tests"] = {
                "status": "done",
                "detail": f"Generated {len(in_files)} input(s) in inputs/",
                "duration_ms": 0,
            }

    manifest_file = prob_dir / "solutions" / "manifest.json"
    if manifest_file.is_file() and _manifest_solutions_valid(prob_dir):
        saved_files.append("solutions/manifest.json")
        detail = "Cached on disk (solutions/)"
        try:
            m_data = json.loads(manifest_file.read_text(encoding="utf-8"))
            c = m_data.get("counts") or {}
            detail = f"AC:{c.get('AC', 0)} WA:{c.get('WA', 0)} TLE:{c.get('TLE', 0)} RE:{c.get('RE', 0)}"
            for sol in m_data.get("solutions") or []:
                rel = sol.get("file")
                if rel:
                    saved_files.append(f"solutions/{rel}")
        except (OSError, json.JSONDecodeError):
            pass
        steps["dump_solutions"] = {"status": "done", "detail": detail, "duration_ms": 0}
        if (prob_dir / "solutions" / "AC" / "ai_solution.cpp").is_file():
            steps["generate_solution"] = {
                "status": "done",
                "detail": "ai_solution.cpp (cached)",
                "duration_ms": 0,
            }

    ac_summary_file = prob_dir / "ac_outputs" / "summary.json"
    if ac_summary_file.is_file():
        saved_files.append("ac_outputs/summary.json")
        detail = "Cached on disk (ac_outputs/)"
        try:
            ac_data = json.loads(ac_summary_file.read_text(encoding="utf-8"))
            detail = (
                f"Ran {ac_data.get('ac_count', 0)} AC on "
                f"{ac_data.get('input_count', 0)} input(s)"
            )
            for sol in ac_data.get("solutions") or []:
                for rel in (sol.get("outputs") or {}).values():
                    if rel and rel not in saved_files:
                        saved_files.append(rel)
        except (OSError, json.JSONDecodeError):
            pass
        steps["run_ac_pc2"] = {"status": "done", "detail": detail, "duration_ms": 0}

    verify_report_file = prob_dir / "verification_report.json"
    if verify_report_file.is_file():
        saved_files.append("verification_report.json")
        detail = "Cached verification_report.json"
        try:
            vr = json.loads(verify_report_file.read_text(encoding="utf-8"))
            matched = int(vr.get("matched_tests", 0))
            total = int(vr.get("total_tests", 0))
            warn_cnt = int(vr.get("warning_count", 0))
            mode = str(vr.get("mode") or "standard")
            eps = vr.get("eps")
            mode_tag = f"float(eps={eps:g})" if isinstance(eps, (int, float)) else mode
            detail = (
                f"{matched}/{total} matched, {warn_cnt} warning(s) [{mode_tag}]"
                if warn_cnt
                else f"{matched}/{total} matched [{mode_tag}]"
            )
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            pass
        outputs_dir = prob_dir / "outputs"
        if outputs_dir.is_dir():
            for ans in sorted(outputs_dir.glob("*.ans")):
                saved_files.append(f"outputs/{ans.name}")
        if inputs_dir.is_dir():
            for ans in sorted(inputs_dir.glob("*.ans")):
                saved_files.append(f"inputs/{ans.name}")
        steps["verify_outputs"] = {"status": "done", "detail": detail, "duration_ms": 0}

    for bucket, step_key in (("WA", "check_wa"), ("TLE", "check_tle"), ("RE", "check_re")):
        chk_summary = prob_dir / "check_outputs" / bucket / "summary.json"
        if not chk_summary.is_file():
            continue
        saved_files.append(f"check_outputs/{bucket}/summary.json")
        detail = f"Cached on disk (check_outputs/{bucket}/)"
        try:
            chk_data = json.loads(chk_summary.read_text(encoding="utf-8"))
            matched = int(chk_data.get("matched_count", 0))
            total = int(chk_data.get("checked_count", 0))
            warn_cnt = int(chk_data.get("warning_count", 0))
            unexp_ac = int(chk_data.get("unexpected_ac_count", 0))
            if warn_cnt:
                extra = f" ({unexp_ac} got AC!)" if unexp_ac else ""
                detail = f"{matched}/{total} {bucket} matched, {warn_cnt} warning(s){extra}"
            else:
                detail = f"{matched}/{total} {bucket} matched"
            for sol in chk_data.get("solutions") or []:
                for rel in (sol.get("outputs") or {}).values():
                    if rel and rel not in saved_files:
                        saved_files.append(rel)
                vfile = sol.get("verdict_file")
                if vfile and vfile not in saved_files:
                    saved_files.append(vfile)
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            pass
        steps[step_key] = {"status": "done", "detail": detail, "duration_ms": 0}

    scripted_modes: tuple[tuple[str, str, str, str, str, str, str], ...] = (
        ("interactive", "generator.py", "validator.py", "interactive_setup", "interactive_test_ac", "interactive_test_wrong", "Interactive"),
        ("custom_checker", "generator.py", "checker.py", "checker_setup", "checker_test_ac", "checker_test_wrong", "Checker"),
        ("communication", "generator.py", "harness.py", "comm_setup", "comm_test_ac", "comm_test_wrong", "Comm"),
        ("output_only", "extractor.py", "checker.py", "output_only_setup", "output_only_test_ac", "output_only_test_wrong", "Out-Only"),
    )
    for subdir, pfile, jfile, setup_k, ac_k, wr_k, lbl in scripted_modes:
        if (prob_dir / subdir / jfile).is_file() and (prob_dir / subdir / pfile).is_file() and inputs_dir.is_dir():
            in_files = sorted(p.name for p in inputs_dir.glob("*.in") if p.is_file())
            if in_files:
                saved_files.extend([f"{subdir}/{pfile}", f"{subdir}/{jfile}"])
                steps[setup_k] = {
                    "status": "done",
                    "detail": f"{jfile} + {len(in_files)} {lbl.lower()} input(s)",
                    "duration_ms": 0,
                }
        for fname, step_key, prefix_lbl in (
            ("ac_summary.json", ac_k, "AC"),
            ("wrong_summary.json", wr_k, "Wrong"),
        ):
            isum = prob_dir / subdir / fname
            if isum.is_file():
                saved_files.append(f"{subdir}/{fname}")
                detail = f"Cached {lbl} {prefix_lbl} runs"
                try:
                    idata = json.loads(isum.read_text(encoding="utf-8"))
                    matched = int(idata.get("matched_count", 0))
                    total = int(idata.get("checked_count", 0))
                    warn_cnt = int(idata.get("warning_count", 0))
                    detail = (
                        f"{matched}/{total} {prefix_lbl} passed, {warn_cnt} warning(s)"
                        if warn_cnt
                        else f"{matched}/{total} {prefix_lbl} matched"
                    )
                except (OSError, json.JSONDecodeError, TypeError, ValueError):
                    pass
                steps[step_key] = {"status": "done", "detail": detail, "duration_ms": 0}

    if _has_required_polygon_testlib(prob_dir):
        poly_dir = prob_dir / "polygon"
        poly_files = (
            sorted(p.name for p in poly_dir.glob("*.cpp"))
            if poly_dir.is_dir()
            else []
        )
        saved_files.extend(f"polygon/{name}" for name in poly_files)
        steps["polygon_testlib"] = {
            "status": "done",
            "detail": (
                f"Cached: {', '.join(poly_files)}"
                if poly_files
                else "Cached Polygon testlib C++"
            ),
            "duration_ms": 0,
        }

    if not steps:
        return {}
    return {"steps": steps, "saved_files": saved_files, "chat_log": []}


def load_problem_step_cache(
    prob_dir: Path, prob: DetectedProblem | None = None
) -> dict[str, Any]:
    """Load persisted `step_cache.json`, merging in inferred disk artifacts if `prob` is provided."""
    cache_path = prob_dir / STEP_CACHE_FILENAME
    data: dict[str, Any] = {}
    if cache_path.is_file():
        try:
            loaded = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, json.JSONDecodeError):
            data = {}

    if prob is None:
        return data

    inferred = _infer_disk_cache(prob_dir, prob)
    if not data:
        return inferred
    if not inferred:
        return data

    merged_steps = dict(inferred.get("steps") or {})
    merged_steps.update(dict(data.get("steps") or {}))
    merged_files = list(data.get("saved_files") or [])
    for rel in inferred.get("saved_files") or []:
        if rel not in merged_files:
            merged_files.append(rel)
    data = dict(data)
    data["steps"] = merged_steps
    data["saved_files"] = merged_files
    return data


def save_problem_step_cache(
    contest_id: int,
    prob_dir: Path,
    flow: ProblemFlowState,
) -> Path:
    """Persist completed/skipped steps, cycle history, and recent chat to `step_cache.json`."""
    prob_dir.mkdir(parents=True, exist_ok=True)
    cache_path = prob_dir / STEP_CACHE_FILENAME
    existing = load_problem_step_cache(prob_dir)

    merged_steps: dict[str, dict[str, Any]] = dict(existing.get("steps") or {})
    for step in flow.steps:
        if step.status in {"done", "skipped"}:
            merged_steps[step.key] = {
                "label": step.label,
                "status": step.status,
                "detail": step.detail,
                "duration_ms": step.duration_ms,
                "visits": step.visits,
            }
        elif step.status in {"failed", "pending"} and step.key in merged_steps:
            merged_steps.pop(step.key, None)

    merged_files: list[str] = list(existing.get("saved_files") or [])
    for fname in flow.saved_files:
        if fname not in merged_files:
            merged_files.append(fname)

    payload = {
        "contest_id": contest_id,
        "problem_index": flow.index,
        "updated_at": dt.datetime.now().astimezone().isoformat(),
        "cycle_count": flow.cycle_count,
        "cycle_history": list(flow.cycle_history[-20:]),
        "steps": merged_steps,
        "saved_files": merged_files,
        "chat_log": [
            {
                "timestamp": c.timestamp,
                "role": c.role,
                "step_label": c.step_label,
                "text": c.text,
                **({"details": c.details} if c.details else {}),
            }
            for c in flow.chat_log[-80:]
        ],
    }
    cache_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return cache_path


def clear_contest_step_cache(contest_id: int, output_dir: Path) -> int:
    """Delete all per-problem `step_cache.json` files for a contest."""
    contest_dir = output_dir / sanitize_filename(str(contest_id), fallback=str(contest_id))
    if not contest_dir.is_dir():
        return 0
    removed = 0
    for cache_file in contest_dir.glob(f"*/{STEP_CACHE_FILENAME}"):
        cache_file.unlink(missing_ok=True)
        removed += 1
    return removed


def is_cached_step_valid(
    step_key: str,
    status: str,
    prob_dir: Path,
    prob: DetectedProblem,
    opts: DumpOptions,
) -> bool:
    """Validate whether a cached step's required output files still exist on disk."""
    if status not in {"done", "skipped"}:
        return False
    if step_key == "fetch_statement":
        return status == "done" and (
            prob.has_statement or (prob_dir / "problem.json").is_file()
        )
    if step_key == "save_files":
        if status != "done" or not (prob_dir / "problem.json").is_file():
            return False
        if opts.save_html and prob.statement_html and not (prob_dir / "statement.html").is_file():
            return False
        return not (
            opts.save_markdown
            and prob.statement_text
            and not (prob_dir / "statement.md").is_file()
        )
    if step_key == "save_samples":
        if status == "skipped":
            return not prob.samples or not opts.save_samples
        samples_dir = prob_dir / "samples"
        return samples_dir.is_dir() and any(samples_dir.glob("*.in"))
    if step_key == "download_images":
        if status == "skipped":
            return True
        images_dir = prob_dir / "images"
        return images_dir.is_dir() and any(images_dir.iterdir())
    if step_key == "detect_type":
        if status == "skipped":
            return True
        pt_f = prob_dir / "problem_type.json"
        if not pt_f.is_file():
            return False
        try:
            pt_d = json.loads(pt_f.read_text(encoding="utf-8"))
            if (
                str(pt_d.get("problem_type") or "") == "pdf_only"
                and not pt_d.get("extracted_from_pdf")
                and not (prob_dir / "statement.md").is_file()
            ):
                return False
        except (OSError, json.JSONDecodeError):
            return False
        return True
    if step_key == "generate_solution":
        if status == "skipped":
            return True
        return (
            (prob_dir / "solutions" / "AC" / "ai_solution.cpp").is_file()
            and _manifest_solutions_valid(prob_dir)
        )
    if step_key == "generate_tests":
        if status == "skipped":
            return True
        inputs_dir = prob_dir / "inputs"
        return (
            (prob_dir / "generator.py").is_file()
            and inputs_dir.is_dir()
            and any(inputs_dir.glob("*.in"))
        )
    if step_key == "dump_solutions":
        if status == "skipped":
            return True
        return _manifest_solutions_valid(prob_dir)
    if step_key == "run_ac_pc2":
        if status == "skipped":
            return True
        return (prob_dir / "ac_outputs" / "summary.json").is_file()
    if step_key == "verify_outputs":
        if status == "skipped":
            return True
        return (prob_dir / "verification_report.json").is_file()
    check_bucket_map = {"check_wa": "WA", "check_tle": "TLE", "check_re": "RE"}
    if step_key in check_bucket_map:
        if status == "skipped":
            return True
        bucket = check_bucket_map[step_key]
        return (prob_dir / "check_outputs" / bucket / "summary.json").is_file()
    if step_key == "pdf_extract":
        if status == "skipped":
            return True
        return (prob_dir / "statement.md").is_file() and (
            prob_dir / "problem_type.json"
        ).is_file()
    if step_key == "polygon_testlib":
        if status == "skipped":
            return True
        return _has_required_polygon_testlib(prob_dir)
    scripted_cache_map: dict[str, tuple[str, str, str | None]] = {
        "interactive_setup": ("interactive", "validator.py", "generator.py"),
        "interactive_test_ac": ("interactive", "ac_summary.json", None),
        "interactive_test_wrong": ("interactive", "wrong_summary.json", None),
        "checker_setup": ("custom_checker", "checker.py", "generator.py"),
        "checker_test_ac": ("custom_checker", "ac_summary.json", None),
        "checker_test_wrong": ("custom_checker", "wrong_summary.json", None),
        "comm_setup": ("communication", "harness.py", "generator.py"),
        "comm_test_ac": ("communication", "ac_summary.json", None),
        "comm_test_wrong": ("communication", "wrong_summary.json", None),
        "output_only_setup": ("output_only", "checker.py", "extractor.py"),
        "output_only_test_ac": ("output_only", "ac_summary.json", None),
        "output_only_test_wrong": ("output_only", "wrong_summary.json", None),
    }
    if step_key in scripted_cache_map:
        if status == "skipped":
            return True
        subdir, req_a, req_b = scripted_cache_map[step_key]
        if req_b is not None:
            inputs_dir = prob_dir / "inputs"
            return (
                (prob_dir / subdir / req_a).is_file()
                and (prob_dir / subdir / req_b).is_file()
                and inputs_dir.is_dir()
                and any(inputs_dir.glob("*.in"))
            )
        return (prob_dir / subdir / req_a).is_file()
    return True
