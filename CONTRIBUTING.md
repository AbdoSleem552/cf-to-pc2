# Contributing to CF → PC² Studio

Thank you for helping make **CF → PC² Studio** easier to use and extend! This guide covers local setup, repository architecture boundaries, quality checks, and common contribution workflows.

---

## 1. Prerequisites & Setup

- **Python:** 3.11+ (3.13 recommended)
- **Node.js:** 20+ (used for Chromium Manifest V3 extension unit tests)
- **Optional:** Java JDK/JRE + PC² 9.x installation (only needed when running live PC² judge integration commands locally; all unit tests mock PC² cleanly)

Clone the repository and install runtime + development dependencies:

```bash
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# Linux / macOS:
# source .venv/bin/activate

python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
```

Or install as an editable package with dev extras:

```bash
python -m pip install -e ".[google,dev]"
```

---

## 2. Running Locally

| Task | Command |
|---|---|
| Launch the Dear PyGui desktop studio | `python -m python_app` |
| Run the headless WebSocket/HTTP bridge server | `python -m python_app serve` |
| Open interactive bridge REPL | `python -m python_app -i` |
| Standalone PC² CDP / runner CLI | `python -m pc2_bridge --help` |

To test with the browser extension:
1. Open `chrome://extensions` (or `edge://extensions`) and enable **Developer mode**.
2. Click **Load unpacked** and select the `extension/` folder.
3. Open `https://codeforces.com` (and `https://gemini.google.com` if using the default zero-key `gemini_web` backend).

---

## 3. Architecture & Layer Rules

The repository is organized into three standalone Python packages plus the browser extension:

- **`ai_bridge/`** — Standalone AI protocol layer (`ModelBackend` interface, registry, prompt builders, extractors, and `protocols/`). Must **never** import `python_app`.
- **`pc2_bridge/`** — Standalone PC² Contest Data Package (CDP) builder, CLICS validator JAR bridge, and execution engine. Must **never** import `python_app`.
- **`python_app/`** — Layered desktop studio, Codeforces bridge, workflow DAG engine, and CLI:
  `ui` → `studio` → `services` → domain (`pipeline`, `ai`, `verifier`, `library`, `cf`) → `bridge` → `core`.

**Golden rule:** Lower layers never import higher layers. This invariant is enforced automatically in CI by [`tests/pipeline/test_architecture_layers.py`](tests/pipeline/test_architecture_layers.py).

For step-by-step recipes (*adding an AI protocol*, *adding a pipeline step*, *adding a UI page or widget*), see **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**.

---

## 4. Quality Gates (Run Before Every PR)

Every pull request must pass all four checks with zero warnings/errors:

```bash
# 1. Lint & import sorting
python -m ruff check ai_bridge python_app pc2_bridge scripts tests examples

# 2. Static type checking
python -m mypy

# 3. Chrome extension unit tests
node --test tests/extension/test_extension_utils.js

# 4. Full Python & headless Dear PyGui test suite
python -m pytest -v
```

### Test Suite Layout (`tests/`)

| Folder | Coverage |
|---|---|
| `tests/ai/` | Prompt templates, model profiles, API key vault, Live WS, CLI & web backends, quota retries |
| `tests/bridge/` | WebSocket/HTTP extension bridge server, sync client, Codeforces status/source dumper & rate-limit pacing |
| `tests/pipeline/` | DAG execution, repair cycles, 5-branch routing, step caching, and AST layer-boundary invariants |
| `tests/pc2/` | PC² CDP generation, CLICS validators, output comparison (`EPS` float tolerance), verdict checks |
| `tests/library/` | Saved Problem Library (`ProblemDatabase`) and multi-problem contest export |
| `tests/ui/` | Headless Dear PyGui Studio views, callbacks, node graph, HiDPI scaling, confirm modals, notifications & shortcuts |
| `tests/extension/` | Node.js tests for Manifest V3 extension URL validation, CSRF injection, and fetch encoding |

---

## 5. Coding Conventions

- **Formatting & style:** 4-space indentation for Python, 2-space for JS/JSON/CSS/HTML/YAML (configured in `.editorconfig`), `from __future__ import annotations` in new Python modules, explicit `__all__` on public modules.
- **No secrets in git:** Never commit API keys or personal `config.json` files (`config.json` is git-ignored; update `config.example.json` when adding new config fields with safe defaults).
- **UI responsiveness:** Long-running I/O, AI calls, and PC² runs belong in `services/` or domain coroutines dispatched via `StudioController.runtime.submit(...)` — never block the Dear PyGui render thread.
- **Destructive UI actions:** Always route deletions and cache clears through `ConfirmDialog.ask(...)` from `python_app/ui/widgets.py`.
