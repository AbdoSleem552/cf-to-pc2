from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

IS_FROZEN = bool(getattr(sys, "frozen", False))
BUNDLE_ROOT = (
    Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    if IS_FROZEN
    else Path(__file__).resolve().parent.parent
)
PROJECT_ROOT = (
    Path(sys.executable).resolve().parent
    if IS_FROZEN
    else Path(__file__).resolve().parent.parent
)
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.json"

CUSTOM_PC2_RELEASE_TAG = "v9.11build-6262"
CUSTOM_PC2_RELEASE_PAGE_URL = (
    "https://github.com/AbdoSleem552/pc2v9/releases/tag/v9.11build-6262"
)
CUSTOM_PC2_DOWNLOAD_URL = (
    "https://github.com/AbdoSleem552/pc2v9/releases/download/"
    "v9.11build-6262/pc2-9.11build-6262.develop.zip"
)
DEFAULT_PC2_DIR_NAME = "pc2-9.11build-6262"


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


def _is_valid_pc2_root(candidate: Path) -> bool:
    if not (candidate / "pc2v9.ini").is_file():
        return False
    bin_dir = candidate / "bin"
    return (bin_dir / "pc2server.bat").is_file() or (bin_dir / "pc2server").is_file()


def resolve_pc2_script(
    pc2_bin: Path, base_name: str, *, require_exists: bool = False
) -> Path:
    """Resolve a PC^2 launcher script across 9.10 (`pc2submit.bat`) and 9.11 (`pc2submit-orig.bat`)."""
    stem = base_name[:-4] if base_name.lower().endswith(".bat") else base_name
    candidates = (
        (f"{stem}.bat", f"{stem}-orig.bat", f"{stem}.cmd")
        if os.name == "nt"
        else (stem, f"{stem}-orig", f"{stem}.sh")
    )
    for fname in candidates:
        p = pc2_bin / fname
        if p.is_file():
            return p
    if require_exists:
        checked = ", ".join(candidates)
        raise FileNotFoundError(
            f"PC^2 launcher '{stem}' not found in '{pc2_bin}' (checked: {checked})."
        )
    return pc2_bin / candidates[0]


def resolve_pc2_dir(
    cli_pc2_dir: Path | None = None,
    config_path: Path = DEFAULT_CONFIG_PATH,
) -> Path:
    """Resolve and validate the PC^2 installation directory."""
    raw: str | Path | None = cli_pc2_dir
    from_config = False
    if not raw:
        raw = os.environ.get("PC2_DIR")
    if not raw and config_path.exists():
        data = json.loads(config_path.read_text(encoding="utf-8"))
        raw = data.get("pc2_dir")
        from_config = bool(raw)
    if isinstance(raw, str):
        raw = raw.strip().strip('"').strip("'")
    if not raw:
        for fallback_base in (config_path.parent, PROJECT_ROOT):
            candidate = (fallback_base / DEFAULT_PC2_DIR_NAME).resolve()
            if _is_valid_pc2_root(candidate):
                return candidate
        raise ValueError(
            "PC^2 directory not configured. Pass --pc2-dir, set PC2_DIR, "
            f"set 'pc2_dir' in {config_path}, or install custom PC^2 "
            f"({CUSTOM_PC2_RELEASE_TAG}) from {CUSTOM_PC2_RELEASE_PAGE_URL}."
        )

    raw_path = Path(raw).expanduser()
    if from_config and not raw_path.is_absolute():
        cfg_rel = (config_path.parent / raw_path).resolve()
        pc2_root = cfg_rel if cfg_rel.exists() else raw_path.resolve()
    else:
        pc2_root = raw_path.resolve()

    if not _is_valid_pc2_root(pc2_root) and pc2_root.is_dir():
        # Handle ZIP extracts that wrap PC^2 inside one nested folder (e.g. pc2-9.11/pc2-9.11build-6262)
        for child in sorted(pc2_root.iterdir()):
            if child.is_dir() and _is_valid_pc2_root(child):
                return child

    if not _is_valid_pc2_root(pc2_root):
        raise FileNotFoundError(
            f"Invalid PC^2 directory '{pc2_root}': expected bin/pc2server.bat and pc2v9.ini."
        )
    return pc2_root


def _locate_extracted_pc2_root(extract_root: Path) -> Path:
    if _is_valid_pc2_root(extract_root):
        return extract_root
    for ini_file in sorted(extract_root.rglob("pc2v9.ini")):
        candidate = ini_file.parent
        if _is_valid_pc2_root(candidate):
            return candidate
    raise FileNotFoundError(
        "Downloaded PC^2 archive did not contain bin/pc2server.bat and pc2v9.ini."
    )


def install_custom_pc2(
    dest_dir: Path | None = None,
    *,
    download_url: str = CUSTOM_PC2_DOWNLOAD_URL,
    on_progress: Callable[[float, str], None] | None = None,
) -> Path:
    """Download and extract the custom PC^2 v9.11build-6262 distribution into `dest_dir`."""
    target_dir = (dest_dir or (PROJECT_ROOT / DEFAULT_PC2_DIR_NAME)).expanduser().resolve()

    def _emit(pct: float, msg: str) -> None:
        if on_progress is not None:
            on_progress(max(0.0, min(1.0, float(pct))), msg)

    _emit(0.02, f"Connecting to {CUSTOM_PC2_RELEASE_TAG} release...")
    tmp_root = Path(tempfile.mkdtemp(prefix="pc2_install_"))
    try:
        archive_path = tmp_root / "pc2_custom.zip"
        req = urllib.request.Request(
            download_url,
            headers={"User-Agent": "cf-to-pc2-installer/2.0"},
        )
        with urllib.request.urlopen(req, timeout=120) as resp, archive_path.open(
            "wb"
        ) as out_f:
            total_header = resp.headers.get("Content-Length") if resp.headers else None
            total_bytes = (
                int(total_header)
                if total_header and str(total_header).isdigit()
                else 0
            )
            downloaded = 0
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                out_f.write(chunk)
                downloaded += len(chunk)
                if total_bytes > 0:
                    ratio = min(1.0, downloaded / total_bytes)
                    mb_done = downloaded / (1024 * 1024)
                    mb_total = total_bytes / (1024 * 1024)
                    _emit(
                        0.04 + 0.68 * ratio,
                        f"Downloading PC^2 {CUSTOM_PC2_RELEASE_TAG} ({mb_done:.1f}/{mb_total:.1f} MB)...",
                    )
                else:
                    mb_done = downloaded / (1024 * 1024)
                    _emit(
                        0.35,
                        f"Downloading PC^2 {CUSTOM_PC2_RELEASE_TAG} ({mb_done:.1f} MB)...",
                    )

        _emit(0.75, "Extracting PC^2 distribution archive...")
        extract_dir = tmp_root / "extracted"
        extract_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(archive_path, "r") as zf:
            zf.extractall(extract_dir)

        found_root = _locate_extracted_pc2_root(extract_dir)
        _emit(0.90, f"Installing PC^2 into {target_dir}...")
        target_dir.parent.mkdir(parents=True, exist_ok=True)
        if target_dir.exists():
            shutil.rmtree(target_dir)
        shutil.move(str(found_root), str(target_dir))

        if os.name != "nt":
            bin_dir = target_dir / "bin"
            if bin_dir.is_dir():
                for item in bin_dir.iterdir():
                    if item.is_file() and item.suffix.lower() != ".bat":
                        item.chmod(item.stat().st_mode | 0o111)

        validated = resolve_pc2_dir(target_dir)
        _emit(1.0, f"Installed custom PC^2 ({CUSTOM_PC2_RELEASE_TAG}) at {validated}")
        return validated
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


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
