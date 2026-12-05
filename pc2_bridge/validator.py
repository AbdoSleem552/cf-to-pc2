from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import IO

from .cdp import build_cdp
from .models import (
    DEFAULT_CONFIG_PATH,
    PC2RunResult,
    SubmissionSpec,
    extension_to_pc2_language,
    run_cmd,
)


def run_custom_validator(
    validator_path: Path,
    work_dir: Path,
    testcases_dir: Path,
) -> tuple[str, list[str]]:
    """Run a CLICS custom validator (`exit 42=AC, 43=WA`) against PC^2 `teamoutput.*.txt`."""
    exec_dir = work_dir / "executesite1judge1"
    in_files = sorted(testcases_dir.glob("*.in"))
    details: list[str] = []

    with tempfile.TemporaryDirectory(prefix="pc2_val_fb_") as fb_tmp:
        fb_dir = Path(fb_tmp)
        for idx, in_file in enumerate(in_files):
            ans_file = in_file.with_suffix(".ans")
            team_out = exec_dir / f"teamoutput.{idx}.txt"
            if not team_out.exists():
                return "Wrong Answer", [f"{in_file.name}: missing {team_out.name}"]

            with team_out.open("r", encoding="utf-8", errors="replace") as out_f:
                proc = subprocess.run(
                    [
                        sys.executable,
                        str(validator_path),
                        str(in_file),
                        str(ans_file),
                        str(fb_dir),
                    ],
                    stdin=out_f,
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )

            fb_msg = ""
            fb_file = fb_dir / "judgemessage.txt"
            if fb_file.exists():
                lines = (
                    fb_file.read_text(encoding="utf-8", errors="replace")
                    .strip()
                    .splitlines()
                )
                fb_msg = lines[-1] if lines else ""

            if proc.returncode == 42:
                details.append(f"{in_file.name}: AC {fb_msg}".strip())
            elif proc.returncode == 43:
                details.append(f"{in_file.name}: WA (exit=43) {fb_msg}".strip())
                return "Wrong Answer", details
            else:
                details.append(
                    f"{in_file.name}: Judge Error (exit={proc.returncode}) {fb_msg}".strip()
                )
                return f"Judge Error (exit={proc.returncode})", details

    return "Yes", details


def _compile_submission_for_local_exec(
    solution_path: Path, language: str, build_dir: Path
) -> tuple[list[str] | None, str]:
    """Compile `solution_path` using PC^2's configured compilers. Return `(argv, compile_error)`."""
    if language == "Python":
        res = run_cmd(
            [sys.executable, "-m", "py_compile", str(solution_path)],
            cwd=build_dir,
            timeout=20,
        )
        if res.returncode != 0:
            return None, (res.stderr or res.stdout).strip()
        return [sys.executable, "-u", str(solution_path)], ""

    if language in {"GNU C++", "GNU C"}:
        exe_path = build_dir / f"{solution_path.stem}.exe"
        cmd = (
            ["g++", "-O2", "-std=gnu++23", "-o", str(exe_path), str(solution_path)]
            if language == "GNU C++"
            else ["gcc", "-O2", "-std=gnu17", "-o", str(exe_path), str(solution_path)]
        )
        res = run_cmd(cmd, cwd=build_dir, timeout=30)
        if res.returncode != 0 or not exe_path.is_file():
            return None, (res.stderr or res.stdout).strip()
        return [str(exe_path)], ""

    if language == "Java":
        src_text = solution_path.read_text(encoding="utf-8", errors="replace")
        cls_match = re.search(r"\bpublic\s+class\s+([A-Za-z_]\w*)", src_text)
        cls_name = cls_match.group(1) if cls_match else "Main"
        java_copy = build_dir / f"{cls_name}.java"
        shutil.copy2(solution_path, java_copy)
        res = run_cmd(
            ["javac", "-encoding", "UTF-8", str(java_copy)],
            cwd=build_dir,
            timeout=30,
        )
        if res.returncode != 0:
            return None, (res.stderr or res.stdout).strip()
        return ["java", "-Xmx1024m", "-cp", str(build_dir), cls_name], ""

    return None, f"Unsupported language: {language}"


def _terminate_proc(proc: subprocess.Popen[bytes] | subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            capture_output=True,
            timeout=5,
            check=False,
        )
    else:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()


def _pump_stream(
    src: IO[bytes] | None,
    dst: IO[bytes] | None,
    log_lines: list[str],
    prefix: str,
    counter: list[int],
) -> None:
    if src is None:
        return
    try:
        for raw_line in iter(src.readline, b""):
            counter[0] += len(raw_line)
            decoded = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
            if len(log_lines) < 200:
                log_lines.append(f"{prefix}: {decoded}")
            if dst is not None:
                try:
                    dst.write(raw_line)
                    dst.flush()
                except (BrokenPipeError, OSError, ValueError):
                    break
    except (OSError, ValueError):
        pass
    finally:
        if dst is not None:
            with contextlib.suppress(OSError, ValueError):
                dst.close()


def _run_interactive_testcase(
    sol_cmd: list[str],
    validator_path: Path,
    in_file: Path,
    ans_file: Path,
    fb_dir: Path,
    *,
    cwd: Path,
    timeout_sec: int,
) -> tuple[str, str, str]:
    """Run one `(submission, validator)` pipe session and return `(code, judge_msg, transcript)`."""
    val_cmd = [
        sys.executable,
        "-u",
        str(validator_path),
        str(in_file),
        str(ans_file),
        str(fb_dir),
    ]
    sub_proc = subprocess.Popen(
        sol_cmd,
        cwd=str(cwd),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    val_proc = subprocess.Popen(
        val_cmd,
        cwd=str(validator_path.parent),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    transcript: list[str] = []
    sub_bytes = [0]
    val_bytes = [0]
    t_v2s = threading.Thread(
        target=_pump_stream,
        args=(val_proc.stdout, sub_proc.stdin, transcript, "J->S", val_bytes),
        daemon=True,
    )
    t_s2v = threading.Thread(
        target=_pump_stream,
        args=(sub_proc.stdout, val_proc.stdin, transcript, "S->J", sub_bytes),
        daemon=True,
    )
    t_v2s.start()
    t_s2v.start()

    deadline = time.monotonic() + max(1.0, float(timeout_sec) + 0.5)
    timed_out = False
    while time.monotonic() < deadline:
        val_done = val_proc.poll() is not None
        sub_done = sub_proc.poll() is not None
        if val_done and sub_done:
            break
        if val_done and not sub_done:
            sub_proc.poll()
            try:
                sub_proc.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                _terminate_proc(sub_proc)
            break
        time.sleep(0.03)
    else:
        if val_proc.poll() is None or sub_proc.poll() is None:
            timed_out = True

    if timed_out:
        _terminate_proc(sub_proc)
        _terminate_proc(val_proc)

    for thr in (t_v2s, t_s2v):
        thr.join(timeout=1.0)

    sub_stderr = b""
    val_stderr = b""
    if sub_proc.stderr is not None:
        with contextlib.suppress(OSError, ValueError):
            sub_stderr = sub_proc.stderr.read()
    if val_proc.stderr is not None:
        with contextlib.suppress(OSError, ValueError):
            val_stderr = val_proc.stderr.read()

    fb_file = fb_dir / "judgemessage.txt"
    judge_msg = (
        fb_file.read_text(encoding="utf-8", errors="replace").strip()
        if fb_file.is_file()
        else ""
    )
    if not judge_msg and val_stderr:
        judge_msg = val_stderr.decode("utf-8", errors="replace").strip()

    val_rc = val_proc.returncode
    sub_rc = sub_proc.returncode

    if timed_out:
        return "TLE", judge_msg or f"Exceeded {timeout_sec}s time limit", "\n".join(transcript)
    if val_rc == 42:
        if sub_rc not in (0, None):
            err_txt = sub_stderr.decode("utf-8", errors="replace").strip()
            return "RE", err_txt or f"Solution exited with code {sub_rc}", "\n".join(transcript)
        return "AC", judge_msg, "\n".join(transcript)
    if val_rc == 43:
        if sub_rc not in (0, None) and sub_bytes[0] == 0:
            err_txt = sub_stderr.decode("utf-8", errors="replace").strip()
            return "RE", err_txt or f"Solution crashed (exit {sub_rc})", "\n".join(transcript)
        return "WA", judge_msg or "Validator returned exit 43 (WA)", "\n".join(transcript)
    if sub_rc not in (0, None) and sub_bytes[0] == 0:
        err_txt = sub_stderr.decode("utf-8", errors="replace").strip()
        return "RE", err_txt or f"Solution crashed (exit {sub_rc})", "\n".join(transcript)
    return (
        "JE",
        f"Validator exited with code {val_rc} (expected 42=AC or 43=WA)"
        + (f": {judge_msg}" if judge_msg else ""),
        "\n".join(transcript),
    )


def _run_custom_checker_testcase(
    sol_cmd: list[str],
    checker_path: Path,
    in_file: Path,
    ans_file: Path,
    fb_dir: Path,
    *,
    cwd: Path,
    timeout_sec: int,
) -> tuple[str, str, str]:
    """Run compiled submission against `.in` and judge captured output via CLICS `checker_path` (`42=AC, 43=WA`)."""
    in_bytes = in_file.read_bytes()
    try:
        sub_proc = subprocess.run(
            sol_cmd,
            cwd=str(cwd),
            input=in_bytes,
            capture_output=True,
            timeout=max(1.0, float(timeout_sec) + 0.5),
            check=False,
        )
    except subprocess.TimeoutExpired:
        return "TLE", f"Exceeded {timeout_sec}s time limit", ""

    sub_out = sub_proc.stdout.decode("utf-8", errors="replace")
    sub_err = sub_proc.stderr.decode("utf-8", errors="replace").strip()
    if sub_proc.returncode != 0:
        return "RE", sub_err or f"Solution exited with code {sub_proc.returncode}", sub_out

    chk_proc = subprocess.run(
        [
            sys.executable,
            "-u",
            str(checker_path),
            str(in_file),
            str(ans_file),
            str(fb_dir),
        ],
        cwd=str(checker_path.parent),
        input=sub_proc.stdout,
        capture_output=True,
        timeout=max(5.0, float(timeout_sec) * 2.0),
        check=False,
    )
    fb_file = fb_dir / "judgemessage.txt"
    judge_msg = (
        fb_file.read_text(encoding="utf-8", errors="replace").strip()
        if fb_file.is_file()
        else ""
    )
    if not judge_msg and chk_proc.stderr:
        judge_msg = chk_proc.stderr.decode("utf-8", errors="replace").strip()
    if chk_proc.returncode == 42:
        return "AC", judge_msg, sub_out
    if chk_proc.returncode == 43:
        return "WA", judge_msg or "Checker returned exit 43 (WA)", sub_out
    return (
        "JE",
        f"Checker exited with code {chk_proc.returncode} (expected 42=AC or 43=WA)"
        + (f": {judge_msg}" if judge_msg else ""),
        sub_out,
    )


def _run_communication_testcase(
    sol_cmd: list[str],
    harness_path: Path,
    in_file: Path,
    ans_file: Path,
    fb_dir: Path,
    *,
    cwd: Path,
    timeout_sec: int,
) -> tuple[str, str, str]:
    """Run two-pass communication CLICS `harness_path` with `PC2_SUBMISSION_CMD` env."""
    env = {
        **os.environ,
        "PC2_SUBMISSION_CMD": json.dumps(sol_cmd),
        "PC2_SUBMISSION_CWD": str(cwd),
        "PC2_TIMEOUT_SEC": str(max(1, int(timeout_sec))),
    }
    try:
        proc = subprocess.run(
            [
                sys.executable,
                "-u",
                str(harness_path),
                str(in_file),
                str(ans_file),
                str(fb_dir),
            ],
            cwd=str(harness_path.parent),
            env=env,
            capture_output=True,
            text=True,
            timeout=max(2.0, float(timeout_sec) * 3.0 + 1.0),
            check=False,
        )
    except subprocess.TimeoutExpired:
        return "TLE", f"Exceeded {timeout_sec}s communication limit", ""

    fb_file = fb_dir / "judgemessage.txt"
    judge_msg = (
        fb_file.read_text(encoding="utf-8", errors="replace").strip()
        if fb_file.is_file()
        else ""
    )
    if not judge_msg and proc.stderr:
        judge_msg = proc.stderr.strip()
    log_txt = proc.stdout.strip()
    if proc.returncode == 42:
        return "AC", judge_msg, log_txt
    if proc.returncode == 43:
        return "WA", judge_msg or "Harness returned exit 43 (WA)", log_txt
    return (
        "JE",
        f"Harness exited with code {proc.returncode} (expected 42=AC or 43=WA)"
        + (f": {judge_msg}" if judge_msg else ""),
        log_txt,
    )


def _run_scripted_in_pc2(
    testcases_dir: Path,
    submissions: list[SubmissionSpec],
    judge_script_path: Path,
    *,
    testcase_runner: Callable[..., tuple[str, str, str]],
    validation_mode: str,
    log_ext: str,
    mode_label: str,
    output_dir: Path | None = None,
    pc2_dir: Path | None = None,
    cdp_dir: Path | None = None,
    config_path: Path = DEFAULT_CONFIG_PATH,
    timeout_sec: int = 5,
    on_log: Callable[[str], None] | None = None,
) -> list[PC2RunResult]:
    """Shared PC^2 CDP + local execution harness for interactive, custom_checker, communication, and output_only."""
    if not submissions:
        raise ValueError("At least one submission is required.")
    if not judge_script_path.is_file():
        raise FileNotFoundError(f"{mode_label} script not found: {judge_script_path}")

    def log(msg: str) -> None:
        if on_log:
            on_log(msg)

    _ = (pc2_dir, config_path)
    tc_dir = testcases_dir.resolve()
    in_files = sorted(tc_dir.glob("*.in"))
    if not in_files:
        raise FileNotFoundError(f"No .in files found in {tc_dir}")

    if cdp_dir is not None:
        build_cdp(
            cdp_dir,
            tc_dir,
            timeout_sec=max(1, int(timeout_sec)),
            allow_missing_ans=True,
            interactive_validator=judge_script_path,
            validation_mode=validation_mode,
        )
        log(f"Built PC^2 {mode_label} CDP at {cdp_dir}")

    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)

    results: list[PC2RunResult] = []
    with tempfile.TemporaryDirectory(prefix="pc2_judge_run_") as tmp_root_str:
        tmp_root = Path(tmp_root_str)
        for rid, spec in enumerate(submissions, start=1):
            lang = spec.language or extension_to_pc2_language(spec.path)
            build_dir = tmp_root / f"run_{rid}_{spec.path.stem}"
            build_dir.mkdir(parents=True, exist_ok=True)

            sol_cmd, compile_err = _compile_submission_for_local_exec(
                spec.path.resolve(), lang, build_dir
            )
            run_out_dir = output_dir / spec.path.stem if output_dir is not None else None
            if run_out_dir is not None:
                run_out_dir.mkdir(parents=True, exist_ok=True)

            if sol_cmd is None:
                verdict_line = f"Run {rid} at 0 by team1 Compilation Error custom {lang}"
                if run_out_dir is not None:
                    (run_out_dir / "cstderr.pc2").write_text(
                        compile_err, encoding="utf-8"
                    )
                    (run_out_dir / "verdict.txt").write_text(
                        verdict_line + "\n", encoding="utf-8"
                    )
                log(f"Run #{rid} ({spec.path.name}): {verdict_line}")
                results.append(
                    PC2RunResult(
                        run_id=rid,
                        solution_path=spec.path,
                        language=lang,
                        verdict_line=verdict_line,
                        output_dir=run_out_dir,
                        compile_error=compile_err,
                    )
                )
                continue

            verdict_code = "AC"
            all_judge_msgs: list[str] = []
            mapped_outputs: dict[str, Path] = {}
            for tc_idx, in_file in enumerate(in_files):
                ans_file = in_file.with_suffix(".ans")
                if not ans_file.is_file():
                    ans_file = build_dir / f"{in_file.stem}.ans"
                    ans_file.write_text("", encoding="utf-8")
                fb_dir = build_dir / f"fb_{tc_idx}"
                fb_dir.mkdir(parents=True, exist_ok=True)

                tc_code, tc_msg, tc_artifact = testcase_runner(
                    sol_cmd,
                    judge_script_path.resolve(),
                    in_file,
                    ans_file,
                    fb_dir,
                    cwd=build_dir,
                    timeout_sec=max(1, int(timeout_sec)),
                )
                if run_out_dir is not None:
                    art_path = run_out_dir / f"{in_file.stem}{log_ext}"
                    art_path.write_text(
                        tc_artifact if tc_artifact.endswith("\n") else tc_artifact + "\n",
                        encoding="utf-8",
                    )
                    mapped_outputs[in_file.stem] = art_path
                if tc_msg:
                    all_judge_msgs.append(f"{in_file.name}: {tc_msg}")
                if tc_code != "AC":
                    verdict_code = tc_code
                    break

            verdict_text_map = {
                "AC": "Yes",
                "WA": "Wrong Answer",
                "TLE": "No - Time Limit Exceeded",
                "RE": "No - Run-time Error",
                "JE": "No - Judge Error (Validator)",
            }
            verdict_label = verdict_text_map.get(verdict_code, "Wrong Answer")
            verdict_line = f"Run {rid} at 0 by team1 {verdict_label} custom {lang}"
            combined_msg = "\n".join(all_judge_msgs[-4:])

            if run_out_dir is not None:
                (run_out_dir / "verdict.txt").write_text(
                    verdict_line + "\n", encoding="utf-8"
                )
                if combined_msg:
                    (run_out_dir / "judgemessage.txt").write_text(
                        combined_msg + "\n", encoding="utf-8"
                    )

            log(f"Run #{rid} ({spec.path.name}): {verdict_line}")
            results.append(
                PC2RunResult(
                    run_id=rid,
                    solution_path=spec.path,
                    language=lang,
                    verdict_line=verdict_line,
                    output_dir=run_out_dir,
                    testcase_outputs=mapped_outputs,
                    judge_message=combined_msg,
                )
            )

    return results


def run_interactive_in_pc2(
    testcases_dir: Path,
    submissions: list[SubmissionSpec],
    validator_path: Path,
    *,
    output_dir: Path | None = None,
    pc2_dir: Path | None = None,
    cdp_dir: Path | None = None,
    config_path: Path = DEFAULT_CONFIG_PATH,
    timeout_sec: int = 5,
    on_log: Callable[[str], None] | None = None,
) -> list[PC2RunResult]:
    """Generate PC^2 interactive CDP and execute submissions against CLICS `validator_path` (`42=AC, 43=WA`)."""
    return _run_scripted_in_pc2(
        testcases_dir,
        submissions,
        validator_path,
        testcase_runner=_run_interactive_testcase,
        validation_mode="custom interactive",
        log_ext=".interaction.log",
        mode_label="interactive validator",
        output_dir=output_dir,
        pc2_dir=pc2_dir,
        cdp_dir=cdp_dir,
        config_path=config_path,
        timeout_sec=timeout_sec,
        on_log=on_log,
    )


def run_custom_checker_in_pc2(
    testcases_dir: Path,
    submissions: list[SubmissionSpec],
    checker_path: Path,
    *,
    output_dir: Path | None = None,
    pc2_dir: Path | None = None,
    cdp_dir: Path | None = None,
    config_path: Path = DEFAULT_CONFIG_PATH,
    timeout_sec: int = 5,
    on_log: Callable[[str], None] | None = None,
) -> list[PC2RunResult]:
    """Generate PC^2 custom-validator CDP and judge captured outputs with CLICS `checker_path` (`42=AC, 43=WA`)."""
    return _run_scripted_in_pc2(
        testcases_dir,
        submissions,
        checker_path,
        testcase_runner=_run_custom_checker_testcase,
        validation_mode="custom",
        log_ext=".out",
        mode_label="custom checker",
        output_dir=output_dir,
        pc2_dir=pc2_dir,
        cdp_dir=cdp_dir,
        config_path=config_path,
        timeout_sec=timeout_sec,
        on_log=on_log,
    )


def run_communication_in_pc2(
    testcases_dir: Path,
    submissions: list[SubmissionSpec],
    harness_path: Path,
    *,
    output_dir: Path | None = None,
    pc2_dir: Path | None = None,
    cdp_dir: Path | None = None,
    config_path: Path = DEFAULT_CONFIG_PATH,
    timeout_sec: int = 5,
    on_log: Callable[[str], None] | None = None,
) -> list[PC2RunResult]:
    """Generate PC^2 communication CDP and execute two-pass submissions via CLICS `harness_path` (`42=AC, 43=WA`)."""
    return _run_scripted_in_pc2(
        testcases_dir,
        submissions,
        harness_path,
        testcase_runner=_run_communication_testcase,
        validation_mode="custom",
        log_ext=".comm.log",
        mode_label="communication harness",
        output_dir=output_dir,
        pc2_dir=pc2_dir,
        cdp_dir=cdp_dir,
        config_path=config_path,
        timeout_sec=timeout_sec,
        on_log=on_log,
    )
