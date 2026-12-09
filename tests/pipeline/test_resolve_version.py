"""Tests for single-source-of-truth release and build version resolution."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.resolve_version import (
    main,
    next_patch_for_series,
    normalize_version_tag,
    parse_semver_parts,
    read_pyproject_version,
    resolve_ci_version,
    resolve_local_version,
)


def _write_pyproject(tmp_path: Path, version_line: str) -> Path:
    path = tmp_path / "pyproject.toml"
    path.write_text(
        f'[project]\nname = "cf-to-pc2"\n{version_line}\n',
        encoding="utf-8",
    )
    return path


def test_read_pyproject_version_and_normalization(tmp_path: Path) -> None:
    pp = _write_pyproject(tmp_path, 'version = "2.0.0"')
    assert read_pyproject_version(pp) == "2.0.0"
    assert parse_semver_parts("2") == (2, 0, 0)
    assert parse_semver_parts("2.1") == (2, 1, 0)
    assert parse_semver_parts("v2.3.4") == (2, 3, 4)
    assert normalize_version_tag(" 2.3.1 ") == "v2.3.1"
    assert normalize_version_tag("V2.3.1") == "v2.3.1"
    assert normalize_version_tag("v2.3.1") == "v2.3.1"

    pp_v = _write_pyproject(tmp_path, 'version = "v3.1.4"')
    assert read_pyproject_version(pp_v) == "3.1.4"

    with pytest.raises(ValueError, match="empty"):
        normalize_version_tag("   ")


def test_next_patch_resets_to_zero_for_new_major_minor_series() -> None:
    old_v1_tags = [f"v1.0.{i}" for i in range(5, 29)]  # up to v1.0.28

    # Moving to v2.0.0 starts at 0 (ignores v1.0.28!)
    assert next_patch_for_series(2, 0, 0, old_v1_tags) == 0
    # After v2.0.0 is released -> v2.0.1 -> v2.0.2 -> ... -> v2.0.10 (numeric sort, not string)
    assert next_patch_for_series(2, 0, 0, [*old_v1_tags, "v2.0.0"]) == 1
    assert (
        next_patch_for_series(
            2, 0, 0, [*old_v1_tags, "v2.0.0", "v2.0.1", "v2.0.9", "v2.0.10"]
        )
        == 11
    )

    # Pre-release tags do not pollute integer patch increments
    assert next_patch_for_series(2, 0, 0, ["v2.0.0", "v2.0.1-rc1"]) == 1

    # Explicit start_patch floor in pyproject.toml (e.g. 2.1.5) is respected
    assert next_patch_for_series(2, 1, 5, old_v1_tags) == 5
    assert next_patch_for_series(2, 1, 5, [*old_v1_tags, "v2.1.5"]) == 6


def test_resolve_ci_version_precedence(tmp_path: Path) -> None:
    pp = _write_pyproject(tmp_path, 'version = "2.0.0"')
    old_tags = ["v1.0.26", "v1.0.27", "v1.0.28"]

    # 1. Manual workflow_dispatch input wins over tag and pyproject fallback
    assert (
        resolve_ci_version(
            pp,
            env={
                "GITHUB_EVENT_NAME": "workflow_dispatch",
                "INPUT_VERSION": "2.5.0",
                "GITHUB_REF": "refs/heads/main",
            },
            existing_tags=old_tags,
        )
        == "v2.5.0"
    )

    # 2. Git tag ref wins when not overridden by workflow_dispatch input
    assert (
        resolve_ci_version(
            pp,
            env={
                "GITHUB_EVENT_NAME": "push",
                "GITHUB_REF": "refs/tags/v2.1.0",
                "GITHUB_REF_NAME": "v2.1.0",
            },
            existing_tags=old_tags,
        )
        == "v2.1.0"
    )

    # 3. Normal push after v1.0.28 with pyproject version="2.0.0" starts at v2.0.0, then v2.0.1
    assert (
        resolve_ci_version(
            pp,
            env={"GITHUB_EVENT_NAME": "push", "GITHUB_REF": "refs/heads/main"},
            existing_tags=old_tags,
        )
        == "v2.0.0"
    )
    assert (
        resolve_ci_version(
            pp,
            env={"GITHUB_EVENT_NAME": "push", "GITHUB_REF": "refs/heads/main"},
            existing_tags=[*old_tags, "v2.0.0"],
        )
        == "v2.0.1"
    )

    # 4. Short major-only version = "2" also resolves to v2.0.0 -> v2.0.1
    pp_short = _write_pyproject(tmp_path, 'version = "2"')
    assert (
        resolve_ci_version(
            pp_short,
            env={"GITHUB_EVENT_NAME": "push", "GITHUB_REF": "refs/heads/main"},
            existing_tags=[*old_tags, "v2.0.0"],
        )
        == "v2.0.1"
    )


def test_resolve_local_version_and_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pp = _write_pyproject(tmp_path, 'version = "2.0.0"')

    assert resolve_local_version("", pp) == "v2.0.0"
    assert resolve_local_version("2.2.0", pp) == "v2.2.0"

    assert main(["--pyproject", str(pp)]) == 0
    assert capsys.readouterr().out.strip() == "v2.0.0"

    assert main(["--pyproject", str(pp), "--raw"]) == 0
    assert capsys.readouterr().out.strip() == "2.0.0"

    assert main(["--pyproject", str(pp), "--version", "2.9.0"]) == 0
    assert capsys.readouterr().out.strip() == "v2.9.0"

    # Repo's own pyproject.toml resolves cleanly without arguments
    assert read_pyproject_version() == "2.0.0"
