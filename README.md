# CF → PC² Studio

**Codeforces Browser Bridge, AI Test-Suite Generator, and PC² Contest Automation**

CF → PC² Studio pairs a Chromium Manifest V3 extension (`extension/`) with a cross-platform Python desktop studio (`python_app/`) and a standalone PC² judge runner (`pc2_bridge/`). It dumps Codeforces contests, gyms, groups, and single problems using your live browser session, generates and repairs test suites with AI, verifies AC/WA/TLE/RE solutions against PC², and exports ready-to-import PC² Contest Data Packages (CDPs).

---

## Highlights

- **Zero-Key Default AI (`gemini_web`):** Uses **Gemini Web (Browser Tab)** as the default model—automatically opening or reusing a `gemini.google.com` tab through the Chrome extension, pasting prompts reliably even when backgrounded, and streaming complete responses back.
- **Modular AI Protocol Layer (`ai_bridge/protocols/`):** Standalone outer AI package with unified `ModelBackend` interface supporting both live and non-live protocols:
  - `gemini_web` — Gemini Web via Chrome Extension (default, no API key required)
  - `genai_live` — Google Gemini Live (`v1beta` bidirectional WebSocket)
  - `genai_standard` — Google Gemini Interactions API (streaming)
  - `antigravity` — Antigravity Agent (workspace tools)
  - `openai_compatible` — Any OpenAI-compatible local or cloud endpoint
- **5-Branch Problem Pipeline:** Automated DAG workflow supporting **Standard**, **Custom Checker**, **Interactive**, **Communication**, and **Output-Only** problems, with disk caching, **Start From Step**, **Stop**, and automatic generator-repair cycles when WA/TLE/RE solutions pass.
- **4-Stage Dear PyGui Studio (`python_app/dpg_ui/` + `python_app/app_state.py`):** GPU-accelerated dark studio with a clear step-by-step workflow (**`1. Import`** -> **`2. Workbench`** [interactive Node Editor + Step Inspector + Docs + Streaming AI Chat] -> **`3. Contest & Export`** -> **`4. System`**) backed by a framework-agnostic reactive `StudioController`.
- **PC² Bridge & CDP Builder (`pc2_bridge/`):** Compiles and runs AC/WA/TLE/RE submissions in PC², validates float tolerances (`EPS`) and special judges, and builds multi-problem PC² CDPs.
- **Cross-Platform Releases:** Automated Windows (`cf-to-pc2.exe`, `.zip`), Linux (`cf-to-pc2-linux`, `.tar.gz`), and `extension.zip` release artifacts via GitHub Actions.

---

## Quick Start

### Option 1: Prebuilt Releases (Windows & Linux)

1. Download the latest release for your OS from **GitHub Releases**:
   - **Windows:** `cf-to-pc2-<version>-windows.zip` (or standalone `cf-to-pc2.exe`)
   - **Linux:** `cf-to-pc2-<version>-linux.tar.gz` (or standalone `cf-to-pc2-linux`)
   - **Browser Extension:** `extension.zip` (also bundled inside the release archives)
2. Extract `extension.zip`, open `chrome://extensions` (or `edge://extensions`), enable **Developer mode**, and click **Load unpacked** on the `extension/` folder.
3. Run `cf-to-pc2.exe` (Windows) or `./cf-to-pc2` (Linux), open `https://codeforces.com` and `https://gemini.google.com` in Chrome, and verify the extension badge shows **ON** (green).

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
├── extension/                    # Chrome / Edge MV3 extension
│   ├── manifest.json
│   ├── background.js             # WebSocket bridge, keepalive, tab management
│   ├── content.js                # Same-origin Codeforces fetch + CSRF/handle reader
│   ├── gemini_content.js         # Gemini Web DOM automation & streaming reader
│   ├── request_utils.js          # URL validation, payload encoding, fetch wrapper
│   └── popup.html / .css / .js
├── ai_bridge/                    # Standalone AI protocol & prompt package
│   ├── models.py                 # ModelProfile, BACKEND_LABELS, THINKING_LEVELS
│   ├── base.py                   # Global ModelBackend interface & registry
│   ├── backends.py               # Protocol facade, Google catalog & profile tester
│   ├── client.py                 # Prompt loader & quota/busy error classifiers
│   ├── prompts.py                # Problem & suite prompt builders
│   ├── code_extract.py           # JSON/Python extractors & local PDF parser
│   └── protocols/                # Separated protocols (gemini_web, genai_live, genai_standard, antigravity, openai_compatible)
├── pc2_bridge/                   # Standalone PC^2 CDP builder & judge runner
│   ├── cdp.py                    # Single & multi-problem CDP builder
│   ├── validator.py              # CLICS special-judge, comm & interactive runner
│   ├── runner.py                 # Sequential PC^2 execution engine
│   └── __main__.py               # CLI (`python -m pc2_bridge`)
├── python_app/                   # Desktop Dear PyGui app, bridge server & workflow engine
│   ├── app_state.py              # Framework-agnostic StudioController & AsyncBridgeRuntime
│   ├── services/                 # Backend pipeline & contest controllers (UI-free)
│   ├── cf/                       # Codeforces URL, HTML & status parsers
│   ├── pipeline/                 # DAG models, disk cache & cyclic branched runner
│   ├── verifier/                 # Output comparator (standard / EPS) & verdict checks
│   ├── dpg_ui/                   # 4-stage Dear PyGui studio (views/, components/, theme.py, app.py)
│   ├── server.py                 # CodeforcesBridgeServer (async WebSocket + HTTP)
│   ├── client.py                 # CodeforcesBridgeClient (sync HTTP client)
│   ├── config.py                 # AppConfig & config.json persistence
│   └── main.py                   # GUI & CLI entrypoint
├── prompts/                      # System prompt templates for problem types & repair
├── tests/                        # Pytest & Node.js extension test suites
├── .github/workflows/build.yml   # Windows + Linux + extension.zip CI/CD release
├── build_app.ps1                 # Local Windows EXE + extension.zip builder
├── build_app.sh                  # Local Linux binary + extension.zip builder
└── config.example.json           # Default configuration template
```

---

## Building Locally

**Windows:**

```powershell
.\build_app.ps1 -Version v1.0.0
```

**Linux** (requires `libgl1` and `pyinstaller`):

```bash
chmod +x build_app.sh
./build_app.sh v1.0.0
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

res = cf.request(
    endpoint="/data/customtest",
    method="POST",
    data={"action": "check", "sourceCode": "int main(){}", "programTypeId": "54"},
    data_type="form",
    include_csrf=True,
)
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

## Development & Tests

```bash
python -m ruff check python_app pc2_bridge tests
python -m mypy python_app pc2_bridge
node --test tests/test_extension_utils.js
python -m pytest -v
```
