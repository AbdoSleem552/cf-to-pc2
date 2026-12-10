from __future__ import annotations

import contextlib
import datetime as dt
import json
import shutil
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pc2_bridge.cdp import (
    ContestProblemSpec,
    build_multi_problem_cdp,
    sanitize_cdp_short_name,
)

from ..cf import (
    ParsedTarget,
    extract_standings_teams,
    load_cached_contest_standings,
    parse_contest_input,
    remap_virtual_teams_for_slots,
    sanitize_filename,
)
from ..verifier.specs import parse_epsilon, parse_time_limit_seconds

if TYPE_CHECKING:
    from ..pipeline import ContestDumper, DumpOptions, PipelineStep, ProblemFlowState

_DB_INDEX_FILENAME = "db.json"
_ENTRY_META_FILENAME = "db_entry.json"

_TOP_LEVEL_FILES = (
    "problem.json",
    "problem_type.json",
    "statement.md",
    "statement.html",
    "generator.py",
    "validator.py",
)

_COPY_DIRS = (
    "inputs",
    "samples",
    "solutions",
    "images",
    "polygon",
)

_SCRIPT_SUBDIRS = (
    "custom_checker",
    "interactive",
    "communication",
    "output_only",
)

_SKIP_TRANSIENT_SUBDIRS = frozenset({"cdp", "ac_runs", "wrong_runs"})


def _read_json_dict(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _resolve_validator_relpath(prob_dir: Path, problem_type: str) -> str:
    candidates_by_type: dict[str, tuple[str, ...]] = {
        "interactive": ("interactive/validator.py", "validator.py"),
        "custom_checker": ("custom_checker/checker.py", "validator.py"),
        "communication": ("communication/harness.py",),
        "output_only": ("output_only/extractor.py", "custom_checker/checker.py"),
    }
    for rel in candidates_by_type.get(problem_type, ()):
        if (prob_dir / rel).is_file():
            return rel
    return ""


def _infer_entry_id(
    source_url: str,
    title: str,
    source_dir: Path,
    prob_json: dict[str, Any],
) -> tuple[str, ParsedTarget | None]:
    target: ParsedTarget | None = None
    if source_url:
        with contextlib.suppress(ValueError):
            target = parse_contest_input(source_url)
    if target is not None:
        idx = (
            target.problem_index
            or str(prob_json.get("index") or "").strip()
            or sanitize_filename(title, "P")
        )
        if target.kind == "group" and target.group_id:
            raw_id = f"cf_group_{target.group_id}_{target.contest_id}_{idx}"
        else:
            raw_id = f"cf_{target.kind}_{target.contest_id}_{idx}"
        return sanitize_filename(raw_id, "problem"), target

    prob_idx = str(prob_json.get("index") or "").strip()
    parent_hint = source_dir.parent.name if source_dir.parent else ""
    fallback_slug = sanitize_filename(
        f"{parent_hint}_{prob_idx}_{title}" if title else source_dir.name,
        "problem",
    )
    return f"local_{fallback_slug}".lower(), None


@dataclass
class ProblemDBEntry:
    """Self-contained persisted problem record ready for multi-problem PC^2 contest export."""

    id: str
    title: str
    source_url: str = ""
    contest_id: int | None = None
    problem_index: str = ""
    kind: str = "contest"
    group_id: str | None = None
    problem_type: str = "standard"
    checker_type: str = ""
    float_epsilon: float | None = None
    time_limit_sec: int = 5
    memory_limit: str = ""
    tags: list[str] = field(default_factory=list)
    rating: int | None = None
    testcase_count: int = 0
    has_ans_count: int = 0
    validator_relpath: str = ""
    has_solutions: dict[str, int] = field(default_factory=dict)
    pc2_ready: bool = False
    readiness_note: str = ""
    folder_name: str = ""
    added_at: str = ""
    updated_at: str = ""

    def entry_dir(self, db_dir: Path) -> Path:
        return db_dir / (self.folder_name or self.id)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ProblemDBEntry:
        raw_eps = raw.get("float_epsilon")
        eps_val: float | None = None
        if raw_eps not in (None, ""):
            with contextlib.suppress(TypeError, ValueError):
                eps_val = float(raw_eps)
        raw_sols = raw.get("has_solutions")
        sol_counts = (
            {str(k): int(v) for k, v in raw_sols.items()}
            if isinstance(raw_sols, dict)
            else {}
        )
        raw_cid = raw.get("contest_id")
        cid = int(raw_cid) if isinstance(raw_cid, int) else None
        raw_rating = raw.get("rating")
        rating = int(raw_rating) if isinstance(raw_rating, int) else None
        return cls(
            id=str(raw.get("id") or "").strip(),
            title=str(raw.get("title") or "").strip() or "Untitled Problem",
            source_url=str(raw.get("source_url") or "").strip(),
            contest_id=cid,
            problem_index=str(raw.get("problem_index") or "").strip(),
            kind=str(raw.get("kind") or "contest").strip(),
            group_id=str(raw["group_id"]).strip() if raw.get("group_id") else None,
            problem_type=str(raw.get("problem_type") or "standard").strip(),
            checker_type=str(raw.get("checker_type") or "").strip(),
            float_epsilon=eps_val,
            time_limit_sec=max(1, int(raw.get("time_limit_sec") or 5)),
            memory_limit=str(raw.get("memory_limit") or "").strip(),
            tags=[str(t) for t in (raw.get("tags") or [])],
            rating=rating,
            testcase_count=max(0, int(raw.get("testcase_count") or 0)),
            has_ans_count=max(0, int(raw.get("has_ans_count") or 0)),
            validator_relpath=str(raw.get("validator_relpath") or "").strip(),
            has_solutions=sol_counts,
            pc2_ready=bool(raw.get("pc2_ready", False)),
            readiness_note=str(raw.get("readiness_note") or "").strip(),
            folder_name=str(raw.get("folder_name") or raw.get("id") or "").strip(),
            added_at=str(raw.get("added_at") or "").strip(),
            updated_at=str(raw.get("updated_at") or "").strip(),
        )

    def to_contest_problem_spec(self, db_dir: Path, letter: str) -> ContestProblemSpec:
        pdir = self.entry_dir(db_dir)
        inputs_dir = pdir / "inputs"
        samples_dir = pdir / "samples"
        solutions_dir = pdir / "solutions"
        stmt_md = pdir / "statement.md"
        val_path = (pdir / self.validator_relpath) if self.validator_relpath else None
        if val_path is not None and not val_path.is_file():
            val_path = None

        exec_mode = self.problem_type
        if exec_mode == "pdf_only":
            exec_mode = "custom_checker" if val_path is not None else "standard"
        validation_mode = "custom interactive" if exec_mode == "interactive" else "custom"
        allow_missing = exec_mode not in {"standard", "float_tolerance"}

        display_name = self.title or f"Problem {letter}"
        short = sanitize_cdp_short_name(
            f"{letter}_{self.problem_index}_{display_name}"
            if self.problem_index
            else f"{letter}_{display_name}",
            f"prob_{letter.lower()}",
        )
        return ContestProblemSpec(
            letter=letter,
            name=display_name,
            short_name=short,
            testcases_dir=inputs_dir,
            samples_dir=samples_dir if samples_dir.is_dir() else None,
            validator_path=val_path,
            execution_mode=exec_mode,
            validation_mode=validation_mode,
            timeout_sec=max(1, int(self.time_limit_sec)),
            float_epsilon=self.float_epsilon,
            read_from_stdin=(exec_mode != "output_only"),
            allow_missing_ans=allow_missing,
            source_url=self.source_url,
            statement_md_path=stmt_md if stmt_md.is_file() else None,
            submissions_dir=solutions_dir if solutions_dir.is_dir() else None,
        )


def inspect_problem_dir_for_db(
    prob_dir: Path,
    *,
    source_url: str = "",
    title_override: str = "",
) -> ProblemDBEntry:
    """Build an up-to-date `ProblemDBEntry` describing `prob_dir` and its PC^2 readiness."""
    prob_json = _read_json_dict(prob_dir / "problem.json")
    ptype_json = _read_json_dict(prob_dir / "problem_type.json")

    raw_url = (source_url or str(prob_json.get("url") or "")).strip()
    title = (
        title_override
        or str(ptype_json.get("problem_name") or "")
        or str(prob_json.get("name") or "")
        or prob_dir.name
    ).strip()

    entry_id, parsed_target = _infer_entry_id(raw_url, title, prob_dir, prob_json)

    raw_ptype = str(ptype_json.get("problem_type") or "standard").strip().lower()
    checker_type = str(ptype_json.get("checker_type") or "").strip().lower()
    if ptype_json.get("is_interactive"):
        raw_ptype = "interactive"
    elif raw_ptype == "standard" and checker_type == "float_tolerance":
        raw_ptype = "float_tolerance"

    eps_val = parse_epsilon(ptype_json.get("float_epsilon"))
    if raw_ptype == "float_tolerance" and eps_val is None:
        eps_val = 1e-6

    val_rel = _resolve_validator_relpath(prob_dir, raw_ptype)
    if not val_rel and raw_ptype == "pdf_only":
        val_rel = _resolve_validator_relpath(prob_dir, "custom_checker")

    inputs_dir = prob_dir / "inputs"
    in_files = sorted(inputs_dir.glob("*.in")) if inputs_dir.is_dir() else []
    ans_count = sum(1 for f in in_files if f.with_suffix(".ans").is_file())

    sol_counts: dict[str, int] = {}
    sol_root = prob_dir / "solutions"
    if sol_root.is_dir():
        for bucket in ("AC", "WA", "TLE", "RE"):
            bdir = sol_root / bucket
            if bdir.is_dir():
                cnt = sum(1 for p in bdir.iterdir() if p.is_file())
                if cnt > 0:
                    sol_counts[bucket] = cnt

    tl_sec = parse_time_limit_seconds(prob_dir, default_sec=2, add_margin=False)

    pc2_ready = False
    note = ""
    if not in_files:
        note = "Missing generated tests in inputs/"
    elif raw_ptype in {"standard", "float_tolerance"} and ans_count < len(in_files):
        note = f"Missing .ans outputs ({ans_count}/{len(in_files)}) — run Verify Outputs first"
    elif raw_ptype in {"custom_checker", "interactive", "communication", "output_only"} and not val_rel:
        note = f"Missing {raw_ptype} judge/checker script"
    else:
        pc2_ready = True
        if val_rel:
            note = f"Ready ({raw_ptype}, {len(in_files)} tests, {val_rel})"
        else:
            note = f"Ready ({raw_ptype}, {len(in_files)} test pairs)"

    now_iso = dt.datetime.now().astimezone().isoformat()
    return ProblemDBEntry(
        id=entry_id,
        title=title,
        source_url=raw_url,
        contest_id=(parsed_target.contest_id if parsed_target else None),
        problem_index=(
            (parsed_target.problem_index if parsed_target and parsed_target.problem_index else "")
            or str(prob_json.get("index") or "").strip()
        ),
        kind=(parsed_target.kind if parsed_target else "local"),
        group_id=(parsed_target.group_id if parsed_target else None),
        problem_type=raw_ptype,
        checker_type=checker_type,
        float_epsilon=eps_val,
        time_limit_sec=tl_sec,
        memory_limit=str(prob_json.get("memory_limit") or "").strip(),
        tags=[str(t) for t in (prob_json.get("tags") or [])],
        rating=prob_json.get("rating") if isinstance(prob_json.get("rating"), int) else None,
        testcase_count=len(in_files),
        has_ans_count=ans_count,
        validator_relpath=val_rel,
        has_solutions=sol_counts,
        pc2_ready=pc2_ready,
        readiness_note=note,
        folder_name=entry_id,
        added_at=now_iso,
        updated_at=now_iso,
    )


def _copy_problem_artifacts(src_dir: Path, dest_dir: Path) -> None:
    if src_dir.resolve() == dest_dir.resolve():
        return
    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)

    for fname in _TOP_LEVEL_FILES:
        src_file = src_dir / fname
        if src_file.is_file():
            shutil.copy2(src_file, dest_dir / fname)

    for dname in _COPY_DIRS:
        src_sub = src_dir / dname
        if src_sub.is_dir():
            shutil.copytree(src_sub, dest_dir / dname, dirs_exist_ok=True)

    for sname in _SCRIPT_SUBDIRS:
        src_sub = src_dir / sname
        if not src_sub.is_dir():
            continue
        dest_sub = dest_dir / sname
        dest_sub.mkdir(parents=True, exist_ok=True)
        for child in src_sub.iterdir():
            if child.name in _SKIP_TRANSIENT_SUBDIRS or child.name == "__pycache__":
                continue
            if child.is_file():
                shutil.copy2(child, dest_sub / child.name)
            elif child.is_dir():
                shutil.copytree(child, dest_sub / child.name, dirs_exist_ok=True)


class ProblemDatabase:
    """Disk-backed problem library storing source links and PC^2-ready problem bundles."""

    def __init__(self, db_dir: Path) -> None:
        self.db_dir = db_dir

    @property
    def standings_dir(self) -> Path:
        return self.db_dir / "_standings"

    @staticmethod
    def _standings_filename(kind: str, contest_id: int) -> str:
        clean_kind = sanitize_filename(kind or "contest", "contest").lower()
        return f"{clean_kind}_{int(contest_id)}.json"

    def save_contest_standings(
        self, kind: str, contest_id: int, payload: dict[str, Any]
    ) -> Path:
        """Persist Codeforces standings snapshot so contest exports auto-populate virtual_teams.json."""
        self.standings_dir.mkdir(parents=True, exist_ok=True)
        target = self.standings_dir / self._standings_filename(kind, contest_id)
        target.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return target

    def load_contest_standings(
        self, kind: str, contest_id: int
    ) -> dict[str, Any] | None:
        target = self.standings_dir / self._standings_filename(kind, contest_id)
        if not target.is_file():
            return None
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except (OSError, json.JSONDecodeError):
            return None

    def resolve_virtual_teams_for_entries(
        self,
        slotted_entries: list[tuple[str, ProblemDBEntry]],
    ) -> dict[str, Any] | None:
        """Remap saved Codeforces contest standings to exported PC^2 slot letters (`A`, `B`, ...)."""
        by_contest: dict[tuple[str, int], dict[str, str]] = {}
        for slot_letter, entry in slotted_entries:
            if entry.contest_id is None or not entry.problem_index.strip():
                continue
            key = (entry.kind or "contest", int(entry.contest_id))
            by_contest.setdefault(key, {})[entry.problem_index.strip().upper()] = slot_letter

        merged: list[dict[str, Any]] = []
        for (kind, cid), index_map in by_contest.items():
            cached = self.load_contest_standings(kind, cid)
            if not cached:
                continue
            teams = extract_standings_teams(cached)
            if teams:
                merged.extend(remap_virtual_teams_for_slots(teams, index_map))

        if not merged:
            return None
        return {"teams": merged}

    @property
    def index_path(self) -> Path:
        return self.db_dir / _DB_INDEX_FILENAME

    def _save_index(self, entries: list[ProblemDBEntry]) -> None:
        self.db_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "updated_at": dt.datetime.now().astimezone().isoformat(),
            "entries": [e.to_dict() for e in entries],
        }
        self.index_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    def _load_entries_map(self) -> dict[str, ProblemDBEntry]:
        by_id: dict[str, ProblemDBEntry] = {}
        raw_index = _read_json_dict(self.index_path)
        for item in raw_index.get("entries") or []:
            if isinstance(item, dict):
                entry = ProblemDBEntry.from_dict(item)
                if entry.id and entry.entry_dir(self.db_dir).is_dir():
                    by_id[entry.id] = entry

        # Discover any self-contained entry folders not yet reflected in db.json.
        if self.db_dir.is_dir():
            for child in sorted(self.db_dir.iterdir()):
                if not child.is_dir():
                    continue
                meta = _read_json_dict(child / _ENTRY_META_FILENAME)
                if meta:
                    entry = ProblemDBEntry.from_dict(meta)
                    if entry.id and entry.id not in by_id:
                        entry.folder_name = child.name
                        by_id[entry.id] = entry
        return by_id

    def list_entries(
        self,
        *,
        search: str = "",
        problem_type: str = "",
    ) -> list[ProblemDBEntry]:
        entries = list(self._load_entries_map().values())
        entries.sort(key=lambda e: (e.updated_at or e.added_at, e.title.lower()), reverse=True)

        type_filter = problem_type.strip().lower()
        if type_filter and type_filter != "all":
            entries = [e for e in entries if e.problem_type.lower() == type_filter]

        q = search.strip().lower()
        if q:
            entries = [
                e
                for e in entries
                if q in e.title.lower()
                or q in e.id.lower()
                or q in e.source_url.lower()
                or q in e.problem_index.lower()
                or any(q in t.lower() for t in e.tags)
            ]
        return entries

    def get_entry(self, entry_id: str) -> ProblemDBEntry | None:
        return self._load_entries_map().get(entry_id)

    def add_from_problem_dir(
        self,
        source_prob_dir: Path,
        *,
        source_url: str = "",
        title_override: str = "",
        problem_id: str | None = None,
    ) -> ProblemDBEntry:
        """Copy all problem files and source metadata into the Problem DB."""
        if not source_prob_dir.is_dir():
            raise FileNotFoundError(f"Problem directory not found: {source_prob_dir}")

        entry = inspect_problem_dir_for_db(
            source_prob_dir,
            source_url=source_url,
            title_override=title_override,
        )
        if problem_id:
            clean_id = sanitize_filename(problem_id, entry.id)
            entry.id = clean_id
            entry.folder_name = clean_id

        entries_map = self._load_entries_map()
        prev = entries_map.get(entry.id)
        if prev is not None and prev.added_at:
            entry.added_at = prev.added_at

        self.db_dir.mkdir(parents=True, exist_ok=True)
        dest_dir = entry.entry_dir(self.db_dir)
        _copy_problem_artifacts(source_prob_dir, dest_dir)

        # Re-inspect copied dir so paths/readiness strictly reflect the DB copy.
        verified = inspect_problem_dir_for_db(
            dest_dir,
            source_url=entry.source_url,
            title_override=entry.title,
        )
        verified.id = entry.id
        verified.folder_name = dest_dir.name
        verified.added_at = entry.added_at
        verified.updated_at = entry.updated_at

        (dest_dir / _ENTRY_META_FILENAME).write_text(
            json.dumps(verified.to_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        entries_map[verified.id] = verified
        self._save_index(list(entries_map.values()))
        return verified

    def import_from_dumps_dir(self, dumps_root: Path) -> list[ProblemDBEntry]:
        """Scan `<dumps_root>/<contest>/<problem>` and import prepared problems into DB."""
        imported: list[ProblemDBEntry] = []
        if not dumps_root.is_dir():
            return imported
        for contest_dir in sorted(dumps_root.iterdir()):
            if not contest_dir.is_dir():
                continue
            cached_st = load_cached_contest_standings(contest_dir)
            saved_st = False
            for prob_dir in sorted(contest_dir.iterdir()):
                if not prob_dir.is_dir():
                    continue
                has_core = (prob_dir / "problem.json").is_file() or (
                    prob_dir / "inputs"
                ).is_dir()
                if not has_core:
                    continue
                entry = self.add_from_problem_dir(prob_dir)
                imported.append(entry)
                if (
                    cached_st is not None
                    and not saved_st
                    and entry.contest_id is not None
                ):
                    self.save_contest_standings(
                        entry.kind or "contest", entry.contest_id, cached_st
                    )
                    saved_st = True
        return imported

    def remove_entry(self, entry_id: str, *, delete_files: bool = True) -> bool:
        entries_map = self._load_entries_map()
        target = entries_map.pop(entry_id, None)
        if target is None:
            return False
        if delete_files:
            ed = target.entry_dir(self.db_dir)
            if ed.is_dir():
                shutil.rmtree(ed, ignore_errors=True)
        self._save_index(list(entries_map.values()))
        return True

    def build_pc2_contest(
        self,
        entry_ids: list[str],
        export_dir: Path,
        *,
        contest_name: str = "CF-to-PC2 Contest",
        short_name: str = "CFPC2",
        duration: str = "5:00:00",
        freeze_length: str = "1:00:00",
        penalty_time: int = 20,
        team_count: int = 20,
        judge_count: int = 5,
        running: bool = False,
        include_submissions: bool = True,
        include_standings: bool = True,
        virtual_teams: dict[str, Any] | list[Any] | str | Path | None = None,
        create_zip: bool = False,
        on_progress: Callable[[float, str], None] | None = None,
    ) -> dict[str, Any]:
        """Generate a multi-problem PC^2 CDP from selected DB entries."""
        if not entry_ids:
            raise ValueError("Select at least one problem from the DB first.")

        def _emit(pct: float, msg: str) -> None:
            if on_progress is not None:
                on_progress(max(0.0, min(1.0, float(pct))), msg)

        _emit(0.02, f"Checking {len(entry_ids)} selected problem(s)...")
        entries_map = self._load_entries_map()
        specs: list[ContestProblemSpec] = []
        slotted_entries: list[tuple[str, ProblemDBEntry]] = []
        total = len(entry_ids)
        for idx, eid in enumerate(entry_ids):
            entry = entries_map.get(eid)
            if entry is None:
                raise KeyError(f"Problem DB entry not found: {eid}")
            _emit(
                0.02 + 0.10 * ((idx + 1) / total),
                f"Checking readiness for {entry.title} ({idx + 1}/{total})...",
            )
            # Refresh metadata from disk before export to verify files are intact.
            fresh = inspect_problem_dir_for_db(
                entry.entry_dir(self.db_dir),
                source_url=entry.source_url,
                title_override=entry.title,
            )
            if not fresh.pc2_ready:
                raise ValueError(
                    f"Problem '{entry.title}' is not PC^2 ready: {fresh.readiness_note}"
                )
            fresh.id = entry.id
            fresh.folder_name = entry.folder_name
            letter = (
                chr(ord("A") + idx)
                if idx < 26
                else f"P{idx + 1}"
            )
            specs.append(fresh.to_contest_problem_spec(self.db_dir, letter))
            slotted_entries.append((letter, fresh))

        resolved_virtual_teams = virtual_teams
        if include_standings and resolved_virtual_teams is None:
            auto_vt = self.resolve_virtual_teams_for_entries(slotted_entries)
            if auto_vt is not None:
                resolved_virtual_teams = auto_vt

        return build_multi_problem_cdp(
            export_dir,
            specs,
            contest_name=contest_name,
            short_name=short_name,
            duration=duration,
            freeze_length=freeze_length,
            penalty_time=penalty_time,
            team_count=team_count,
            judge_count=judge_count,
            running=running,
            include_submissions=include_submissions,
            include_standings=include_standings,
            virtual_teams=resolved_virtual_teams,
            create_zip=create_zip,
            on_progress=lambda p, m: _emit(0.12 + 0.88 * p, m),
        )


async def add_problem_from_url_to_db(
    dumper: ContestDumper,
    db: ProblemDatabase,
    source_url: str,
    *,
    work_output_dir: Path,
    extra_steps: list[PipelineStep],
    options: DumpOptions | None = None,
    on_progress: Callable[[str], None] | None = None,
    on_problem_update: Callable[[str, ProblemFlowState], None] | None = None,
) -> ProblemDBEntry:
    """Detect a Codeforces problem URL, run the preparation pipeline, and store it in DB."""
    from ..pipeline import DEFAULT_STEPS, DumpOptions, resolve_active_branch

    target = parse_contest_input(source_url)
    contest = await dumper.detect_contest(source_url, on_progress=on_progress)
    if not contest.problems:
        raise ValueError(f"No problems found at {source_url}")

    chosen = None
    if target.problem_index:
        want = target.problem_index.strip().upper()
        chosen = next(
            (p for p in contest.problems if p.index.strip().upper() == want), None
        )
        if chosen is None:
            raise ValueError(
                f"Problem {target.problem_index} not found in contest {contest.contest_id}."
            )
    elif len(contest.problems) == 1:
        chosen = contest.problems[0]
    else:
        raise ValueError(
            "URL points to a whole contest rather than one problem; include /problem/<index> or use Contest & Problems."
        )

    opts = options or DumpOptions()
    contest_dir = dumper.contest_output_dir(contest, work_output_dir)
    steps = [*DEFAULT_STEPS, *extra_steps]
    flows = dumper.build_initial_flows(
        contest,
        work_output_dir,
        selected_indices={chosen.index},
        extra_steps=extra_steps,
        options=opts,
    )
    flow = flows[chosen.index]
    done_flow = await dumper.run_problem_steps(
        contest,
        chosen,
        flow,
        steps,
        contest_dir=contest_dir,
        options=opts,
        on_progress=on_progress,
        on_problem_update=on_problem_update,
    )
    prob_dir = done_flow.output_dir or (
        contest_dir / sanitize_filename(chosen.index, "prob")
    )
    _ = resolve_active_branch(prob_dir)
    return db.add_from_problem_dir(
        prob_dir,
        source_url=chosen.url or source_url.strip(),
        title_override=chosen.name,
    )
