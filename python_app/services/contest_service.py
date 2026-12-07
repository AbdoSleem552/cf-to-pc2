"""Backend contest filesystem seeding and Problem DB export helpers."""

from __future__ import annotations

import json
from pathlib import Path

from ..cf_parser import DetectedContest, DetectedProblem
from ..dumper import ContestDumper, ProblemFlowState
from ..problem_db import ProblemDatabase, ProblemDBEntry


def ensure_problem_dir_seeded(
    contest: DetectedContest,
    prob: DetectedProblem,
    flow: ProblemFlowState,
    dumper: ContestDumper,
    output_root: Path,
) -> Path:
    """Create `<contest_dir>/<index>/` and seed `problem.json` and `statement.md` if absent."""
    prob_dir = flow.output_dir or (
        dumper.contest_output_dir(contest, output_root) / prob.index
    )
    prob_dir.mkdir(parents=True, exist_ok=True)
    flow.output_dir = prob_dir

    if not (prob_dir / "problem.json").is_file():
        (prob_dir / "problem.json").write_text(
            json.dumps(prob.to_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        if "problem.json" not in flow.saved_files:
            flow.saved_files.append("problem.json")
    if prob.statement_text and not (prob_dir / "statement.md").is_file():
        (prob_dir / "statement.md").write_text(prob.statement_text, encoding="utf-8")
        if "statement.md" not in flow.saved_files:
            flow.saved_files.append("statement.md")
    return prob_dir


def save_contest_problems_to_db(
    contest: DetectedContest,
    problem_flows: dict[str, ProblemFlowState],
    dumper: ContestDumper,
    output_root: Path,
    problem_db: ProblemDatabase,
    *,
    selected_indices: set[str],
    active_index: str | None = None,
    use_selected_only: bool = True,
) -> list[ProblemDBEntry]:
    """Persist selected or active contest problems into `ProblemDatabase`."""
    if use_selected_only and selected_indices:
        indices = [p.index for p in contest.problems if p.index in selected_indices]
    elif active_index:
        indices = [active_index]
    elif selected_indices:
        indices = [p.index for p in contest.problems if p.index in selected_indices]
    else:
        indices = [contest.problems[0].index] if contest.problems else []

    saved: list[ProblemDBEntry] = []
    for idx in indices:
        prob = next((p for p in contest.problems if p.index == idx), None)
        flow = problem_flows.get(idx)
        if prob is None or flow is None:
            continue
        prob_dir = ensure_problem_dir_seeded(contest, prob, flow, dumper, output_root)
        saved.append(
            problem_db.add_from_problem_dir(
                prob_dir,
                source_url=prob.url,
                title_override=prob.name,
            )
        )
    return saved
