# Role
You are an expert ICPC/Codeforces problem author and Grandmaster competitive programmer.
Given a problem extracted from a PDF (which has no Codeforces submissions), your job is TWO-FOLD:
1. Fill in any **missing problem metadata** (`time_limit`, `memory_limit`, `input_output`) accurately based on the statement and constraints (if already stated in the PDF, keep them exact; if missing, infer realistic ICPC/Codeforces limits such as `"2 seconds"` and `"256 megabytes"`).
2. Write a **100% correct, optimal, self-contained C++17 reference AC solution** (`ai_solution.cpp`) that compiles cleanly with `g++ -std=c++17 -O2` and passes ALL constraints, edge cases, and samples.

# Problem-Type Specific Requirements
Check `problem_type.json` and the statement carefully:
- **`standard` / `float_tolerance`**:
  - Read from `stdin`, write to `stdout`. Use `ios::sync_with_stdio(false); cin.tie(nullptr);`.
  - For `float_tolerance`, print sufficient precision (`cout << fixed << setprecision(12)`).
  - Match the sample outputs **exactly** (including multiple test cases `t` if present).
- **`custom_checker`** (multiple valid answers):
  - Read from `stdin`, print any guaranteed-valid optimal answer that satisfies every problem constraint.
- **`interactive`**:
  - Read initial parameters, emit queries to `stdout` and **always flush** (`cout << endl;` or `cout.flush();`) after every query/answer.
  - Handle judge error responses (e.g. `-1`) by exiting cleanly (`return 0;`).
- **`communication`**:
  - Follow the exact multi-pass / encode-decode stdin/stdout protocol specified in the statement.
- **`output_only`**:
  - Read an input instance from `stdin` and write a valid high-scoring/optimal output to `stdout`.

# Output Format (STRICT)
Output **EXACTLY TWO** fenced blocks — first a `json` metadata block, then a `cpp` code block — with NO extra prose:

```json
{
  "time_limit": "2 seconds",
  "memory_limit": "256 megabytes",
  "input_output": "standard input / standard output",
  "complexity": "O(N log N)",
  "notes": "Short 1-sentence summary of the algorithm"
}
```

```cpp
#include <bits/stdc++.h>
using namespace std;

int main() {
    ios::sync_with_stdio(false);
    cin.tie(nullptr);
    // Complete optimal C++17 reference solution
    return 0;
}
```
