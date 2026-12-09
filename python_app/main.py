"""Thin GUI & CLI entrypoint delegating to `python_app.cli`."""

from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):
    _repo_root = str(Path(__file__).resolve().parent.parent)
    if _repo_root not in sys.path:
        sys.path.insert(0, _repo_root)

from python_app.cli import _parse_data_arg, _parse_headers, build_parser, main

__all__ = ["_parse_data_arg", "_parse_headers", "build_parser", "main"]


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
