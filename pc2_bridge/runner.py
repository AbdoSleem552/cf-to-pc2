#!/usr/bin/env python3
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
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.json"


@dataclass
class SubmissionSpec:
    """One solution file to submit to PC^2."""

    path: Path
    expected: str | None = None
    language: str | None = None


@dataclass
class PC2RunResult:
    """Captured verdict, metadata, and per-testcase output files for one submission."""

    run_id: int
    solution_path: Path
    language: str
    verdict_line: str
    output_dir: Path | None = None
    testcase_outputs: dict[str, Path] = field(default_factory=dict)
    compile_error: str = ""


def extension_to_pc2_language(path: Path) -> str:
    """Map solution file extension to PC^2 contest.yaml language name."""
    ext = path.suffix.lower()
    if ext in {".cpp", ".cc", ".cxx", ".c++"}:
        return "GNU C++"
    if ext == ".c":
        return "GNU C"
    if ext == ".py":
        return "Python"
    if ext == ".java":
        return "Java"
    raise ValueError(
        f"Unsupported solution extension {path.suffix!r} for PC^2 ({path.name})."
    )


def resolve_pc2_dir(
    cli_pc2_dir: Path | None = None,
    config_path: Path = DEFAULT_CONFIG_PATH,
) -> Path:
    """Resolve and validate the PC^2 installation directory."""
    raw: str | Path | None = cli_pc2_dir
    if not raw:
        raw = os.environ.get("PC2_DIR")
    if not raw and config_path.exists():
        data = json.loads(config_path.read_text(encoding="utf-8"))
        raw = data.get("pc2_dir")
    if not raw:
        raise ValueError(
            "PC^2 directory not configured. Pass --pc2-dir, set PC2_DIR, "
            f"or set 'pc2_dir' in {config_path}."
        )

    pc2_root = Path(raw).expanduser().resolve()
    pc2_bin = pc2_root / "bin"
    if not (pc2_bin / "pc2server.bat").exists() or not (pc2_root / "pc2v9.ini").exists():
        raise FileNotFoundError(
            f"Invalid PC^2 directory '{pc2_root}': expected bin/pc2server.bat and pc2v9.ini."
        )
    return pc2_root


def run_cmd(
    args: list[str],
    cwd: Path,
    timeout: int = 30,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def build_cdp(
    cdp_config_dir: Path,
    testcases_dir: Path,
    problem_name: str = "custom",
    timeout_sec: int = 5,
    read_from_stdin: bool = True,
    allow_missing_ans: bool = False,
) -> list[Path]:
    """Create a PC^2 Contest Data Package (CDP) from `.in` (and optional `.ans`) files."""
    in_files = sorted(testcases_dir.glob("*.in"))
    if not in_files:
        raise FileNotFoundError(f"No .in files found in {testcases_dir}")

    cdp_config_dir.mkdir(parents=True, exist_ok=True)
    prob_dir = cdp_config_dir / problem_name
    secret_dir = prob_dir / "data" / "secret"
    secret_dir.mkdir(parents=True, exist_ok=True)

    for in_file in in_files:
        ans_file = in_file.with_suffix(".ans")
        shutil.copy2(in_file, secret_dir / in_file.name)
        if ans_file.exists():
            shutil.copy2(ans_file, secret_dir / ans_file.name)
        elif allow_missing_ans:
            (secret_dir / ans_file.name).write_text("", encoding="utf-8")
        else:
            raise FileNotFoundError(f"Missing matching .ans file for {in_file.name}")

    py_exe = sys.executable.replace("\\", "/")
    contest_yaml = f"""---
name: Python Automated Test Contest
short-name: PyTest
duration: 5:00:00
scoreboard-freeze-length: 1:00:00
penalty-time: 20
max-output-size-K: 4096

running: true
computer-judged: true
manual-review: false
send-prelim-judgement: true
load-sample-judges-data: true
load-data-files: true

languages:
  - name: 'Python'
    active: true
    compilerCmd: '"{py_exe}" -m py_compile {{:mainfile}}'
    interpreted: true
    exemask: ''
    execCmd: '"{py_exe}" {{:mainfile}}'
    runner: '"{py_exe}"'
    runner-args: '{{:mainfile}}'

  - name: 'GNU C++'
    active: true
    compilerCmd: 'g++ -O2 -std=gnu++23 -o {{:basename}}.exe {{:mainfile}}'
    interpreted: false
    exemask: '{{:basename}}.exe'
    execCmd: '{{:basename}}.exe'
    runner: '{{:basename}}.exe'
    runner-args: ''

  - name: 'GNU C'
    active: true
    compilerCmd: 'gcc -O2 -std=gnu17 -o {{:basename}}.exe {{:mainfile}}'
    interpreted: false
    exemask: '{{:basename}}.exe'
    execCmd: '{{:basename}}.exe'
    runner: '{{:basename}}.exe'
    runner-args: ''

  - name: 'Java'
    active: true
    compilerCmd: 'javac -encoding UTF-8 {{:mainfile}}'
    interpreted: false
    exemask: '{{:basename}}.class'
    execCmd: 'java -Xmx1024m {{:basename}}'
    runner: 'java'
    runner-args: '{{:basename}}'

problemset:
  - letter: A
    name: {problem_name}
    short-name: {problem_name}
    color: blue
    rgb: "#0000FF"

sites:
  - number: 1
    name: Site 1
    IP: localhost
    port: 50002

accounts:
  - account: TEAM
    site: 1
    count: 2
  - account: JUDGE
    site: 1
    count: 3
  - account: SCOREBOARD
    site: 1
    count: 1

auto-judging:
  - account: JUDGE
    site: 1
    number: 1
    letters: A
    enabled: yes
"""
    (cdp_config_dir / "contest.yaml").write_text(contest_yaml, encoding="utf-8")

    problem_yaml = f"""---
name: {problem_name}
max-output-size-K: 4096

limits:
  timeout: {timeout_sec}

validator:
  validatorProg: pc2.jar edu.csus.ecs.pc2.validator.Validator
  validatorCmd: '{{:validator}} {{:infile}} {{:outfile}} {{:ansfile}} {{:resfile}} -pc2 1 false'
  usingInternal: true
  validatorOption: 1

input:
  readFromSTDIN: {"true" if read_from_stdin else "false"}
"""
    (prob_dir / "problem.yaml").write_text(problem_yaml, encoding="utf-8")
    stmt_dir = prob_dir / "problem_statement"
    stmt_dir.mkdir(parents=True, exist_ok=True)
    (stmt_dir / "problem.en.tex").write_text(
        f"\\problemname{{{problem_name}}}\n", encoding="utf-8"
    )
    return in_files


def wait_for_server(
    pc2_bin: Path,
    work_dir: Path,
    server_proc: subprocess.Popen[str],
    max_wait_sec: int = 45,
) -> None:
    """Poll pc2submit --list until the PC^2 server accepts logins."""
    deadline = time.time() + max_wait_sec
    submit_bat = str(pc2_bin / "pc2submit.bat")
    last_err = ""
    while time.time() < deadline:
        if server_proc.poll() is not None:
            log_txt = (work_dir / "server.log").read_text(
                encoding="utf-8", errors="replace"
            )
            raise RuntimeError(
                f"PC^2 server exited early (code={server_proc.returncode}):\n{log_txt}"
            )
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
    submit_bat = str(pc2_bin / "pc2submit.bat")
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
    submit_bat = str(pc2_bin / "pc2submit.bat")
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
                or re.search(r"\bby\s+\S+\s{2,}custom\b", line)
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
    extract_bat = str(pc2_bin / "pc2extract.bat")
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


def _clear_execute_dir(work_dir: Path) -> None:
    exec_dir = work_dir / "executesite1judge1"
    if not exec_dir.exists():
        return
    for item in exec_dir.iterdir():
        if item.is_file():
            item.unlink(missing_ok=True)


def save_run_outputs(
    work_dir: Path,
    output_dir: Path,
    run_id: int,
    solution_path: Path,
    verdict_line: str,
    in_files: list[Path] | None = None,
) -> tuple[Path, dict[str, Path], str]:
    """Copy per-testcase outputs from PC^2's execute dir into output_dir/<stem>/."""
    run_out_dir = output_dir / solution_path.stem
    run_out_dir.mkdir(parents=True, exist_ok=True)

    exec_dir = work_dir / "executesite1judge1"
    patterns = (
        "teamoutput.*.txt",
        "teamstderr.*.txt",
        "cstdout.pc2",
        "cstderr.pc2",
        "estdout.pc2",
        "estderr.pc2",
        "EXITCODE.TXT",
    )
    if exec_dir.exists():
        for pattern in patterns:
            for src in sorted(exec_dir.glob(pattern)):
                shutil.copy2(src, run_out_dir / src.name)

    mapped_outputs: dict[str, Path] = {}
    if in_files and exec_dir.exists():
        for idx, in_file in enumerate(in_files):
            raw_out = exec_dir / f"teamoutput.{idx}.txt"
            if raw_out.is_file():
                dest = run_out_dir / f"{in_file.stem}.out"
                shutil.copy2(raw_out, dest)
                mapped_outputs[in_file.stem] = dest

    compile_err = ""
    cstderr = exec_dir / "cstderr.pc2"
    if cstderr.is_file() and "compilation error" in verdict_line.lower():
        compile_err = cstderr.read_text(encoding="utf-8", errors="replace").strip()

    (run_out_dir / "verdict.txt").write_text(verdict_line + "\n", encoding="utf-8")
    return run_out_dir, mapped_outputs, compile_err


def run_solutions_in_pc2(
    testcases_dir: Path,
    submissions: list[SubmissionSpec],
    *,
    output_dir: Path | None = None,
    pc2_dir: Path | None = None,
    config_path: Path = DEFAULT_CONFIG_PATH,
    timeout_sec: int = 5,
    allow_missing_ans: bool = True,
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
                in_files = build_cdp(
                    cdp_config,
                    testcases_dir.resolve(),
                    timeout_sec=max(1, int(timeout_sec)),
                    allow_missing_ans=allow_missing_ans,
                )
                log(f"Loaded {len(in_files)} input case(s) into PC^2 CDP")

                server_log = log_stack.enter_context(
                    (work_dir / "server.log").open("w", encoding="utf-8")
                )
                server_proc = subprocess.Popen(
                    [
                        str(pc2_bin / "pc2server.bat"),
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
                        str(pc2_bin / "pc2tools.bat"),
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
                        str(pc2_bin / "pc2aj.bat"),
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
                    _clear_execute_dir(work_dir)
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
                        )
                    )

                return results
            finally:
                try:
                    run_cmd(
                        [
                            str(pc2_bin / "pc2tools.bat"),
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

                for proc in (aj_proc, server_proc):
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
    finally:
        if not keep_temp:
            shutil.rmtree(work_dir, ignore_errors=True)
        else:
            log(f"Kept temp directory: {work_dir}")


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
    parser.add_argument("--demo", action="store_true", help="Run built-in AC/WA/RTE demo")
    parser.add_argument("--testcases", type=Path, help="Directory containing .in (and .ans) files")
    parser.add_argument(
        "--solution",
        action="append",
        default=[],
        help="Solution file (optionally path:expected_verdict, e.g. sol.py:Yes)",
    )
    parser.add_argument("--timeout", type=int, default=5, help="Per-problem time limit in seconds")
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="Save per-test-case PC^2 outputs and verdicts to this folder",
    )
    parser.add_argument("--keep-temp", action="store_true", help="Keep temporary PC^2 work directory")
    args = parser.parse_args(argv)

    if not args.demo and (not args.testcases or not args.solution):
        parser.error("Provide --demo, or both --testcases and at least one --solution.")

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

        results = run_solutions_in_pc2(
            tc_dir,
            submissions,
            output_dir=args.output_dir.resolve() if args.output_dir else None,
            pc2_dir=args.pc2_dir,
            config_path=args.config,
            timeout_sec=args.timeout,
            allow_missing_ans=allow_missing_ans,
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
