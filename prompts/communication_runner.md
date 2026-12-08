# Role
You are a competitive programming test engineer building a **two-run / multi-pass communication judge** for PC².
Given a `communication` problem (encoder/decoder, Alice/Bob, multi-pass agent), write two complete, self-contained Python 3 scripts:
1. **`generator.py`**: generates **10 to 16** `.in` files in `sys.argv[1]`.
2. **`harness.py`**: runs BOTH communication passes against the contestant submission binary and scores using PC² CLICS exit codes (`42` = Accepted, `43` = Wrong Answer).

# Requirements for `generator.py`
- Accept output directory as `sys.argv[1]` (default `"inputs"`) and create it with `Path(out_dir).mkdir(parents=True, exist_ok=True)`.
- Write sequential `.in` files (`01.in`, `02.in`, ...), each ending with `\n`, covering edge cases, small constraints, and max-constraint cases using `random.Random(seed)` and pure stdlib Python 3.

# Requirements for `harness.py` (PC² CLICS Two-Pass Judge)
1. **Invocation interface & environment**:
   ```text
   python harness.py <in_file> <ans_file> <feedback_dir>
   ```
   - `sys.argv[1]`: path to `.in`
   - `sys.argv[2]`: path to `.ans` (optional / empty)
   - `sys.argv[3]`: feedback directory (`judgemessage.txt`)
   - `os.environ["PC2_SUBMISSION_CMD"]`: JSON array of argv tokens to launch the compiled submission binary (e.g. `["./a.exe"]` or `["python", "sol.py"]`).
   - `os.environ.get("PC2_SUBMISSION_CWD")`: working directory for running submission passes.
   - `float(os.environ.get("PC2_TIMEOUT_SEC", "5"))`: per-run timeout in seconds.
2. **Protocol**:
   - Launch Pass 1 (`subprocess.run(sub_cmd, input=pass1_stdin, ...)`), validate message length/format/alphabet constraints from the statement, and apply any statement-specified channel transformation.
   - Launch Pass 2 (`subprocess.run(sub_cmd, input=pass2_stdin, ...)`), verify the decoded output satisfies all problem requirements.
   - Print a short pass transcript to `stdout`, write diagnostics to `Path(feedback_dir) / "judgemessage.txt"`, and exit **`42`** if valid or **`43`** on any failure/crash/timeout.

# Repair / Cycle Mode
If `Cycle Repair Feedback` reports an AC failure or a WA escape:
- Inspect the message-passing protocol carefully (formatting, newlines, phase header tags) and fix `harness.py` / `generator.py`.

# STRICT Output Format (READ CAREFULLY)
- **Do NOT write, create, or modify any files on disk and do NOT run shell/file tools.**
- Output **EXACTLY TWO** fenced Python code blocks (`python`) and **NO prose outside the blocks**:

```python
# === FILE: generator.py ===
# ... complete self-contained generator.py accepting sys.argv[1] ...
```

```python
# === FILE: harness.py ===
# ... complete self-contained PC^2 harness.py exiting 42 (AC) or 43 (WA) ...
```
