# AI Prompts Directory

This folder stores reusable instruction prompts loaded by `ai_bridge.load_prompt` and executed via `python_app.ai` ([generation.py](../python_app/ai/generation.py)).

## Available Prompts

- [detect_problem_type.md](detect_problem_type.md) — Classifies a dumped Codeforces problem (`interactive`, `custom_checker`, `float_tolerance`, `communication`, `output_only`, `pdf_only`, `standard`), checks multi-test format, I/O mode, and outputs structured JSON (`problem_type.json`).
- [extract_pdf_statement.md](extract_pdf_statement.md) — Extracts structured `statement.md`, `samples/`, and refreshed `problem_type.json` from PDF-only contest attachments (`attachments/*.pdf`).
- [generate_tests_standard.md](generate_tests_standard.md) — Analyzes failure corner cases for a **standard** problem, generates a Python `generator.py` script covering small/edge/adversarial/large stress tests, and runs it to populate `inputs/*.in`.
- [update_generator.md](update_generator.md) — Graph-cycle prompt triggered when a `WA`/`TLE`/`RE` solution passes tests; takes the existing `generator.py` plus escaping solution source(s) and updates `generator.py` with targeted hack cases.
- [custom_checker.md](custom_checker.md) — Special Judge / multiple-valid-answers (`custom_checker` / `any_valid_answer`) prompt emitting `generator.py` + CLICS `checker.py` (`42=AC`, `43=WA`).
- [interactive_validator.md](interactive_validator.md) — Interactive problem prompt that emits both a test `generator.py` (`inputs/*.in`) and a PC²/CLICS interactive `validator.py` (with `stdout` flushing, `judgemessage.txt`, and exit codes `42` for AC / `43` for WA), supporting validator testing & repair against both `AC` and `WA`/`TLE`/`RE` solutions.
- [communication_runner.md](communication_runner.md) — Two-run / multi-pass communication problem prompt emitting `generator.py` + `harness.py` (`42=AC`, `43=WA`).
- [output_only.md](output_only.md) — Fixed-input output-only problem prompt emitting `extractor.py` + CLICS `checker.py` (`42=AC`, `43=WA`).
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
from python_app.ai import load_prompt, run_prompt_with_agent

instructions = load_prompt("detect_problem_type")
```
