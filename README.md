<div align="center">

<img src="assets/app_icon.png" alt="CF → PC² Studio Logo" width="96" />

# CF → PC² Studio

**End-to-End Competitive Programming Contest Studio: Codeforces & PDF Intake, AI Test-Suite Synthesis, 5-Branch PC² Verification, Live Standings, and Codeforces Polygon Publishing**

[![CI Tests](https://github.com/AbdoSleem552/cf-to-pc2/actions/workflows/tests.yml/badge.svg)](.github/workflows/tests.yml)
[![Build & Release](https://github.com/AbdoSleem552/cf-to-pc2/actions/workflows/build.yml/badge.svg)](.github/workflows/build.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux-0078D4)](#quick-start)
[![Extension](https://img.shields.io/badge/extension-Chrome%20%7C%20Edge%20MV3-4285F4?logo=googlechrome&logoColor=white)](extension/manifest.json)

**[Quick Start](#quick-start)** · **[Visual Tour](#visual-tour)** · **[User Guide](docs/USER_GUIDE.md)** · **[Architecture](docs/ARCHITECTURE.md)** · **[CLI Reference](#cli--automation-reference)** · **[Contributing](CONTRIBUTING.md)**

</div>

---

![CF → PC² Studio — 3-Pane Problem Workbench & 5-Branch Verification Pipeline](docs/screenshots/04-workbench-pipeline.png)

**CF → PC² Studio** automates the entire lifecycle of preparing ICPC / Codeforces-style contests for onsite judging and online practice. It pairs a **Chromium Manifest V3 browser bridge** (`extension/`) with a **GPU-accelerated Dear PyGui desktop studio** (`python_app/`), a **9-protocol AI adapter library** (`ai_bridge/`), and a **CLICS / PC² judge engine** (`pc2_bridge/`).

---

## Key Capabilities

| Pillar | What It Automates |
|---|---|
| **Dual Contest Intake** | Dump live **Codeforces** contests, gyms, private groups, and single problems via your signed-in browser session—or upload **one or multiple PDF problem sets** and split/extract problems automatically with AI CLIs. |
| **9 AI Protocols (Zero-Key Ready)** | Works out of the box via **Gemini Web (`gemini_web`)** and local coding CLIs (`antigravity_cli`, `codex_cli`, `qoder_cli`, `opencode_cli`), plus multi-key API vaults for `genai_standard`, `genai_live`, `antigravity`, and `openai_compatible`. |
| **5-Branch Verified DAG** | Routes each problem through **Standard** (`exact_token` / `float_tolerance`), **Custom Checker**, **Interactive**, **Communication**, or **Output-Only** verification, automatically cycling back to strengthen tests whenever a WA/TLE/RE submission passes. |
| **PC² CDP & Live Standings** | Builds multi-problem **PC² Contest Data Packages** (`contest.yaml`, CLICS exit-42 validators, Java bridges) bundled with `data/xsl/{official.xsl, index.php, Virtual.json}` and one-click install of custom [PC² v9.11build-6262](https://github.com/AbdoSleem552/pc2v9/releases/tag/v9.11build-6262). |
| **Codeforces Polygon Publishing** | Synthesizes C++17 `testlib.h` `validator.cpp`, `interactor.cpp`, and `checker.cpp` (with `setTestCase(tc)`), converts statements to Polygon LaTeX, generates `VALID`/`INVALID` validator tests, pushes via signed SHA-512 HTTP API, and grants `codeforces` manager access. |

---

## Visual Tour

### 1 · Import — Codeforces Link & Contest PDF Intake

Import directly from any Codeforces URL/ID (public contests, gyms, or private group contests using your browser cookies + CSRF token), or switch to **`Upload PDFs (AI CLI)`** to split a PDF problem set into per-problem Workbench flows.

| Codeforces Link & Problem Queue | PDF Contest Splitting via AI CLI |
|---|---|
| ![Stage 1 — Codeforces Link Import](docs/screenshots/01-import-codeforces.png) | ![Stage 1 — Upload PDFs via AI CLI](docs/screenshots/02-import-pdf.png) |

---

### 2 · Workbench — Contest Overview & 5-Branch Problem Pipeline

Switch between **`• Gym Overview`** (for dumping official/virtual standings, fetching per-team `AC`/`WA`/`TLE` timestamps into `Virtual.json`, and tracking contest-wide completion) and individual problem pipelines featuring an interactive **Node Graph**, **Step Inspector**, **Statement / Scripts** tabs, and streaming **Agent Trace & Chat**.

| Contest / Gym Overview & Virtual Standings | Per-Problem 5-Branch DAG & Live Agent Trace |
|---|---|
| ![Stage 2 — Contest & Gym Overview](docs/screenshots/03-workbench-overview.png) | ![Stage 2 — Problem Pipeline & Agent Trace](docs/screenshots/04-workbench-pipeline.png) |

---

### 3 · Export & Publish — PC² Contest Builder & Codeforces Polygon

Curate verified problems in the persistent **Saved Problem Library (`3A`)**, then build an onsite **PC² Contest Data Package** with live PHP/XSL scoreboard assets—or switch to **`Polygon`** to export a Polygon package folder and push directly via Polygon's signed HTTP API (with safe Problem ID protection and one-click `codeforces` `READ`/`WRITE` manager access).

| `3B · PC^2 Contest` CDP & Standings Builder | `3B · Polygon` Export & Signed API Upload |
|---|---|
| ![Stage 3 — PC² Contest Export](docs/screenshots/05-export-pc2.png) | ![Stage 3 — Codeforces Polygon Push](docs/screenshots/06-export-polygon.png) |

---

### System — AI Models Catalog, Multi-Key Vault & Preferences

Manage all 9 AI protocols, test live streaming latency, rotate multiple API keys automatically on rate limits, install the custom **PC² v9.11build-6262** engine in one click, and toggle individual pipeline steps globally.

| Configured AI Models & Profile Studio | Workspace, Anti-Block Pacing & PC² Preferences |
|---|---|
| ![System — AI Models Studio](docs/screenshots/07-system-models.png) | ![System — Preferences & PC² Setup](docs/screenshots/08-system-settings.png) |

---

## Architecture & Pipeline Flow

```mermaid
flowchart LR
    subgraph Intake["1 · Import"]
        CF["Codeforces Tab<br/>(Chrome/Edge MV3)"]
        PDF["Contest PDF(s)<br/>(Local AI CLI)"]
    end

    subgraph Trunk["2 · Workbench Trunk"]
        ST["Statement, Samples<br/>& PDF Extraction"]
        DT["Detect Type (AI)<br/>5-Branch Router"]
        SOL["Dump CF Solutions<br/>or Gen Reference AC"]
    end

    subgraph Verify["Verified Judge Branches + Auto-Repair"]
        B1["Standard / Float EPS<br/>Gen Tests -> PC^2 AC/WA/TLE/RE"]
        B2["Custom Checker<br/>CLICS exit-42 checker.py"]
        B3["Interactive<br/>CLICS exit-42 validator.py"]
        B4["Communication<br/>Multi-run harness.py"]
        B5["Output-Only<br/>Archive & checker.py"]
        PT["Polygon Testlib (AI)<br/>C++17 validator / interactor / checker"]
    end

    subgraph Publish["3 · Export & Publish"]
        PC2["PC^2 CDP + Standings<br/>(index.php + Virtual.json)"]
        POLY["Codeforces Polygon<br/>Signed SHA-512 API Push"]
    end

    CF --> ST
    PDF --> ST
    ST --> DT --> SOL
    SOL --> B1 & B2 & B3 & B4 & B5
    B1 & B2 & B3 & B4 & B5 --> PT
    PT --> PC2 & POLY
```

The codebase enforces strict downward package boundaries in CI (`tests/pipeline/test_architecture_layers.py` & `tests/ai/test_models_and_live.py`):
- `ai_bridge/` and `pc2_bridge/` are 100% standalone packages (zero imports from `python_app` or each other).
- Inside `python_app/`: `core` (0) ← `bridge` (1) ← `cf` (2) ← `pipeline` (3) ← `ai` / `verifier` / `library` (4) ← `services` (5, UI-free) ← `studio` (6) ← `ui` (7) / `cli` (8).

---

## Quick Start

### Option 1: Prebuilt Releases (Windows & Linux)

1. Download the latest archive for your platform from **GitHub Releases**:
   - **Windows:** `cf-to-pc2-<version>-windows.zip` (or standalone `cf-to-pc2.exe`)
   - **Linux:** `cf-to-pc2-<version>-linux.tar.gz` (or standalone `cf-to-pc2-linux`)
   - **Browser Extension:** `extension.zip` (also bundled inside the release archives)
2. Extract `extension.zip`, open `chrome://extensions` (or `edge://extensions`), enable **Developer mode**, and click **Load unpacked** on the `extension/` folder.
3. Launch `cf-to-pc2.exe` (Windows) or `./cf-to-pc2` (Linux), open `https://codeforces.com` (and `https://gemini.google.com` for zero-key `gemini_web`), and verify the header pill shows **`● Extension connected`**.

### Option 2: Run from Source

```bash
pip install -r requirements.txt
# Optional: enable Google GenAI Standard & Live WebSocket backends
pip install google-genai

# Launch the desktop studio (starts the local bridge on ws://127.0.0.1:8765/ws)
python -m python_app
```

Headless WebSocket/HTTP bridge server or interactive CLI mode:

```bash
python -m python_app serve
python -m python_app -i
```

> For a full walkthrough of every stage, PDF import, PC² live standings (`php -S 0.0.0.0:8080`), and Codeforces Polygon publishing, read the **[Complete User & Operator Guide](docs/USER_GUIDE.md)**.

---

## CLI & Automation Reference

### Pipeline & PC² Verification Commands

```bash
python -m python_app detect-type dumps/105420/A
python -m python_app generate-tests dumps/105420/A
python -m python_app run-ac dumps/105420/A --max-ac 4
python -m python_app verify-outputs dumps/105420/A --eps 1e-6
python -m python_app check-wa dumps/105420/A
python -m python_app update-generator dumps/105420/A
python -m pc2_bridge --help
```

### Codeforces Polygon Export & Signed API Upload

```bash
# Export local Polygon package folder + preview planned signed API calls
python -m python_app export-polygon dumps/105420/B --dry-run

# Create a new Polygon problem, grant 'codeforces' READ access, and wait for package build
python -m python_app export-polygon dumps/105420/B \
  --push --name permutation-secrets --grant-codeforces READ --wait

# Update an existing Polygon problem ID cleanly
python -m python_app export-polygon dumps/105420/B \
  --push --problem-id 1613490 --grant-codeforces READ
```

### Python Bridge Client

```python
from python_app import CodeforcesBridgeClient

cf = CodeforcesBridgeClient("http://127.0.0.1:8765")
res = cf.request("/api/user.info", method="GET", data={"handles": "tourist"})
print(res.status, res.json)
```

---

## Keyboard Shortcuts

| Shortcut | Action |
|---|---|
| `Ctrl + 1` / `2` / `3` | Switch between **1 · Import**, **2 · Workbench**, and **3 · Export** |
| `Ctrl + M` | Open **Models** (AI protocols, profiles & live connection tester) |
| `Ctrl + ,` | Open **Settings** (workspace, anti-block pacing, PC² & pipeline toggles) |
| `Ctrl + =` / `-` / `0` | Zoom UI in, out, or reset to `100%` (also `Ctrl + Mouse Wheel`) |
| `F1` | Toggle Keyboard Shortcuts overlay |
| `F11` | Toggle application fullscreen |
| `Esc` | Close active modal / overlay or exit Node Graph fullscreen |

---

## Project Structure

```text
cf-to-pc2/
├── extension/                    # Chrome / Edge Manifest V3 extension
│   ├── manifest.json
│   ├── background.js             # WebSocket bridge, keepalive & tab routing
│   ├── content.js                # Same-origin Codeforces fetch + CSRF/handle reader
│   ├── gemini_content.js         # Gemini Web DOM automation & streaming reader
│   ├── request_utils.js          # URL whitelist, payload encoding & fetch wrapper
│   └── popup.html / .css / .js
├── ai_bridge/                    # Standalone AI protocol & prompt package
│   ├── models.py                 # ModelProfile, ApiKeyEntry, BACKEND_LABELS, THINKING_LEVELS
│   ├── base.py / backends.py     # ModelBackend registry, Google catalog & profile tester
│   ├── client.py / prompts.py    # Prompt builders & quota/rate-limit classifiers
│   ├── code_extract.py           # JSON/Python/C++ extractors & PDF splitter/parser
│   └── protocols/                # gemini_web, genai_live, gemini_interactions, antigravity*, codex, qoder, opencode, openai
├── pc2_bridge/                   # Standalone PC^2 CDP builder & judge runner
│   ├── cdp.py                    # Single & multi-problem CLICS/PC^2 CDP generator
│   ├── jar_bridge.py             # Java validator bridge JAR compiler
│   ├── validator.py              # CLICS exit-42 checker, interactive & comm harness
│   ├── runner.py                 # Sequential PC^2 submission & verdict runner
│   └── __main__.py               # Standalone CLI (`python -m pc2_bridge`)
├── python_app/                   # Layered desktop studio, workflow engine & CLI
│   ├── core/                     # paths.py, config.py, errors.py, system.py
│   ├── bridge/                   # protocol.py, server.py (WS+HTTP), client.py
│   ├── cf/                       # Codeforces URL/HTML/status/standings parsers & solution fetcher
│   ├── pipeline/                 # models.py, cache.py, default_steps.py, graph.py, runner.py
│   ├── ai/                       # generation.py, chat.py, steps.py (including Polygon Testlib C++)
│   ├── verifier/                 # specs.py, standard.py, interactive.py, pc2_checks.py, steps.py
│   ├── library/                  # problem_db.py & polygon_export.py (Polygon converter & signed API client)
│   ├── services/                 # UI-free pipeline_controller.py & contest_service.py
│   ├── studio/                   # runtime.py (AsyncBridgeRuntime) & controller.py (StudioController)
│   ├── cli/                      # parser.py & commands.py
│   ├── ui/                       # Dear PyGui desktop studio (theme/, components/, views/)
│   └── main.py                   # GUI & CLI entrypoint (`python -m python_app`)
├── assets/                       # App icons & bundled live standings kit (index.php, official.xsl, virtual_teams.json)
├── prompts/                      # Markdown system prompts (type detection, PDF extraction, 5 branches, Polygon testlib, chat)
├── docs/
│   ├── USER_GUIDE.md             # End-to-end operator & user manual
│   ├── ARCHITECTURE.md           # Layer invariants & extension recipes
│   └── screenshots/              # High-resolution Studio UI screenshots
├── CONTRIBUTING.md               # Development setup, quality gates & coding conventions
├── AGENTS.md                     # Fast architecture jump table for coding agents
├── .github/workflows/            # tests.yml (automated CI) & build.yml (manual Win/Linux release)
├── build_app.ps1 / build_app.sh  # Local PyInstaller binary + extension.zip builders
└── config.example.json           # Sanitized configuration template
```

---

## Building Releases Locally

Versions are managed from `[project].version` in [pyproject.toml](pyproject.toml) (resolved by [scripts/resolve_version.py](scripts/resolve_version.py)):

```powershell
# Windows (produces dist/cf-to-pc2.exe, windows zip, and extension.zip)
.\build_app.ps1
```

```bash
# Linux (requires libgl1 & pyinstaller; produces dist/cf-to-pc2, tar.gz, and extension.zip)
chmod +x build_app.sh
./build_app.sh
```

---

## Quality Gates & Contributing

Install developer dependencies (`pip install -r requirements-dev.txt`) and run the full verification suite:

```bash
python -m ruff check ai_bridge python_app pc2_bridge scripts tests examples
python -m mypy
node --test tests/extension/test_extension_utils.js
python -m pytest -v
```

See **[docs/USER_GUIDE.md](docs/USER_GUIDE.md)**, **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**, and **[CONTRIBUTING.md](CONTRIBUTING.md)** for full workflows, architecture rules, and contribution recipes.
