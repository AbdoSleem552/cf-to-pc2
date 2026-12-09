"""Resolve release and local build versions from `pyproject.toml` and git tags."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections.abc import Iterable, Mapping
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


def parse_semver_parts(raw: str) -> tuple[int, int, int]:
    """Parse `'2'`, `'2.0'`, or `'v2.0.3'` into `(major, minor, patch)` ints."""
    clean = raw.strip().lstrip("vV")
    nums = [int(p) for p in clean.split(".") if p.isdigit()]
    if not nums:
        raise ValueError(f"Invalid version string: {raw!r}")
    major = nums[0]
    minor = nums[1] if len(nums) > 1 else 0
    patch = nums[2] if len(nums) > 2 else 0
    return major, minor, patch


def normalize_version_tag(raw: str) -> str:
    """Trim whitespace and ensure a single lowercase `v` prefix (e.g. `v2.0.0`)."""
    clean = raw.strip()
    if not clean:
        raise ValueError("Version string cannot be empty")
    if clean.startswith(("v", "V")):
        clean = clean[1:]
    return f"v{clean}"


def list_git_tags(repo_dir: Path | None = None) -> list[str]:
    """Return all git tag names in `repo_dir` (empty list if git metadata is absent)."""
    cwd = repo_dir or DEFAULT_PYPROJECT.parent
    try:
        proc = subprocess.run(
            ["git", "tag", "--list"],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return []
    if proc.returncode != 0:
        return []
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def next_patch_for_series(
    major: int,
    minor: int,
    start_patch: int,
    existing_tags: Iterable[str],
) -> int:
    """Return `max(start_patch, max_existing_patch + 1)` for tags matching `v<major>.<minor>.<N>`."""
    pattern = re.compile(rf"^v?{major}\.{minor}\.(\d+)$")
    max_patch = -1
    for tag in existing_tags:
        m = pattern.match(tag.strip())
        if m:
            max_patch = max(max_patch, int(m.group(1)))
    return max(start_patch, max_patch + 1)


def resolve_ci_version(
    pyproject_path: Path | None = None,
    env: Mapping[str, str] | None = None,
    existing_tags: Iterable[str] | None = None,
) -> str:
    """Resolve CI release version: input override -> tag ref -> next patch for `pyproject.toml` series."""
    source = os.environ if env is None else env
    event_name = source.get("GITHUB_EVENT_NAME", "").strip()
    input_ver = source.get("INPUT_VERSION", "").strip()
    if event_name == "workflow_dispatch" and input_ver:
        return normalize_version_tag(input_ver)

    ref = source.get("GITHUB_REF", "").strip()
    ref_name = source.get("GITHUB_REF_NAME", "").strip()
    if ref.startswith("refs/tags/") and ref_name:
        return normalize_version_tag(ref_name)

    pp = pyproject_path or DEFAULT_PYPROJECT
    major, minor, start_patch = parse_semver_parts(read_pyproject_version(pp))
    tags = list_git_tags(pp.parent) if existing_tags is None else existing_tags
    patch = next_patch_for_series(major, minor, start_patch, tags)
    return f"v{major}.{minor}.{patch}"


def resolve_local_version(
    explicit_version: str = "",
    pyproject_path: Path | None = None,
) -> str:
    """Resolve local build version using `explicit_version` or `pyproject.toml`."""
    if explicit_version.strip():
        return normalize_version_tag(explicit_version)
    major, minor, patch = parse_semver_parts(read_pyproject_version(pyproject_path))
    return f"v{major}.{minor}.{patch}"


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
        help="Resolve GitHub Actions version (input / tag / next patch in pyproject series)",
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
    "list_git_tags",
    "main",
    "next_patch_for_series",
    "normalize_version_tag",
    "parse_semver_parts",
    "read_pyproject_version",
    "resolve_ci_version",
    "resolve_local_version",
]


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
