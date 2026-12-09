# CF → PC² Studio — Architecture & Extension Recipes

This document explains how the codebase is structured, how data flows from the browser extension through the AI pipeline into PC², and how contributors can add new AI backends, pipeline nodes, or UI pages cleanly.

---

## 1. High-Level Package Map

```mermaid
flowchart TD
    ext["extension/ (Chrome/Edge MV3)"] <-->|"WebSocket ws://127.0.0.1:PORT/ws"| bridge["python_app.bridge"]
    ui["python_app.ui (Dear PyGui)"] --> studio["python_app.studio (StudioController + Runtime)"]
    cli["python_app.cli"] --> services["python_app.services"]
    studio --> services
    services --> pipeline["python_app.pipeline (DAG & Cache)"]
    services --> ai["python_app.ai (Generation, Chat, Steps)"]
    services --> verifier["python_app.verifier (Outputs & PC^2 Checks)"]
    services --> library["python_app.library (ProblemDatabase)"]
    pipeline --> cf["python_app.cf (Parsers & Solution Fetcher)"]
    pipeline --> bridge
    ai --> ai_bridge["ai_bridge/ (Standalone Protocols & Prompts)"]
    verifier --> pc2_bridge["pc2_bridge/ (Standalone CDP & Judge Runner)"]
    library --> pc2_bridge
    bridge --> core["python_app.core (Paths, Config, Errors, OS)"]
    cf --> core
```

### Top-Level Boundaries

| Package / Folder | Responsibility | Allowed Internal Imports |
|---|---|---|
| `extension/` | Manifest V3 extension bridging live Codeforces & Gemini Web tabs over local WebSocket | Standalone JS (`request_utils.js`, `background.js`, `content.js`, `gemini_content.js`) |
| `ai_bridge/` | Unified `ModelBackend` protocol registry, prompt builders, code/JSON/PDF extractors | Stdlib + optional AI SDKs/CLIs only (zero `python_app` or `pc2_bridge` imports) |
| `pc2_bridge/` | Single/multi-problem PC² CDP builder, Java validator JAR compiler, PC² CLI judge runner | Stdlib only (zero `python_app` or `ai_bridge` imports) |
| `python_app/` | Layered desktop studio, bridge server, 5-branch problem DAG, saved library, and CLI | Strictly downward across `python_app` layers + `ai_bridge` + `pc2_bridge` |
| `prompts/` | Markdown system prompts loaded by `ai_bridge.load_prompt("<name>")` | Data assets bundled into PyInstaller builds |

---

## 2. `python_app/` Layer Hierarchy

Inside `python_app/`, dependencies flow **strictly top-down** (enforced on every test run by `tests/pipeline/test_architecture_layers.py`):

1. **`python_app/core/`** *(Rank 0 — Foundation)*
   - `paths.py` — `REPO_ROOT`, `BUNDLE_ROOT`, `CONFIG_PATH`, `IS_FROZEN`, `resolve_python_executable()`.
   - `errors.py` — `BridgeError`, `ExtensionNotConnectedError`, `ExtensionTimeoutError`, `SkipStep`, `TaskCancelledError`.
   - `system.py` — `open_path_in_os()`.
   - `config.py` — `AppConfig`, `load_config()`, `save_config()`, built-in `default_model_profiles()`, and multi-key API vault resolvers.
2. **`python_app/bridge/`** *(Rank 1 — Browser Link)*
   - `protocol.py` — `ExtensionRequest` & `ExtensionResponse`.
   - `server.py` — Async `CodeforcesBridgeServer` (`/ws`, `/status`, `/request`, `/csrf`).
   - `client.py` — Sync `CodeforcesBridgeClient`.
3. **`python_app/cf/`** *(Rank 2 — Codeforces Domain)*
   - `models.py`, `url_parser.py`, `statement_parser.py`, `status_parser.py` — Pure HTML/URL/status parsers.
   - `solutions.py` — `SolutionFetcher` & `SolutionDumpConfig` with anti-block pacing and 429 backoff.
4. **`python_app/pipeline/`** *(Rank 3 — Workflow DAG Engine)*
   - `models.py` — `PipelineStep`, `PipelineEdge`, `GraphTransition`, `ProblemContext`, `ProblemFlowState`, `StepRecord`, `ChatEntry`.
   - `cache.py` — Disk `step_cache.json` persistence and artifact validation.
   - `default_steps.py` — `DEFAULT_STEPS` (statement, files, samples, images) + `make_dump_solutions_pipeline_step`.
   - `graph.py` — Branched + cyclic DAG executor (`standard`, `custom_checker`, `interactive`, `communication`, `output_only`).
   - `runner.py` — `ContestDumper` high-level contest detector and problem runner.
5. **`python_app/ai/`, `python_app/verifier/`, `python_app/library/`** *(Rank 4 — Domain Capabilities)*
   - `ai/` — `generation.py` (agent prompt execution, busy retries, script generators), `chat.py` (workspace-grounded problem chat), `steps.py` (`PipelineStep` factories).
   - `verifier/` — `specs.py`, `standard.py` (token / `EPS` float comparator), `interactive.py` (CLICS exit-42 judge checks), `pc2_checks.py` (AC/WA/TLE/RE PC² runs), `steps.py` (`PipelineStep` factories).
   - `library/` — `problem_db.py` (`ProblemDatabase`, `ProblemDBEntry`, multi-problem CDP export).
6. **`python_app/services/`** *(Rank 5 — Headless Orchestration)*
   - `pipeline_controller.py` — Assembles full DAG steps and `SingleStepSpec` descriptors from `PipelineRunConfig` without any UI dependencies.
   - `contest_service.py` — Problem directory seeding and formatted text reports for statements, samples, scripts, and manifests.
7. **`python_app/studio/`** *(Rank 6 — Reactive State & Async Runtime)*
   - `runtime.py` — `AsyncBridgeRuntime` (background asyncio event loop thread + thread-safe UI callback queue).
   - `controller.py` — Framework-agnostic `StudioController`, pub/sub event bus (`subscribe` / `emit`), and 50-item `notification_history`.
8. **`python_app/ui/` & `python_app/cli/`** *(Rank 7/8 — Presentation)*
   - `ui/theme/` — `palette.py`, `display.py` (HiDPI probing), `icons.py` (SDF vector rasterizer), `fonts.py`, `themes.py`.
   - `ui/widgets.py` — Shared `card()`, `toolbar_row()`, `heading_text()`, `status_badge()`, `empty_state()`, `ConfirmDialog`.
   - `ui/components/` — `HeaderBar`, `WorkflowNodeGraph`, `AgentChatPanel`, `NotificationBar`.
   - `ui/views/` — `ImportView`, `WorkbenchView`, `ExportView`, and `system/` (`ModelsPage`, `CredentialsPage`, `SettingsPage`, `ModelTestChatDialog`).
   - `cli/` — `parser.py` & `commands.py` powering `python -m python_app <subcommand>`.

---

## 3. Contributor Recipes

### Recipe 1: Adding a New AI Protocol Backend

1. **Implement `ModelBackend`** in `ai_bridge/protocols/<your_protocol>.py`:
   ```python
   from ..base import ModelBackend, ModelRequest, emit_text_chunk

   class MyCustomBackend(ModelBackend):
       name = "my_protocol"
       is_live = False

       async def generate(self, req: ModelRequest) -> str:
           # Stream chunks via emit_text_chunk(req, chunk) and return full text
           ...
   ```
2. **Register the backend** in `ai_bridge/protocols/__init__.py` via `register_backend(MyCustomBackend())`.
3. **Declare metadata** in `ai_bridge/models.py` (`BACKEND_LABELS`, and add to `_KEY_REQUIRED_BACKENDS` / `_KEY_OPTIONAL_BACKENDS` if it uses API keys) and add a display color/filter pill in `python_app/ui/theme/palette.py` (`BACKEND_COLORS`, `BACKEND_LABELS`) and `python_app/ui/views/system/helpers.py` (`PROTOCOL_FILTERS`, `profile_summary`).
4. **Add default profile(s)** (optional) in `python_app/core/config.py` (`default_model_profiles()`) and `config.example.json`.
5. **Write unit tests** in `tests/ai/` mocking network/CLI calls.

---

### Recipe 2: Adding a New Pipeline Step

1. **Write the domain function & step factory** in `python_app/ai/steps.py` (for AI steps) or `python_app/verifier/steps.py` (for verification steps):
   ```python
   def make_my_custom_pipeline_step(...) -> PipelineStep:
       async def _run(ctx: ProblemContext) -> str | GraphTransition:
           # Raise SkipStep("reason") when not applicable
           ctx.emit_chat("step", "Finished custom check", step_label="My Step", force_emit=True)
           return "Summary shown in node & table"

       return PipelineStep("my_step", "My Step", _run, branch="standard")
   ```
2. **Add a config toggle** (if optional) to `AppConfig` and `PIPELINE_NODE_CONFIG_FIELDS` in `python_app/core/config.py`, `PipelineRunConfig` in `python_app/services/pipeline_controller.py`, and `NODE_COLUMNS` in `python_app/ui/views/system/helpers.py`.
3. **Wire into DAG & single-step runner** in `python_app/services/pipeline_controller.py` (`build_pipeline_steps()` and `build_single_step_spec()`) and `STEP_BRANCH_MAP` in `python_app/pipeline/graph.py`.
4. **Add cache validation** (if the step produces files on disk) in `python_app/pipeline/cache.py` (`is_cached_step_valid()`).
5. **Add tests** in `tests/pipeline/`.

---

### Recipe 3: Adding or Extending a UI View or Component

1. **Keep state and async work in `StudioController`** (`python_app/studio/controller.py`) and emit a topic (`self.emit("my_topic", payload)`).
2. **Build UI with shared primitives** from `python_app/ui/widgets.py`:
   - `with card(themes, kind="card", height=...)` instead of manual `dpg.child_window` + `dpg.bind_item_theme`.
   - `with toolbar_row():` for left-aligned headers + right-aligned action buttons.
   - `status_badge(status, detail)` for consistent status glyphs and colors.
   - `empty_state(title, subtitle, themes)` whenever a table or list can be empty.
   - `confirm_dialog.ask(...)` before any destructive mutation.
3. **Support HiDPI & dynamic zoom** by implementing `apply_zoom(self, scale: float)` on your view/component and calling it from `DearPyGuiStudioApp.set_zoom()`.
4. **Test headlessly** in `tests/ui/` using the `studio_app` and `dpg_fire` fixtures from `tests/conftest.py`.
