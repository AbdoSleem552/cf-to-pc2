"""Resolve release and local build versions from `pyproject.toml` as single source of truth."""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Mapping
from pathlib import Path

DEFAULT_PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"


def _parse_version_from_toml(text: str) -> str:
    try:
        import tomllib

        data = tomllib.loads(text)
        project = data.get("project")
        if isinstance(project, dict) and project.get("version"):
            return str(project["version"]).strip()
    except ImportError:
        pass

    # Fallback for Python < 3.11 (e.g. minimal CI containers without setup-python)
    in_project = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            in_project = stripped == "[project]"
            continue
        if in_project:
            m = re.match(r'^version\s*=\s*["\']([^"\']+)["\']', stripped)
            if m:
                return m.group(1).strip()

    raise ValueError("Could not find [project].version in pyproject.toml")


def read_pyproject_version(pyproject_path: Path | None = None) -> str:
    """Return raw version string from `pyproject.toml` without a leading `v`."""
    path = pyproject_path or DEFAULT_PYPROJECT
    raw = _parse_version_from_toml(path.read_text(encoding="utf-8"))
    clean = raw.strip().lstrip("vV")
    if not clean:
        raise ValueError(f"Empty [project].version in {path}")
    return clean


def normalize_version_tag(raw: str) -> str:
    """Trim whitespace and ensure a single lowercase `v` prefix (e.g. `v2.0.0`)."""
    clean = raw.strip()
    if not clean:
        raise ValueError("Version string cannot be empty")
    if clean.startswith(("v", "V")):
        clean = clean[1:]
    return f"v{clean}"


def resolve_ci_version(
    pyproject_path: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> str:
    """Resolve GitHub Actions release version from input, tag ref, or `pyproject.toml`."""
    source = os.environ if env is None else env
    event_name = source.get("GITHUB_EVENT_NAME", "").strip()
    input_ver = source.get("INPUT_VERSION", "").strip()
    if event_name == "workflow_dispatch" and input_ver:
        return normalize_version_tag(input_ver)

    ref = source.get("GITHUB_REF", "").strip()
    ref_name = source.get("GITHUB_REF_NAME", "").strip()
    if ref.startswith("refs/tags/") and ref_name:
        return normalize_version_tag(ref_name)

    base = read_pyproject_version(pyproject_path)
    parts = [p for p in base.split(".") if p]
    major = parts[0] if len(parts) > 0 else "0"
    minor = parts[1] if len(parts) > 1 else "0"
    run_number = source.get("GITHUB_RUN_NUMBER", "").strip() or "0"
    return f"v{major}.{minor}.{run_number}"


def resolve_local_version(
    explicit_version: str = "",
    pyproject_path: Path | None = None,
) -> str:
    """Resolve local build version using `explicit_version` or `pyproject.toml`."""
    if explicit_version.strip():
        return normalize_version_tag(explicit_version)
    return normalize_version_tag(read_pyproject_version(pyproject_path))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Resolve release/build version from pyproject.toml"
    )
    parser.add_argument(
        "--pyproject",
        type=Path,
        default=DEFAULT_PYPROJECT,
        help="Path to pyproject.toml",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--ci",
        action="store_true",
        help="Resolve GitHub Actions version (input / tag / major.minor.<run_number>)",
    )
    mode.add_argument(
        "--raw",
        action="store_true",
        help="Print bare [project].version without leading v",
    )
    mode.add_argument(
        "--version",
        nargs="?",
        const="",
        default=None,
        help="Optional explicit version override; falls back to pyproject.toml",
    )
    args = parser.parse_args(argv)

    if args.ci:
        print(resolve_ci_version(args.pyproject))
    elif args.raw:
        print(read_pyproject_version(args.pyproject))
    else:
        print(resolve_local_version(args.version or "", args.pyproject))
    return 0


__all__ = [
    "DEFAULT_PYPROJECT",
    "main",
    "normalize_version_tag",
    "read_pyproject_version",
    "resolve_ci_version",
    "resolve_local_version",
]


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
