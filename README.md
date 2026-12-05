# Codeforces Browser Extension ↔ Python Bridge

A Chromium Manifest V3 browser extension (`extension/`) paired with a Python bridge application (`python_app/`).  
Your Python app instructs the extension to execute HTTP requests against `codeforces.com` endpoints with any HTTP method, optional payload (`data`), headers, and automatic Codeforces CSRF token injection—using your browser's live Codeforces session and cookies.

## Project Structure

```text
cf-to-pc2/
├── extension/              # Load this folder as an unpacked Chrome/Edge extension
│   ├── manifest.json
│   ├── background.js       # WebSocket client, keepalive, tab/background dispatcher
│   ├── content.js          # Same-origin Codeforces fetch + DOM CSRF/handle reader
│   ├── request_utils.js    # Shared URL validation, payload encoding, fetch wrapper
│   ├── popup.html / .css / .js
│   └── icons/
├── python_app/             # Modular Python desktop GUI, WebSocket/HTTP bridge & workflow engine
│   ├── cf/                 # Codeforces models, URL parser, HTML statement & status parsers
│   ├── pipeline/           # DAG flow models, disk/inferred step cache, cyclic branched runner
│   ├── ai/                 # Separated model adapters (`backends`), prompt loader, quota classifier, code extractors & builders
│   ├── verifier/           # Output comparator (float EPS/standard), WA/TLE/RE specs & interactive checks
│   ├── ui/                 # Single-window multi-page dark UI (`theme`, `runtime`, `graph_widget`, `agent_chat`, `detail_window`, `models_page`, `settings_page`)
│   ├── cf_parser.py        # Public facade re-exporting `python_app.cf`
│   ├── dumper.py           # ContestDumper & public pipeline facade
│   ├── solutions_dumper.py # Dumps AC/WA/TLE/RE submissions (skips unavailable/'N/A' sources)
│   ├── output_verifier.py  # Solution judging & pipeline step factories facade
│   ├── ai_agent.py         # AI workflow orchestrators & step factories
│   ├── gui.py              # `CodeforcesDumperApp` orchestrator & `launch_gui`
│   ├── graph_widget.py     # Compatibility re-export for `ui.graph_widget`
│   ├── config.py           # Loads config.json settings & API key
│   ├── server.py           # CodeforcesBridgeServer (async WebSocket + HTTP API)
│   ├── client.py           # CodeforcesBridgeClient (sync HTTP client)
│   ├── models.py           # ExtensionRequest / ExtensionResponse / exceptions
│   └── main.py             # Entrypoint (`gui`, `serve`, `send`, `detect-type`, `extract-pdf`, `generate-tests`, `setup-checker`, `setup-interactive`, `setup-comm`, `setup-output-only`, `run-ac`, `verify-outputs`)
├── pc2_bridge/             # Separated PC^2 contest/judge automation package
│   ├── models.py           # `SubmissionSpec`, `PC2RunResult`, `resolve_pc2_dir`, language mapping
│   ├── cdp.py              # Standard, custom checker & interactive Contest Data Package (CDP) builder
│   ├── validator.py        # CLICS special-judge, communication & interactive stdio runner (`42=AC, 43=WA`)
│   ├── runner.py           # Sequential PC^2 server/auto-judge runner & CLI facade
│   └── __main__.py         # Standalone PC^2 CLI (`python -m pc2_bridge`)
├── config.json             # Local config (API key, model, bridge host/port)
├── config.example.json     # Safe config template
├── prompts/                # AI prompt templates (Antigravity SDK)
│   ├── communication_runner.md
│   ├── custom_checker.md
│   ├── detect_problem_type.md
│   ├── extract_pdf_statement.md
│   ├── generate_standard_tests.md
│   ├── interactive_validator.md
│   ├── output_only.md
│   ├── problem_chat.md
│   ├── update_generator.md
│   └── README.md
├── examples/
│   ├── example_requests.py
│   └── detect_problem_type_ai.py
├── tests/
│   ├── test_server.py
│   └── test_extension_utils.js
└── requirements.txt
```

## Setup

### 1. Install Python dependencies

```powershell
pip install -r requirements.txt
```

### 2. Start the Python app (Modern GUI or Headless Server)

Launch the **desktop GUI app** (automatically starts the extension WebSocket bridge at `ws://127.0.0.1:8765/ws`):

```powershell
python -m python_app
# or directly:
python python_app/main.py
```

Or run headless server mode / interactive terminal mode:

```powershell
python -m python_app serve
python -m python_app -i
```

In the GUI you can:
1. Launch in a **single maximized full-screen window** (`F11` toggles fullscreen, `Esc` exits fullscreen) with clean **Pages** navigation (`Contest & Problems`, `Workflow Graph`, `Statement & Files`, `Agent Chat`, `Models`, and `Settings`) — zero popup windows.
2. Enter a Contest ID (`1950`), Gym ID (`104857`), or any full URL (`/contest/...`, `/gym/...`, `/group/.../contest/...`), or click **Active Tab** to detect problems and inline attachments.
3. Inspect each problem on focused pages: **Workflow Graph** (with auto-saved ON/OFF node pills and live **Steps & Cycles**), **Statement & Files** (**Statement**, **Samples**, **Scripts**, **Files & Info**), and full-screen **Agent Chat**.
4. Add and test **Google Live (`gemini-4-live`, `gemini-3.8-live` over `v1beta` WebSocket)**, **Antigravity Agent**, **Google Gemini Interactions API (`gemini-4-hydrogen`, `gemini-4-carbon`, `gemini-3.5-flash-lite`)**, or any **OpenAI-compatible HTTP endpoint** in the **Models** page — each using its own separated `ModelBackend` adapter.
5. Configure AI keys, models, paths, and all workflow nodes (all ON by default) in the embedded **Settings** page with instant auto-save to `config.json`.

### 3. Load the Chrome / Edge extension

1. Open `chrome://extensions` (or `edge://extensions`).
2. Enable **Developer mode**.
3. Click **Load unpacked** and select the `extension` folder inside this workspace.
4. Click the extension icon to verify the badge shows **Connected** (green `ON`).
5. Open a tab on `https://codeforces.com` (and log in if your endpoints require authentication).

> **How execution works:** If an open `codeforces.com` tab matches the request origin, the extension runs `fetch()` inside that tab's content script (true same-origin with cookies and `X-Csrf-Token` access). Otherwise it falls back to the extension service worker with `credentials: "include"`.

## Usage from Python

### Option A: Synchronous client (while `python -m python_app` is running)

```python
from python_app import CodeforcesBridgeClient

cf = CodeforcesBridgeClient("http://127.0.0.1:8765")

# GET request with query parameters
res = cf.request("/api/user.info", method="GET", data={"handles": "tourist"})
print(res.status, res.json)

# POST form request with automatic Codeforces CSRF token injection
res = cf.request(
    endpoint="/data/customtest",
    method="POST",
    data={"action": "check", "sourceCode": "int main(){}", "programTypeId": "54"},
    data_type="form",       # "auto" (defaults to form), "form", "json", "multipart", "text"
    include_csrf=True,
)
print(res.status, res.body)
```

### Option B: Async in-process server

```python
import asyncio
from python_app import CodeforcesBridgeServer

async def main():
    async with CodeforcesBridgeServer("127.0.0.1", 8765) as bridge:
        await bridge.wait_for_extension()
        res = await bridge.request("/api/contest.list", method="GET", data={"gym": "false"})
        print(res.status, len(res.json["result"]))

asyncio.run(main())
```

### Option C: CLI `send` command or HTTP `POST /request`

```powershell
python -m python_app send -m GET -e "/api/user.info?handles=tourist"
```

Or HTTP JSON request to `http://127.0.0.1:8765/request`:

```json
{
  "endpoint": "/data/customtest",
  "method": "POST",
  "data": { "action": "check" },
  "data_type": "form",
  "include_csrf": true
}
```

## Request Options

| Field | Default | Description |
| --- | --- | --- |
| `endpoint` | *(required)* | Relative path (`/api/user.info`) or `https://*.codeforces.com/...` URL |
| `method` | `"GET"` | HTTP method (`GET`, `POST`, `PUT`, `DELETE`, `PATCH`, etc.) |
| `data` | `null` | Dict or string; on `GET`/`HEAD` dicts become query params; on `POST`+ dicts are encoded per `data_type` |
| `params` | `null` | Optional dict always appended to URL query string |
| `headers` | `{}` | Optional request headers |
| `data_type` | `"auto"` | `"auto"` (defaults to form-urlencoded), `"form"`, `"json"`, `"multipart"`, `"text"` |
| `include_csrf` | `false` | Reads `csrf_token` from Codeforces and injects into `data` and `X-Csrf-Token` header |
| `response_type` | `"auto"` | `"auto"`, `"text"`, or `"base64"` |
| `timeout_ms` | `30000` | Request timeout in milliseconds |

## Running Tests

```powershell
pytest -v
node --test tests/test_extension_utils.js
```

## Running AC Solutions in PC² & Verifying Outputs

Configure `"pc2_dir"` in `config.json` (or set `$env:PC2_DIR` / pass `--pc2-dir`), generate tests (`inputs/*.in`), and dump AC solutions (`solutions/AC/`):

```powershell
# Run 1-4 AC solutions through PC^2 and capture per-test outputs in ac_outputs/
python -m python_app run-ac dumps/106733/A --max-ac 4

# Verify AC outputs (averages float outputs & logs EPS warnings if diff > EPS; writes outputs/*.ans and inputs/*.ans)
python -m python_app verify-outputs dumps/106733/A

# Check dumped WA / TLE / RE solutions in PC^2 and emit warnings if any unexpectedly pass (AC) or mismatch
python -m python_app check-wa dumps/106733/A
python -m python_app check-tle dumps/106733/A
python -m python_app check-re dumps/106733/A

# Manually run the AI generator-repair step on any WA/TLE/RE solutions that passed tests
python -m python_app update-generator dumps/106733/A

# Interactive problems: generate interactive/generator.py, PC^2 CLICS validator.py (42=AC, 43=WA), and CDP
python -m python_app setup-interactive dumps/106733/B
python -m python_app test-interactive-ac dumps/106733/B
python -m python_app test-interactive-wrong dumps/106733/B
```

Or run directly via the separated `pc2_bridge` package (supports `--validator` for custom validators and `--interactive` for interactive CLICS pipes):

```powershell
python -m pc2_bridge --help
python -m pc2_bridge --testcases dumps/106733/B/inputs --validator dumps/106733/B/interactive/validator.py --interactive dumps/106733/B/solutions/AC/sol.cpp:AC
```
