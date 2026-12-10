# CF → PC² Studio

**Codeforces Browser Bridge, AI Test-Suite Generator, and PC² Contest Automation**

CF → PC² Studio pairs a Chromium Manifest V3 extension (`extension/`) with a layered cross-platform Python desktop studio (`python_app/`), a standalone AI protocol package (`ai_bridge/`), and a standalone PC² judge runner (`pc2_bridge/`). It dumps Codeforces contests, gyms, groups, and single problems using your live browser session, generates and repairs test suites with AI, verifies AC/WA/TLE/RE solutions against PC², and exports ready-to-import PC² Contest Data Packages (CDPs).

---

## Highlights

- **Zero-Key Default AI (`gemini_web`) & Local CLI Backends:** Uses **Gemini Web (Browser Tab)** out of the box—no API key required—plus zero-key local CLI protocols (`antigravity_cli`, `codex_cli`, `qoder_cli`, `opencode_cli`) and API backends (`genai_live`, `genai_standard`, `antigravity`, `openai_compatible`).
- **5-Branch Problem Pipeline:** Automated DAG workflow supporting **Standard**, **Custom Checker**, **Interactive**, **Communication**, and **Output-Only** problems, with disk caching, **Start From Step**, **Stop**, and automatic generator-repair cycles when WA/TLE/RE solutions pass.
- **Guided Dear PyGui Studio (`python_app/ui/` + `python_app/studio/`):**
  - Clear 3-step workflow stepper (**`1 · Import`** › **`2 · Workbench`** › **`3 · Export`**) separated from global **`Models`** & **`Settings`** utilities.
  - Interactive **Getting Started Checklist** with live extension/model readiness and one-click example sources.
  - **Workbench** combining an interactive Node Graph, Step Inspector, Statement/Scripts viewer, and streaming Problem AI Chat.
  - Safe confirmation modals for destructive actions, busy-aware controls, 50-item notification history, and keyboard shortcuts (`Ctrl+1/2/3`, `Ctrl+M`, `Ctrl+,`, `Ctrl+=/−/0`, `F1`, `F11`).
- **PC² Bridge, Live Standings & CDP Builder (`pc2_bridge/`):** Compiles and runs AC/WA/TLE/RE submissions in PC², supports one-click installation of the custom [PC² v9.11build-6262](https://github.com/AbdoSleem552/pc2v9/releases/tag/v9.11build-6262) build (with live XML timer/freeze tags), and exports multi-problem PC² CDPs bundled with `html/index.php`, `html/virtual_teams.json`, and `data/xsl/onesite.xsl`.
- **Cross-Platform Releases:** Automated Windows (`cf-to-pc2.exe`, `.zip`), Linux (`cf-to-pc2-linux`, `.tar.gz`), and `extension.zip` release artifacts via GitHub Actions.

---

## Quick Start

### Option 1: Prebuilt Releases (Windows & Linux)

1. Download the latest release for your OS from **GitHub Releases**:
   - **Windows:** `cf-to-pc2-<version>-windows.zip` (or standalone `cf-to-pc2.exe`)
   - **Linux:** `cf-to-pc2-<version>-linux.tar.gz` (or standalone `cf-to-pc2-linux`)
   - **Browser Extension:** `extension.zip` (also bundled inside the release archives)
2. Extract `extension.zip`, open `chrome://extensions` (or `edge://extensions`), enable **Developer mode**, and click **Load unpacked** on the `extension/` folder.
3. Run `cf-to-pc2.exe` (Windows) or `./cf-to-pc2` (Linux), open `https://codeforces.com` and `https://gemini.google.com` in Chrome, and verify the header pill shows **● Extension connected**.

### Option 2: Run from Source

```bash
pip install -r requirements.txt
# Optional for Google API / Live WebSocket backends:
pip install google-genai
```

Launch the desktop studio (starts the WebSocket bridge at `ws://127.0.0.1:8765/ws`):

```bash
python -m python_app
```

Headless bridge server or interactive CLI:

```bash
python -m python_app serve
python -m python_app -i
```

---

## Project Structure

```text
cf-to-pc2/
├── extension/                    # Chrome / Edge Manifest V3 extension
│   ├── manifest.json
│   ├── background.js             # WebSocket bridge, keepalive, tab management
│   ├── content.js                # Same-origin Codeforces fetch + CSRF/handle reader
│   ├── gemini_content.js         # Gemini Web DOM automation & streaming reader
│   ├── request_utils.js          # URL validation, payload encoding, fetch wrapper
│   └── popup.html / .css / .js
├── ai_bridge/                    # Standalone AI protocol & prompt package
│   ├── models.py                 # ModelProfile, ApiKeyEntry, BACKEND_LABELS, THINKING_LEVELS
│   ├── base.py                   # ModelBackend interface & global registry
│   ├── backends.py               # Protocol facade, Google catalog & profile tester
│   ├── client.py                 # Prompt loader & quota/busy error classifiers
│   ├── prompts.py                # Problem & suite prompt builders
│   ├── code_extract.py           # JSON/Python extractors & local PDF parser
│   └── protocols/                # gemini_web, genai_live, gemini_interactions, antigravity*, codex, qoder, opencode, openai
├── pc2_bridge/                   # Standalone PC^2 CDP builder & judge runner
│   ├── cdp.py                    # Single & multi-problem CDP builder
│   ├── jar_bridge.py             # Java validator bridge compiler
│   ├── validator.py              # CLICS special-judge, comm & interactive runner
│   ├── runner.py                 # Sequential PC^2 execution engine
│   └── __main__.py               # CLI (`python -m pc2_bridge`)
├── python_app/                   # Layered desktop studio, workflow engine & CLI
│   ├── core/                     # paths.py, config.py, errors.py, system.py
│   ├── bridge/                   # protocol.py, server.py (WS+HTTP), client.py
│   ├── cf/                       # Codeforces URL/HTML/status parsers & solutions.py fetcher
│   ├── pipeline/                 # models.py, cache.py, default_steps.py, graph.py, runner.py
│   ├── ai/                       # generation.py, chat.py, steps.py
│   ├── verifier/                 # specs.py, standard.py, interactive.py, pc2_checks.py, steps.py
│   ├── library/                  # problem_db.py (saved problem library & contest export)
│   ├── services/                 # UI-free pipeline_controller.py & contest_service.py
│   ├── studio/                   # runtime.py (AsyncBridgeRuntime) & controller.py (StudioController)
│   ├── cli/                      # parser.py & commands.py
│   ├── ui/                       # Dear PyGui studio
│   │   ├── app.py                # Viewport, event bindings & keyboard shortcuts
│   │   ├── widgets.py            # card(), toolbar_row(), status_badge(), empty_state(), ConfirmDialog
│   │   ├── theme/                # palette.py, display.py, icons.py, fonts.py, themes.py
│   │   ├── components/           # header_bar.py, node_graph.py, chat_panel.py, notifications.py
│   │   └── views/                # import_view.py, workbench_view.py, export_view.py, system/
│   └── main.py                   # GUI & CLI entrypoint (`python -m python_app`)
├── assets/standings/             # Bundled PHP standings (index.php), onesite.xsl & virtual_teams.json
├── prompts/                      # Markdown system prompts for problem types & repair
├── docs/ARCHITECTURE.md          # Layer rules & step-by-step extension recipes
├── CONTRIBUTING.md               # Local setup, quality gates & coding conventions
├── examples/                     # Standalone bridge, Antigravity & Gemini Live scripts
├── tests/                        # Grouped suites: ai/, bridge/, pipeline/, pc2/, library/, ui/, extension/
├── .github/workflows/tests.yml   # Automated CI checks (ruff, mypy, Node & pytest on Win/Linux)
├── .github/workflows/build.yml   # Manual Windows + Linux + extension.zip build & release
├── build_app.ps1 / build_app.sh  # Local single-file binary + extension.zip builders
└── config.example.json           # Default configuration template
```

---

## Keyboard Shortcuts

| Shortcut | Action |
|---|---|
| `Ctrl + 1` / `2` / `3` | Switch between **1 · Import**, **2 · Workbench**, and **3 · Export** |
| `Ctrl + M` | Open **Models** (AI protocols & profiles) |
| `Ctrl + ,` | Open **Settings** (workspace, pacing & PC²) |
| `Ctrl + =` / `-` / `0` | Zoom UI in, out, or reset to `100%` (also `Ctrl + Mouse Wheel`) |
| `F1` | Toggle Keyboard Shortcuts overlay |
| `F11` | Toggle application fullscreen |
| `Esc` | Close active dialog / overlay or exit Node Graph fullscreen |

---

## Building Locally

Versions are driven from `[project].version` in [pyproject.toml](pyproject.toml) (currently `2.0.0`) — local builds use that exact version, and manual GitHub Actions builds ([build.yml](.github/workflows/build.yml) via **Actions → Run workflow**) automatically start each new `major.minor` series at `.0` (`v2.0.0`, `v2.0.1`, …) based on existing git tags (while [tests.yml](.github/workflows/tests.yml) runs CI checks automatically on pushes and PRs).

**Windows:**

```powershell
.\build_app.ps1                # uses version from pyproject.toml (or pass -Version v2.0.0)
```

**Linux** (requires `libgl1` and `pyinstaller`):

```bash
chmod +x build_app.sh
./build_app.sh                 # uses version from pyproject.toml (or pass v2.0.0)
```

Outputs are written to `dist/` (`cf-to-pc2.exe` / `cf-to-pc2`, platform archive, and `extension.zip`).

---

## CLI & Bridge Usage

### Codeforces Bridge Client

```python
from python_app import CodeforcesBridgeClient

cf = CodeforcesBridgeClient("http://127.0.0.1:8765")

res = cf.request("/api/user.info", method="GET", data={"handles": "tourist"})
print(res.status, res.json)
```

### PC² Automation Commands

```bash
python -m python_app run-ac dumps/106733/A --max-ac 4
python -m python_app verify-outputs dumps/106733/A
python -m python_app check-wa dumps/106733/A
python -m python_app update-generator dumps/106733/A
python -m pc2_bridge --help
```

---

## Contributing & Tests

Install dev dependencies (`pip install -r requirements-dev.txt`) and run all checks:

```bash
python -m ruff check ai_bridge python_app pc2_bridge scripts tests examples
python -m mypy
node --test tests/extension/test_extension_utils.js
python -m pytest -v
```

See **[CONTRIBUTING.md](CONTRIBUTING.md)** and **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** for layer rules and recipes on adding new AI protocols, pipeline steps, and UI views.
