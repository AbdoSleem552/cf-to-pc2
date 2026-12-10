from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import fitz  # type: ignore[import-untyped]
import pytest

from ai_bridge import (
    build_pdf_contest_import_message,
    build_pdf_extract_message,
    extract_json_object,
    extract_local_pdf_pages,
    extract_local_pdf_text,
    get_pdf_page_count,
    split_pdf_pages,
)
from python_app.ai import import_pdf_contest_with_ai
from python_app.bridge import CodeforcesBridgeServer
from python_app.cf import ParsedTarget
from python_app.pipeline import (
    DEFAULT_STEPS,
    DumpOptions,
    ProblemContext,
    ProblemFlowState,
    SkipStep,
    make_dump_solutions_pipeline_step,
)
from python_app.services import (
    build_local_pdf_contest,
    stage_local_pdf_contest_dir,
)


def _write_fake_pdf(path: Path, body_text: str) -> Path:
    """Write a minimal single-stream PDF containing literal text for stdlib fallback tests."""
    escaped = body_text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    raw = (
        b"%PDF-1.4\n1 0 obj\n<< /Length 64 >>\nstream\nBT ("
        + escaped.encode("latin-1", errors="ignore")
        + b") Tj ET\nendstream\nendobj\n%%EOF\n"
    )
    path.write_bytes(raw)
    return path


def _write_multipage_pdf(path: Path, pages_text: list[str]) -> Path:
    """Create a real multi-page PDF using PyMuPDF (fitz)."""
    doc = fitz.open()
    try:
        for text in pages_text:
            page = doc.new_page()
            page.insert_textbox(fitz.Rect(36, 36, 560, 800), text, fontsize=9)
        doc.save(str(path))
    finally:
        doc.close()
    return path


def test_build_pdf_contest_import_message_single_and_multiple_pdfs(tmp_path: Path) -> None:
    pdf_a = _write_multipage_pdf(
        tmp_path / "A_sum.pdf", ["Problem A. Two Sums\nGiven an array..."]
    )
    pdf_b = _write_multipage_pdf(
        tmp_path / "B_tree.pdf", ["Problem B. Hidden Tree\nInteractive problem..."]
    )

    msg = build_pdf_contest_import_message(
        [pdf_a, pdf_b],
        contest_title_hint="ECPC Practice 2026",
        workspace_dir=tmp_path,
    )
    assert "ECPC Practice 2026" in msg
    assert "A_sum.pdf" in msg
    assert "B_tree.pdf" in msg
    assert "Two Sums" in msg
    assert "Hidden Tree" in msg
    assert "1 page(s)" in msg
    assert "start_page" in msg and "end_page" in msg


def test_large_pdf_writes_full_text_file_and_stays_under_win32_cli_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ai_bridge.protocols._cli_runner import (
        WIN32_SAFE_CMD_LIMIT,
        prepare_win32_cli_prompt,
    )

    pages = [
        f"Problem {chr(65 + i % 26)} Title_{i}\n" + ("Statement_Content_Padding " * 120)
        for i in range(20)
    ]
    pdf_big = _write_multipage_pdf(tmp_path / "ACPC-2.pdf", pages)

    ws_dir = tmp_path / "ws"
    msg = build_pdf_contest_import_message(
        [pdf_big],
        contest_title_hint="ACPC 2",
        workspace_dir=ws_dir,
    )
    assert len(msg) < WIN32_SAFE_CMD_LIMIT
    dump_file = ws_dir / "attachments" / "_extracted_pdf_text.txt"
    assert dump_file.is_file()
    dump_text = dump_file.read_text(encoding="utf-8")
    assert "Title_0" in dump_text
    assert "Title_19" in dump_text
    assert "--- PAGE 1 of 20 ---" in dump_text
    assert "--- PAGE 20 of 20 ---" in dump_text
    assert "_extracted_pdf_text.txt" in msg
    # Outline must cover every page so late problems are never truncated away
    assert "Title_0" in msg
    assert "Title_19" in msg

    # Verify prepare_win32_cli_prompt spills >29K prompts safely into workspace and cleans up
    monkeypatch.setattr("ai_bridge.protocols._cli_runner.os.name", "nt")
    oversized = "X" * 55_000
    with prepare_win32_cli_prompt(
        oversized, ws_dir, cli_flag_label="agy -p"
    ) as cli_prompt:
        assert len(cli_prompt) < 1000
        spill_files = list(ws_dir.glob(".cf_cli_prompt_*.md"))
        assert len(spill_files) == 1
        assert spill_files[0].read_text(encoding="utf-8") == oversized
    assert list(ws_dir.glob(".cf_cli_prompt_*.md")) == []


def test_pdf_text_extraction_strips_embedded_null_chars_and_decodes_utf16be(
    tmp_path: Path,
) -> None:
    from ai_bridge.protocols._cli_runner import prepare_win32_cli_prompt

    # PDF containing raw NUL bytes and a UTF-16BE title string (\xfe\xff...)
    utf16_title = b"\xfe\xff" + "ACPC Finals".encode("utf-16-be")
    raw_pdf = (
        b"%PDF-1.4\n("
        + utf16_title
        + b") Tj\n(Problem\x00 A\x00: Zero\x00 Test) Tj\n%%EOF\n"
    )
    pdf_path = tmp_path / "null_bytes.pdf"
    pdf_path.write_bytes(raw_pdf)

    extracted = extract_local_pdf_text(pdf_path)
    assert "\x00" not in extracted
    assert "ACPC Finals" in extracted
    assert "Problem A: Zero Test" in extracted

    msg = build_pdf_contest_import_message(
        [pdf_path], workspace_dir=tmp_path / "ws_null"
    )
    assert "\x00" not in msg

    with prepare_win32_cli_prompt(
        "hello\x00world", tmp_path, cli_flag_label="agy -p"
    ) as clean_prompt:
        assert clean_prompt == "helloworld"


def test_extract_json_object_handles_empty_and_fenced_responses() -> None:
    with pytest.raises(ValueError, match="empty response"):
        extract_json_object("   \n\t ")

    with pytest.raises(ValueError, match="valid JSON object"):
        extract_json_object("Sorry, I cannot read that file.")

    parsed = extract_json_object(
        'Here is the index:\n```json\n{"contest_title": "ACPC", "problems": [{"index": "A", "name": "Alpha"}]}\n```\nDone.'
    )
    assert parsed["contest_title"] == "ACPC"


def test_split_pdf_pages_creates_exact_page_slices(tmp_path: Path) -> None:
    booklet = _write_multipage_pdf(
        tmp_path / "booklet.pdf",
        [
            "Cover Page: ACPC 2026",
            "Problem A. Olivewood Puzzle (Page 1)",
            "Problem A. Sample Tests (Page 2)",
            "Problem B. Hidden Tree",
            "Problem C. Final Boss",
        ],
    )
    assert get_pdf_page_count(booklet) == 5

    out_a = tmp_path / "A.pdf"
    written = split_pdf_pages(booklet, out_a, 2, 3)
    assert written == out_a
    assert get_pdf_page_count(out_a) == 2
    pages_a = extract_local_pdf_pages(out_a)
    assert "Olivewood Puzzle" in pages_a[0]
    assert "Sample Tests" in pages_a[1]
    assert "Hidden Tree" not in "\n".join(pages_a)


@pytest.mark.asyncio
async def test_import_pdf_contest_retries_empty_reply_and_splits_per_problem_pdfs(
    tmp_path: Path,
) -> None:
    booklet = _write_multipage_pdf(
        tmp_path / "ACPC-Booklet.pdf",
        [
            "ACPC Regional 2026 Contest Booklet",
            "Problem A. Olivewood Puzzle\nPage 1 of A",
            "Problem A continued\nSamples for A",
            "Problem B. Hidden Tree\nOnly one page",
            "Problem C. Final Boss\nLast page",
        ],
    )

    contest_id, contest_dir, staged = stage_local_pdf_contest_dir(
        [booklet],
        tmp_path / "dumps",
        contest_title_hint="",
    )
    assert 900000 <= contest_id <= 999999
    assert len(staged) == 1
    assert staged[0].is_file() and staged[0].parent == contest_dir / "attachments"

    # First attempt returns empty string (simulating CLI glitch); second returns lean JSON
    # Intentionally omit end_page on B to verify auto-inference from C's start_page
    fake_ai_reply = json.dumps(
        {
            "contest_title": "ACPC Regional 2026",
            "problems": [
                {
                    "index": "Problem A.",
                    "name": "Olivewood Puzzle",
                    "source_pdf": "ACPC-Booklet.pdf",
                    "start_page": 2,
                    "end_page": 3,
                },
                {
                    "index": "",
                    "name": "Hidden Tree",
                    "source_pdf": "ACPC-Booklet.pdf",
                    "start_page": 4,
                    "end_page": None,
                },
                {
                    "index": "C",
                    "name": "Final Boss",
                    "source_pdf": "ACPC-Booklet.pdf",
                    "start_page": 5,
                    "end_page": 5,
                },
            ],
        }
    )

    with patch(
        "python_app.ai.generation.run_prompt_with_agent",
        side_effect=["", fake_ai_reply],
    ) as mock_run:
        parsed = await import_pdf_contest_with_ai(
            staged,
            workspace_dir=contest_dir,
            contest_title_hint="",
            model="qoder-deepseek",
        )

    assert mock_run.await_count == 2
    assert mock_run.call_args_list[0].args[0] == "import_pdf_contest"
    assert "Format Correction" in mock_run.call_args_list[1].args[1]
    assert parsed["contest_title"] == "ACPC Regional 2026"
    assert [(p["index"], p["name"]) for p in parsed["problems"]] == [
        ("A", "Olivewood Puzzle"),
        ("B", "Hidden Tree"),
        ("C", "Final Boss"),
    ]
    # Stage 1 must NOT compute or return time_limit / memory_limit / statement_markdown / samples
    for entry in parsed["problems"]:
        assert set(entry.keys()) == {
            "index",
            "name",
            "source_pdf",
            "start_page",
            "end_page",
        }

    contest = build_local_pdf_contest(contest_id, contest_dir, staged, parsed)
    assert contest.kind == "local_pdf"
    assert contest.source == "pdf_ai"
    assert contest.title == "ACPC Regional 2026"
    assert len(contest.problems) == 3

    # Verify each problem got its own split PDF slice and NO premature time_limit / statement.md
    prob_a_dir = contest_dir / "A"
    prob_b_dir = contest_dir / "B"
    prob_c_dir = contest_dir / "C"

    split_a = prob_a_dir / "attachments" / "A.pdf"
    split_b = prob_b_dir / "attachments" / "B.pdf"
    split_c = prob_c_dir / "attachments" / "C.pdf"
    assert split_a.is_file() and get_pdf_page_count(split_a) == 2
    assert split_b.is_file() and get_pdf_page_count(split_b) == 1
    assert split_c.is_file() and get_pdf_page_count(split_c) == 1

    assert "Olivewood Puzzle" in extract_local_pdf_text(split_a)
    assert "Hidden Tree" not in extract_local_pdf_text(split_a)
    assert "Hidden Tree" in extract_local_pdf_text(split_b)
    assert "Final Boss" not in extract_local_pdf_text(split_b)
    assert "Final Boss" in extract_local_pdf_text(split_c)

    # No time_limit, memory_limit, statement.md, or samples computed in Stage 1
    for prob, pdir in zip(contest.problems, (prob_a_dir, prob_b_dir, prob_c_dir), strict=True):
        assert prob.time_limit == ""
        assert prob.memory_limit == ""
        assert prob.samples == []
        assert not (pdir / "statement.md").exists()
        pj = json.loads((pdir / "problem.json").read_text(encoding="utf-8"))
        assert pj["index"] == prob.index
        assert pj["name"] == prob.name
        assert pj["time_limit"] == ""
        pt = json.loads((pdir / "problem_type.json").read_text(encoding="utf-8"))
        assert pt["problem_type"] == "pdf_only"
        assert pt["extracted_from_pdf"] is False

    # Workbench's Extract PDF step reads ONLY the split per-problem PDF (A.pdf), not the full booklet
    extract_msg_a = build_pdf_extract_message(prob_a_dir)
    assert "A.pdf" in extract_msg_a
    assert "Olivewood Puzzle" in extract_msg_a
    assert "Final Boss" not in extract_msg_a

    # Pipeline steps handle local_pdf without touching Codeforces extension
    server = CodeforcesBridgeServer(host="127.0.0.1", port=0)
    target = ParsedTarget(kind="local_pdf", contest_id=contest_id, explicit_kind=True)
    ctx_a = ProblemContext(
        contest=contest,
        problem=contest.problems[0],
        target=target,
        contest_dir=contest_dir,
        problem_dir=prob_a_dir,
        server=server,
        options=DumpOptions(),
        flow=ProblemFlowState(index="A", output_dir=prob_a_dir),
    )
    fetch_step = DEFAULT_STEPS[0]
    with pytest.raises(SkipStep, match="Local PDF"):
        await fetch_step.handler(ctx_a)

    dump_sol_step = make_dump_solutions_pipeline_step(server)
    with pytest.raises(SkipStep, match="Local PDF"):
        await dump_sol_step.handler(ctx_a)


def _write_pdf_with_embedded_image(path: Path, text: str) -> Path:
    """Create a 1-page PDF containing both text and a real embedded 32x32 PNG image."""
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 32, 32), False)
    pix.clear_with(200)
    png_bytes = pix.tobytes("png")
    doc = fitz.open()
    try:
        page = doc.new_page()
        page.insert_textbox(fitz.Rect(36, 36, 560, 200), text, fontsize=11)
        page.insert_image(fitz.Rect(36, 220, 120, 304), stream=png_bytes)
        doc.save(str(path))
    finally:
        doc.close()
    return path


@pytest.mark.asyncio
async def test_local_pdf_standard_workpath_extracts_images_generates_solution_limits_tests_and_answers(
    tmp_path: Path,
) -> None:
    from pc2_bridge.models import PC2RunResult, SubmissionSpec
    from python_app.cf import SolutionDumpConfig, SolutionFetcher
    from python_app.pipeline import ContestDumper
    from python_app.pipeline.cache import load_problem_step_cache
    from python_app.services import (
        PipelineRunConfig,
        build_pipeline_steps,
        build_single_step_spec,
    )

    booklet = _write_pdf_with_embedded_image(
        tmp_path / "ACPC.pdf",
        "Problem A. Sum Plus One\nGiven integer N, print N + 1.\nSample Input: 4\nSample Output: 5",
    )
    contest_id, contest_dir, staged = stage_local_pdf_contest_dir(
        [booklet], tmp_path / "dumps", contest_title_hint="ACPC PDF Test"
    )
    contest = build_local_pdf_contest(
        contest_id,
        contest_dir,
        staged,
        {
            "contest_title": "ACPC PDF Test",
            "problems": [
                {
                    "index": "A",
                    "name": "Sum Plus One",
                    "source_pdf": "ACPC.pdf",
                    "start_page": 1,
                    "end_page": 1,
                }
            ],
        },
    )

    prob_dir = contest_dir / "A"
    # Freshly imported pdf_only stub must NOT be cached as detect_type=done
    inferred = load_problem_step_cache(prob_dir, contest.problems[0])
    assert "detect_type" not in (inferred.get("steps") or {})

    server = CodeforcesBridgeServer(host="127.0.0.1", port=0)
    cfg = PipelineRunConfig(
        model_ref="mock-model",
        pc2_dir=None,
        max_ac=2,
        solution_config=SolutionDumpConfig(),
        solution_fetcher=SolutionFetcher(server),
        bridge_server=server,
    )
    pdf_steps = build_pipeline_steps(cfg, contest_kind="local_pdf")
    step_keys = [s.key for s in pdf_steps]
    assert step_keys[:3] == ["pdf_extract", "detect_type", "generate_solution"]
    assert "generate_tests" in step_keys
    assert "run_ac_pc2" in step_keys
    assert "verify_outputs" in step_keys
    assert "checker_setup" in step_keys and "checker_test_ac" in step_keys
    assert "interactive_setup" in step_keys and "interactive_test_ac" in step_keys
    assert "comm_setup" in step_keys and "comm_test_ac" in step_keys
    assert "output_only_setup" in step_keys and "output_only_test_ac" in step_keys
    assert step_keys[-1] == "finish"
    assert "fetch_statement" not in step_keys
    assert "dump_solutions" not in step_keys
    assert "check_wa" not in step_keys

    # Single-step spec for generate_solution exists and requires no extension
    sol_spec = build_single_step_spec(
        "generate_solution", contest=contest, index="A", cfg=cfg
    )
    assert sol_spec is not None and sol_spec.require_extension is False

    # Fake AI responses for every step of the PDF work path
    async def _fake_agent(prompt_name: str, _msg: str, **_kwargs: object) -> str:
        if prompt_name == "extract_pdf_statement":
            # Intentionally omit time_limit & memory_limit to verify generate_solution fills them!
            return json.dumps(
                {
                    "problem_index": "A",
                    "problem_name": "Sum Plus One",
                    "time_limit": "",
                    "memory_limit": "",
                    "statement_markdown": "# A. Sum Plus One\nGiven integer N, output N + 1.\n![Diagram](images/page_1_img_1.png)",
                    "samples": [{"input": "4\n", "output": "5\n"}],
                    "problem_type": "standard",
                    "is_interactive": False,
                    "has_multiple_test_cases": False,
                    "checker_type": "exact_token",
                }
            )
        if prompt_name == "detect_problem_type":
            return json.dumps(
                {
                    "problem_type": "standard",
                    "is_interactive": False,
                    "has_multiple_test_cases": False,
                    "checker_type": "exact_token",
                    "float_epsilon": None,
                }
            )
        if prompt_name == "generate_solution":
            return (
                '```json\n{"time_limit": "1.5 seconds", "memory_limit": "256 megabytes", '
                '"input_output": "standard input / standard output", "complexity": "O(1)"}\n```\n'
                "```cpp\n"
                "#include <iostream>\n"
                "int main() { long long n; if (std::cin >> n) std::cout << (n + 1) << '\\n'; return 0; }\n"
                "```\n"
            )
        if prompt_name == "generate_tests_standard":
            return (
                "```python\n"
                "import sys\n"
                "from pathlib import Path\n"
                "out = Path(sys.argv[1])\n"
                "out.mkdir(parents=True, exist_ok=True)\n"
                "(out / '01.in').write_text('4\\n', encoding='utf-8')\n"
                "(out / '02.in').write_text('99\\n', encoding='utf-8')\n"
                "```\n"
            )
        if prompt_name == "polygon_testlib":
            return (
                "### `validator.cpp`\n```cpp\n"
                '#include "testlib.h"\n'
                "int main(int argc, char* argv[]) { registerValidation(argc, argv); inf.readInt(); inf.readEoln(); inf.readEof(); }\n"
                "```\n"
            )
        raise AssertionError(f"Unexpected prompt_name: {prompt_name}")

    def _fake_pc2_run(
        inputs_dir: Path,
        specs: list[SubmissionSpec],
        *,
        output_dir: Path,
        **_kwargs: object,
    ) -> list[PC2RunResult]:
        res_list: list[PC2RunResult] = []
        for sp in specs:
            sol_p = Path(sp.path)
            sol_out = output_dir / sol_p.stem
            sol_out.mkdir(parents=True, exist_ok=True)
            tc_outs: dict[str, Path] = {}
            for in_f in sorted(inputs_dir.glob("*.in")):
                val = int(in_f.read_text(encoding="utf-8").strip())
                out_file = sol_out / f"{in_f.stem}.out"
                out_file.write_text(f"{val + 1}\n", encoding="utf-8")
                tc_outs[in_f.stem] = out_file
            (sol_out / "verdict.txt").write_text("Yes\n", encoding="utf-8")
            res_list.append(
                PC2RunResult(
                    solution_path=sol_p,
                    language="C++",
                    run_id=1,
                    verdict_line="Yes",
                    output_dir=sol_out,
                    testcase_outputs=tc_outs,
                )
            )
        return res_list

    dumper = ContestDumper(server)
    flows = dumper.build_initial_flows(
        contest, tmp_path / "dumps", extra_steps=pdf_steps, use_cache=False
    )
    flow_a = flows["A"]

    with (
        patch("python_app.ai.generation.run_prompt_with_agent", side_effect=_fake_agent),
        patch("python_app.verifier.pc2_checks.run_solutions_in_pc2", side_effect=_fake_pc2_run),
    ):
        done_flow = await dumper.run_problem_steps(
            contest,
            contest.problems[0],
            flow_a,
            dumper.get_pipeline_steps(pdf_steps, contest_kind="local_pdf"),
            contest_dir=contest_dir,
            use_cache=False,
        )

    assert done_flow.overall_status == "done"
    by_key = {s.key: s for s in done_flow.steps}
    assert by_key["pdf_extract"].status == "done"
    assert by_key["detect_type"].status == "done"
    assert by_key["generate_solution"].status == "done"
    assert by_key["generate_tests"].status == "done"
    assert by_key["run_ac_pc2"].status == "done"
    assert by_key["verify_outputs"].status == "done"
    assert by_key["finish"].status == "done"
    # Inactive branches were skipped cleanly
    assert by_key["checker_setup"].status == "skipped"
    assert by_key["interactive_setup"].status == "skipped"
    assert by_key["comm_setup"].status == "skipped"
    assert by_key["output_only_setup"].status == "skipped"

    # Step 1 extracted statement.md, statement.html, samples, AND embedded PDF image
    assert (prob_dir / "statement.md").is_file()
    assert (prob_dir / "statement.html").is_file()
    assert (prob_dir / "samples" / "sample_1.in").read_text(encoding="utf-8") == "4\n"
    assert (prob_dir / "samples" / "sample_1.ans").read_text(encoding="utf-8") == "5\n"
    assert (prob_dir / "images" / "page_1_img_1.png").is_file()

    # Step 3 filled missing limits in problem.json & generated solutions/AC/ai_solution.cpp
    pj = json.loads((prob_dir / "problem.json").read_text(encoding="utf-8"))
    assert pj["time_limit"] == "1.5 seconds"
    assert pj["memory_limit"] == "256 megabytes"
    assert pj["input_output"] == "standard input / standard output"
    assert (prob_dir / "solutions" / "AC" / "ai_solution.cpp").is_file()
    assert (prob_dir / "solutions" / "manifest.json").is_file()

    # Steps 4-6 generated inputs AND ran AC solution to produce canonical .ans answers
    assert (prob_dir / "outputs" / "01.ans").read_text(encoding="utf-8") == "5\n"
    assert (prob_dir / "outputs" / "02.ans").read_text(encoding="utf-8") == "100\n"
    assert (prob_dir / "inputs" / "02.ans").read_text(encoding="utf-8") == "100\n"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("ptype", "checker_type", "is_int", "setup_key", "ac_key", "runner_attr", "subdir", "primary_f", "judge_f"),
    [
        (
            "custom_checker",
            "any_valid_answer",
            False,
            "checker_setup",
            "checker_test_ac",
            "run_custom_checker_in_pc2",
            "custom_checker",
            "generator.py",
            "checker.py",
        ),
        (
            "interactive",
            "custom_interactor",
            True,
            "interactive_setup",
            "interactive_test_ac",
            "run_interactive_in_pc2",
            "interactive",
            "generator.py",
            "validator.py",
        ),
        (
            "communication",
            "custom_interactor",
            False,
            "comm_setup",
            "comm_test_ac",
            "run_communication_in_pc2",
            "communication",
            "generator.py",
            "harness.py",
        ),
        (
            "output_only",
            "any_valid_answer",
            False,
            "output_only_setup",
            "output_only_test_ac",
            "run_custom_checker_in_pc2",
            "output_only",
            "extractor.py",
            "checker.py",
        ),
    ],
)
async def test_local_pdf_non_standard_problem_types_end_to_end(
    tmp_path: Path,
    ptype: str,
    checker_type: str,
    is_int: bool,
    setup_key: str,
    ac_key: str,
    runner_attr: str,
    subdir: str,
    primary_f: str,
    judge_f: str,
) -> None:
    from pc2_bridge.models import PC2RunResult, SubmissionSpec
    from python_app.cf import SolutionDumpConfig, SolutionFetcher
    from python_app.pipeline import ContestDumper
    from python_app.services import PipelineRunConfig, build_pipeline_steps

    booklet = _write_multipage_pdf(
        tmp_path / f"{ptype}.pdf", [f"Problem A. {ptype} task\nSolve it."]
    )
    contest_id, contest_dir, staged = stage_local_pdf_contest_dir(
        [booklet], tmp_path / "dumps", contest_title_hint=f"{ptype} PDF"
    )
    contest = build_local_pdf_contest(
        contest_id,
        contest_dir,
        staged,
        {
            "contest_title": f"{ptype} PDF",
            "problems": [
                {
                    "index": "A",
                    "name": f"{ptype} task",
                    "source_pdf": f"{ptype}.pdf",
                    "start_page": 1,
                    "end_page": 1,
                }
            ],
        },
    )

    server = CodeforcesBridgeServer(host="127.0.0.1", port=0)
    cfg = PipelineRunConfig(
        model_ref="mock-model",
        pc2_dir=None,
        max_ac=2,
        solution_config=SolutionDumpConfig(),
        solution_fetcher=SolutionFetcher(server),
        bridge_server=server,
    )
    pdf_steps = build_pipeline_steps(cfg, contest_kind="local_pdf")

    async def _fake_agent(prompt_name: str, _msg: str, **_kwargs: object) -> str:
        if prompt_name == "extract_pdf_statement":
            return json.dumps(
                {
                    "problem_index": "A",
                    "problem_name": f"{ptype} task",
                    "time_limit": "",
                    "memory_limit": "",
                    "statement_markdown": f"# A. {ptype} task\nSpecial problem.",
                    "samples": [],
                    "problem_type": ptype,
                    "is_interactive": is_int,
                    "checker_type": checker_type,
                }
            )
        if prompt_name == "detect_problem_type":
            return json.dumps(
                {
                    "problem_type": ptype,
                    "is_interactive": is_int,
                    "checker_type": checker_type,
                }
            )
        if prompt_name == "generate_solution":
            return (
                '```json\n{"time_limit": "2 seconds", "memory_limit": "512 megabytes"}\n```\n'
                "```cpp\n#include <iostream>\nint main() { std::cout << 42 << '\\n'; return 0; }\n```\n"
            )
        if prompt_name == "polygon_testlib":
            blocks = [
                '### `validator.cpp`\n```cpp\n#include "testlib.h"\nint main(int argc,char*argv[]){registerValidation(argc,argv);inf.readEof();}\n```'
            ]
            if is_int:
                blocks.append(
                    '### `interactor.cpp`\n```cpp\n#include "testlib.h"\nint main(int argc,char*argv[]){registerInteraction(argc,argv);quitf(_ok,"ok");}\n```'
                )
            if ptype in {"custom_checker", "output_only"}:
                blocks.append(
                    '### `checker.cpp`\n```cpp\n#include "testlib.h"\nint main(int argc,char*argv[]){registerTestlibCmd(argc,argv);quitf(_ok,"ok");}\n```'
                )
            return "\n\n".join(blocks) + "\n"
        # Dual-script branch setup prompts (custom_checker / interactive / communication / output_only)
        return (
            f"### `{primary_f}`\n```python\n"
            "import sys\nfrom pathlib import Path\n"
            "out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)\n"
            "(out / '01.in').write_text('10\\n', encoding='utf-8')\n"
            "```\n\n"
            f"### `{judge_f}`\n```python\nimport sys\nsys.exit(42)\n```\n"
        )

    def _fake_scripted_runner(
        inputs_dir: Path,
        specs: list[SubmissionSpec],
        _judge_path: Path,
        *,
        output_dir: Path,
        **_kwargs: object,
    ) -> list[PC2RunResult]:
        out_list: list[PC2RunResult] = []
        for sp in specs:
            sol_p = Path(sp.path)
            sol_out = output_dir / sol_p.stem
            sol_out.mkdir(parents=True, exist_ok=True)
            (sol_out / "verdict.txt").write_text("Yes\n", encoding="utf-8")
            tc_outs: dict[str, Path] = {}
            for in_f in sorted(inputs_dir.glob("*.in")):
                out_file = sol_out / f"{in_f.stem}.out"
                out_file.write_text("42\n", encoding="utf-8")
                tc_outs[in_f.stem] = out_file
            out_list.append(
                PC2RunResult(
                    solution_path=sol_p,
                    language="C++",
                    run_id=1,
                    verdict_line="Yes",
                    output_dir=sol_out,
                    testcase_outputs=tc_outs,
                )
            )
        return out_list

    dumper = ContestDumper(server)
    flows = dumper.build_initial_flows(
        contest, tmp_path / "dumps", extra_steps=pdf_steps, use_cache=False
    )
    with (
        patch("python_app.ai.generation.run_prompt_with_agent", side_effect=_fake_agent),
        patch(f"python_app.verifier.interactive.{runner_attr}", side_effect=_fake_scripted_runner),
    ):
        done_flow = await dumper.run_problem_steps(
            contest,
            contest.problems[0],
            flows["A"],
            dumper.get_pipeline_steps(pdf_steps, contest_kind="local_pdf"),
            contest_dir=contest_dir,
            use_cache=False,
        )

    assert done_flow.overall_status == "done"
    by_key = {s.key: s for s in done_flow.steps}
    assert by_key["pdf_extract"].status == "done"
    assert by_key["detect_type"].status == "done"
    assert by_key["generate_solution"].status == "done"
    assert by_key[setup_key].status == "done"
    assert by_key[ac_key].status == "done"
    assert by_key["finish"].status == "done"
    assert by_key["generate_tests"].status == "skipped"

    prob_dir = contest_dir / "A"
    assert (prob_dir / subdir / primary_f).is_file()
    assert (prob_dir / subdir / judge_f).is_file()
    assert (prob_dir / "solutions" / "AC" / "ai_solution.cpp").is_file()
    pj = json.loads((prob_dir / "problem.json").read_text(encoding="utf-8"))
    assert pj["time_limit"] == "2 seconds"
    assert pj["memory_limit"] == "512 megabytes"
    if ptype in {"custom_checker", "output_only"}:
        assert (prob_dir / "outputs" / "01.ans").read_text(encoding="utf-8") == "42\n"

