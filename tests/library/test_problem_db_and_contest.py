from __future__ import annotations

import gc
import json
import subprocess
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from pc2_bridge.cdp import (
    ContestProblemSpec,
    build_multi_problem_cdp,
    validate_virtual_teams_payload,
)
from pc2_bridge.runner import verify_pc2_contest_load, wait_for_verdicts
from python_app.cf import DetectedContest, DetectedProblem
from python_app.library import (
    ProblemDatabase,
    add_problem_from_url_to_db,
    inspect_problem_dir_for_db,
)
from python_app.pipeline import ContestDumper, DumpOptions, ProblemFlowState


def _make_standard_problem(
    root: Path,
    folder: str = "A",
    *,
    name: str = "Sum Two",
    url: str = "https://codeforces.com/contest/900/problem/A",
) -> Path:
    p = root / folder
    (p / "inputs").mkdir(parents=True, exist_ok=True)
    (p / "samples").mkdir(parents=True, exist_ok=True)
    (p / "solutions" / "AC").mkdir(parents=True, exist_ok=True)
    (p / "solutions" / "WA").mkdir(parents=True, exist_ok=True)
    (p / "inputs" / "1.in").write_text("2 3\n", encoding="utf-8")
    (p / "inputs" / "1.ans").write_text("5\n", encoding="utf-8")
    (p / "samples" / "01.in").write_text("1 2\n", encoding="utf-8")
    (p / "samples" / "01.ans").write_text("3\n", encoding="utf-8")
    (p / "solutions" / "AC" / "101_ac.py").write_text(
        "a, b = map(int, input().split()); print(a + b)\n", encoding="utf-8"
    )
    (p / "solutions" / "WA" / "102_wa.py").write_text(
        "print(999)\n", encoding="utf-8"
    )
    (p / "statement.md").write_text(f"# {folder}. {name}\nAdd two numbers.\n", encoding="utf-8")
    (p / "problem.json").write_text(
        json.dumps(
            {
                "index": folder,
                "name": name,
                "url": url,
                "time_limit": "2.0 seconds",
                "memory_limit": "256 megabytes",
                "tags": ["math", "implementation"],
                "rating": 800,
            }
        ),
        encoding="utf-8",
    )
    (p / "problem_type.json").write_text(
        json.dumps({"problem_type": "standard"}), encoding="utf-8"
    )
    return p


def _make_float_problem(root: Path, folder: str = "B") -> Path:
    p = root / folder
    (p / "inputs").mkdir(parents=True, exist_ok=True)
    (p / "inputs" / "1.in").write_text("3\n", encoding="utf-8")
    (p / "inputs" / "1.ans").write_text("1.500000\n", encoding="utf-8")
    (p / "problem.json").write_text(
        json.dumps(
            {
                "index": folder,
                "name": "Half Float",
                "url": "https://codeforces.com/contest/900/problem/B",
                "time_limit": "1.5 seconds",
            }
        ),
        encoding="utf-8",
    )
    (p / "problem_type.json").write_text(
        json.dumps(
            {
                "problem_type": "standard",
                "checker_type": "float_tolerance",
                "float_epsilon": 1e-4,
            }
        ),
        encoding="utf-8",
    )
    return p


def _make_custom_checker_problem(root: Path, folder: str = "C") -> Path:
    p = root / folder
    (p / "inputs").mkdir(parents=True, exist_ok=True)
    (p / "custom_checker" / "cdp").mkdir(parents=True, exist_ok=True)
    (p / "custom_checker" / "ac_runs").mkdir(parents=True, exist_ok=True)
    (p / "custom_checker" / "cdp" / "stale.txt").write_text("skip me", encoding="utf-8")
    (p / "inputs" / "1.in").write_text("10\n", encoding="utf-8")
    (p / "problem.json").write_text(
        json.dumps(
            {
                "index": folder,
                "name": "Split Pair",
                "url": "https://codeforces.com/contest/900/problem/C",
                "time_limit": "2.0 seconds",
            }
        ),
        encoding="utf-8",
    )
    (p / "problem_type.json").write_text(
        json.dumps({"problem_type": "custom_checker"}), encoding="utf-8"
    )
    (p / "custom_checker" / "checker.py").write_text(
        "import sys\n"
        "n = int(open(sys.argv[1]).read())\n"
        "a, b = map(int, sys.stdin.read().split())\n"
        "sys.exit(42 if a + b == n else 43)\n",
        encoding="utf-8",
    )
    return p


def _make_interactive_problem(root: Path, folder: str = "D") -> Path:
    p = root / folder
    (p / "inputs").mkdir(parents=True, exist_ok=True)
    (p / "interactive").mkdir(parents=True, exist_ok=True)
    (p / "inputs" / "1.in").write_text("42\n", encoding="utf-8")
    (p / "problem.json").write_text(
        json.dumps(
            {
                "index": folder,
                "name": "Guess Secret",
                "url": "https://codeforces.com/gym/101021/problem/1",
                "time_limit": "2.0 seconds",
            }
        ),
        encoding="utf-8",
    )
    (p / "problem_type.json").write_text(
        json.dumps({"problem_type": "interactive", "is_interactive": True}),
        encoding="utf-8",
    )
    (p / "interactive" / "validator.py").write_text(
        "import sys\n"
        "sec = int(open(sys.argv[1]).read())\n"
        "print('1 100', flush=True)\n"
        "parts = sys.stdin.readline().strip().split()\n"
        "sys.exit(42 if len(parts) == 2 and parts[0] == '!' and int(parts[1]) == sec else 43)\n",
        encoding="utf-8",
    )
    return p


def test_problem_database_crud_import_and_readiness(tmp_path: Path) -> None:
    dumps = tmp_path / "dumps"
    contest_dir = dumps / "contest_900"
    _make_standard_problem(contest_dir, "A")
    _make_float_problem(contest_dir, "B")
    _make_custom_checker_problem(contest_dir, "C")
    _make_interactive_problem(contest_dir, "D")

    # Incomplete problem without .ans and without validator
    incomplete = contest_dir / "E"
    (incomplete / "inputs").mkdir(parents=True)
    (incomplete / "inputs" / "1.in").write_text("1\n", encoding="utf-8")
    (incomplete / "problem.json").write_text(
        json.dumps(
            {
                "index": "E",
                "name": "Broken Problem",
                "url": "https://codeforces.com/group/uBT8fo9vzz/contest/658045/problem/E",
            }
        ),
        encoding="utf-8",
    )
    (incomplete / "problem_type.json").write_text(
        json.dumps({"problem_type": "standard"}), encoding="utf-8"
    )

    db = ProblemDatabase(tmp_path / "problems_db")
    imported = db.import_from_dumps_dir(dumps)
    assert len(imported) == 5

    by_id = {e.id: e for e in db.list_entries()}
    assert "cf_contest_900_A" in by_id
    assert "cf_contest_900_B" in by_id
    assert "cf_contest_900_C" in by_id
    assert "cf_gym_101021_1" in by_id
    assert "cf_group_uBT8fo9vzz_658045_E" in by_id

    assert by_id["cf_contest_900_A"].pc2_ready is True
    assert by_id["cf_contest_900_A"].source_url == "https://codeforces.com/contest/900/problem/A"
    assert by_id["cf_contest_900_A"].has_solutions == {"AC": 1, "WA": 1}
    assert by_id["cf_contest_900_B"].problem_type == "float_tolerance"
    assert by_id["cf_contest_900_B"].float_epsilon == pytest.approx(1e-4)
    assert by_id["cf_contest_900_C"].problem_type == "custom_checker"
    assert by_id["cf_gym_101021_1"].problem_type == "interactive"

    # Transient subdirs inside custom_checker were skipped on copy
    c_entry_dir = by_id["cf_contest_900_C"].entry_dir(db.db_dir)
    assert (c_entry_dir / "custom_checker" / "checker.py").is_file()
    assert not (c_entry_dir / "custom_checker" / "cdp").exists()
    assert not (c_entry_dir / "custom_checker" / "ac_runs").exists()

    # Incomplete standard problem reports readiness note and blocks contest export
    broken_entry = by_id["cf_group_uBT8fo9vzz_658045_E"]
    assert broken_entry.pc2_ready is False
    assert "Missing .ans" in broken_entry.readiness_note
    with pytest.raises(ValueError, match="not PC\\^2 ready"):
        db.build_pc2_contest([broken_entry.id], tmp_path / "fail_export")

    # Search and problem_type filters
    assert [e.id for e in db.list_entries(search="uBT8fo9vzz")] == [
        "cf_group_uBT8fo9vzz_658045_E"
    ]
    assert [e.id for e in db.list_entries(problem_type="float_tolerance")] == [
        "cf_contest_900_B"
    ]
    assert [e.id for e in db.list_entries(search="math")] == ["cf_contest_900_A"]

    # Source URL override works when adding a folder without URL in problem.json
    no_url_dir = _make_standard_problem(tmp_path / "manual", "F", name="Manual Prob", url="")
    manual_entry = db.add_from_problem_dir(
        no_url_dir, source_url="https://codeforces.com/contest/901/problem/F"
    )
    assert manual_entry.id == "cf_contest_901_F"
    assert manual_entry.source_url == "https://codeforces.com/contest/901/problem/F"

    # Remove entry deletes files and index record
    assert db.remove_entry(manual_entry.id, delete_files=True) is True
    assert db.get_entry(manual_entry.id) is None
    assert not manual_entry.entry_dir(db.db_dir).exists()

    # inspect_problem_dir_for_db reflects readiness cleanly
    inspected = inspect_problem_dir_for_db(contest_dir / "D")
    assert inspected.problem_type == "interactive"
    assert inspected.pc2_ready is True


@pytest.mark.asyncio
async def test_add_problem_from_url_to_db(tmp_path: Path) -> None:
    prepared_dir = _make_standard_problem(
        tmp_path / "work" / "group_658045",
        "L",
        name="Lucky Group Prob",
        url="https://codeforces.com/group/uBT8fo9vzz/contest/658045/problem/L",
    )
    p_l = DetectedProblem(
        index="L",
        name="Lucky Group Prob",
        url="https://codeforces.com/group/uBT8fo9vzz/contest/658045/problem/L",
    )
    p_other = DetectedProblem(
        index="A",
        name="Other",
        url="https://codeforces.com/group/uBT8fo9vzz/contest/658045/problem/A",
    )
    contest = DetectedContest(
        contest_id=658045,
        kind="group",
        group_id="uBT8fo9vzz",
        title="Group Round",
        url="https://codeforces.com/group/uBT8fo9vzz/contest/658045",
        base_path="/group/uBT8fo9vzz/contest/658045",
        problems=[p_other, p_l],
    )

    dumper = ContestDumper(object())  # type: ignore[arg-type]
    db = ProblemDatabase(tmp_path / "problems_db")

    with (
        patch.object(dumper, "detect_contest", new=AsyncMock(return_value=contest)),
        patch.object(
            dumper,
            "run_problem_steps",
            new=AsyncMock(return_value=ProblemFlowState(index="L", output_dir=prepared_dir)),
        ) as mock_run,
    ):
        entry = await add_problem_from_url_to_db(
            dumper,
            db,
            "https://codeforces.com/group/uBT8fo9vzz/contest/658045/problem/L",
            work_output_dir=tmp_path / "work",
            extra_steps=[],
            options=DumpOptions(),
        )

    assert mock_run.await_count == 1
    assert entry.id == "cf_group_uBT8fo9vzz_658045_L"
    assert entry.source_url == "https://codeforces.com/group/uBT8fo9vzz/contest/658045/problem/L"
    assert entry.pc2_ready is True
    assert (entry.entry_dir(db.db_dir) / "inputs" / "1.ans").is_file()

    # Whole contest URL (without /problem/<index>) refuses ambiguous single add
    with (
        patch.object(dumper, "detect_contest", new=AsyncMock(return_value=contest)),
        pytest.raises(ValueError, match="whole contest"),
    ):
        await add_problem_from_url_to_db(
            dumper,
            db,
            "https://codeforces.com/group/uBT8fo9vzz/contest/658045",
            work_output_dir=tmp_path / "work",
            extra_steps=[],
        )


def test_build_multi_problem_cdp_non_deferred_and_deferred_bridges(tmp_path: Path) -> None:
    src = tmp_path / "src"
    p_std = _make_standard_problem(src, "A")
    p_flt = _make_float_problem(src, "B")
    p_chk = _make_custom_checker_problem(src, "C")
    p_int = _make_interactive_problem(src, "D")

    db = ProblemDatabase(tmp_path / "problems_db")
    for pdir in (p_std, p_flt, p_chk, p_int):
        db.add_from_problem_dir(pdir)

    # 1. Non-deferred CDP (standard + float_tolerance + custom_checker)
    export_std = tmp_path / "export_std"
    res_std = db.build_pc2_contest(
        ["cf_contest_900_A", "cf_contest_900_B", "cf_contest_900_C"],
        export_std,
        contest_name="Regional Warmup",
        short_name="REG1",
        running=True,
        include_submissions=True,
        create_zip=True,
    )
    assert res_std["defer_exec_to_bridge"] is False
    assert res_std["problem_count"] == 3
    cfg_std = Path(res_std["config_dir"])
    contest_yaml_std = (cfg_std / "contest.yaml").read_text(encoding="utf-8")
    assert "name: 'Regional Warmup'" in contest_yaml_std
    assert "letter: A" in contest_yaml_std
    assert "letter: B" in contest_yaml_std
    assert "letter: C" in contest_yaml_std
    assert "letters: All" in contest_yaml_std
    assert "execCmd: '{:basename}.exe'" in contest_yaml_std
    assert "g++ -O2 -DONLINE_JUDGE" in contest_yaml_std
    assert "gcc -O2 -DONLINE_JUDGE" in contest_yaml_std

    # Critical regression check: float_tolerance YAML must NOT include a `validator:` block,
    # otherwise PC^2 ContestSnakeYAMLLoader skips validator_flags!
    flt_short = res_std["problems"][1]["short_name"]
    flt_yaml = (cfg_std / flt_short / "problem.yaml").read_text(encoding="utf-8")
    assert "validator_flags: float_tolerance 0.0001" in flt_yaml
    assert "\nvalidator:\n" not in flt_yaml

    std_short = res_std["problems"][0]["short_name"]
    assert (cfg_std / std_short / "data" / "sample" / "01.in").is_file()
    assert (cfg_std / std_short / "submissions" / "accepted" / "101_ac.py").is_file()
    assert (cfg_std / std_short / "submissions" / "wrong_answer" / "102_wa.py").is_file()
    zip_path = Path(res_std["zip_path"])
    assert zip_path.is_file()
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = zf.namelist()
        assert "config/contest.yaml" in names
        assert f"config/{std_short}/data/secret/1.ans" in names
        assert "data/xsl/official.xsl" in names
        assert "data/xsl/index.php" in names
        assert "data/xsl/Virtual.json" in names

    # Standings kit files live together inside data/xsl/ (not html/)
    assert not (export_std / "html").exists()
    assert (export_std / "data" / "xsl" / "official.xsl").is_file()
    index_php_txt = (export_std / "data" / "xsl" / "index.php").read_text(
        encoding="utf-8"
    )
    assert "$CONTEST_DURATION_MINUTES = 300;" in index_php_txt
    assert "$FREEZE_MINUTES        = 240;" in index_php_txt
    assert "'Regional Warmup'" in index_php_txt
    vt_data = json.loads(
        (export_std / "data" / "xsl" / "Virtual.json").read_text(encoding="utf-8")
    )
    assert vt_data == {
        "teams": [
            {
                "team": "tourist (ITMO)",
                "subs": [
                    {"problem": "A", "time": 4, "verdict": "AC"},
                    {"problem": "B", "time": 8, "verdict": "WA"},
                    {"problem": "B", "time": 11, "verdict": "AC"},
                    {"problem": "C", "time": 200, "verdict": "WA"},
                    {"problem": "C", "time": 245, "verdict": "AC"},
                ],
            },
            {
                "team": "Petr (Unofficial)",
                "subs": [
                    {"problem": "A", "time": 3, "verdict": "WA"},
                    {"problem": "A", "time": 6, "verdict": "AC"},
                    {"problem": "C", "time": 10, "verdict": "WA"},
                    {"problem": "C", "time": 15, "verdict": "TLE"},
                    {"problem": "B", "time": 270, "verdict": "WA"},
                    {"problem": "B", "time": 280, "verdict": "AC"},
                ],
            },
        ]
    }

    # 2. Mixed deferred CDP (+ interactive) + execute built JAR validators directly
    export_mix = tmp_path / "export_mix"
    res_mix = db.build_pc2_contest(
        ["cf_contest_900_A", "cf_contest_900_B", "cf_contest_900_C", "cf_gym_101021_1"],
        export_mix,
        contest_name="Mixed Contest",
        short_name="MIX4",
    )
    assert res_mix["defer_exec_to_bridge"] is True
    cfg_mix = Path(res_mix["config_dir"])
    mix_yaml = (cfg_mix / "contest.yaml").read_text(encoding="utf-8")
    assert 'execCmd:' in mix_yaml and '-V\'' in mix_yaml

    # Run the packaged pc2_judge_bridge.jar directly for deferred_standard, deferred_float,
    # and deferred_custom_checker to confirm java -> worker.py -> feedback exit codes 42/43.
    cases = [
        (0, "a, b = map(int, input().split()); print(a + b)\n", "print(99)\n", "accepted"),
        (1, "print('1.50001')\n", "print('1.9')\n", "accepted"),
        (2, "n = int(input()); print(4, n - 4)\n", "print(1, 2)\n", "accepted"),
    ]
    for idx, ac_code, wa_code, exp_ac_judgement in cases:
        pshort = res_mix["problems"][idx]["short_name"]
        jar = cfg_mix / pshort / "output_validators" / "validator" / "pc2_judge_bridge.jar"
        in_file = cfg_mix / pshort / "data" / "secret" / "1.in"
        ans_file = cfg_mix / pshort / "data" / "secret" / "1.ans"
        assert jar.is_file()

        run_dir = tmp_path / f"jar_run_{idx}"
        run_dir.mkdir()
        sol = run_dir / "sol.py"
        fb_ac = run_dir / "fb_ac"
        fb_wa = run_dir / "fb_wa"

        sol.write_text(ac_code, encoding="utf-8")
        p_ac = subprocess.run(
            ["java", "-jar", str(jar), str(in_file), str(ans_file), str(fb_ac)],
            cwd=str(run_dir),
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        assert p_ac.returncode == 42, f"idx={idx} stderr={p_ac.stderr}"
        assert (fb_ac / "judgement.txt").read_text(encoding="utf-8").strip() == exp_ac_judgement

        sol.write_text(wa_code, encoding="utf-8")
        p_wa = subprocess.run(
            ["java", "-jar", str(jar), str(in_file), str(ans_file), str(fb_wa)],
            cwd=str(run_dir),
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        assert p_wa.returncode == 43, f"idx={idx} stderr={p_wa.stderr}"
        assert (fb_wa / "judgement.txt").read_text(encoding="utf-8").strip() == "wrong-answer"


def test_direct_build_multi_problem_cdp_validation_errors(tmp_path: Path) -> None:
    tc = tmp_path / "tc"
    tc.mkdir()
    (tc / "1.in").write_text("1\n", encoding="utf-8")
    (tc / "1.ans").write_text("1\n", encoding="utf-8")

    with pytest.raises(ValueError, match="at least one"):
        build_multi_problem_cdp(tmp_path / "e0", [])

    specs = [
        ContestProblemSpec(letter="A", name="P1", short_name="dup", testcases_dir=tc),
        ContestProblemSpec(letter="A", name="P2", short_name="dup", testcases_dir=tc),
    ]
    with pytest.raises(ValueError, match="Duplicate problem letter"):
        build_multi_problem_cdp(tmp_path / "e_dup", specs)


def test_verify_pc2_contest_load_and_wait_for_verdicts(tmp_path: Path) -> None:
    pc2 = tmp_path / "pc2"
    (pc2 / "bin").mkdir(parents=True)
    (pc2 / "bin" / "pc2server.bat").write_text("@echo off\n", encoding="utf-8")
    (pc2 / "pc2v9.ini").write_text("[pc2]\n", encoding="utf-8")

    cdp_cfg = tmp_path / "cdp" / "config"
    cdp_cfg.mkdir(parents=True)
    (cdp_cfg / "contest.yaml").write_text("name: 'Demo'\n", encoding="utf-8")

    fake_proc = SimpleNamespace(poll=lambda: None, kill=lambda: None, wait=lambda timeout=None: 0)
    fake_list = subprocess.CompletedProcess(
        args=["pc2submit.bat"],
        returncode=5,  # PC^2 returns exit code 5 on --list success
        stdout=(
            "Contacting server at localhost:50002\n"
            "Problems\n"
            "   A - Sum Two\n"
            "   B - Half Float\n"
            "Languages\n"
            "   Python\n"
        ),
        stderr="",
    )
    with (
        patch("pc2_bridge.runner.subprocess.Popen", return_value=fake_proc),
        patch("pc2_bridge.runner.wait_for_server"),
        patch("pc2_bridge.runner.run_cmd", return_value=fake_list),
        patch("pc2_bridge.runner._shutdown_pc2_processes") as mock_shut,
    ):
        loaded = verify_pc2_contest_load(cdp_cfg, pc2_dir=pc2)

    assert loaded == ["A - Sum Two", "B - Half Float"]
    assert mock_shut.call_count == 1

    # wait_for_verdicts must wait past any problem name showing blank verdict (two spaces)
    polls = [
        {1: "Run 1 at 0 by team1  Sum Two Python"},
        {1: "Run 1 at 0 by team1 Yes Sum Two Python"},
    ]
    with patch("pc2_bridge.runner.list_runs", side_effect=polls):
        res = wait_for_verdicts(pc2 / "bin", tmp_path, [1], max_wait_sec=5)
    assert "Yes Sum Two Python" in res[1]


def test_problem_db_gui_page_save_reorder_and_export(tmp_path: Path) -> None:
    import dearpygui.dearpygui as dpg

    from python_app.ui import DearPyGuiStudioApp

    cfg_path = tmp_path / "config.json"
    app: DearPyGuiStudioApp | None = DearPyGuiStudioApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path,
        config_path=cfg_path,
        headless=True,
    )
    try:
        p_a = DetectedProblem(
            index="A",
            name="Alpha",
            url="https://codeforces.com/contest/900/problem/A",
            statement_text="# A\nAlpha",
        )
        p_b = DetectedProblem(
            index="B",
            name="Half Float",
            url="https://codeforces.com/contest/900/problem/B",
            statement_text="# B\nHalf",
        )
        contest = DetectedContest(
            contest_id=900,
            kind="contest",
            title="Round 900",
            url="https://codeforces.com/contest/900",
            base_path="/contest/900",
            problems=[p_a, p_b],
        )
        cdir = app.ctrl.runtime.dumper.contest_output_dir(contest, tmp_path)
        _make_standard_problem(cdir, "A", name="Alpha")
        _make_float_problem(cdir, "B")
        app.ctrl.apply_detected_contest(contest)

        saved = app.ctrl.save_contest_to_db(use_selected_only=True)
        assert len(saved) == 2

        app.show_stage("export")
        assert app.ctrl.active_stage == "export"
        ev = app.export_view
        assert len(ev._db_rows) == 2

        app.ctrl.db_selected_order = ["cf_contest_900_A", "cf_contest_900_B"]
        app.ctrl.move_db_selected("cf_contest_900_B", -1)
        assert app.ctrl.db_selected_order == ["cf_contest_900_B", "cf_contest_900_A"]
        assert len(ev._sel_rows) == 2

        seen_export_events: list[dict[str, Any]] = []
        app.ctrl.subscribe("export_progress", lambda p: seen_export_events.append(dict(p)))

        dpg.set_value(ev.contest_name_input, "My Custom PC2 Contest")
        dpg.set_value(ev.short_name_input, "MY900")
        dpg.set_value(ev.export_dir_input, str(tmp_path / "exported_cdp"))
        ev.generate_contest()

        assert app.ctrl.export_busy is True
        assert app.ctrl.export_op == "build"
        assert dpg.get_item_configuration(ev.build_btn)["label"] == "Building..."

        deadline = time.monotonic() + 10.0
        while app.ctrl.busy and time.monotonic() < deadline:
            app.pump()
            time.sleep(0.01)
        app.pump()

        cfg_out = tmp_path / "exported_cdp" / "config"
        assert (cfg_out / "contest.yaml").is_file()
        assert not (tmp_path / "exported_cdp" / "html").exists()
        assert (tmp_path / "exported_cdp" / "data" / "xsl" / "index.php").is_file()
        assert (
            tmp_path / "exported_cdp" / "data" / "xsl" / "Virtual.json"
        ).is_file()
        assert (tmp_path / "exported_cdp" / "data" / "xsl" / "official.xsl").is_file()
        assert not (tmp_path / "exported_cdp" / "my900_cdp.zip").exists()
        assert "Generated 2 problem(s)" in str(dpg.get_value(ev.export_status_txt))
        assert "Standings (data/xsl):" in str(dpg.get_value(ev.export_status_txt))
        assert float(dpg.get_value(ev.progress_bar)) == 1.0
        assert dpg.get_item_configuration(ev.progress_bar)["overlay"] == "Complete 100%"
        assert dpg.get_item_configuration(ev.build_btn)["label"] == "Build PC^2 CDP"
        assert any(bool(ev_item["busy"]) for ev_item in seen_export_events)

        # Verify in PC^2 Server also shows live progress -> Verified 100%
        import python_app.studio.controller as _app_state_mod

        orig_verify = _app_state_mod.verify_pc2_contest_load

        def _fake_verify(cdp_dir: Path, **kw: Any) -> list[str]:
            _ = cdp_dir
            cb = kw.get("on_progress")
            if callable(cb):
                cb(0.25, "Preparing sandbox...")
                cb(0.60, "Booting PC^2 server...")
            return ["Alpha", "Half Float"]

        _app_state_mod.verify_pc2_contest_load = _fake_verify
        try:
            seen_export_events.clear()
            app.ctrl.verify_last_pc2_contest()
            assert app.ctrl.export_busy is True
            assert app.ctrl.export_op == "verify"
            assert dpg.get_item_configuration(ev.verify_btn)["label"] == "Testing PC^2..."

            deadline = time.monotonic() + 5.0
            while app.ctrl.busy and time.monotonic() < deadline:
                app.pump()
                time.sleep(0.01)
            app.pump()

            assert float(dpg.get_value(ev.progress_bar)) == 1.0
            assert dpg.get_item_configuration(ev.progress_bar)["overlay"] == "Verified 100%"
            assert dpg.get_item_configuration(ev.verify_btn)["label"] == "Verify in PC^2 Server"
            assert "Verified in PC^2 Server (2 problem(s))" in str(
                dpg.get_value(ev.export_status_txt)
            )
            assert any(
                ev_item["op"] == "verify" and 0.2 <= float(ev_item["progress"]) <= 0.7
                for ev_item in seen_export_events
            )
        finally:
            _app_state_mod.verify_pc2_contest_load = orig_verify
    finally:
        if app is not None:
            app.close()
            app = None
        gc.collect()


def test_standings_virtual_teams_override_and_preserve(tmp_path: Path) -> None:
    tc = tmp_path / "tc"
    tc.mkdir()
    (tc / "1.in").write_text("1\n", encoding="utf-8")
    (tc / "1.ans").write_text("1\n", encoding="utf-8")
    specs = [
        ContestProblemSpec(letter="A", name="First", short_name="first", testcases_dir=tc),
        ContestProblemSpec(letter="B", name="Second", short_name="second", testcases_dir=tc),
    ]

    custom_vt_file = tmp_path / "my_virtual.json"
    custom_payload = {
        "virtual_teams": [
            {
                "team": "ACPC Legend (Cairo)",
                "group": "Unofficial",
                "solves": {
                    "A": {"accepted": True, "time": 12, "wrong": 1},
                    "B": {"accepted": False, "time": 0, "wrong": 3},
                },
            }
        ]
    }
    custom_vt_file.write_text(json.dumps(custom_payload), encoding="utf-8")

    exp_dir = tmp_path / "exp_custom"
    res = build_multi_problem_cdp(
        exp_dir,
        specs,
        contest_name="4h Practice",
        duration="4:00:00",
        freeze_length="0:45:00",
        penalty_time=15,
        virtual_teams=custom_vt_file,
    )
    assert res["zip_path"] == ""
    assert not list(exp_dir.glob("*_cdp.zip"))
    assert Path(res["standings_dir"]) == exp_dir / "data" / "xsl"
    assert not (exp_dir / "html").exists()
    php_out = Path(res["standings_index_php"]).read_text(encoding="utf-8")
    assert "$CONTEST_DURATION_MINUTES = 240;" in php_out
    assert "$FREEZE_MINUTES        = 195;" in php_out
    assert "$PENALTY_PER_WRONG  = 15;" in php_out
    written_vt = json.loads(Path(res["virtual_teams_path"]).read_text(encoding="utf-8"))
    assert written_vt["virtual_teams"][0]["team"] == "ACPC Legend (Cairo)"

    # Re-exporting without virtual_teams override preserves user's edited Virtual.json
    res_again = build_multi_problem_cdp(exp_dir, specs, contest_name="4h Practice")
    preserved_vt = json.loads(
        Path(res_again["virtual_teams_path"]).read_text(encoding="utf-8")
    )
    assert preserved_vt["virtual_teams"][0]["team"] == "ACPC Legend (Cairo)"

    # Opting out of standings omits data/xsl/
    exp_no_st = tmp_path / "exp_no_standings"
    res_no = build_multi_problem_cdp(exp_no_st, specs, include_standings=False)
    assert res_no["standings_dir"] == ""
    assert not (exp_no_st / "data").exists()

    with pytest.raises(ValueError, match="missing 'team'"):
        validate_virtual_teams_payload({"virtual_teams": [{"solves": {}}]})
