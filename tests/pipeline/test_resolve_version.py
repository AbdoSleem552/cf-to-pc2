"""Tests for single-source-of-truth release and build version resolution."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.resolve_version import (
    main,
    normalize_version_tag,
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
    assert normalize_version_tag(" 2.3.1 ") == "v2.3.1"
    assert normalize_version_tag("V2.3.1") == "v2.3.1"
    assert normalize_version_tag("v2.3.1") == "v2.3.1"

    pp_v = _write_pyproject(tmp_path, 'version = "v3.1.4"')
    assert read_pyproject_version(pp_v) == "3.1.4"

    with pytest.raises(ValueError, match="empty"):
        normalize_version_tag("   ")


def test_resolve_ci_version_precedence(tmp_path: Path) -> None:
    pp = _write_pyproject(tmp_path, 'version = "2.0.0"')

    # 1. Manual workflow_dispatch input wins over tag and pyproject fallback
    assert (
        resolve_ci_version(
            pp,
            env={
                "GITHUB_EVENT_NAME": "workflow_dispatch",
                "INPUT_VERSION": "2.5.0",
                "GITHUB_REF": "refs/heads/main",
                "GITHUB_RUN_NUMBER": "99",
            },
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
                "GITHUB_RUN_NUMBER": "99",
            },
        )
        == "v2.1.0"
    )

    # 3. Normal push derives v<major>.<minor>.<run_number> from pyproject.toml
    assert (
        resolve_ci_version(
            pp,
            env={
                "GITHUB_EVENT_NAME": "push",
                "GITHUB_REF": "refs/heads/main",
                "GITHUB_RUN_NUMBER": "42",
            },
        )
        == "v2.0.42"
    )

    # Changing pyproject.toml major/minor updates CI auto-version without touching build.yml
    pp3 = _write_pyproject(tmp_path, 'version = "3.4.0"')
    assert (
        resolve_ci_version(
            pp3,
            env={
                "GITHUB_EVENT_NAME": "push",
                "GITHUB_REF": "refs/heads/main",
                "GITHUB_RUN_NUMBER": "7",
            },
        )
        == "v3.4.7"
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
