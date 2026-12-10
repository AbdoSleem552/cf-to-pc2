"""CLI command handlers and headless bridge server interactive loop."""

from __future__ import annotations

import asyncio
import json
import logging
import shlex
import sys
from pathlib import Path
from typing import Any

from ..bridge import CodeforcesBridgeClient, CodeforcesBridgeServer
from ..core import BridgeError, SkipStep, load_config
from .parser import build_parser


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
        from ..ui import launch_gui

        return launch_gui(host=args.host, port=args.port)

    if args.command == "detect-type":
        from ..ai import detect_problem_type_with_ai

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
        from ..ai import generate_standard_tests_with_ai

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
        from ..ai import update_generator_with_ai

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
        from ..verifier import run_ac_solutions_in_pc2_for_problem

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
        from ..verifier import verify_ac_outputs_for_problem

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
        from ..verifier import check_solutions_in_pc2_for_problem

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
        from ..ai import (
            extract_pdf_statement_with_ai,
            generate_communication_suite_with_ai,
            generate_custom_checker_suite_with_ai,
            generate_interactive_suite_with_ai,
            generate_output_only_suite_with_ai,
        )

        setup_dispatch: dict[str, Any] = {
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
        from ..verifier import (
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
        from ..verifier import (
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

    if args.command == "export-polygon":
        from ..core.paths import REPO_ROOT
        from ..library import (
            POLYGON_API_BASE,
            PolygonError,
            export_problem_to_polygon_folder,
            push_polygon_folder,
        )

        src_dir = Path(args.problem_dir).expanduser().resolve()
        dest_dir = (
            Path(args.out).expanduser().resolve()
            if args.out
            else (REPO_ROOT / "polygon_exports" / src_dir.name).resolve()
        )
        try:
            if getattr(args, "gen_testlib", False):
                from ..ai import generate_polygon_testlib_files_with_ai

                asyncio.run(
                    generate_polygon_testlib_files_with_ai(
                        src_dir, model=getattr(args, "model", None)
                    )
                )
            exp_res = export_problem_to_polygon_folder(
                src_dir,
                dest_dir,
                problem_name=str(getattr(args, "name", "") or ""),
                verify_package=not args.no_verify,
                full_package=bool(args.full_package),
            )
            output: dict[str, Any] = {"export": exp_res}
            if args.push or args.dry_run:
                cfg = load_config()
                grant_cf = str(getattr(args, "grant_codeforces", "none") or "none")
                push_res = push_polygon_folder(
                    dest_dir,
                    api_key=args.api_key or cfg.polygon_api_key,
                    api_secret=args.api_secret or cfg.polygon_api_secret,
                    problem_id=args.problem_id,
                    base_url=args.base_url or POLYGON_API_BASE,
                    dry_run=bool(args.dry_run),
                    wait_for_build=bool(args.wait),
                    full_package=bool(args.full_package),
                    verify_package=not args.no_verify,
                    grant_codeforces="" if grant_cf == "none" else grant_cf,
                    on_progress=lambda _p, m: print(m, file=sys.stderr),
                )
                output["push"] = push_res
            print(json.dumps(output, indent=2, ensure_ascii=False))
            return 0
        except (PolygonError, OSError, ValueError) as exc:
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


__all__ = ["_parse_data_arg", "_parse_headers", "_print_response", "main"]
