from __future__ import annotations

import argparse
import asyncio
import json
import logging
import shlex
import sys
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    _repo_root = str(Path(__file__).resolve().parent.parent)
    if _repo_root not in sys.path:
        sys.path.insert(0, _repo_root)

from python_app.client import CodeforcesBridgeClient
from python_app.config import load_config
from python_app.models import BridgeError
from python_app.server import CodeforcesBridgeServer


def _parse_data_arg(raw_data: str | None, force_raw: bool = False) -> Any:
    if raw_data is None:
        return None
    if force_raw:
        return raw_data
    stripped = raw_data.strip()
    if stripped.startswith(("{", "[")):
        try:
            return json.loads(stripped)
        except json.JSONDecodeError:
            return raw_data
    return raw_data


def _parse_headers(header_list: list[str] | None) -> dict[str, str]:
    headers: dict[str, str] = {}
    for item in header_list or []:
        if ":" not in item:
            raise ValueError(f"Invalid header '{item}'. Expected 'Key: Value'.")
        key, val = item.split(":", 1)
        headers[key.strip()] = val.strip()
    return headers


def _print_response(resp_dict: dict[str, Any]) -> None:
    summary = {
        "ok": resp_dict.get("ok"),
        "status": resp_dict.get("status"),
        "url": resp_dict.get("url"),
        "executed_in": resp_dict.get("executed_in"),
        "error": resp_dict.get("error"),
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    if resp_dict.get("json") is not None:
        print("--- JSON ---")
        print(json.dumps(resp_dict["json"], indent=2, ensure_ascii=False))
    elif resp_dict.get("body"):
        body = str(resp_dict["body"])
        preview = body if len(body) <= 2000 else body[:2000] + "\n... [truncated]"
        print("--- BODY ---")
        print(preview)


async def _run_interactive_loop(server: CodeforcesBridgeServer) -> None:
    print(
        "\nInteractive mode ready. Type 'help' for commands or 'quit' to exit.\n"
    )
    loop = asyncio.get_running_loop()
    while True:
        try:
            line = await loop.run_in_executor(None, lambda: input("cf> "))
        except (EOFError, KeyboardInterrupt):
            print()
            break

        line = line.strip()
        if not line:
            continue
        if line.lower() in {"quit", "exit"}:
            break
        if line.lower() == "help":
            print(
                "Commands:\n"
                "  status\n"
                "  csrf\n"
                "  <METHOD> [--csrf] [--json] <ENDPOINT> [JSON_OR_RAW_DATA]\n"
                "Examples:\n"
                "  GET /api/user.info?handles=tourist\n"
                '  POST --csrf /data/customtest {"source":"...","lang":"54"}\n'
                "  quit\n"
            )
            continue
        if line.lower() == "status":
            print(json.dumps(server.status_dict(), indent=2))
            continue
        if line.lower() == "csrf":
            try:
                info = await server.get_page_info()
                print(json.dumps(info, indent=2))
            except BridgeError as exc:
                print(f"Error: {exc}")
            continue

        try:
            tokens = shlex.split(line)
        except ValueError as exc:
            print(f"Parse error: {exc}")
            continue

        method = tokens[0].upper()
        include_csrf = False
        data_type = "auto"
        rest: list[str] = []
        for tok in tokens[1:]:
            if tok == "--csrf":
                include_csrf = True
            elif tok == "--json":
                data_type = "json"
            elif tok == "--form":
                data_type = "form"
            else:
                rest.append(tok)

        if not rest:
            print("Missing endpoint. Example: GET /api/user.info?handles=tourist")
            continue

        endpoint = rest[0]
        raw_data = " ".join(rest[1:]) if len(rest) > 1 else None
        data = _parse_data_arg(raw_data)

        try:
            resp = await server.request(
                endpoint=endpoint,
                method=method,
                data=data,
                data_type=data_type,
                include_csrf=include_csrf,
            )
            _print_response(resp.to_dict())
        except (BridgeError, ValueError) as exc:
            print(f"Error: {exc}")


async def _serve_async(host: str, port: int, interactive: bool) -> None:
    server = CodeforcesBridgeServer(host=host, port=port)
    await server.start()
    print(f"Bridge HTTP API : {server.http_url}")
    print(f"Extension WS URL: {server.ws_url}")
    print("Waiting for the Chrome extension to connect...")

    try:
        if interactive:
            await _run_interactive_loop(server)
        else:
            stop_event = asyncio.Event()
            try:
                await stop_event.wait()
            except asyncio.CancelledError:
                pass
    finally:
        await server.stop()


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

    serve_p = sub.add_parser("serve", help="Run the headless WebSocket + HTTP bridge server")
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
    send_p.add_argument("-e", "--endpoint", required=True, help="Codeforces endpoint or URL")
    send_p.add_argument("-m", "--method", default="GET", help="HTTP method (GET, POST, ...)")
    send_p.add_argument("-d", "--data", default=None, help="JSON or string request payload")
    send_p.add_argument("--raw-data", action="store_true", help="Do not parse --data as JSON")
    send_p.add_argument(
        "--data-type",
        default="auto",
        choices=["auto", "form", "json", "multipart", "text"],
        help="Payload encoding for object data",
    )
    send_p.add_argument("--csrf", action="store_true", help="Auto-inject Codeforces CSRF token")
    send_p.add_argument("--header", action="append", help="Extra header 'Key: Value'")
    send_p.add_argument("--timeout-ms", type=int, default=30000)

    ai_p = sub.add_parser(
        "detect-type",
        help="Run prompts/detect_problem_type.md on a dumped problem folder using Antigravity SDK",
    )
    ai_p.add_argument("problem_dir", help="Path to dumped problem folder (e.g. dumps/106733/A)")
    ai_p.add_argument("--model", default=None, help="Model override (default: config.json / GEMINI_MODEL)")

    gen_p = sub.add_parser(
        "generate-tests",
        help="Run prompts/generate_tests_standard.md to create generator.py and inputs/*.in",
    )
    gen_p.add_argument("problem_dir", help="Path to dumped problem folder (e.g. dumps/106733/A)")
    gen_p.add_argument("--model", default=None, help="Model override (default: config.json / GEMINI_MODEL)")

    upd_p = sub.add_parser(
        "update-generator",
        help="Run prompts/update_generator.md to break WA/TLE/RE solutions that passed tests",
    )
    upd_p.add_argument("problem_dir", help="Path to dumped problem folder (e.g. dumps/106733/A)")
    upd_p.add_argument("--model", default=None, help="Model override (default: config.json / GEMINI_MODEL)")

    ac_p = sub.add_parser(
        "run-ac",
        help="Run 1..4 dumped AC solutions on inputs/*.in inside PC^2 and save ac_outputs/",
    )
    ac_p.add_argument("problem_dir", help="Path to dumped problem folder (e.g. dumps/106733/A)")
    ac_p.add_argument("--max-ac", type=int, default=None, help="Number of AC solutions to run (1..4)")
    ac_p.add_argument("--pc2-dir", default=None, help="PC^2 install directory (overrides config.json / PC2_DIR)")

    ver_p = sub.add_parser(
        "verify-outputs",
        help="Compare AC outputs across tests, average floats / warn > EPS, and write .ans files",
    )
    ver_p.add_argument("problem_dir", help="Path to dumped problem folder (e.g. dumps/106733/A)")
    ver_p.add_argument("--eps", type=float, default=None, help="Float tolerance EPS override (e.g. 1e-6)")

    for cmd_name, bucket_label in (
        ("check-wa", "WA"),
        ("check-tle", "TLE"),
        ("check-re", "RE"),
    ):
        chk_p = sub.add_parser(
            cmd_name,
            help=f"Run dumped {bucket_label} solutions on inputs/*.in inside PC^2 and check verdicts",
        )
        chk_p.add_argument("problem_dir", help="Path to dumped problem folder (e.g. dumps/106733/A)")
        chk_p.add_argument("--max", type=int, default=None, dest="max_solutions", help=f"Max {bucket_label} solutions to run")
        chk_p.add_argument("--pc2-dir", default=None, help="PC^2 install directory (overrides config.json / PC2_DIR)")

    for cmd_name, help_txt in (
        ("setup-interactive", "Run prompts/interactive_validator.md -> interactive/generator.py + validator.py"),
        ("setup-checker", "Run prompts/custom_checker.md -> custom_checker/generator.py + checker.py"),
        ("setup-comm", "Run prompts/communication_runner.md -> communication/generator.py + harness.py"),
        ("setup-output-only", "Run prompts/output_only.md -> output_only/extractor.py + checker.py"),
        ("extract-pdf", "Run prompts/extract_pdf_statement.md for pdf_only problems"),
    ):
        sp = sub.add_parser(cmd_name, help=help_txt)
        sp.add_argument("problem_dir", help="Path to dumped problem folder")
        sp.add_argument("--model", default=None, help="Model override (default: config.json / GEMINI_MODEL)")

    for cmd_name, help_txt in (
        ("test-interactive-ac", "Test AC solutions against interactive/validator.py (expect exit 42)"),
        ("test-checker-ac", "Test AC solutions against custom_checker/checker.py (expect exit 42)"),
        ("test-comm-ac", "Test AC solutions against communication/harness.py (expect exit 42)"),
        ("test-output-only-ac", "Test AC solutions against output_only/checker.py (expect exit 42)"),
    ):
        tac = sub.add_parser(cmd_name, help=help_txt)
        tac.add_argument("problem_dir", help="Path to dumped problem folder")
        tac.add_argument("--max-ac", type=int, default=None, help="Number of AC solutions to test (1..4)")
        tac.add_argument("--pc2-dir", default=None, help="PC^2 install directory")

    for cmd_name, help_txt in (
        ("test-interactive-wrong", "Test WA/TLE/RE solutions against interactive/validator.py (expect non-AC)"),
        ("test-checker-wrong", "Test WA/TLE/RE solutions against custom_checker/checker.py (expect non-AC)"),
        ("test-comm-wrong", "Test WA/TLE/RE solutions against communication/harness.py (expect non-AC)"),
        ("test-output-only-wrong", "Test WA/TLE/RE solutions against output_only/checker.py (expect non-AC)"),
    ):
        twr = sub.add_parser(cmd_name, help=help_txt)
        twr.add_argument("problem_dir", help="Path to dumped problem folder")
        twr.add_argument("--max", type=int, default=None, dest="max_solutions", help="Max wrong solutions per bucket")
        twr.add_argument("--pc2-dir", default=None, help="PC^2 install directory")

    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )
    parser = build_parser()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if not raw_argv:
        raw_argv = ["gui"]
    elif raw_argv[0].startswith("-") and raw_argv[0] not in {"-h", "--help"}:
        if any(flag in raw_argv for flag in ("-i", "--interactive")):
            raw_argv = ["serve", *raw_argv]
        else:
            raw_argv = ["gui", *raw_argv]

    args = parser.parse_args(raw_argv)

    if args.command == "gui":
        from python_app.gui import launch_gui

        return launch_gui(host=args.host, port=args.port)

    if args.command == "detect-type":
        from python_app.ai_agent import detect_problem_type_with_ai

        try:
            result = asyncio.run(
                detect_problem_type_with_ai(Path(args.problem_dir), model=args.model)
            )
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0
        except (OSError, RuntimeError, ValueError, TypeError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2

    if args.command == "generate-tests":
        from python_app.ai_agent import generate_standard_tests_with_ai
        from python_app.dumper import SkipStep

        try:
            result = asyncio.run(
                generate_standard_tests_with_ai(
                    Path(args.problem_dir), model=args.model
                )
            )
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0
        except SkipStep as exc:
            print(f"Skipped: {exc}")
            return 0
        except (OSError, RuntimeError, ValueError, TypeError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2

    if args.command == "update-generator":
        from python_app.ai_agent import update_generator_with_ai
        from python_app.dumper import SkipStep

        try:
            result = asyncio.run(
                update_generator_with_ai(Path(args.problem_dir), model=args.model)
            )
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0
        except SkipStep as exc:
            print(f"Skipped: {exc}")
            return 0
        except (OSError, RuntimeError, ValueError, TypeError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2

    if args.command == "run-ac":
        from python_app.dumper import SkipStep
        from python_app.output_verifier import run_ac_solutions_in_pc2_for_problem

        cfg = load_config()
        max_ac = cfg.max_ac_for_verify if args.max_ac is None else args.max_ac
        pc2_path = Path(args.pc2_dir).expanduser() if args.pc2_dir else None
        try:
            result = asyncio.run(
                run_ac_solutions_in_pc2_for_problem(
                    Path(args.problem_dir),
                    max_ac=max_ac,
                    pc2_dir=pc2_path,
                    on_log=lambda m: print(m, file=sys.stderr),
                )
            )
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0
        except SkipStep as exc:
            print(f"Skipped: {exc}")
            return 0
        except (OSError, RuntimeError, ValueError, TypeError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2

    if args.command == "verify-outputs":
        from python_app.dumper import SkipStep
        from python_app.output_verifier import verify_ac_outputs_for_problem

        try:
            result = verify_ac_outputs_for_problem(
                Path(args.problem_dir),
                eps_override=args.eps,
                on_warning=lambda w: print(w, file=sys.stderr),
            )
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0
        except SkipStep as exc:
            print(f"Skipped: {exc}")
            return 0
        except (OSError, RuntimeError, ValueError, TypeError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2

    check_cmd_map = {"check-wa": "WA", "check-tle": "TLE", "check-re": "RE"}
    if args.command in check_cmd_map:
        from python_app.dumper import SkipStep
        from python_app.output_verifier import check_solutions_in_pc2_for_problem

        bucket = check_cmd_map[args.command]
        pc2_path = Path(args.pc2_dir).expanduser() if args.pc2_dir else None
        try:
            result = asyncio.run(
                check_solutions_in_pc2_for_problem(
                    Path(args.problem_dir),
                    bucket,
                    max_solutions=args.max_solutions,
                    pc2_dir=pc2_path,
                    on_log=lambda m: print(m, file=sys.stderr),
                    on_warning=lambda w: print(w, file=sys.stderr),
                )
            )
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0
        except SkipStep as exc:
            print(f"Skipped: {exc}")
            return 0
        except (OSError, RuntimeError, ValueError, TypeError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2

    if args.command in {
        "setup-interactive",
        "setup-checker",
        "setup-comm",
        "setup-output-only",
        "extract-pdf",
    }:
        from python_app.ai_agent import (
            extract_pdf_statement_with_ai,
            generate_communication_suite_with_ai,
            generate_custom_checker_suite_with_ai,
            generate_interactive_suite_with_ai,
            generate_output_only_suite_with_ai,
        )
        from python_app.dumper import SkipStep

        setup_dispatch = {
            "setup-interactive": generate_interactive_suite_with_ai,
            "setup-checker": generate_custom_checker_suite_with_ai,
            "setup-comm": generate_communication_suite_with_ai,
            "setup-output-only": generate_output_only_suite_with_ai,
            "extract-pdf": extract_pdf_statement_with_ai,
        }
        try:
            result = asyncio.run(
                setup_dispatch[args.command](Path(args.problem_dir), model=args.model)
            )
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0
        except SkipStep as exc:
            print(f"Skipped: {exc}")
            return 0
        except (OSError, RuntimeError, ValueError, TypeError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2

    if args.command in {
        "test-interactive-ac",
        "test-checker-ac",
        "test-comm-ac",
        "test-output-only-ac",
    }:
        from python_app.dumper import SkipStep
        from python_app.output_verifier import (
            test_communication_ac_for_problem,
            test_custom_checker_ac_for_problem,
            test_interactive_ac_for_problem,
            test_output_only_ac_for_problem,
        )

        ac_dispatch = {
            "test-interactive-ac": test_interactive_ac_for_problem,
            "test-checker-ac": test_custom_checker_ac_for_problem,
            "test-comm-ac": test_communication_ac_for_problem,
            "test-output-only-ac": test_output_only_ac_for_problem,
        }
        cfg = load_config()
        max_ac = cfg.max_ac_for_verify if args.max_ac is None else args.max_ac
        pc2_path = Path(args.pc2_dir).expanduser() if args.pc2_dir else None
        try:
            result = asyncio.run(
                ac_dispatch[args.command](
                    Path(args.problem_dir),
                    max_ac=max_ac,
                    pc2_dir=pc2_path,
                    on_log=lambda m: print(m, file=sys.stderr),
                    on_warning=lambda w: print(w, file=sys.stderr),
                )
            )
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0
        except SkipStep as exc:
            print(f"Skipped: {exc}")
            return 0
        except (OSError, RuntimeError, ValueError, TypeError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2

    if args.command in {
        "test-interactive-wrong",
        "test-checker-wrong",
        "test-comm-wrong",
        "test-output-only-wrong",
    }:
        from python_app.dumper import SkipStep
        from python_app.output_verifier import (
            test_communication_wrong_for_problem,
            test_custom_checker_wrong_for_problem,
            test_interactive_wrong_for_problem,
            test_output_only_wrong_for_problem,
        )

        wrong_dispatch = {
            "test-interactive-wrong": test_interactive_wrong_for_problem,
            "test-checker-wrong": test_custom_checker_wrong_for_problem,
            "test-comm-wrong": test_communication_wrong_for_problem,
            "test-output-only-wrong": test_output_only_wrong_for_problem,
        }
        pc2_path = Path(args.pc2_dir).expanduser() if args.pc2_dir else None
        try:
            result = asyncio.run(
                wrong_dispatch[args.command](
                    Path(args.problem_dir),
                    max_per_bucket=args.max_solutions,
                    pc2_dir=pc2_path,
                    on_log=lambda m: print(m, file=sys.stderr),
                    on_warning=lambda w: print(w, file=sys.stderr),
                )
            )
            print(json.dumps(result, indent=2, ensure_ascii=False))
            return 0
        except SkipStep as exc:
            print(f"Skipped: {exc}")
            return 0
        except (OSError, RuntimeError, ValueError, TypeError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2

    if args.command == "send":
        client = CodeforcesBridgeClient(args.bridge_url)
        try:
            headers = _parse_headers(args.header)
            data = _parse_data_arg(args.data, force_raw=args.raw_data)
            resp = client.request(
                endpoint=args.endpoint,
                method=args.method,
                data=data,
                headers=headers,
                data_type=args.data_type,
                include_csrf=args.csrf,
                timeout_ms=args.timeout_ms,
            )
            _print_response(resp.to_dict())
            return 0 if resp.ok else 1
        except (BridgeError, ValueError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2

    try:
        asyncio.run(
            _serve_async(
                host=args.host,
                port=args.port,
                interactive=args.interactive,
            )
        )
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
