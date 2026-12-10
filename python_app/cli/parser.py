"""Command-line argument parser for `python -m python_app`."""

from __future__ import annotations

import argparse

from ..core.config import load_config


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m python_app",
        description="Codeforces browser extension <-> Python bridge app",
    )
    sub = parser.add_subparsers(dest="command")

    cfg = load_config()
    gui_p = sub.add_parser(
        "gui", help="Launch the modern GUI contest & gym dumper (default)"
    )
    gui_p.add_argument("--host", default=cfg.bridge_host)
    gui_p.add_argument("--port", type=int, default=cfg.bridge_port)

    serve_p = sub.add_parser(
        "serve", help="Run the headless WebSocket + HTTP bridge server"
    )
    serve_p.add_argument("--host", default=cfg.bridge_host)
    serve_p.add_argument("--port", type=int, default=cfg.bridge_port)
    serve_p.add_argument(
        "-i",
        "--interactive",
        action="store_true",
        help="Open an interactive terminal prompt to send requests",
    )

    send_p = sub.add_parser(
        "send", help="Tell a running bridge server to make a Codeforces request"
    )
    send_p.add_argument(
        "--bridge-url",
        default=f"http://{cfg.bridge_host}:{cfg.bridge_port}",
        help="Running bridge HTTP URL",
    )
    send_p.add_argument(
        "-e", "--endpoint", required=True, help="Codeforces endpoint or URL"
    )
    send_p.add_argument(
        "-m", "--method", default="GET", help="HTTP method (GET, POST, ...)"
    )
    send_p.add_argument(
        "-d", "--data", default=None, help="JSON or string request payload"
    )
    send_p.add_argument(
        "--raw-data", action="store_true", help="Do not parse --data as JSON"
    )
    send_p.add_argument(
        "--data-type",
        default="auto",
        choices=["auto", "form", "json", "multipart", "text"],
        help="Payload encoding for object data",
    )
    send_p.add_argument(
        "--csrf", action="store_true", help="Auto-inject Codeforces CSRF token"
    )
    send_p.add_argument("--header", action="append", help="Extra header 'Key: Value'")
    send_p.add_argument("--timeout-ms", type=int, default=30000)

    ai_p = sub.add_parser(
        "detect-type",
        help="Run prompts/detect_problem_type.md on a dumped problem folder using Antigravity SDK",
    )
    ai_p.add_argument(
        "problem_dir", help="Path to dumped problem folder (e.g. dumps/106733/A)"
    )
    ai_p.add_argument(
        "--model",
        default=None,
        help="Model override (default: config.json / GEMINI_MODEL)",
    )

    gen_p = sub.add_parser(
        "generate-tests",
        help="Run prompts/generate_tests_standard.md to create generator.py and inputs/*.in",
    )
    gen_p.add_argument(
        "problem_dir", help="Path to dumped problem folder (e.g. dumps/106733/A)"
    )
    gen_p.add_argument(
        "--model",
        default=None,
        help="Model override (default: config.json / GEMINI_MODEL)",
    )

    upd_p = sub.add_parser(
        "update-generator",
        help="Run prompts/update_generator.md to break WA/TLE/RE solutions that passed tests",
    )
    upd_p.add_argument(
        "problem_dir", help="Path to dumped problem folder (e.g. dumps/106733/A)"
    )
    upd_p.add_argument(
        "--model",
        default=None,
        help="Model override (default: config.json / GEMINI_MODEL)",
    )

    ac_p = sub.add_parser(
        "run-ac",
        help="Run 1..4 dumped AC solutions on inputs/*.in inside PC^2 and save ac_outputs/",
    )
    ac_p.add_argument(
        "problem_dir", help="Path to dumped problem folder (e.g. dumps/106733/A)"
    )
    ac_p.add_argument(
        "--max-ac",
        type=int,
        default=None,
        help="Number of AC solutions to run (1..4)",
    )
    ac_p.add_argument(
        "--pc2-dir",
        default=None,
        help="PC^2 install directory (overrides config.json / PC2_DIR)",
    )

    ver_p = sub.add_parser(
        "verify-outputs",
        help="Compare AC outputs across tests, average floats / warn > EPS, and write .ans files",
    )
    ver_p.add_argument(
        "problem_dir", help="Path to dumped problem folder (e.g. dumps/106733/A)"
    )
    ver_p.add_argument(
        "--eps",
        type=float,
        default=None,
        help="Float tolerance EPS override (e.g. 1e-6)",
    )

    for cmd_name, bucket_label in (
        ("check-wa", "WA"),
        ("check-tle", "TLE"),
        ("check-re", "RE"),
    ):
        chk_p = sub.add_parser(
            cmd_name,
            help=f"Run dumped {bucket_label} solutions on inputs/*.in inside PC^2 and check verdicts",
        )
        chk_p.add_argument(
            "problem_dir", help="Path to dumped problem folder (e.g. dumps/106733/A)"
        )
        chk_p.add_argument(
            "--max",
            type=int,
            default=None,
            dest="max_solutions",
            help=f"Max {bucket_label} solutions to run",
        )
        chk_p.add_argument(
            "--pc2-dir",
            default=None,
            help="PC^2 install directory (overrides config.json / PC2_DIR)",
        )

    for cmd_name, help_txt in (
        (
            "setup-interactive",
            "Run prompts/interactive_validator.md -> interactive/generator.py + validator.py",
        ),
        (
            "setup-checker",
            "Run prompts/custom_checker.md -> custom_checker/generator.py + checker.py",
        ),
        (
            "setup-comm",
            "Run prompts/communication_runner.md -> communication/generator.py + harness.py",
        ),
        (
            "setup-output-only",
            "Run prompts/output_only.md -> output_only/extractor.py + checker.py",
        ),
        (
            "extract-pdf",
            "Run prompts/extract_pdf_statement.md for pdf_only problems",
        ),
    ):
        sp = sub.add_parser(cmd_name, help=help_txt)
        sp.add_argument("problem_dir", help="Path to dumped problem folder")
        sp.add_argument(
            "--model",
            default=None,
            help="Model override (default: config.json / GEMINI_MODEL)",
        )

    for cmd_name, help_txt in (
        (
            "test-interactive-ac",
            "Test AC solutions against interactive/validator.py (expect exit 42)",
        ),
        (
            "test-checker-ac",
            "Test AC solutions against custom_checker/checker.py (expect exit 42)",
        ),
        (
            "test-comm-ac",
            "Test AC solutions against communication/harness.py (expect exit 42)",
        ),
        (
            "test-output-only-ac",
            "Test AC solutions against output_only/checker.py (expect exit 42)",
        ),
    ):
        tac = sub.add_parser(cmd_name, help=help_txt)
        tac.add_argument("problem_dir", help="Path to dumped problem folder")
        tac.add_argument(
            "--max-ac",
            type=int,
            default=None,
            help="Number of AC solutions to test (1..4)",
        )
        tac.add_argument("--pc2-dir", default=None, help="PC^2 install directory")

    for cmd_name, help_txt in (
        (
            "test-interactive-wrong",
            "Test WA/TLE/RE solutions against interactive/validator.py (expect non-AC)",
        ),
        (
            "test-checker-wrong",
            "Test WA/TLE/RE solutions against custom_checker/checker.py (expect non-AC)",
        ),
        (
            "test-comm-wrong",
            "Test WA/TLE/RE solutions against communication/harness.py (expect non-AC)",
        ),
        (
            "test-output-only-wrong",
            "Test WA/TLE/RE solutions against output_only/checker.py (expect non-AC)",
        ),
    ):
        twr = sub.add_parser(cmd_name, help=help_txt)
        twr.add_argument("problem_dir", help="Path to dumped problem folder")
        twr.add_argument(
            "--max",
            type=int,
            default=None,
            dest="max_solutions",
            help="Max wrong solutions per bucket",
        )
        twr.add_argument("--pc2-dir", default=None, help="PC^2 install directory")

    ep = sub.add_parser(
        "export-polygon",
        help="Export a problem folder to Polygon format and optionally push via Polygon API",
    )
    ep.add_argument("problem_dir", help="Path to dumped or DB problem folder")
    ep.add_argument(
        "--out",
        default=None,
        help="Destination folder for Polygon package files (default: polygon_exports/<name>)",
    )
    ep.add_argument(
        "--push",
        action="store_true",
        help="Upload the exported folder directly to Polygon via its HTTP API",
    )
    ep.add_argument(
        "--dry-run",
        action="store_true",
        help="Print planned Polygon API calls without sending network requests",
    )
    ep.add_argument(
        "--name",
        default="",
        help="Optional Polygon problem name override",
    )
    ep.add_argument(
        "--problem-id",
        default=None,
        help="Existing Polygon problem ID to update (blank = create new problem)",
    )
    ep.add_argument(
        "--grant-codeforces",
        choices=["none", "READ", "WRITE"],
        default="none",
        help="Grant 'codeforces' user READ or WRITE access in Polygon (for CF Mashups/Gyms)",
    )
    ep.add_argument("--api-key", default=None, help="Polygon API key (or POLYGON_API_KEY)")
    ep.add_argument(
        "--api-secret", default=None, help="Polygon API secret (or POLYGON_API_SECRET)"
    )
    ep.add_argument("--base-url", default=None, help="Polygon API base URL override")
    ep.add_argument("--full-package", action="store_true", help="Build full Polygon package")
    ep.add_argument(
        "--no-verify",
        action="store_true",
        help="Build Polygon package without verifying all solutions",
    )
    ep.add_argument(
        "--wait",
        action="store_true",
        help="Wait until Polygon finishes building the package",
    )
    ep.add_argument(
        "--gen-testlib",
        action="store_true",
        help="Generate missing C++ testlib.h validator/interactor/checker with AI before exporting",
    )
    ep.add_argument("--model", default=None, help="AI model override for --gen-testlib")

    return parser


__all__ = ["build_parser"]
