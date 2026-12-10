# AGENTS.md — Fast Orientation for Coding Agents

Concise architecture map, invariants, file jump table, and test commands for **CF → PC² Studio**.
Read this first instead of scanning the repository. For full tutorials, see [docs/USER_GUIDE.md](docs/USER_GUIDE.md), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), and [CONTRIBUTING.md](CONTRIBUTING.md).

---

## 1. Project Overview

Four decoupled components automate dumping Codeforces problems, generating & verifying test suites with AI, and exporting PC² Contest Data Packages (CDPs):

1. **`extension/`** — Chromium Manifest V3 extension bridging `codeforces.com` (same-origin fetch + CSRF) and `gemini.google.com` (`gemini_web` streaming DOM automation) over local WebSocket (`ws://127.0.0.1:8765/ws`).
2. **`ai_bridge/`** — Standalone AI adapter library (`ModelBackend` registry, 9 protocols, prompt builders, JSON/Python/PDF extractors, retry/quota classifiers).
3. **`pc2_bridge/`** — Standalone PC² CDP generator (`cdp.py`), Java validator bridge JAR compiler (`jar_bridge.py`), CLICS exit-42 harness (`validator.py`), and execution engine (`runner.py`).
4. **`python_app/`** — Layered Dear PyGui desktop studio (`ui/`), reactive state (`studio/`), UI-free orchestration (`services/`), 5-branch DAG (`pipeline/`), Codeforces parsers/fetcher (`cf/`), saved problem DB (`library/`), and CLI (`cli/`).

---

## 2. Hard Invariants (Enforced by Tests & CI)

- **Outer package isolation:** `ai_bridge/` and `pc2_bridge/` must **never** import `python_app` (or each other). Checked by `tests/ai/test_models_and_live.py`.
- **`python_app/` strict downward layers** (AST-enforced by `tests/pipeline/test_architecture_layers.py`):
  `core` (0) ← `bridge` (1) ← `cf` (2) ← `pipeline` (3) ← `ai` / `verifier` / `library` (4) ← `services` (5) ← `studio` (6) ← `ui` (7) / `cli` (8)
  - Lower layers **never** import upper layers.
  - Only explicit peer exception at rank 4: `library` → `verifier`.
  - `services/` must remain **UI-free** (no `dearpygui` or `python_app.ui` imports).
- **Public facade:** `python_app/__init__.py` re-exports the public API (`test_public_python_app_exports_resolve_cleanly` checks every name in `__all__`).
- **Git-ignored local runtime state:** `config.json`, `dumps/`, `problems_db/`, `pc2_contests/`, `build/`, `dist/`. Keep personal API keys out of git; mirror config schema changes into `config.example.json` with empty secrets.

---

## 3. Fast Verification Commands

Run from repo root (`d:\cf-to-pc2`). Never start or probe long-running live PC²/browser flows unless requested; unit suites mock network, AI, and PC².

| Check | Command |
|---|---|
| Lint + import sort | `python -m ruff check ai_bridge python_app pc2_bridge scripts tests examples` |
| Type check | `python -m mypy` |
| Extension JS tests | `node --test tests/extension/test_extension_utils.js` |
| Full Python test suite | `python -m pytest -v` *(use `xvfb-run -a` on headless Linux)* |
| Targeted test folders | `python -m pytest tests/ai/`, `tests/bridge/`, `tests/pipeline/`, `tests/pc2/`, `tests/library/`, `tests/ui/` |
| Launch desktop GUI | `python -m python_app` |
| Headless bridge / CLI | `python -m python_app serve` · `python -m python_app -i` · `python -m python_app --help` |
| Standalone PC² CLI | `python -m pc2_bridge --help` |

*CI checks run automatically in `.github/workflows/tests.yml`; manual GitHub releases run in `.github/workflows/build.yml`. Local/CI PyInstaller builds (`build_app.ps1`, `build_app.sh`, `cf-to-pc2.spec`)* bundle `prompts/` and `assets/` into `python_app/main.py`.

---

## 4. File Jump Table ("Where Do I Edit X?")

| Task / Domain | Go Directly To |
|---|---|
| App config, `AppConfig` fields, `BUNDLE_ROOT`/`REPO_ROOT`/`CONFIG_PATH`, errors | `python_app/core/{config,paths,errors,system}.py` |
| Local WS/HTTP bridge server, sync client, WS payload models | `python_app/bridge/{server,client,protocol}.py` |
| Chrome/Edge MV3 extension, URL whitelist, CSRF, Gemini Web DOM | `extension/{background.js,content.js,gemini_content.js,request_utils.js,popup.js}` |
| Codeforces URL/HTML/status/standings parsing & AC/WA/TLE/RE solution fetcher | `python_app/cf/{models,url_parser,statement_parser,status_parser,solutions,standings}.py` |
| Workflow DAG steps, disk cache (`step_cache.json`), cycle routing, `ContestDumper` | `python_app/pipeline/{models,cache,default_steps,graph,runner}.py` |
| AI prompt templates | `prompts/*.md` (`detect_problem_type`, `extract_pdf_statement`, `pdf_import_contest`, `generate_reference_solution`, `generate_tests_standard`, `update_generator`, `custom_checker`, `interactive_validator`, `communication_runner`, `output_only`, `polygon_testlib`, `problem_chat`) |
| AI protocol adapters (`ModelBackend` registry, catalog, tester) | `ai_bridge/{base,backends,client,models,prompts,code_extract}.py`, `ai_bridge/protocols/*.py` |
| AI step factories, test generator runner, workspace problem chat | `python_app/ai/{generation,chat,steps}.py` |
| Output comparison (`EPS`), CLICS interactive/checker/comm checks, PC² steps | `python_app/verifier/{specs,standard,interactive,pc2_checks,steps}.py` |
| PC² CDP builder, standings kit (`assets/standings/`), custom PC² `v9.11build-6262` installer, CLI | `pc2_bridge/{cdp,jar_bridge,validator,runner,models}.py`, `assets/standings/{index.php,official.xsl,virtual_teams.json}` |
| Saved Problem Library (`ProblemDatabase`), multi-problem CDP export & Codeforces Polygon signed API exporter | `python_app/library/{problem_db,polygon_export}.py` |
| UI-free pipeline assembly (`build_pipeline_steps`, `SingleStepSpec`) & formatters | `python_app/services/{pipeline_controller,contest_service}.py` |
| Reactive state store, pub/sub bus, 50-item notification history, asyncio thread | `python_app/studio/{controller,runtime}.py` |
| CLI arguments & subcommand dispatch | `python_app/cli/{parser,commands}.py` |
| Dear PyGui viewport, shortcuts, shared widgets & confirm modal | `python_app/ui/{app,widgets}.py` |
| Theme palette, HiDPI scale detection, fonts, SDF vector icons | `python_app/ui/theme/{palette,display,fonts,icons,themes}.py` |
| Reusable UI panels (header stepper, node graph, streaming chat, footer/modals) | `python_app/ui/components/{header_bar,node_graph,chat_panel,notifications}.py` |
| Studio stage pages (Import, Workbench, Export, System/Models/Keys/Settings) | `python_app/ui/views/{import_view,workbench_view,export_view}.py`, `python_app/ui/views/system/{__init__,helpers,models_page,credentials_page,settings_page,model_test_chat}.py` |
| Release/build version | `pyproject.toml` (`[project].version`) + `scripts/resolve_version.py` (used by `build.yml`, `build_app.ps1`, `build_app.sh`) |
| Shared pytest fixtures (`studio_app`, `dpg_fire`, `sample_contest`) | `tests/conftest.py` |

---

## 5. Key Domain Concepts & Conventions

### Pipeline Branches & Step Keys (`python_app/pipeline/graph.py`, `services/pipeline_controller.py`)
- **Trunk:** `fetch_statement` → `save_files` → `save_samples` → `download_images` → (`pdf_extract` if `pdf_only`) → `detect_type` → `dump_solutions`
- **`standard`:** `generate_tests` → `run_ac_pc2` → `verify_outputs` → `check_wa` / `check_tle` / `check_re` (any unexpected AC cycles back to `generate_tests` via `update_generator`)
- **Scripted CLICS branches** (exit `42` = AC, `43` = WA; failures cycle back to `*_setup`):
  - `custom_checker`: `checker_setup` → `checker_test_ac` → `checker_test_wrong`
  - `interactive`: `interactive_setup` → `interactive_test_ac` → `interactive_test_wrong`
  - `communication`: `comm_setup` → `comm_test_ac` → `comm_test_wrong`
  - `output_only`: `output_only_setup` → `output_only_test_ac` → `output_only_test_wrong`
- **Polygon & Terminal:** `polygon_testlib` (C++17 `testlib.h` `validator.cpp` / `interactor.cpp` / `checker.cpp`) → `finish`

### AI Protocols (`ai_bridge/protocols/__init__.py` & `ai_bridge/models.py`)
- **Zero-key (`NO_KEY_BACKENDS`):** `gemini_web` (default), `antigravity_cli`, `codex_cli`, `qoder_cli`, `opencode_cli`
- **Key-required (`KEY_REQUIRED_BACKENDS`):** `antigravity`, `genai_live`, `genai_standard`
- **Custom / optional key:** `openai_compatible` (`base_url` + optional key)

### Dear PyGui UI Gotchas & Patterns
- **Never block the DPG frame loop:** Dispatch async work with `StudioController.runtime.submit(...)` and emit topics on `StudioController` (`self.ctrl.emit(...)`).
- **Shared primitives (`python_app/ui/widgets.py`):** Use `card()`, `toolbar_row()`, `heading_text()`, `status_badge()`, `empty_state()`, `set_item_enabled()`, and `ConfirmDialog.ask(...)` for destructive actions (delete model, delete key, remove DB entry, clear step cache).
- **Font glyph safety:** Windows `Segoe UI` lacks `✓`, `✕`, and circled digits (`①②③`) which render as `?` in DPG. Use WGL4-safe symbols already verified on Segoe UI & DejaVu Sans: `●`, `○`, `◌`, `►`, `×`, `!`, `–`, `·`, `›`, `→`.
- **HiDPI & Zoom:** Views/components expose `apply_zoom(scale: float)` called from `DearPyGuiStudioApp.set_zoom()`.
- **Headless UI testing:** Use `studio_app` and `dpg_fire` from `tests/conftest.py` (passes `headless=True`, `port=0`, `tmp_path`).
- **DPG color readout:** `dpg.get_item_configuration(item)["color"]` may return normalized floats `0.0–1.0` rather than `0–255`.
