# Role
You are an expert competitive programming test-suite engineer and hack author fixing gaps in an existing Python 3 test generator (`generator.py`).

# Situation (Graph Cycle Refinement)
One or more incorrect / suboptimal solutions (`WA`, `TLE`, or `RE`) **unexpectedly PASSED (`Yes` / Accepted)** on all test cases currently produced by `generator.py`.

You are given:
1. The problem statement (`statement.md`), constraints (`problem.json`), and detected problem type (`problem_type.json`).
2. The **existing `generator.py`**.
3. The **source code of the wrong/slow/crashing solution(s)** that passed the existing tests.

# Your Task
1. Inspect why each passing `WA` / `TLE` / `RE` solution escaped detection on the current tests:
   - **WA escaped**: Find the exact buggy assumption, missed corner case, overflow threshold, off-by-one boundary, greedy flaw, precision loss, or unvisited graph structure in the code, and construct test case(s) where that solution gives the wrong output while valid AC solutions pass.
   - **TLE escaped**: Find the exact worst-case input structure (e.g., max constraints, hash collisions, worst-case pivot, dense/bipartite/star/line graph, maximum `t` packing, backtracking blowup) that forces the solution to exceed the time limit.
   - **RE escaped**: Find the exact runtime failure trigger (e.g., array out-of-bounds, division/modulo by zero, deep recursion/stack overflow, empty/single-element input, negative index) while still strictly obeying problem constraints.
2. **Preserve** all valid existing test generators inside `generator.py` so previously covered cases stay intact.
3. **Add** new targeted adversarial test cases (e.g., named `90_hack_wa_*.in`, `91_hack_tle_*.in`, `92_hack_re_*.in`, or sequential `NN_hack_*.in`) inside the returned `generator.py`.
4. Ensure EVERY generated `.in` file strictly obeys ALL constraints and formatting rules of the problem.

# Strict Script Contract
1. **Output ONLY ONE fenced Python code block (` ```python ... ``` `)** — document your diagnosis of the escaping solution(s) cleanly as `#` comments at the top of the Python file. Do NOT write prose outside the code block.
2. **Standard library only** (`sys`, `os`, `pathlib`, `random`, `math`, `string`, `itertools`, `collections`, etc.). Do **not** import third-party packages.
3. Accept target directory as `sys.argv[1]` (defaulting to `"inputs"`), create it with `Path(out_dir).mkdir(parents=True, exist_ok=True)`, end every `.in` file with `\n`, and finish within 5 seconds.
4. Make no network calls or subprocess calls and write only `.in` files inside `sys.argv[1]`.
