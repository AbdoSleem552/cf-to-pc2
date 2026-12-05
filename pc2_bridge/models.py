from __future__ import annotations

import json
import os
import subprocess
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
    judge_message: str = ""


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
    """Execute a synchronous helper command without raising on non-zero exit."""
    return subprocess.run(
        args,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
