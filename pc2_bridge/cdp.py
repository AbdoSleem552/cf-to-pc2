from __future__ import annotations

import json
import re
import shutil
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .jar_bridge import build_validator_bridge_jar, resolve_python_exe
from .models import BUNDLE_ROOT

_STANDINGS_ASSETS_DIR = BUNDLE_ROOT / "assets" / "standings"
_INDEX_PHP_ASSET = _STANDINGS_ASSETS_DIR / "index.php"
_OFFICIAL_XSL_ASSET = _STANDINGS_ASSETS_DIR / "official.xsl"
_VIRTUAL_TEAMS_ASSET = _STANDINGS_ASSETS_DIR / "virtual_teams.json"

_BALLOON_PALETTE: tuple[tuple[str, str], ...] = (
    ("orange", "#FFA500"),
    ("black", "#000000"),
    ("white", "#FFFFFF"),
    ("green", "#00FF00"),
    ("yellow", "#FFFF00"),
    ("lightyellow", "#FFFE7A"),
    ("lightgreen", "#76FF7B"),
    ("bronze", "#A87900"),
    ("purple", "#800080"),
    ("blue", "#0000FF"),
    ("gray", "#808080"),
    ("red", "#FF0000"),
    ("gold", "#FFD700"),
    ("pink", "#FFC0CB"),
    ("lightblue", "#ADD8E6"),
)


def _php_single_quote(value: str) -> str:
    return "'" + str(value).replace("\\", "\\\\").replace("'", "\\'") + "'"


def _parse_hms_minutes(raw: str, default_minutes: int) -> int:
    text = raw.strip()
    if not text:
        return default_minutes
    if text.isdigit():
        return int(text)
    parts = text.split(":")
    if all(p.strip().isdigit() for p in parts):
        nums = [int(p.strip()) for p in parts]
        if len(nums) == 3:
            return nums[0] * 60 + nums[1]
        if len(nums) == 2:
            return nums[0]
    return default_minutes


def default_virtual_teams_payload() -> dict[str, Any]:
    """Return the standard `teams` JSON template bundled with CF-to-PC2."""
    if _VIRTUAL_TEAMS_ASSET.is_file():
        data = json.loads(_VIRTUAL_TEAMS_ASSET.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    return {
        "teams": [
            {
                "team": "tourist (ITMO)",
                "subs": [
                    {"problem": "A", "time": 4, "verdict": "AC"},
                    {"problem": "B", "time": 8, "verdict": "WA"},
                    {"problem": "B", "time": 11, "verdict": "AC"},
                    {"problem": "C", "time": 200, "verdict": "WA"},
                    {"problem": "C", "time": 245, "verdict": "AC"},
                ],
            },
            {
                "team": "Petr (Unofficial)",
                "subs": [
                    {"problem": "A", "time": 3, "verdict": "WA"},
                    {"problem": "A", "time": 6, "verdict": "AC"},
                    {"problem": "C", "time": 10, "verdict": "WA"},
                    {"problem": "C", "time": 15, "verdict": "TLE"},
                    {"problem": "B", "time": 270, "verdict": "WA"},
                    {"problem": "B", "time": 280, "verdict": "AC"},
                ],
            },
        ]
    }


def validate_virtual_teams_payload(
    source: dict[str, Any] | list[Any] | str | Path,
) -> dict[str, Any]:
    """Load and validate a virtual teams schedule (dict, list, JSON string, or file path)."""
    parsed: Any
    if isinstance(source, Path):
        if not source.is_file():
            raise FileNotFoundError(f"Virtual teams JSON file not found: {source}")
        parsed = json.loads(source.read_text(encoding="utf-8"))
    elif isinstance(source, str):
        stripped = source.strip()
        if not stripped:
            return default_virtual_teams_payload()
        if stripped.startswith(("{", "[")):
            parsed = json.loads(stripped)
        else:
            candidate = Path(stripped).expanduser()
            if not candidate.is_file():
                raise FileNotFoundError(
                    f"Virtual teams JSON file not found: {candidate}"
                )
            parsed = json.loads(candidate.read_text(encoding="utf-8"))
    else:
        parsed = source

    if isinstance(parsed, list):
        parsed = {"virtual_teams": parsed}
    if not isinstance(parsed, dict):
        raise TypeError(
            "Virtual teams payload must be a JSON object with 'virtual_teams' (or 'teams')."
        )

    teams_raw = parsed.get("virtual_teams")
    key_used = "virtual_teams"
    if teams_raw is None and "teams" in parsed:
        teams_raw = parsed.get("teams")
        key_used = "teams"
    if not isinstance(teams_raw, list):
        raise TypeError(
            "Virtual teams JSON must contain a 'virtual_teams' (or 'teams') list."
        )

    for idx, item in enumerate(teams_raw, start=1):
        if not isinstance(item, dict):
            raise TypeError(f"Virtual team entry #{idx} must be a JSON object.")
        team_name = str(item.get("team") or item.get("name") or "").strip()
        if not team_name:
            raise ValueError(f"Virtual team entry #{idx} is missing 'team' name.")
        solves = item.get("solves")
        subs = item.get("subs")
        if solves is not None and not isinstance(solves, dict):
            raise TypeError(
                f"Virtual team '{team_name}' field 'solves' must be an object."
            )
        if subs is not None and not isinstance(subs, list):
            raise TypeError(
                f"Virtual team '{team_name}' field 'subs' must be a list."
            )
        if isinstance(solves, dict):
            for prob_key, info in solves.items():
                if not isinstance(info, dict):
                    raise TypeError(
                        f"Virtual team '{team_name}' solve '{prob_key}' must be an object."
                    )
        if isinstance(subs, list):
            for s_idx, sub in enumerate(subs, start=1):
                if not isinstance(sub, dict):
                    raise TypeError(
                        f"Virtual team '{team_name}' sub #{s_idx} must be an object."
                    )

    if key_used == "virtual_teams":
        return parsed
    return dict(parsed)


def _customize_standings_index_php(
    php_source: str,
    *,
    contest_name: str,
    duration: str,
    freeze_length: str,
    penalty_time: int,
    problems: list[ContestProblemSpec],
) -> str:
    dur_mins = max(1, _parse_hms_minutes(duration, 300))
    freeze_len_mins = max(0, _parse_hms_minutes(freeze_length, 60))
    freeze_at_str = (
        str(max(0, dur_mins - freeze_len_mins)) if freeze_len_mins > 0 else "null"
    )

    updated = re.sub(
        r"(^\$CONTEST_DURATION_MINUTES\s*=\s*)\d+(\s*;)",
        rf"\g<1>{dur_mins}\2",
        php_source,
        count=1,
        flags=re.MULTILINE,
    )
    updated = re.sub(
        r"(^\$FREEZE_MINUTES\s*=\s*)(?:\d+|null)(\s*;)",
        rf"\g<1>{freeze_at_str}\2",
        updated,
        count=1,
        flags=re.MULTILINE,
    )
    updated = re.sub(
        r"(^\$PENALTY_PER_WRONG\s*=\s*)\d+(\s*;)",
        rf"\g<1>{max(0, int(penalty_time))}\2",
        updated,
        count=1,
        flags=re.MULTILINE,
    )
    clean_title = contest_name.strip() or "CF-to-PC2 Contest"
    updated = updated.replace(
        "'The 2026 ICPC Collegiate Programming Contest'",
        _php_single_quote(clean_title),
    )

    if problems:
        prob_entries = ", ".join(
            f"['letter' => {_php_single_quote(p.letter)}, "
            f"'title' => {_php_single_quote(p.name)}]"
            for p in problems
        )
        updated = re.sub(
            r"if\s*\(!\$problems\)\s*\{\s*foreach\s*\(\['A',\s*'B',\s*'C'\]\s*as\s*\$l\)\s*\$problems\[\]\s*=\s*\['letter'\s*=>\s*\$l,\s*'title'\s*=>\s*\$l\];\s*\}",
            f"if (!$problems) {{\n    $problems = [{prob_entries}];\n}}",
            updated,
            count=1,
        )
    return updated


def write_standings_kit(
    export_root_dir: Path,
    problems: list[ContestProblemSpec],
    *,
    contest_name: str = "CF-to-PC2 Contest",
    duration: str = "5:00:00",
    freeze_length: str = "1:00:00",
    penalty_time: int = 20,
    virtual_teams: dict[str, Any] | list[Any] | str | Path | None = None,
) -> dict[str, Path]:
    """Write `official.xsl`, `index.php`, and `Virtual.json` into `<export_root_dir>/data/xsl/`."""
    if not _INDEX_PHP_ASSET.is_file():
        raise FileNotFoundError(
            f"Bundled standings template missing at {_INDEX_PHP_ASSET}"
        )
    if not _OFFICIAL_XSL_ASSET.is_file():
        raise FileNotFoundError(
            f"Bundled PC^2 XSL template missing at {_OFFICIAL_XSL_ASSET}"
        )

    xsl_dir = export_root_dir / "data" / "xsl"
    xsl_dir.mkdir(parents=True, exist_ok=True)

    xsl_dest = xsl_dir / "official.xsl"
    shutil.copy2(_OFFICIAL_XSL_ASSET, xsl_dest)

    raw_php = _INDEX_PHP_ASSET.read_text(encoding="utf-8")
    tuned_php = _customize_standings_index_php(
        raw_php,
        contest_name=contest_name,
        duration=duration,
        freeze_length=freeze_length,
        penalty_time=penalty_time,
        problems=problems,
    )
    index_dest = xsl_dir / "index.php"
    index_dest.write_text(tuned_php, encoding="utf-8")

    vt_dest = xsl_dir / "Virtual.json"
    has_override = virtual_teams is not None and (
        not isinstance(virtual_teams, str) or bool(virtual_teams.strip())
    )
    if has_override:
        assert virtual_teams is not None
        vt_payload = validate_virtual_teams_payload(virtual_teams)
        vt_dest.write_text(
            json.dumps(vt_payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    elif not vt_dest.is_file():
        vt_payload = default_virtual_teams_payload()
        vt_dest.write_text(
            json.dumps(vt_payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    return {
        "xsl_dir": xsl_dir,
        "index_php": index_dest,
        "virtual_teams_json": vt_dest,
        "xsl_file": xsl_dest,
    }


def _yaml_quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


@dataclass
class ContestProblemSpec:
    """Configuration and artifact paths for one problem inside a PC^2 CDP."""

    letter: str
    name: str
    short_name: str
    testcases_dir: Path
    samples_dir: Path | None = None
    validator_path: Path | None = None
    execution_mode: str = "standard"
    validation_mode: str = "custom"
    timeout_sec: int = 5
    float_epsilon: float | None = None
    read_from_stdin: bool = True
    allow_missing_ans: bool = False
    source_url: str = ""
    statement_md_path: Path | None = None
    submissions_dir: Path | None = None


def _render_contest_yaml(
    py_exe: str,
    problems: list[ContestProblemSpec],
    *,
    contest_name: str = "Python Automated Test Contest",
    short_name: str = "PyTest",
    duration: str = "5:00:00",
    freeze_length: str = "1:00:00",
    penalty_time: int = 20,
    team_count: int = 2,
    judge_count: int = 3,
    running: bool = True,
    defer_exec_to_bridge: bool = False,
    auto_judge_letters: str | None = None,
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

    prob_lines: list[str] = ["problemset:"]
    for idx, prob in enumerate(problems):
        color_name, color_hex = _BALLOON_PALETTE[idx % len(_BALLOON_PALETTE)]
        prob_lines.extend(
            [
                f"  - letter: {prob.letter}",
                f"    name: {_yaml_quote(prob.name)}",
                f"    short-name: {prob.short_name}",
                f"    color: {color_name}",
                f'    rgb: "{color_hex}"',
                "",
            ]
        )
    problemset_block = "\n".join(prob_lines).rstrip()
    aj_letters = auto_judge_letters or (
        problems[0].letter if len(problems) == 1 else "All"
    )
    running_str = "true" if running else "false"

    return f"""---
name: {_yaml_quote(contest_name)}
short-name: {_yaml_quote(short_name)}
duration: {duration}
scoreboard-freeze-length: {freeze_length}
penalty-time: {penalty_time}
max-output-size-K: 4096

running: {running_str}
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
    compilerCmd: 'g++ -O2 -DONLINE_JUDGE -Wl,--stack,268435456 -std=gnu++23 -include cstdint -o {{:basename}}.exe {{:mainfile}}'
    interpreted: false
    exemask: '{{:basename}}.exe'
    execCmd: '{cpp_exec}'
    runner: '{cpp_runner}'
    runner-args: '{cpp_args}'

  - name: 'GNU C'
    active: true
    compilerCmd: 'gcc -O2 -DONLINE_JUDGE -Wl,--stack,268435456 -std=gnu17 -o {{:basename}}.exe {{:mainfile}}'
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

{problemset_block}

sites:
  - number: 1
    name: Site 1
    IP: localhost
    port: 50002

accounts:
  - account: TEAM
    site: 1
    count: {max(1, int(team_count))}
  - account: JUDGE
    site: 1
    count: {max(1, int(judge_count))}
  - account: SCOREBOARD
    site: 1
    count: 1
  - account: ADMINISTRATOR
    site: 1
    count: 1

auto-judging:
  - account: JUDGE
    site: 1
    number: 1
    letters: {aj_letters}
    enabled: yes
"""


def _copy_test_pairs(
    src_dir: Path,
    dest_dir: Path,
    *,
    allow_missing_ans: bool,
) -> list[Path]:
    in_files = sorted(src_dir.glob("*.in"))
    if not in_files:
        return []
    dest_dir.mkdir(parents=True, exist_ok=True)
    for in_file in in_files:
        ans_file = in_file.with_suffix(".ans")
        shutil.copy2(in_file, dest_dir / in_file.name)
        if ans_file.exists():
            shutil.copy2(ans_file, dest_dir / ans_file.name)
        elif allow_missing_ans:
            (dest_dir / ans_file.name).write_text("", encoding="utf-8")
        else:
            raise FileNotFoundError(f"Missing matching .ans file for {in_file.name}")
    return in_files


def _write_problem_package(
    cdp_config_dir: Path,
    spec: ContestProblemSpec,
    *,
    defer_exec_to_bridge: bool,
    include_submissions: bool = False,
) -> list[Path]:
    prob_dir = cdp_config_dir / spec.short_name
    secret_dir = prob_dir / "data" / "secret"
    in_files = _copy_test_pairs(
        spec.testcases_dir, secret_dir, allow_missing_ans=spec.allow_missing_ans
    )
    if not in_files:
        raise FileNotFoundError(f"No .in files found in {spec.testcases_dir}")

    if spec.samples_dir is not None and spec.samples_dir.is_dir():
        _copy_test_pairs(
            spec.samples_dir,
            prob_dir / "data" / "sample",
            allow_missing_ans=True,
        )

    resolved_mode = spec.execution_mode.strip().lower()
    if resolved_mode == "standard" and spec.validator_path is not None:
        resolved_mode = (
            "interactive" if "interactive" in spec.validation_mode.lower() else "custom_checker"
        )

    source_line = f"source_url: {_yaml_quote(spec.source_url)}\n" if spec.source_url else ""
    read_stdin = "true" if spec.read_from_stdin else "false"
    timeout_sec = max(1, int(spec.timeout_sec))

    if spec.validator_path is not None:
        val_dest_dir = prob_dir / "output_validators" / "validator"
        val_dest_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(spec.validator_path, val_dest_dir / spec.validator_path.name)

        if spec.validator_path.suffix.lower() == ".jar":
            val_rel = f"validator/{spec.validator_path.name}"
        else:
            bridge_mode = (
                "deferred_custom_checker"
                if (defer_exec_to_bridge and resolved_mode in {"custom_checker", "output_only"})
                else resolved_mode
            )
            bridge_jar = val_dest_dir / "pc2_judge_bridge.jar"
            build_validator_bridge_jar(
                bridge_jar,
                spec.validator_path,
                execution_mode=bridge_mode,
                timeout_sec=timeout_sec,
            )
            val_rel = "validator/pc2_judge_bridge.jar"

        problem_yaml = f"""---
name: {_yaml_quote(spec.name)}
{source_line}validation: custom
# bridge-mode: {resolved_mode} ({spec.validation_mode})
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
  readFromSTDIN: {read_stdin}
"""
    elif resolved_mode == "float_tolerance" and defer_exec_to_bridge:
        eps = spec.float_epsilon if spec.float_epsilon is not None else 1e-6
        val_dest_dir = prob_dir / "output_validators" / "validator"
        bridge_jar = val_dest_dir / "pc2_judge_bridge.jar"
        build_validator_bridge_jar(
            bridge_jar,
            None,
            execution_mode="deferred_float",
            timeout_sec=timeout_sec,
            float_epsilon=eps,
        )
        problem_yaml = f"""---
name: {_yaml_quote(spec.name)}
{source_line}validation: custom
# bridge-mode: float_tolerance (deferred_float eps={eps})
max-output-size-K: 4096

limits:
  timeout: {timeout_sec}

validator:
  validatorProg: 'validator/pc2_judge_bridge.jar'
  validatorCmd: '{{:validator}} {{:infile}} {{:ansfile}} {{:feedbackdir}}'
  usingInternal: false
  validatorOption: 0
  use-internal-validator: false
  use-clics-validator: false
  use-custom-validator: true
  use-clics-custom-validator-interface: true

input:
  readFromSTDIN: {read_stdin}
"""
    elif resolved_mode == "float_tolerance":
        eps = spec.float_epsilon if spec.float_epsilon is not None else 1e-6
        problem_yaml = f"""---
name: {_yaml_quote(spec.name)}
{source_line}max-output-size-K: 4096
validator_flags: float_tolerance {eps:g}

limits:
  timeout: {timeout_sec}

input:
  readFromSTDIN: {read_stdin}
"""
    elif defer_exec_to_bridge:
        val_dest_dir = prob_dir / "output_validators" / "validator"
        bridge_jar = val_dest_dir / "pc2_judge_bridge.jar"
        build_validator_bridge_jar(
            bridge_jar,
            None,
            execution_mode="deferred_standard",
            timeout_sec=timeout_sec,
        )
        problem_yaml = f"""---
name: {_yaml_quote(spec.name)}
{source_line}validation: custom
# bridge-mode: standard (deferred_standard)
max-output-size-K: 4096

limits:
  timeout: {timeout_sec}

validator:
  validatorProg: 'validator/pc2_judge_bridge.jar'
  validatorCmd: '{{:validator}} {{:infile}} {{:ansfile}} {{:feedbackdir}}'
  usingInternal: false
  validatorOption: 0
  use-internal-validator: false
  use-clics-validator: false
  use-custom-validator: true
  use-clics-custom-validator-interface: true

input:
  readFromSTDIN: {read_stdin}
"""
    else:
        problem_yaml = f"""---
name: {_yaml_quote(spec.name)}
{source_line}max-output-size-K: 4096

limits:
  timeout: {timeout_sec}

validator:
  validatorProg: pc2.jar edu.csus.ecs.pc2.validator.Validator
  validatorCmd: '{{:validator}} {{:infile}} {{:outfile}} {{:ansfile}} {{:resfile}} -pc2 1 false'
  usingInternal: true
  validatorOption: 1

input:
  readFromSTDIN: {read_stdin}
"""
    (prob_dir / "problem.yaml").write_text(problem_yaml, encoding="utf-8")

    stmt_dir = prob_dir / "problem_statement"
    stmt_dir.mkdir(parents=True, exist_ok=True)
    safe_tex_title = spec.name.replace("{", "").replace("}", "")
    tex_body = f"\\problemname{{{safe_tex_title}}}\n"
    if spec.source_url:
        tex_body += f"% Source: {spec.source_url}\n"
    (stmt_dir / "problem.en.tex").write_text(tex_body, encoding="utf-8")
    if spec.statement_md_path is not None and spec.statement_md_path.is_file():
        shutil.copy2(spec.statement_md_path, stmt_dir / "statement.md")

    if include_submissions and spec.submissions_dir is not None and spec.submissions_dir.is_dir():
        bucket_map = {
            "AC": "accepted",
            "WA": "wrong_answer",
            "TLE": "time_limit_exceeded",
            "RE": "run_time_error",
        }
        for src_name, clics_name in bucket_map.items():
            src_bucket = spec.submissions_dir / src_name
            if not src_bucket.is_dir():
                continue
            dest_bucket = prob_dir / "submissions" / clics_name
            copied_files = [p for p in sorted(src_bucket.iterdir()) if p.is_file()]
            if copied_files:
                dest_bucket.mkdir(parents=True, exist_ok=True)
                for sol_file in copied_files:
                    shutil.copy2(sol_file, dest_bucket / sol_file.name)

    return in_files


def _build_contest_yaml_for_mode(
    py_exe: str,
    problem_name: str,
    *,
    defer_exec_to_bridge: bool = False,
) -> str:
    return _render_contest_yaml(
        py_exe,
        [
            ContestProblemSpec(
                letter="A",
                name=problem_name,
                short_name=problem_name,
                testcases_dir=Path("."),
            )
        ],
        defer_exec_to_bridge=defer_exec_to_bridge,
        auto_judge_letters="A",
    )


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
    """Create a single-problem PC^2 Contest Data Package (CDP) from testcases."""
    cdp_config_dir.mkdir(parents=True, exist_ok=True)
    py_exe = resolve_python_exe().replace("\\", "/")
    resolved_mode = execution_mode.strip().lower()
    if resolved_mode == "standard" and interactive_validator is not None:
        resolved_mode = (
            "interactive" if "interactive" in validation_mode.lower() else "custom_checker"
        )
    defer_exec = resolved_mode in {"interactive", "communication"}

    spec = ContestProblemSpec(
        letter="A",
        name=problem_name,
        short_name=problem_name,
        testcases_dir=testcases_dir,
        validator_path=interactive_validator,
        execution_mode=resolved_mode,
        validation_mode=validation_mode,
        timeout_sec=timeout_sec,
        read_from_stdin=read_from_stdin,
        allow_missing_ans=allow_missing_ans,
    )
    contest_yaml = _render_contest_yaml(
        py_exe,
        [spec],
        defer_exec_to_bridge=defer_exec,
        auto_judge_letters="A",
    )
    (cdp_config_dir / "contest.yaml").write_text(contest_yaml, encoding="utf-8")
    return _write_problem_package(
        cdp_config_dir, spec, defer_exec_to_bridge=defer_exec
    )


def sanitize_cdp_short_name(raw: str, fallback: str) -> str:
    """Return an ASCII directory-safe short-name for a PC^2 problem folder."""
    slug = re.sub(r"[^A-Za-z0-9_]+", "_", raw).strip("_").lower()
    return (slug[:36].strip("_")) or fallback


def build_multi_problem_cdp(
    export_root_dir: Path,
    problems: list[ContestProblemSpec],
    *,
    contest_name: str = "CF-to-PC2 Contest",
    short_name: str = "CFPC2",
    duration: str = "5:00:00",
    freeze_length: str = "1:00:00",
    penalty_time: int = 20,
    team_count: int = 20,
    judge_count: int = 5,
    running: bool = False,
    include_submissions: bool = True,
    include_standings: bool = True,
    virtual_teams: dict[str, Any] | list[Any] | str | Path | None = None,
    create_zip: bool = False,
    on_progress: Callable[[float, str], None] | None = None,
) -> dict[str, Any]:
    """Export a multi-problem PC^2 CDP directory (and optional ZIP) ready for direct import."""
    if not problems:
        raise ValueError("Select at least one problem to build a PC^2 contest.")

    def _emit_progress(pct: float, msg: str) -> None:
        if on_progress is not None:
            on_progress(max(0.0, min(1.0, float(pct))), msg)

    _emit_progress(0.04, "Validating contest specification...")

    seen_letters: set[str] = set()
    seen_shorts: set[str] = set()
    normalized: list[ContestProblemSpec] = []
    for idx, prob in enumerate(problems):
        letter = prob.letter.strip().upper() or chr(ord("A") + idx)
        if letter in seen_letters:
            raise ValueError(f"Duplicate problem letter in contest: {letter}")
        seen_letters.add(letter)

        base_short = sanitize_cdp_short_name(
            prob.short_name or f"{letter}_{prob.name}", f"prob_{letter.lower()}"
        )
        short = base_short
        suffix = 2
        while short in seen_shorts:
            short = f"{base_short}_{suffix}"
            suffix += 1
        seen_shorts.add(short)

        normalized.append(
            ContestProblemSpec(
                letter=letter,
                name=prob.name.strip() or f"Problem {letter}",
                short_name=short,
                testcases_dir=prob.testcases_dir,
                samples_dir=prob.samples_dir,
                validator_path=prob.validator_path,
                execution_mode=prob.execution_mode,
                validation_mode=prob.validation_mode,
                timeout_sec=prob.timeout_sec,
                float_epsilon=prob.float_epsilon,
                read_from_stdin=prob.read_from_stdin,
                allow_missing_ans=prob.allow_missing_ans,
                source_url=prob.source_url,
                statement_md_path=prob.statement_md_path,
                submissions_dir=prob.submissions_dir,
            )
        )

    export_root_dir.mkdir(parents=True, exist_ok=True)
    cdp_config_dir = export_root_dir / "config"
    if cdp_config_dir.exists():
        shutil.rmtree(cdp_config_dir)
    cdp_config_dir.mkdir(parents=True, exist_ok=True)

    has_deferred = any(
        p.execution_mode.strip().lower() in {"interactive", "communication"}
        for p in normalized
    )
    _emit_progress(0.10, "Writing contest.yaml configuration...")
    py_exe = resolve_python_exe().replace("\\", "/")
    contest_yaml = _render_contest_yaml(
        py_exe,
        normalized,
        contest_name=contest_name.strip() or "CF-to-PC2 Contest",
        short_name=sanitize_cdp_short_name(short_name, "cfpc2"),
        duration=duration.strip() or "5:00:00",
        freeze_length=freeze_length.strip() or "1:00:00",
        penalty_time=max(0, int(penalty_time)),
        team_count=max(1, int(team_count)),
        judge_count=max(1, int(judge_count)),
        running=running,
        defer_exec_to_bridge=has_deferred,
        auto_judge_letters="All",
    )
    (cdp_config_dir / "contest.yaml").write_text(contest_yaml, encoding="utf-8")

    summary_problems: list[dict[str, Any]] = []
    total_probs = len(normalized)
    for idx, prob in enumerate(normalized):
        _emit_progress(
            0.12 + 0.58 * (idx / total_probs),
            f"Packaging {prob.letter}. {prob.name} ({idx + 1}/{total_probs})...",
        )
        in_files = _write_problem_package(
            cdp_config_dir,
            prob,
            defer_exec_to_bridge=has_deferred,
            include_submissions=include_submissions,
        )
        summary_problems.append(
            {
                "letter": prob.letter,
                "name": prob.name,
                "short_name": prob.short_name,
                "execution_mode": prob.execution_mode,
                "timeout_sec": prob.timeout_sec,
                "testcase_count": len(in_files),
                "source_url": prob.source_url,
            }
        )

    standings_paths: dict[str, Path] = {}
    if include_standings:
        _emit_progress(0.70, "Writing PHP standings & Virtual.json...")
        standings_paths = write_standings_kit(
            export_root_dir,
            normalized,
            contest_name=contest_name.strip() or "CF-to-PC2 Contest",
            duration=duration.strip() or "5:00:00",
            freeze_length=freeze_length.strip() or "1:00:00",
            penalty_time=max(0, int(penalty_time)),
            virtual_teams=virtual_teams,
        )

    _emit_progress(0.72, "Writing contest_manifest.json...")
    manifest_path = export_root_dir / "contest_manifest.json"
    manifest: dict[str, Any] = {
        "contest_name": contest_name.strip() or "CF-to-PC2 Contest",
        "short_name": sanitize_cdp_short_name(short_name, "cfpc2"),
        "config_dir": str(cdp_config_dir),
        "defer_exec_to_bridge": has_deferred,
        "problems": summary_problems,
    }
    if standings_paths:
        manifest["standings"] = {
            "xsl_dir": str(standings_paths["xsl_dir"]),
            "index_php": str(standings_paths["index_php"]),
            "virtual_teams_json": str(standings_paths["virtual_teams_json"]),
            "xsl_file": str(standings_paths["xsl_file"]),
        }
    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    zip_path: Path | None = None
    if create_zip:
        safe_zip_stem = sanitize_cdp_short_name(short_name or contest_name, "pc2_contest")
        zip_path = export_root_dir / f"{safe_zip_stem}_cdp.zip"
        items = [p for p in sorted(cdp_config_dir.rglob("*")) if p.is_file()]
        if standings_paths:
            for extra_key in ("xsl_file", "index_php", "virtual_teams_json"):
                extra_file = standings_paths[extra_key]
                if extra_file.is_file():
                    items.append(extra_file)
        total_items = max(1, len(items))
        _emit_progress(0.75, f"Compressing {zip_path.name} ({len(items)} files)...")
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for item_idx, item in enumerate(items, start=1):
                zf.write(item, item.relative_to(export_root_dir))
                if item_idx % 12 == 0 or item_idx == total_items:
                    _emit_progress(
                        0.75 + 0.23 * (item_idx / total_items),
                        f"Compressing {zip_path.name} ({item_idx}/{total_items} files)...",
                    )

    _emit_progress(1.0, f"PC^2 CDP package ready ({len(normalized)} problem(s)).")

    return {
        "export_dir": str(export_root_dir),
        "config_dir": str(cdp_config_dir),
        "zip_path": str(zip_path) if zip_path else "",
        "manifest_path": str(manifest_path),
        "problem_count": len(normalized),
        "defer_exec_to_bridge": has_deferred,
        "problems": summary_problems,
        "standings_dir": str(standings_paths["xsl_dir"]) if standings_paths else "",
        "standings_index_php": str(standings_paths["index_php"])
        if standings_paths
        else "",
        "virtual_teams_path": str(standings_paths["virtual_teams_json"])
        if standings_paths
        else "",
        "xsl_path": str(standings_paths["xsl_file"]) if standings_paths else "",
    }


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
