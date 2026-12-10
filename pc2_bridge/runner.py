"""
Automate testing and judging solutions against PC^2 using test cases from files (.in / .ans).

PC^2 installation path resolution order:
  1. explicit / --pc2-dir CLI flag
  2. PC2_DIR environment variable
  3. "pc2_dir" in config.json (next to pyproject.toml)
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from .cdp import (
    build_cdp,
    clear_execute_dir,
    collect_judge_message,
    save_run_outputs,
)
from .models import (
    CUSTOM_PC2_DOWNLOAD_URL,
    CUSTOM_PC2_RELEASE_PAGE_URL,
    CUSTOM_PC2_RELEASE_TAG,
    DEFAULT_CONFIG_PATH,
    DEFAULT_PC2_DIR_NAME,
    PROJECT_ROOT,
    PC2RunResult,
    SubmissionSpec,
    extension_to_pc2_language,
    install_custom_pc2,
    resolve_pc2_dir,
    resolve_pc2_script,
    run_cmd,
)
from .validator import (
    run_communication_in_pc2,
    run_custom_checker_in_pc2,
    run_custom_validator,
    run_interactive_in_pc2,
)

_clear_execute_dir = clear_execute_dir

__all__ = [
    "CUSTOM_PC2_DOWNLOAD_URL",
    "CUSTOM_PC2_RELEASE_PAGE_URL",
    "CUSTOM_PC2_RELEASE_TAG",
    "DEFAULT_CONFIG_PATH",
    "DEFAULT_PC2_DIR_NAME",
    "PROJECT_ROOT",
    "PC2RunResult",
    "SubmissionSpec",
    "build_cdp",
    "create_demo_files",
    "extension_to_pc2_language",
    "extract_report",
    "install_custom_pc2",
    "list_runs",
    "main",
    "parse_solution_arg",
    "resolve_pc2_dir",
    "resolve_pc2_script",
    "run_cmd",
    "run_communication_in_pc2",
    "run_custom_checker_in_pc2",
    "run_custom_validator",
    "run_interactive_in_pc2",
    "run_solutions_in_pc2",
    "save_run_outputs",
    "submit_solution",
    "verify_pc2_contest_load",
    "wait_for_server",
    "wait_for_verdicts",
]


def _shutdown_pc2_processes(
    pc2_bin: Path,
    work_dir: Path,
    procs: tuple[subprocess.Popen[str] | None, ...],
) -> None:
    try:
        run_cmd(
            [
                str(resolve_pc2_script(pc2_bin, "pc2tools")),
                "--login",
                "administrator1",
                "--password",
                "administrator1",
                "--shutdown",
            ],
            cwd=work_dir,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        pass

    for proc in procs:
        if proc is not None and proc.poll() is None:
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
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()


def wait_for_server(
    pc2_bin: Path,
    work_dir: Path,
    server_proc: subprocess.Popen[str],
    max_wait_sec: int = 45,
    on_tick: Callable[[int, float], None] | None = None,
) -> None:
    """Poll pc2submit --list until the PC^2 server accepts logins."""
    start_ts = time.time()
    deadline = start_ts + max_wait_sec
    submit_bat = str(resolve_pc2_script(pc2_bin, "pc2submit"))
    last_err = ""
    attempt = 0
    while time.time() < deadline:
        attempt += 1
        if server_proc.poll() is not None:
            log_txt = (work_dir / "server.log").read_text(
                encoding="utf-8", errors="replace"
            )
            raise RuntimeError(
                f"PC^2 server exited early (code={server_proc.returncode}):\n{log_txt}"
            )
        if on_tick is not None:
            on_tick(attempt, time.time() - start_ts)
        res = run_cmd(
            [submit_bat, "--login", "team1", "--password", "team1", "--list"],
            cwd=work_dir,
            timeout=15,
        )
        if "Problems" in res.stdout or "Languages" in res.stdout:
            return
        last_err = (res.stdout + "\n" + res.stderr).strip()
        time.sleep(1.5)
    raise RuntimeError(
        f"PC^2 server did not become ready within {max_wait_sec}s:\n{last_err}"
    )


def list_runs(pc2_bin: Path, work_dir: Path) -> dict[int, str]:
    """Return {run_id: raw_line} from pc2submit --listruns."""
    submit_bat = str(resolve_pc2_script(pc2_bin, "pc2submit"))
    res = run_cmd(
        [submit_bat, "--login", "team1", "--password", "team1", "--listruns"],
        cwd=work_dir,
        timeout=15,
    )
    runs: dict[int, str] = {}
    for line in res.stdout.splitlines():
        stripped = line.strip()
        if not stripped or "runs for " in stripped.lower():
            continue
        m = re.match(
            r"^(?:Run\s*#?\s*|Site\s+\d+\s+Run\s*#?\s*)?(\d+)\b(.+)$",
            stripped,
            re.IGNORECASE,
        )
        if m:
            runs[int(m.group(1))] = stripped
    return runs


def submit_solution(
    pc2_bin: Path,
    work_dir: Path,
    solution_path: Path,
    problem_letter: str = "A",
    language: str | None = None,
) -> int:
    """Submit a solution via pc2submit.bat and return the assigned run ID."""
    lang = language or extension_to_pc2_language(solution_path)
    submit_bat = str(resolve_pc2_script(pc2_bin, "pc2submit"))
    res = run_cmd(
        [
            submit_bat,
            "--login",
            "team1",
            "--password",
            "team1",
            str(solution_path.resolve()),
            problem_letter,
            lang,
        ],
        cwd=work_dir,
        timeout=20,
    )
    output = (res.stdout + "\n" + res.stderr).strip()
    if res.returncode != 5:
        raise RuntimeError(f"pc2submit failed (exit={res.returncode}):\n{output}")

    match = re.search(r"(?:Run\s*#?|id\s*=?\s*)(\d+)", output, re.IGNORECASE)
    if match:
        return int(match.group(1))
    runs = list_runs(pc2_bin, work_dir)
    if not runs:
        raise RuntimeError(
            f"Submitted run but could not determine run ID. Output:\n{output}"
        )
    return max(runs.keys())


def wait_for_verdicts(
    pc2_bin: Path,
    work_dir: Path,
    run_ids: list[int],
    max_wait_sec: int = 90,
) -> dict[int, str]:
    """Wait until all given run_ids have been judged."""
    deadline = time.time() + max_wait_sec
    pending_markers = ("NEW", "BEING_JUDGED", "QUEUED", "Pending", "Judging")
    latest: dict[int, str] = {}

    while time.time() < deadline:
        latest = list_runs(pc2_bin, work_dir)
        all_done = True
        for rid in run_ids:
            line = latest.get(rid, "")
            if (
                not line
                or re.search(r"\bby\s+\S+\s{2,}", line)
                or any(tok.lower() in line.lower() for tok in pending_markers)
            ):
                all_done = False
                break
        if all_done:
            return {rid: latest[rid] for rid in run_ids}
        time.sleep(1.2)

    return {rid: latest.get(rid, "MISSING") for rid in run_ids}


def extract_report(pc2_bin: Path, work_dir: Path, report_name: str) -> str:
    """Run pc2extract.bat for a report (submission, scoreboard, results, standings.json)."""
    extract_bat = str(resolve_pc2_script(pc2_bin, "pc2extract"))
    res = run_cmd(
        [
            extract_bat,
            "--login",
            "scoreboard1",
            "--password",
            "scoreboard1",
            report_name,
        ],
        cwd=work_dir,
        timeout=20,
    )
    return (res.stdout + "\n" + res.stderr).strip()


def run_solutions_in_pc2(
    testcases_dir: Path,
    submissions: list[SubmissionSpec],
    *,
    output_dir: Path | None = None,
    pc2_dir: Path | None = None,
    config_path: Path = DEFAULT_CONFIG_PATH,
    timeout_sec: int = 5,
    allow_missing_ans: bool = True,
    validator_path: Path | None = None,
    validation_mode: str = "custom",
    execution_mode: str = "standard",
    cdp_output_dir: Path | None = None,
    log_ext: str = ".out",
    keep_temp: bool = False,
    on_log: Callable[[str], None] | None = None,
) -> list[PC2RunResult]:
    """Boot PC^2 once, run each submission sequentially, and collect outputs per testcase."""
    if not submissions:
        raise ValueError("At least one submission is required.")

    def log(msg: str) -> None:
        if on_log:
            on_log(msg)

    pc2_root = resolve_pc2_dir(pc2_dir, config_path)
    pc2_bin = pc2_root / "bin"
    log(f"Using PC^2 at {pc2_root}")

    work_dir = Path(tempfile.mkdtemp(prefix="pc2_run_"))

    try:
        with contextlib.ExitStack() as log_stack:
            server_proc: subprocess.Popen[str] | None = None
            aj_proc: subprocess.Popen[str] | None = None
            try:
                ini_path = work_dir / "pc2v9.ini"
                shutil.copy2(pc2_root / "pc2v9.ini", ini_path)

                cdp_config = work_dir / "cdp" / "config"
                resolved_val = validator_path.resolve() if validator_path else None
                in_files = build_cdp(
                    cdp_config,
                    testcases_dir.resolve(),
                    timeout_sec=max(1, int(timeout_sec)),
                    allow_missing_ans=allow_missing_ans,
                    interactive_validator=resolved_val,
                    validation_mode=validation_mode,
                    execution_mode=execution_mode,
                )
                if cdp_output_dir is not None:
                    build_cdp(
                        cdp_output_dir,
                        testcases_dir.resolve(),
                        timeout_sec=max(1, int(timeout_sec)),
                        allow_missing_ans=allow_missing_ans,
                        interactive_validator=resolved_val,
                        validation_mode=validation_mode,
                        execution_mode=execution_mode,
                    )
                log(
                    f"Loaded {len(in_files)} input case(s) into PC^2 CDP"
                    + (f" ({execution_mode} judge in PC^2)" if resolved_val else "")
                )

                server_log = log_stack.enter_context(
                    (work_dir / "server.log").open("w", encoding="utf-8")
                )
                server_proc = subprocess.Popen(
                    [
                        str(resolve_pc2_script(pc2_bin, "pc2server")),
                        "--nogui",
                        "--login",
                        "site1",
                        "--password",
                        "site1",
                        "--contestpassword",
                        "contestpass",
                        "--load",
                        str(cdp_config),
                        "--ini",
                        str(ini_path),
                    ],
                    cwd=str(work_dir),
                    stdout=server_log,
                    stderr=subprocess.STDOUT,
                    text=True,
                )
                log("Waiting for PC^2 server...")
                wait_for_server(pc2_bin, work_dir, server_proc)

                run_cmd(
                    [
                        str(resolve_pc2_script(pc2_bin, "pc2tools")),
                        "--login",
                        "administrator1",
                        "--password",
                        "administrator1",
                        "--startnow",
                    ],
                    cwd=work_dir,
                    timeout=15,
                )

                aj_log = log_stack.enter_context(
                    (work_dir / "autojudge.log").open("w", encoding="utf-8")
                )
                aj_proc = subprocess.Popen(
                    [
                        str(resolve_pc2_script(pc2_bin, "pc2aj")),
                        "--ini",
                        str(ini_path),
                        "--login",
                        "judge1",
                        "--password",
                        "judge1",
                    ],
                    cwd=str(work_dir),
                    stdout=aj_log,
                    stderr=subprocess.STDOUT,
                    text=True,
                )
                time.sleep(2.5)

                if output_dir is not None:
                    output_dir.mkdir(parents=True, exist_ok=True)

                results: list[PC2RunResult] = []
                wait_per_run = max(60, len(in_files) * max(2, timeout_sec) + 20)

                for spec in submissions:
                    lang = spec.language or extension_to_pc2_language(spec.path)
                    clear_execute_dir(work_dir)
                    rid = submit_solution(
                        pc2_bin,
                        work_dir,
                        spec.path,
                        problem_letter="A",
                        language=lang,
                    )
                    log(f"Submitted {spec.path.name} ({lang}) -> PC^2 Run #{rid}")
                    verdicts = wait_for_verdicts(
                        pc2_bin, work_dir, [rid], max_wait_sec=wait_per_run
                    )
                    verdict_line = verdicts.get(rid, "MISSING")
                    judge_msg = collect_judge_message(work_dir) if resolved_val is not None else ""

                    run_out_dir: Path | None = None
                    mapped_outputs: dict[str, Path] = {}
                    compile_err = ""
                    if output_dir is not None:
                        run_out_dir, mapped_outputs, compile_err = save_run_outputs(
                            work_dir,
                            output_dir,
                            rid,
                            spec.path,
                            verdict_line,
                            in_files=in_files,
                            log_ext=log_ext,
                        )
                        if judge_msg and run_out_dir is not None:
                            (run_out_dir / "judgemessage.txt").write_text(
                                judge_msg + "\n", encoding="utf-8"
                            )

                    log(
                        f"Run #{rid} ({spec.path.name}): {len(mapped_outputs)}/{len(in_files)} "
                        f"output(s) captured ({verdict_line})"
                    )
                    results.append(
                        PC2RunResult(
                            run_id=rid,
                            solution_path=spec.path,
                            language=lang,
                            verdict_line=verdict_line,
                            output_dir=run_out_dir,
                            testcase_outputs=mapped_outputs,
                            compile_error=compile_err,
                            judge_message=judge_msg,
                        )
                    )

                return results
            finally:
                _shutdown_pc2_processes(pc2_bin, work_dir, (aj_proc, server_proc))
    finally:
        if not keep_temp:
            shutil.rmtree(work_dir, ignore_errors=True)
        else:
            log(f"Kept temp directory: {work_dir}")


def verify_pc2_contest_load(
    cdp_config_dir: Path,
    *,
    pc2_dir: Path | None = None,
    config_path: Path = DEFAULT_CONFIG_PATH,
    on_log: Callable[[str], None] | None = None,
    on_progress: Callable[[float, str], None] | None = None,
) -> list[str]:
    """Boot a sandboxed `pc2server.bat --load` against `cdp_config_dir` and list loaded problems."""

    def log(msg: str) -> None:
        if on_log:
            on_log(msg)

    def emit_prog(pct: float, msg: str) -> None:
        if on_progress is not None:
            on_progress(max(0.0, min(1.0, float(pct))), msg)

    emit_prog(0.08, "Checking contest.yaml & PC^2 installation...")
    contest_yaml = cdp_config_dir / "contest.yaml"
    if not contest_yaml.is_file():
        raise FileNotFoundError(f"contest.yaml not found in {cdp_config_dir}")

    pc2_root = resolve_pc2_dir(pc2_dir, config_path=config_path)
    pc2_bin = pc2_root / "bin"
    emit_prog(0.20, "Preparing sandboxed PC^2 server workspace...")
    work_dir = Path(tempfile.mkdtemp(prefix="pc2_verify_cdp_"))
    server_proc: subprocess.Popen[str] | None = None
    try:
        ini_path = work_dir / "pc2v9.ini"
        shutil.copy2(pc2_root / "pc2v9.ini", ini_path)
        with (work_dir / "server.log").open("w", encoding="utf-8") as server_log:
            server_proc = subprocess.Popen(
                [
                    str(resolve_pc2_script(pc2_bin, "pc2server")),
                    "--nogui",
                    "--login",
                    "site1",
                    "--password",
                    "site1",
                    "--contestpassword",
                    "contestpass",
                    "--load",
                    str(cdp_config_dir.resolve()),
                    "--ini",
                    str(ini_path),
                ],
                cwd=str(work_dir),
                stdout=server_log,
                stderr=subprocess.STDOUT,
                text=True,
            )
            boot_msg = f"Booting PC^2 server to verify {cdp_config_dir.name}..."
            log(boot_msg)
            emit_prog(0.32, boot_msg)
            wait_for_server(
                pc2_bin,
                work_dir,
                server_proc,
                on_tick=lambda attempt, elapsed: emit_prog(
                    min(0.72, 0.34 + attempt * 0.04),
                    f"Waiting for PC^2 server boot... ({int(elapsed)}s)",
                ),
            )

            emit_prog(0.78, "Querying loaded problems via pc2submit --list...")
            res = run_cmd(
                [
                    str(resolve_pc2_script(pc2_bin, "pc2submit")),
                    "--login",
                    "team1",
                    "--password",
                    "team1",
                    "--list",
                ],
                cwd=work_dir,
                timeout=15,
            )
            if "Problems" not in res.stdout and "Languages" not in res.stdout:
                raise RuntimeError(
                    f"pc2submit --list failed ({res.returncode}): {res.stderr or res.stdout}"
                )
            problems_out: list[str] = []
            in_probs = False
            for line in res.stdout.splitlines():
                stripped = line.strip()
                if stripped.lower().startswith("problems"):
                    in_probs = True
                    continue
                if stripped.lower().startswith("languages"):
                    break
                if in_probs and stripped:
                    problems_out.append(stripped)
            done_msg = f"PC^2 loaded {len(problems_out)} problem(s) successfully."
            log(done_msg)
            emit_prog(0.95, done_msg)
            return problems_out
    finally:
        emit_prog(0.96, "Stopping sandboxed PC^2 server...")
        _shutdown_pc2_processes(pc2_bin, work_dir, (server_proc,))
        shutil.rmtree(work_dir, ignore_errors=True)


def create_demo_files(base_dir: Path) -> tuple[Path, list[SubmissionSpec]]:
    """Create sample test cases (sum two integers) and AC/WA/RTE solutions."""
    tc_dir = base_dir / "testcases"
    tc_dir.mkdir(parents=True, exist_ok=True)

    cases = [
        ("1.in", "2 3\n", "1.ans", "5\n"),
        ("2.in", "10 -4\n", "2.ans", "6\n"),
        ("3.in", "100 250\n", "3.ans", "350\n"),
    ]
    for in_name, in_data, ans_name, ans_data in cases:
        (tc_dir / in_name).write_text(in_data, encoding="utf-8")
        (tc_dir / ans_name).write_text(ans_data, encoding="utf-8")

    sol_dir = base_dir / "solutions"
    sol_dir.mkdir(parents=True, exist_ok=True)

    ac_py = sol_dir / "sol_ac.py"
    ac_py.write_text(
        "import sys\nfor line in sys.stdin:\n    if line.strip():\n        a, b = map(int, line.split())\n        print(a + b)\n",
        encoding="utf-8",
    )

    wa_py = sol_dir / "sol_wa.py"
    wa_py.write_text(
        "import sys\nfor line in sys.stdin:\n    if line.strip():\n        a, b = map(int, line.split())\n        print(a - b)\n",
        encoding="utf-8",
    )

    rte_py = sol_dir / "sol_rte.py"
    rte_py.write_text("raise RuntimeError('intentional crash')\n", encoding="utf-8")

    return tc_dir, [
        SubmissionSpec(ac_py, "Yes"),
        SubmissionSpec(wa_py, "Wrong Answer"),
        SubmissionSpec(rte_py, "Run-time Error"),
    ]


def parse_solution_arg(raw: str) -> SubmissionSpec:
    """Parse 'path/to/sol.py' or 'path/to/sol.py:ExpectedVerdict'."""
    if ":" in raw and not (len(raw) >= 2 and raw[1] == ":" and raw.count(":") == 1):
        path_part, expected = raw.rsplit(":", 1)
        return SubmissionSpec(Path(path_part), expected.strip() or None)
    return SubmissionSpec(Path(raw), None)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run test cases and judge with PC^2")
    parser.add_argument(
        "--pc2-dir",
        type=Path,
        help="Path to PC^2 installation folder (overrides PC2_DIR and config.json)",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG_PATH,
        help=f"Path to config.json (default: {DEFAULT_CONFIG_PATH})",
    )
    parser.add_argument(
        "--install-pc2",
        action="store_true",
        help=(
            f"Download and install custom PC^2 ({CUSTOM_PC2_RELEASE_TAG}) "
            f"from {CUSTOM_PC2_RELEASE_PAGE_URL}"
        ),
    )
    parser.add_argument("--demo", action="store_true", help="Run built-in AC/WA/RTE demo")
    parser.add_argument("--testcases", type=Path, help="Directory containing .in (and .ans) files")
    parser.add_argument(
        "--solution",
        action="append",
        default=[],
        help="Solution file (optionally path:expected_verdict, e.g. sol.py:Yes)",
    )
    parser.add_argument(
        "--validator",
        type=Path,
        help="CLICS custom/interactive validator script (exit 42=AC, 43=WA)",
    )
    parser.add_argument(
        "--interactive",
        action="store_true",
        help="Run submissions interactively against --validator over stdio pipes",
    )
    parser.add_argument("--timeout", type=int, default=5, help="Per-problem time limit in seconds")
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="Save per-test-case PC^2 outputs and verdicts to this folder",
    )
    parser.add_argument("--keep-temp", action="store_true", help="Keep temporary PC^2 work directory")
    args = parser.parse_args(argv)

    if args.install_pc2:
        installed = install_custom_pc2(
            dest_dir=args.pc2_dir,
            on_progress=lambda _p, msg: print(f"[pc2-install] {msg}"),
        )
        if args.config and args.config.is_file():
            with contextlib.suppress(OSError, json.JSONDecodeError):
                cfg_data = json.loads(args.config.read_text(encoding="utf-8"))
                if isinstance(cfg_data, dict):
                    cfg_data["pc2_dir"] = str(installed)
                    args.config.write_text(
                        json.dumps(cfg_data, indent=2, ensure_ascii=False) + "\n",
                        encoding="utf-8",
                    )
        print(f"Custom PC^2 ({CUSTOM_PC2_RELEASE_TAG}) ready at: {installed}")
        return 0

    if not args.demo and (not args.testcases or not args.solution):
        parser.error(
            "Provide --install-pc2, --demo, or both --testcases and at least one --solution."
        )

    demo_dir: Path | None = None
    try:
        if args.demo:
            demo_dir = Path(tempfile.mkdtemp(prefix="pc2_demo_"))
            tc_dir, submissions = create_demo_files(demo_dir)
            allow_missing_ans = False
        else:
            tc_dir = args.testcases.resolve()
            submissions = [parse_solution_arg(s) for s in args.solution]
            allow_missing_ans = True

        if args.interactive:
            if not args.validator:
                parser.error("--interactive requires --validator <path/to/validator.py>.")
            results = run_interactive_in_pc2(
                tc_dir,
                submissions,
                args.validator.resolve(),
                output_dir=args.output_dir.resolve() if args.output_dir else None,
                pc2_dir=args.pc2_dir,
                config_path=args.config,
                timeout_sec=args.timeout,
                on_log=lambda m: print(f"[pc2-interactive] {m}"),
            )
        else:
            results = run_solutions_in_pc2(
                tc_dir,
                submissions,
                output_dir=args.output_dir.resolve() if args.output_dir else None,
                pc2_dir=args.pc2_dir,
                config_path=args.config,
                timeout_sec=args.timeout,
                allow_missing_ans=allow_missing_ans,
                validator_path=args.validator.resolve() if args.validator else None,
                keep_temp=args.keep_temp,
                on_log=lambda m: print(f"[pc2] {m}"),
            )

        print("\n=== PC^2 Judging Results ===")
        all_ok = True
        for res, spec in zip(results, submissions, strict=True):
            status = "PASS"
            if spec.expected is not None and spec.expected.lower() not in res.verdict_line.lower():
                status = f"FAIL (expected '{spec.expected}')"
                all_ok = False
            print(f"Run #{res.run_id} ({spec.path.name}): {res.verdict_line}  [{status}]")
        return 0 if all_ok else 1
    finally:
        if demo_dir is not None:
            shutil.rmtree(demo_dir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
