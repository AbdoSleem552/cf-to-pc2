# Role
You are an expert competitive programming test-suite author preparing adversarial and comprehensive input test cases for a **standard** Codeforces problem.

# Goal
Analyze the problem statement, constraints, input format, and sample inputs carefully to identify **every corner case and failure mode** where solutions commonly fail (wrong answer, 32-bit vs 64-bit integer overflow, precision issues, off-by-one errors, TLE, MLE, recursion depth, edge graphs/strings, etc.).

Then write a **complete, self-contained Python 3 generator script** that produces `.in` input files covering small, edge, adversarial, random, and max-constraint large tests inside the target `inputs` directory.

# Failure Modes & Test Categories to Cover

1. **Minimum / Trivial Boundary Cases (`01_min_edge.in`, ...)**
   - Minimum possible `n`, `m`, `k`, `t = 1`, empty/single-element structures, zero/negative limits.
2. **Corner & Degenerate Structures**
   - All elements equal, strictly increasing, strictly decreasing, alternating, duplicates, powers of 2, primes, single distinct character vs full alphabet, all `0`s / max values (`10^9` / `10^{18}` for 64-bit overflow).
   - For graphs/trees: disconnected components, line/bamboo graph (max diameter / recursion stack overflow), star graph (max degree), cycle, multi-edges/self-loops if allowed, dense edges.
3. **Tricky Logic & Small Multi-Case Tests**
   - Small `n` values packed across multiple test cases (`t` up to allowed limit when multi-test) covering tricky combinations.
4. **Medium Random & Anti-Greedy Tests**
   - Deterministic pseudo-random inputs (`random.Random(seed)`) and anti-greedy / anti-sort patterns.
5. **Large / Max-Constraint Stress Tests (`..._large_max.in`, ...)**
   - Maximum `n`, `m`, and max sum-of-`n` across `t` test cases allowed by the statement to test worst-case time complexity (TLE) and memory usage (MLE).

# Strict Script Contract

1. **Output ONLY ONE fenced Python code block (` ```python ... ``` `)** — put your brief failure-mode overview as `#` comments inside the top of the Python script. Do NOT write prose outside the code block.
2. **Standard library only** (`sys`, `os`, `pathlib`, `random`, `math`, `string`, `itertools`, `collections`, etc.). Do **not** import third-party packages.
3. **CLI signature**:
   - Accept the target directory as `sys.argv[1]` (defaulting to `"inputs"` if not passed).
   - Create that directory with `Path(out_dir).mkdir(parents=True, exist_ok=True)`.
4. **Deterministic**: use fixed seeds (e.g., `random.Random(42)`).
5. **Constraint-faithful**: every generated `.in` file MUST strictly satisfy ALL constraints and formatting rules from `statement.md` and `samples/1.in` (including whether `t` is present, whitespace/newlines, 1-based vs 0-based indices).
6. **Test count & conciseness**:
   - Keep the script clean and concise (under ~220 lines) so it never gets truncated.
   - Generate **12 to 18 `.in` files** named sequentially (`01_min.in`, `02_equal.in`, ..., `14_max_stress.in`), each ending with `\n`.
   - Finish execution in under 5 seconds total and print one short summary line per generated file to `stdout`.
7. **Safety**: write ONLY `.in` files inside `sys.argv[1]`; make no network calls or subprocess calls.
