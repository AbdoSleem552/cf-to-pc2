from __future__ import annotations

import shutil
import sys
from pathlib import Path

from .jar_bridge import build_validator_bridge_jar


def _build_contest_yaml_for_mode(
    py_exe: str,
    problem_name: str,
    *,
    defer_exec_to_bridge: bool = False,
) -> str:
    if defer_exec_to_bridge:
        deferred_exec = f'"{py_exe}" -V'
        cpp_exec = deferred_exec
        c_exec = deferred_exec
        java_exec = deferred_exec
        py_exec_cmd = deferred_exec
        py_runner = f'"{py_exe}"'
        py_args = "-V"
        cpp_runner = f'"{py_exe}"'
        cpp_args = "-V"
        java_runner = f'"{py_exe}"'
        java_args = "-V"
    else:
        py_exec_cmd = f'"{py_exe}" {{:mainfile}}'
        py_runner = f'"{py_exe}"'
        py_args = "{:mainfile}"
        cpp_exec = "{:basename}.exe"
        cpp_runner = "{:basename}.exe"
        cpp_args = ""
        c_exec = "{:basename}.exe"
        java_exec = "java -Xmx1024m {:basename}"
        java_runner = "java"
        java_args = "{:basename}"

    return f"""---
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
    execCmd: '{py_exec_cmd}'
    runner: '{py_runner}'
    runner-args: '{py_args}'

  - name: 'GNU C++'
    active: true
    compilerCmd: 'g++ -O2 -std=gnu++23 -o {{:basename}}.exe {{:mainfile}}'
    interpreted: false
    exemask: '{{:basename}}.exe'
    execCmd: '{cpp_exec}'
    runner: '{cpp_runner}'
    runner-args: '{cpp_args}'

  - name: 'GNU C'
    active: true
    compilerCmd: 'gcc -O2 -std=gnu17 -o {{:basename}}.exe {{:mainfile}}'
    interpreted: false
    exemask: '{{:basename}}.exe'
    execCmd: '{c_exec}'
    runner: '{cpp_runner}'
    runner-args: '{cpp_args}'

  - name: 'Java'
    active: true
    compilerCmd: 'javac -encoding UTF-8 {{:mainfile}}'
    interpreted: false
    exemask: '{{:basename}}.class'
    execCmd: '{java_exec}'
    runner: '{java_runner}'
    runner-args: '{java_args}'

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


def build_cdp(
    cdp_config_dir: Path,
    testcases_dir: Path,
    problem_name: str = "custom",
    timeout_sec: int = 5,
    read_from_stdin: bool = True,
    allow_missing_ans: bool = False,
    interactive_validator: Path | None = None,
    validation_mode: str = "custom",
    execution_mode: str = "standard",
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
    resolved_mode = execution_mode.strip().lower()
    if resolved_mode == "standard" and interactive_validator is not None:
        resolved_mode = (
            "interactive" if "interactive" in validation_mode.lower() else "custom_checker"
        )
    defer_exec = resolved_mode in {"interactive", "communication"}

    contest_yaml = _build_contest_yaml_for_mode(
        py_exe, problem_name, defer_exec_to_bridge=defer_exec
    )
    (cdp_config_dir / "contest.yaml").write_text(contest_yaml, encoding="utf-8")

    if interactive_validator is not None:
        val_dest_dir = prob_dir / "output_validators" / "validator"
        val_dest_dir.mkdir(parents=True, exist_ok=True)
        val_dest = val_dest_dir / interactive_validator.name
        shutil.copy2(interactive_validator, val_dest)

        if interactive_validator.suffix.lower() == ".jar":
            val_rel = f"validator/{interactive_validator.name}"
        else:
            bridge_jar = val_dest_dir / "pc2_judge_bridge.jar"
            build_validator_bridge_jar(
                bridge_jar,
                interactive_validator,
                execution_mode=resolved_mode,
                timeout_sec=timeout_sec,
            )
            val_rel = "validator/pc2_judge_bridge.jar"

        problem_yaml = f"""---
name: {problem_name}
validation: custom
# bridge-mode: {resolved_mode} ({validation_mode})
max-output-size-K: 4096

limits:
  timeout: {timeout_sec}

validator:
  validatorProg: '{val_rel}'
  validatorCmd: '{{:validator}} {{:infile}} {{:ansfile}} {{:feedbackdir}}'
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
        elif item.is_dir() and "XRSAM." in item.name:
            shutil.rmtree(item, ignore_errors=True)


def collect_judge_message(work_dir: Path) -> str:
    """Collect CLICS validator `judgemessage.txt` and stderr hints from PC^2 execute dir."""
    exec_dir = work_dir / "executesite1judge1"
    if not exec_dir.is_dir():
        return ""
    messages: list[str] = []
    fb_dirs = sorted(
        (p for p in exec_dir.iterdir() if p.is_dir() and "XRSAM." in p.name),
        key=lambda p: (int(p.suffix[1:]) if p.suffix[1:].isdigit() else 999999, p.name),
    )
    for fb_dir in fb_dirs:
        jm = fb_dir / "judgemessage.txt"
        if jm.is_file():
            txt = jm.read_text(encoding="utf-8", errors="replace").strip()
            if txt:
                messages.append(f"[case {fb_dir.suffix.lstrip('.')}] {txt}")
    if not messages:
        for fallback_name in ("vstderr.pc2", "valerr.0.txt"):
            p = exec_dir / fallback_name
            if p.is_file():
                txt = p.read_text(encoding="utf-8", errors="replace").strip()
                if txt:
                    messages.append(txt)
                    break
    return "\n".join(messages[-4:])


def save_run_outputs(
    work_dir: Path,
    output_dir: Path,
    run_id: int,
    solution_path: Path,
    verdict_line: str,
    in_files: list[Path] | None = None,
    *,
    log_ext: str = ".out",
) -> tuple[Path, dict[str, Path], str]:
    """Copy per-testcase outputs from PC^2's execute dir into output_dir/<stem>/."""
    _ = run_id
    run_out_dir = output_dir / solution_path.stem
    run_out_dir.mkdir(parents=True, exist_ok=True)

    exec_dir = work_dir / "executesite1judge1"
    patterns = (
        "teamoutput.*.txt",
        "teamstderr.*.txt",
        "valout.*.txt",
        "valerr.*.txt",
        "cstdout.pc2",
        "cstderr.pc2",
        "estdout.pc2",
        "estderr.pc2",
        "vstdout.pc2",
        "vstderr.pc2",
        "EXITCODE.TXT",
    )
    if exec_dir.exists():
        for pattern in patterns:
            for src in sorted(exec_dir.glob(pattern)):
                shutil.copy2(src, run_out_dir / src.name)

    mapped_outputs: dict[str, Path] = {}
    if in_files and exec_dir.exists():
        source_prefix = (
            "valout" if log_ext in {".interaction.log", ".comm.log"} else "teamoutput"
        )
        for idx, in_file in enumerate(in_files):
            raw_out = exec_dir / f"{source_prefix}.{idx}.txt"
            if not raw_out.is_file() and source_prefix != "teamoutput":
                raw_out = exec_dir / f"teamoutput.{idx}.txt"
            if raw_out.is_file():
                dest = run_out_dir / f"{in_file.stem}{log_ext}"
                shutil.copy2(raw_out, dest)
                mapped_outputs[in_file.stem] = dest

    compile_err = ""
    cstderr = exec_dir / "cstderr.pc2"
    if cstderr.is_file() and "compilation error" in verdict_line.lower():
        compile_err = cstderr.read_text(encoding="utf-8", errors="replace").strip()

    (run_out_dir / "verdict.txt").write_text(verdict_line + "\n", encoding="utf-8")
    return run_out_dir, mapped_outputs, compile_err
