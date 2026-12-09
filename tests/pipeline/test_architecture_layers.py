"""Architecture invariant tests enforcing strict layered dependencies across `python_app`."""

from __future__ import annotations

import ast
from pathlib import Path

import python_app

REPO_ROOT = Path(__file__).resolve().parents[2]
PYTHON_APP_DIR = REPO_ROOT / "python_app"

# Higher rank layers may depend on strictly lower rank layers (plus explicit same-rank domain edges).
LAYER_RANK: dict[str, int] = {
    "core": 0,
    "bridge": 1,
    "cf": 2,
    "pipeline": 3,
    "ai": 4,
    "verifier": 4,
    "library": 4,
    "services": 5,
    "studio": 6,
    "ui": 7,
    "cli": 8,
}

ALLOWED_PEER_IMPORTS: set[tuple[str, str]] = {
    ("library", "verifier"),
}


def _resolve_target_layer(
    file_parts: tuple[str, ...],
    module: str | None,
    level: int,
) -> str | None:
    """Resolve an `import` or `from ... import` inside `python_app/<layer>/...` to its target layer."""
    if level == 0:
        if not module or not module.startswith("python_app."):
            return None
        segs = module.split(".")
        return segs[1] if len(segs) >= 2 and segs[1] in LAYER_RANK else None

    # Relative import from `python_app/<parts...>`:
    # `file_parts` is relative to `python_app/`, e.g. `("ui", "views", "import_view.py")`
    package_parts = list(file_parts[:-1])  # e.g. ["ui", "views"]
    up_count = level - 1
    if up_count > len(package_parts):
        return None
    base = package_parts[: len(package_parts) - up_count]
    if module:
        base.extend(module.split("."))
    if not base:
        return None
    return base[0] if base[0] in LAYER_RANK else None


def test_python_app_layered_dependency_direction() -> None:
    """Lower layers in `python_app/` must never import from upper layers."""
    violations: list[str] = []

    for py_file in sorted(PYTHON_APP_DIR.rglob("*.py")):
        rel_parts = py_file.relative_to(PYTHON_APP_DIR).parts
        if len(rel_parts) < 2:
            # Top-level `__init__.py`, `__main__.py`, `main.py` are public entrypoints
            continue
        src_layer = rel_parts[0]
        if src_layer not in LAYER_RANK:
            continue
        src_rank = LAYER_RANK[src_layer]

        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            targets: list[str | None] = []
            if isinstance(node, ast.ImportFrom):
                target = _resolve_target_layer(rel_parts, node.module, node.level)
                targets.append(target)
                if target is None and node.level > 0 and node.module is None:
                    # `from .. import <layer>`
                    for alias in node.names:
                        targets.append(
                            _resolve_target_layer(rel_parts, alias.name, node.level)
                        )
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    targets.append(_resolve_target_layer(rel_parts, alias.name, 0))

            for dst_layer in targets:
                if dst_layer is None or dst_layer == src_layer:
                    continue
                dst_rank = LAYER_RANK[dst_layer]
                if dst_rank > src_rank or (
                    dst_rank == src_rank
                    and (src_layer, dst_layer) not in ALLOWED_PEER_IMPORTS
                ):
                    rel_str = py_file.relative_to(REPO_ROOT).as_posix()
                    violations.append(
                        f"{rel_str}: layer '{src_layer}' (rank {src_rank}) "
                        f"must not import '{dst_layer}' (rank {dst_rank})"
                    )

    assert not violations, "Layer boundary violations:\n" + "\n".join(violations)


def test_public_python_app_exports_resolve_cleanly() -> None:
    """Every symbol listed in `python_app.__all__` must exist on `python_app`."""
    assert len(python_app.__all__) >= 90
    for symbol in python_app.__all__:
        assert hasattr(python_app, symbol), f"Missing exported symbol: {symbol}"
