# CF → PC² Studio — Complete User & Operator Guide

End-to-end manual for importing competitive programming contests (from **Codeforces** or **PDF problem sets**), synthesizing and verifying test suites across all 5 problem types, exporting **PC² Contest Data Packages (CDPs)** with live standings, and publishing directly to **Codeforces Polygon**.

---

## Table of Contents

1. [Installation & Initial Setup](#1-installation--initial-setup)
2. [Configuring AI Models & Credentials](#2-configuring-ai-models--credentials)
3. [Stage 1 · Import (Codeforces Links & Contest PDFs)](#3-stage-1--import-codeforces-links--contest-pdfs)
4. [Stage 2 · Workbench (Contest Overview & 5-Branch Problem DAG)](#4-stage-2--workbench-contest-overview--5-branch-problem-dag)
5. [Stage 3A & 3B · PC² Contest Export & Live Standings](#5-stage-3a--3b--pc-contest-export--live-standings)
6. [Stage 3B · Codeforces Polygon Export & Signed API Upload](#6-stage-3b--codeforces-polygon-export--signed-api-upload)
7. [Command-Line Interface (CLI) Reference](#7-command-line-interface-cli-reference)
8. [Troubleshooting & FAQ](#8-troubleshooting--faq)

---

## 1. Installation & Initial Setup

### 1.1 Desktop Application

- **Prebuilt Binary (Recommended for Contest Operators):**
  1. Download `cf-to-pc2-<version>-windows.zip` (Windows) or `cf-to-pc2-<version>-linux.tar.gz` (Linux) from **GitHub Releases**.
  2. Extract the archive and launch `cf-to-pc2.exe` (Windows) or `./cf-to-pc2` (Linux).
- **From Source (Python 3.11+):**
  ```bash
  pip install -r requirements.txt
  # Optional: enable Google GenAI Standard & Live WebSocket protocols
  pip install google-genai

  python -m python_app
  ```

### 1.2 Chrome / Edge Manifest V3 Extension

The browser extension lets CF → PC² Studio reuse your signed-in browser session for **private Codeforces groups/gyms**, CSRF-protected submission & standings requests, and zero-key **Gemini Web** prompts over a local WebSocket (`ws://127.0.0.1:8765/ws`).

1. Open `chrome://extensions` (Chrome) or `edge://extensions` (Edge).
2. Toggle **Developer mode** ON (top-right).
3. Click **Load unpacked** and select the `extension/` folder.
4. Open [https://codeforces.com](https://codeforces.com) (and [https://gemini.google.com](https://gemini.google.com) if using `gemini_web`).
5. Confirm the top-right Studio header pill turns green: **`● Extension connected`**.

---

## 2. Configuring AI Models & Credentials

Open **`Models`** (`Ctrl + M`) from the top navigation bar.

![System Models Studio](screenshots/07-system-models.png)

### Supported Protocols (9 Backends)

| Category | Protocol ID | Key Required? | Best For |
|---|---|---|---|
| **Browser Session** | `gemini_web` | No (Default) | Zero-setup generation using an open `gemini.google.com` tab |
| **Local AI CLIs** | `antigravity_cli`, `codex_cli`, `qoder_cli`, `opencode_cli` | No | High-context local coding CLI tools & large PDF contest splitting |
| **Google GenAI** | `genai_standard`, `genai_live`, `antigravity` | Yes (API Vault) | Fast streaming API execution, extended thinking, multi-key rotation |
| **Custom / OpenAI** | `openai_compatible` | Optional | Local Ollama/vLLM or any OpenAI-compatible `/v1/chat/completions` endpoint |

- **Multi-Key Vault (`Models` → `API Keys`):** Store multiple API keys per provider with automatic cooldown and failover when rate-limited (`429` / quota).
- **Test Connection:** Click **`Test`** on any model row (or **`Test Active Model`**) to open an interactive latency & streaming check dialog.

---

## 3. Stage 1 · Import (Codeforces Links & Contest PDFs)

Press `Ctrl + 1` to open **`1 · Import`**. Two intake modes are available at the top-right of the intake card:

### 3.1 Codeforces Link (`Codeforces Link`)

![Stage 1 — Codeforces Link Import](screenshots/01-import-codeforces.png)

Accepts any Codeforces URL or shorthand ID:
- **Standard Contest:** `1950` or `https://codeforces.com/contest/1950`
- **Gym Contest:** `105420` or `https://codeforces.com/gym/105420`
- **Private Group Contest:** `https://codeforces.com/group/<groupCode>/contest/<contestId>`
- **Single Problem:** `1950A` or `https://codeforces.com/contest/1950/problem/A`

Click **`Detect Source`** to inspect all problems, sample counts, and PDF attachments. From the queue below you can:
- Toggle which problems to include (`Select All` or per-row checkboxes).
- Click **`Dump & Run (N)`** to execute the full pipeline across all selected problems automatically.
- Click **`Open Workbench ->`** (or **`Workbench ->`** on a row) to inspect and run steps interactively.

### 3.2 Contest PDF Upload (`Upload PDFs (AI CLI)`)

![Stage 1 — Upload Contest PDFs](screenshots/02-import-pdf.png)

When preparing an offline contest where only a PDF problem set exists (no Codeforces HTML page):
1. Switch to **`Upload PDFs (AI CLI)`**.
2. Optionally enter a contest title (auto-detected from the PDF cover page if left blank) and choose an AI CLI / Model.
3. Click **`Add PDF(s)...`** to select either **one combined contest PDF** or **multiple per-problem PDFs**.
4. Click **`Extract Problems (AI)`**:
   - Studio extracts problem letters (`A`, `B`, …) and titles, splits the PDF pages per problem into `dumps/pdf_<slug>/<letter>/problem.pdf`, and creates ready-to-run Workbench flows.
   - In Workbench, PDF problems automatically run `Extract PDF` → `Detect Type` (inferring time/memory limits) → `Generate Solution` (synthesizing a reference C++ AC solution) before generating and verifying tests.

---

## 4. Stage 2 · Workbench (Contest Overview & 5-Branch Problem DAG)

Press `Ctrl + 2` to open **`2 · Workbench`**.

### 4.1 Contest / Gym Overview (`• Gym Overview`)

Click **`• Gym Overview`** at the top of the left problem rail to manage contest-wide operations:

![Stage 2 — Contest & Gym Overview](screenshots/03-workbench-overview.png)

- **`Dump Standings`:** Fetches official and virtual teams from Codeforces (automatically filtering out post-contest upsolvers).
- **`Virtual JSON (Wrong Times)`:** Fetches exact per-team submission timelines (`AC`, `WA`, `TLE` minute timestamps) via Codeforces participant history for realistic virtual replay on the live scoreboard.
- **`Completed Problems (x/total)`:** Tracks how many selected problems have finished verification.
- **`Build Contest`:** Packages all completed problems and standings directly into a PC² CDP.

### 4.2 Per-Problem 5-Branch Verification Pipeline

Select any problem (`A`, `B`, …) in the left rail to open its interactive workflow graph, step inspector, statement/scripts viewer, and **Agent Trace & Chat** pane:

![Stage 2 — 5-Branch Problem Pipeline & Agent Trace](screenshots/04-workbench-pipeline.png)

Every problem runs through a shared trunk before routing into one of **5 specialized verification branches**:

1. **Trunk (`Stage 1 — Statement & Setup`):**
   - `Fetch Statement` → `Save Files` → `Save Samples` → `Download Images` → (`Extract PDF` if PDF-only) → `Detect Type (AI)` → (`Dump Solutions` from CF or `Generate Solution (AI)` for PDFs).
2. **Branch Verification (`Stage 2`):**
   - **`standard` (including `float_tolerance`):** `Gen Tests (AI)` → `Run AC (PC^2)` → `Verify Outputs` → `Check WA` / `Check TLE` / `Check RE`. If any wrong submission unexpectedly passes all tests, the graph **automatically cycles back** via `update_generator` to synthesize stronger adversarial tests (up to `Max Repair Cycles`).
   - **`custom_checker`:** Synthesizes a CLICS exit-42 `custom_checker/checker.py` + test generator and verifies AC solutions return `42` while wrong solutions return `43`.
   - **`interactive`:** Synthesizes a CLICS exit-42 `interactive/validator.py` interactor + secret test inputs and verifies AC & WA/TLE/RE submissions inside the bidirectional interactive harness.
   - **`communication`:** Synthesizes a multi-pass communication runner (`communication/harness.py`) and verifies AC & wrong submissions.
   - **`output_only`:** Synthesizes output-only test cases and answer verifier (`output_only/checker.py`).
3. **Polygon Assets & Completion:**
   - **`Polygon Testlib (AI)`:** Generates C++17 `testlib.h` files in `polygon/` (`validator.cpp` for all problems, plus `interactor.cpp` for interactive or `checker.cpp` for custom checker / output-only) with `setTestCase(tc)` multi-test support.
   - **`Complete`:** Marks the problem verified and auto-syncs any saved Problem Library entry.

> **Tip:** Click any node in the graph (or **`Inspect`** in the Steps table) to view its outputs or re-run from that specific step without redoing earlier cached steps.

---

## 5. Stage 3A & 3B · PC² Contest Export & Live Standings

Press `Ctrl + 3` to open **`3 · Export`**.

![Stage 3 — PC² Contest Export & Saved Problem Library](screenshots/05-export-pc2.png)

1. **`3A · Saved Problem Library` (Left):**
   - Click **`Save Loaded Contest`** (or **`Scan Dumps Folder`**) to add verified problems to your persistent library (`problems_db/`).
   - You can also paste any single problem URL and click **`Add + Setup AI`** to dump, generate tests, verify, and save it in one shot.
   - Check the problems you want in your contest; only **`● Ready`** problems with verified inputs/outputs/validators are marked ready for PC².
2. **`3B · PC^2 Contest` (Right):**
   - Reorder contest slots (`A`, `B`, `C`, …) using `^` / `v`.
   - Set **Contest Name**, **Short Name**, **Duration** (`5:00:00`), **Teams**, and **Judges**.
   - Enable **`Include AC/WA submissions`** and **`Standings (index.php)`** (optionally pointing to `dumps/<id>/virtual_teams.json` so virtual teams appear alongside live onsite teams).
   - Click **`Build PC^2 CDP`** to write a complete CLICS/PC² Contest Data Package (`contest.yaml`, `problem.yaml`, `data/secret/`, `output_validators/`, `submissions/`, and `data/xsl/{official.xsl, index.php, Virtual.json}`).
   - Click **`Verify in PC^2 Server`** to run automated end-to-end submission checks inside PC².

### Serving the Live Scoreboard (`index.php`)

From the exported contest's `data/xsl/` (or your PC² HTML scoreboard directory where PC² writes `standings.xml`):

```bash
php -S 0.0.0.0:8080
```

Open `http://localhost:8080` in any browser to view the live ICPC-style standings with automatic virtual-team merging and freeze support (powered by the custom [PC² v9.11build-6262](https://github.com/AbdoSleem552/pc2v9/releases/tag/v9.11build-6262) build, installable in one click under **`Settings`**).

---

## 6. Stage 3B · Codeforces Polygon Export & Signed API Upload

Switch `3B · Export & Publish` to the **`Polygon`** sub-tab:

![Stage 3B — Codeforces Polygon Export & API Push](screenshots/06-export-polygon.png)

1. **Select Target Problem(s):** Check one or more problems in `3A` (notice the teal readiness line confirms detected C++ `testlib.h` files, e.g., `Permutation Secrets [interactor.cpp, validator.cpp]`).
2. **API Credentials:** Generate an API key & secret in Polygon (**`Settings` → `API keys`**), paste them into **Polygon API Key** and **Polygon API Secret**, and click **`Save Keys`**.
3. **Options:**
   - **Problem Name (optional):** Custom Polygon short slug / title (auto-generated from the problem title if blank).
   - **Problem ID (optional):** Leave blank to create a **new** Polygon problem. To update an **existing** Polygon problem, enter its numeric Polygon ID (Studio refuses to silently overwrite an existing problem when Problem ID is blank).
   - **Verify solutions / Full package / Wait for build:** Controls `problem.buildPackage` flags and optional build polling.
   - **Add `'codeforces'` manager (`READ` / `WRITE`):** Grants user `codeforces` direct access via `problem.setAccess` so the problem can be imported immediately into Codeforces Mashups, Groups, or Gyms.
4. **Actions:**
   - **`Export Polygon Folder`:** Writes a self-contained local folder (`polygon_exports/<name>/`) with Polygon-compliant LaTeX statements (`$$$...$$$` → `$...$`, `` ``quotes'' ``, `---` dashes), secret tests (plus `testInputForStatements` / `testOutputForStatements` transcripts for interactive problems), auto-generated `VALID`/`INVALID` validator tests, `MA`/`OK`/`RJ`-tagged solutions, and `problem.json`.
   - **`Dry Run`:** Lists every planned signed Polygon API call without touching the network.
   - **`Push to Polygon`:** Executes the signed SHA-512 upload, clears old testsets cleanly when updating an existing Problem ID, commits the working copy, sets `codeforces` access, and triggers package building.

---

## 7. Command-Line Interface (CLI) Reference

```bash
# Launch desktop GUI (default)
python -m python_app

# Run headless WebSocket/HTTP bridge server or interactive prompt
python -m python_app serve --host 127.0.0.1 --port 8765
python -m python_app -i

# AI & PC^2 single-step pipeline commands
python -m python_app detect-type dumps/105420/A
python -m python_app generate-tests dumps/105420/A
python -m python_app run-ac dumps/105420/A --max-ac 4
python -m python_app verify-outputs dumps/105420/A --eps 1e-6
python -m python_app check-wa dumps/105420/A
python -m python_app update-generator dumps/105420/A

# Export to Codeforces Polygon (local folder, dry-run, or live signed API push)
python -m python_app export-polygon dumps/105420/B --dry-run
python -m python_app export-polygon dumps/105420/B --push --name permutation-secrets --grant-codeforces READ --wait
python -m python_app export-polygon dumps/105420/B --push --problem-id 1613490 --grant-codeforces READ

# Standalone PC^2 CDP & runner CLI
python -m pc2_bridge --help
```

---

## 8. Troubleshooting & FAQ

- **Header says `Extension offline`:**
  Ensure the unpacked extension from `extension/` is enabled in `chrome://extensions` and at least one `https://codeforces.com` tab is open.
- **PC² path not detected or missing launcher scripts:**
  Open **`Settings`** (`Ctrl + ,`) → **`PC^2 Judge Engine & Auto-Repair`** and click **`Install Custom PC^2 (v9.11build-6262)`** (or point `PC^2 Directory` to your installation root containing `bin/pc2server` or `bin/pc2submit`).
- **Polygon error `Polygon problem '<name>' already exists (Problem ID: <id>)`:**
  By design, Studio protects existing Polygon problems from accidental overwrites when `Problem ID` is empty. Paste `<id>` into **Problem ID** to update that problem, or enter a new **Problem Name**.
- **Interactive problem statement images on Polygon:**
  Polygon's HTTP API only accepts text statement sections; any downloaded `images/` are copied into `polygon_exports/<name>/images/` for quick drag-and-drop upload in Polygon's Statement Files panel.
