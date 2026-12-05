from __future__ import annotations

import shutil
import sys
from pathlib import Path


def build_cdp(
    cdp_config_dir: Path,
    testcases_dir: Path,
    problem_name: str = "custom",
    timeout_sec: int = 5,
    read_from_stdin: bool = True,
    allow_missing_ans: bool = False,
    interactive_validator: Path | None = None,
    validation_mode: str = "custom interactive",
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

    if interactive_validator is not None:
        val_dest_dir = prob_dir / "output_validators" / "validator"
        val_dest_dir.mkdir(parents=True, exist_ok=True)
        val_dest = val_dest_dir / interactive_validator.name
        shutil.copy2(interactive_validator, val_dest)
        val_rel = f"validator/{interactive_validator.name}"
        problem_yaml = f"""---
name: {problem_name}
validation: {validation_mode}
max-output-size-K: 4096

limits:
  timeout: {timeout_sec}

validator:
  validatorProg: '{val_rel}'
  validatorCmd: '"{py_exe}" {{:validator}} {{:infile}} {{:ansfile}} {{:feedbackdir}}'
  usingInternal: false
  validatorOption: 0
  use-internal-validator: false
  use-clics-validator: false
  use-custom-validator: true
  use-clics-custom-validator-interface: true

input:
  readFromSTDIN: {"true" if read_from_stdin else "false"}
"""
    else:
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


def clear_execute_dir(work_dir: Path) -> None:
    """Remove per-run execution artifacts from PC^2's auto-judge work folder."""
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
    _ = run_id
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
