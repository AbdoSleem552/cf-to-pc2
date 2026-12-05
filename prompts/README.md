# AI Prompts Directory

This folder stores reusable instruction prompts loaded by the Antigravity Python SDK integration ([ai_agent.py](../python_app/ai_agent.py)).

## Available Prompts

- [detect_problem_type.md](detect_problem_type.md) — Classifies a dumped Codeforces problem (`interactive`, `custom_checker`, `float_tolerance`, `standard`, etc.), checks multi-test format, I/O mode, and outputs structured JSON (`problem_type.json`).
- [generate_tests_standard.md](generate_tests_standard.md) — Analyzes failure corner cases for a **standard** problem, generates a Python `generator.py` script covering small/edge/adversarial/large stress tests, and runs it to populate `inputs/*.in`.
- [update_generator.md](update_generator.md) — Graph-cycle prompt triggered when a `WA`/`TLE`/`RE` solution passes tests; takes the existing `generator.py` plus escaping solution source(s) and updates `generator.py` with targeted hack cases.
- [interactive_validator.md](interactive_validator.md) — Interactive problem prompt that emits both a test `generator.py` (`inputs/*.in`) and a PC²/CLICS interactive `validator.py` (with `stdout` flushing, `judgemessage.txt`, and exit codes `42` for AC / `43` for WA), supporting validator testing & repair against both `AC` and `WA`/`TLE`/`RE` solutions.
- [problem_chat.md](problem_chat.md) — Interactive Agent Chat workspace assistant prompt for free-form Q&A, debugging test generators, inspecting PC² results, and reviewing solutions.

## Usage

Put your API key in [config.json](../config.json) (gitignored):

```json
{
  "gemini_api_key": "YOUR_API_KEY",
  "gemini_model": "gemini-4-hydrogen"
}
```

Or set `$env:GEMINI_API_KEY` in PowerShell as an environment variable.

Run problem type detection on any dumped problem folder:

```powershell
python -m python_app detect-type dumps/106733/A
```

Or run the standalone SDK example:

```powershell
python examples/detect_problem_type_ai.py dumps/106733/A
```

## Adding New Prompts

Add any new `.md` file in `prompts/` (for example `generate_tests.md` or `write_checker.md`) and load it with:

```python
from python_app.ai_agent import load_prompt, run_prompt_with_agent

instructions = load_prompt("detect_problem_type")
```
