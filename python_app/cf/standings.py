"""Fetch and parse Codeforces contest/gym/group standings and detailed submission timelines."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from lxml import html as lxml_html

from ..bridge import CodeforcesBridgeServer
from .models import CF_BASE_URL, DetectedContest
from .url_parser import is_cloudflare_or_login_wall

logger = logging.getLogger("cf_bridge.standings")

STANDINGS_META_FILENAME = "standings.json"
VIRTUAL_TEAMS_FILENAME = "virtual_teams.json"
VIRTUAL_SHORT_FILENAME = "virtual.json"

ALLOWED_STANDINGS_PARTICIPANT_TYPES: frozenset[str] = frozenset(
    {"CONTESTANT", "OUT_OF_COMPETITION", "VIRTUAL"}
)

_CF_VERDICT_TO_SHORT: dict[str, str] = {
    "OK": "AC",
    "WRONG_ANSWER": "WA",
    "TIME_LIMIT_EXCEEDED": "TLE",
    "RUNTIME_ERROR": "RE",
    "MEMORY_LIMIT_EXCEEDED": "MLE",
    "IDLENESS_LIMIT_EXCEEDED": "ILE",
    "PRESENTATION_ERROR": "PE",
    "FAILED": "FAIL",
    "CHALLENGED": "HACK",
    "REJECTED": "REJ",
    "PARTIAL": "PART",
    "CRASHED": "RE",
    "INPUT_PREPARATION_CRASHED": "RE",
    "SECURITY_VIOLATED": "WA",
}


def _format_party_team_name(party: dict[str, Any]) -> str:
    team_name = str(party.get("teamName") or "").strip()
    members = [
        str(m.get("handle") or "").strip()
        for m in (party.get("members") or [])
        if isinstance(m, dict) and str(m.get("handle") or "").strip()
    ]
    ptype = str(party.get("participantType") or "").strip().upper()

    if team_name:
        if members and not team_name.endswith(")"):
            joined = ", ".join(members[:3])
            return f"{team_name} ({joined})"
        return team_name

    base = ", ".join(members[:3]) if members else "Unknown"
    if ptype == "VIRTUAL":
        return f"{base} (Virtual)"
    if ptype == "OUT_OF_COMPETITION":
        return f"{base} (Unofficial)"
    return base


def _party_member_handles(party: dict[str, Any]) -> list[str]:
    return [
        str(m.get("handle") or "").strip()
        for m in (party.get("members") or [])
        if isinstance(m, dict) and str(m.get("handle") or "").strip()
    ]


def _party_candidate_keys(party: dict[str, Any]) -> list[tuple[str, str]]:
    """Return ordered lookup keys matching standings `party` against status `author`."""
    ptype = str(party.get("participantType") or "").strip().upper()
    keys: list[tuple[str, str]] = [_party_identity_key(party)]
    team_id = party.get("teamId")
    if team_id is not None:
        keys.append((ptype, f"team:{team_id}"))
        keys.append(("ANY", f"team:{team_id}"))
    members = sorted(h.lower() for h in _party_member_handles(party))
    team_name = str(party.get("teamName") or "").strip()
    if team_name:
        keys.append((ptype, f"tname:{team_name.lower()}|{'/'.join(members)}"))
        keys.append((ptype, f"tname:{team_name.lower()}"))
        keys.append(("ANY", f"tname:{team_name.lower()}"))
    if members:
        mkey = "/".join(members)
        keys.append((ptype, f"members:{mkey}"))
        keys.append(("ANY", f"members:{mkey}"))
    deduped: list[tuple[str, str]] = []
    for k in keys:
        if k not in deduped:
            deduped.append(k)
    return deduped


def _party_identity_key(party: dict[str, Any]) -> tuple[str, str]:
    """Build a deterministic `(participantType, identity)` key matching standings & status rows."""
    ptype = str(party.get("participantType") or "").strip().upper()
    team_id = party.get("teamId")
    if team_id is not None:
        return (ptype, f"team:{team_id}")
    team_name = str(party.get("teamName") or "").strip()
    members = sorted(h.lower() for h in _party_member_handles(party))
    if team_name:
        return (ptype, f"tname:{team_name.lower()}|{'/'.join(members)}")
    start_ts = int(party.get("startTimeSeconds") or 0)
    if ptype == "VIRTUAL" and start_ts:
        return (ptype, f"virt:{'/'.join(members)}@{start_ts}")
    return (ptype, f"members:{'/'.join(members)}")


def parse_api_status_to_team_subs(
    status_rows: list[dict[str, Any]],
    *,
    allowed_participant_types: set[str] | frozenset[str] = ALLOWED_STANDINGS_PARTICIPANT_TYPES,
    duration_seconds: int = 0,
    allowed_problem_indices: set[str] | frozenset[str] | None = None,
) -> dict[tuple[str, str], dict[str, Any]]:
    """Group `/api/contest.status` submissions into chronological per-team `subs` timelines.

    Excludes `PRACTICE` upsolves and invalid/upsolve timestamps (`relativeTimeSeconds == 2147483647`
    or beyond contest duration), preserving exact submission minutes for `WA`, `TLE`, `RE`, `MLE`,
    and `AC` up to the first accepted submission on each problem.
    """
    duration_cap = (duration_seconds + 300) if duration_seconds > 0 else (12 * 3600)
    raw_by_team: dict[tuple[str, str], dict[str, Any]] = {}

    for sub in status_rows:
        if not isinstance(sub, dict):
            continue
        author = sub.get("author")
        if not isinstance(author, dict):
            continue
        ptype = str(author.get("participantType") or "").strip().upper()
        if ptype not in allowed_participant_types:
            continue

        rel_sec = sub.get("relativeTimeSeconds")
        if not isinstance(rel_sec, (int, float)):
            continue
        rel_int = int(rel_sec)
        if rel_int < 0 or rel_int > duration_cap or rel_int >= 2_000_000_000:
            continue

        prob_obj = sub.get("problem")
        if not isinstance(prob_obj, dict):
            continue
        prob_idx = str(prob_obj.get("index") or "").strip().upper()
        if not prob_idx:
            continue
        if allowed_problem_indices and prob_idx not in allowed_problem_indices:
            continue

        verdict_raw = str(sub.get("verdict") or "").strip().upper()
        verdict_short = _CF_VERDICT_TO_SHORT.get(verdict_raw)
        if not verdict_short:
            continue

        tkey = _party_identity_key(author)
        bucket = raw_by_team.setdefault(
            tkey,
            {
                "team": _format_party_team_name(author),
                "participant_type": ptype,
                "aliases": _party_candidate_keys(author),
                "raw_subs": [],
            },
        )
        bucket["raw_subs"].append(
            (rel_int, int(sub.get("id") or 0), prob_idx, verdict_short)
        )

    cleaned: dict[tuple[str, str], dict[str, Any]] = {}
    for tkey, bucket in raw_by_team.items():
        events = sorted(bucket["raw_subs"], key=lambda x: (x[0], x[1]))
        solved_probs: set[str] = set()
        subs_list: list[dict[str, Any]] = []
        for rel_int, _sid, prob_idx, vshort in events:
            if prob_idx in solved_probs:
                continue
            subs_list.append(
                {
                    "problem": prob_idx,
                    "time": max(0, rel_int // 60),
                    "verdict": vshort,
                }
            )
            if vshort == "AC":
                solved_probs.add(prob_idx)
        if subs_list:
            cleaned[tkey] = {
                "team": bucket["team"],
                "participant_type": bucket["participant_type"],
                "aliases": bucket["aliases"],
                "subs": subs_list,
            }
    return cleaned


def extract_standings_teams(payload: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Return the virtual teams list from a standings payload (`teams` or legacy `virtual_teams`)."""
    if not isinstance(payload, dict):
        return []
    raw = payload.get("teams")
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    legacy = payload.get("virtual_teams")
    if isinstance(legacy, list):
        return [item for item in legacy if isinstance(item, dict)]
    return []


def _build_sub_lookup_index(
    team_subs_map: dict[tuple[str, str], dict[str, Any]] | None,
) -> dict[tuple[str, str], dict[str, Any]]:
    index: dict[tuple[str, str], dict[str, Any]] = {}
    if not team_subs_map:
        return index
    for tkey, entry in team_subs_map.items():
        index.setdefault(tkey, entry)
        for alias in entry.get("aliases") or ():
            if isinstance(alias, tuple) and len(alias) == 2:
                index.setdefault(alias, entry)
    return index


def parse_api_standings_to_virtual_teams(
    api_result: dict[str, Any],
    *,
    fallback_indices: list[str] | None = None,
    allowed_participant_types: set[str] | frozenset[str] = ALLOWED_STANDINGS_PARTICIPANT_TYPES,
    team_subs_map: dict[tuple[str, str], dict[str, Any]] | None = None,
) -> tuple[list[str], list[dict[str, Any]]]:
    """Convert Codeforces `/api/contest.standings` `result` into `(problem_indices, virtual_teams)`.

    Strictly excludes `PRACTICE` upsolvers and attaches chronological `subs` (`WA`, `TLE`, `RE`,
    `AC` timestamps) whenever matched in `team_subs_map`. Never synthesizes fake wrong timestamps.
    """
    api_problems = api_result.get("problems") or []
    prob_indices: list[str] = [
        str(p.get("index") or "").strip().upper()
        for p in api_problems
        if isinstance(p, dict) and str(p.get("index") or "").strip()
    ]
    if not prob_indices and fallback_indices:
        prob_indices = [idx.strip().upper() for idx in fallback_indices if idx.strip()]

    virtual_teams: list[dict[str, Any]] = []
    seen_names: dict[str, int] = {}
    sub_lookup = _build_sub_lookup_index(team_subs_map)

    for row in api_result.get("rows") or []:
        if not isinstance(row, dict):
            continue
        party = row.get("party")
        if not isinstance(party, dict):
            continue
        ptype = str(party.get("participantType") or "").strip().upper()
        if ptype not in allowed_participant_types:
            continue

        raw_name = _format_party_team_name(party)
        sub_entry: dict[str, Any] | None = None
        for cand_key in _party_candidate_keys(party):
            sub_entry = sub_lookup.get(cand_key)
            if sub_entry is not None:
                break
        if sub_entry is not None:
            subs = sub_entry["subs"]
            count = seen_names.get(raw_name, 0) + 1
            seen_names[raw_name] = count
            unique_name = raw_name if count == 1 else f"{raw_name} #{count}"
            virtual_teams.append(
                {
                    "team": unique_name,
                    "subs": subs,
                }
            )
            continue

        prob_results = row.get("problemResults") or []
        solves: dict[str, dict[str, Any]] = {}
        for idx, pr in enumerate(prob_results):
            if idx >= len(prob_indices) or not isinstance(pr, dict):
                continue
            p_letter = prob_indices[idx]
            points = float(pr.get("points") or 0.0)
            accepted = points > 0.0
            wrong = max(0, int(pr.get("rejectedAttemptCount") or 0))
            best_sec = pr.get("bestSubmissionTimeSeconds")
            if accepted and best_sec is None:
                # Upsolve/practice entry lacking contest-relative timestamp
                continue
            time_min = (
                max(0, int(best_sec) // 60)
                if (accepted and isinstance(best_sec, (int, float)))
                else 0
            )
            if accepted or wrong > 0:
                solves[p_letter] = {
                    "accepted": accepted,
                    "time": time_min,
                    "wrong": wrong,
                }

        if not solves:
            continue

        count = seen_names.get(raw_name, 0) + 1
        seen_names[raw_name] = count
        unique_name = raw_name if count == 1 else f"{raw_name} #{count}"
        virtual_teams.append(
            {
                "team": unique_name,
                "solves": solves,
            }
        )

    return prob_indices, virtual_teams


def _parse_html_standings_cell(cell_text: str) -> tuple[dict[str, Any] | None, bool]:
    """Return `(cell_dict, is_practice_upsolve)` for one Codeforces standings HTML cell."""
    text = " ".join(cell_text.replace("\xa0", " ").split()).strip()
    if not text or text in {".", "-"}:
        return None, False

    m_ac = re.match(r"^\+(\d*)(?:\s+(\d{1,3}):(\d{2}))?$", text)
    if m_ac:
        wrong = int(m_ac.group(1)) if m_ac.group(1) else 0
        if m_ac.group(2) is None or m_ac.group(3) is None:
            # Accepted without HH:MM timestamp on CF HTML standings is an upsolve
            return None, True
        mins = int(m_ac.group(2)) * 60 + int(m_ac.group(3))
        return {"accepted": True, "time": mins, "wrong": wrong}, False

    m_wa = re.match(r"^-(\d+)$", text)
    if m_wa:
        return {"accepted": False, "time": 0, "wrong": max(1, int(m_wa.group(1)))}, False

    return None, False


def _extract_html_party_display(party_td: Any) -> tuple[str, bool, bool]:
    """Extract clean `(team_name, is_unofficial_star, is_virtual_hash)` from HTML standings cell."""
    full_txt = " ".join(party_td.text_content().replace("\xa0", " ").split()).strip()
    is_unofficial_star = full_txt.startswith("*")
    is_virtual_hash = full_txt.startswith("#")

    for sup in party_td.xpath(".//sup"):
        stxt = " ".join(sup.text_content().split()).strip()
        stitle = str(sup.get("title") or "").lower()
        if "#" in stxt or "virtual" in stitle:
            is_virtual_hash = True
        elif "*" in stxt or "out of competition" in stitle or "unofficial" in stitle:
            is_unofficial_star = True

    if full_txt.endswith("#"):
        is_virtual_hash = True
    elif full_txt.endswith("*"):
        is_unofficial_star = True

    raw_clean = re.sub(r"\s*[#*]+\s*$", "", full_txt.lstrip("*# ")).strip()
    # Expand truncated team link title when team + members match pattern "<trunc>: handles"
    team_links = party_td.xpath('.//a[contains(@href, "/team/")]')
    if team_links:
        t_link = team_links[0]
        t_full = str(t_link.get("title") or "").strip()
        t_short = " ".join(t_link.text_content().split()).strip()
        if (
            t_full
            and t_short
            and t_full != t_short
            and (len(t_full) > len(t_short) or "..." in t_short)
            and raw_clean.startswith(t_short)
        ):
            suffix = raw_clean[len(t_short) :].lstrip(": ").strip()
            raw_clean = f"{t_full} ({suffix})" if suffix else t_full

    return raw_clean, is_unofficial_star, is_virtual_hash


def parse_standings_html_participants(
    html_text: str,
    *,
    fallback_indices: list[str] | None = None,
) -> tuple[list[str], list[dict[str, Any]]]:
    """Parse HTML `<contest>/standings` rows into `(prob_indices, participants)` with `participant_id`.

    Strictly excludes pure `PRACTICE` upsolvers (rows lacking rank AND lacking `#`/`*` marker,
    or `+` cells without contest timestamps).
    """
    if not html_text.strip():
        return (list(fallback_indices or []), [])

    doc = lxml_html.fromstring(html_text)
    tables = doc.xpath('//table[contains(@class, "standings")]')
    if not tables:
        return (list(fallback_indices or []), [])
    table = tables[0]

    prob_indices: list[str] = []
    header_ths = table.xpath(".//tr[1]/th")
    for th in header_ths:
        links = th.xpath(".//a")
        label = (
            links[0].text_content().strip().upper()
            if links
            else th.text_content().strip().upper()
        )
        if re.fullmatch(r"[A-Z][0-9]?", label):
            prob_indices.append(label)

    if not prob_indices and fallback_indices:
        prob_indices = [idx.strip().upper() for idx in fallback_indices if idx.strip()]
    if not prob_indices:
        return ([], [])

    participants: list[dict[str, Any]] = []
    seen_names: dict[str, int] = {}

    for tr in table.xpath(".//tr[@participantid] | .//tr[td]"):
        tds = tr.xpath("./td")
        if len(tds) < 4 + len(prob_indices):
            continue
        rank_txt = " ".join(tds[0].text_content().replace("\xa0", " ").split()).strip()
        clean_team, is_unofficial_star, is_virtual_hash = _extract_html_party_display(tds[1])
        if not clean_team:
            continue

        # Codeforces official rows have a numeric rank; out-of-competition use '*' ;
        # virtual rows use '#'. Rows with empty rank and no marker are pure practice upsolvers.
        if not rank_txt and not is_unofficial_star and not is_virtual_hash:
            continue

        if is_virtual_hash and not clean_team.endswith("(Virtual)"):
            clean_team = f"{clean_team} (Virtual)"
        elif is_unofficial_star and not clean_team.endswith("(Unofficial)"):
            clean_team = f"{clean_team} (Unofficial)"

        prob_cells = tds[-len(prob_indices) :]
        solves: dict[str, dict[str, Any]] = {}
        has_upsolve_only = False
        for idx, td in enumerate(prob_cells):
            parsed_cell, is_upsolve = _parse_html_standings_cell(td.text_content())
            if is_upsolve:
                has_upsolve_only = True
                continue
            if parsed_cell is not None:
                solves[prob_indices[idx]] = parsed_cell

        if not solves:
            if has_upsolve_only:
                continue
            continue

        pid = str(tr.get("participantid") or "").strip()
        count = seen_names.get(clean_team, 0) + 1
        seen_names[clean_team] = count
        unique_name = clean_team if count == 1 else f"{clean_team} #{count}"
        participants.append(
            {
                "participant_id": pid,
                "team": unique_name,
                "solves": solves,
            }
        )

    return prob_indices, participants


def parse_standings_html_to_virtual_teams(
    html_text: str,
    *,
    fallback_indices: list[str] | None = None,
) -> tuple[list[str], list[dict[str, Any]]]:
    """Fallback HTML parser for `<contest>/standings` excluding pure practice upsolvers."""
    prob_indices, participants = parse_standings_html_participants(
        html_text, fallback_indices=fallback_indices
    )
    return (
        prob_indices,
        [{"team": p["team"], "solves": p["solves"]} for p in participants],
    )


def _load_virtual_file(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        vt_data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(vt_data, dict):
            teams_list = extract_standings_teams(vt_data)
            if isinstance(vt_data.get("teams"), list) or isinstance(
                vt_data.get("virtual_teams"), list
            ):
                return {
                    "team_count": len(teams_list),
                    "problem_indices": [],
                    "teams": teams_list,
                }
    except (OSError, json.JSONDecodeError):
        pass
    return None


def load_cached_contest_standings(contest_dir: Path) -> dict[str, Any] | None:
    """Return parsed `standings.json` (or `virtual_teams.json` / `virtual.json`) from `contest_dir`."""
    meta_path = contest_dir / STANDINGS_META_FILENAME
    if meta_path.is_file():
        try:
            data = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and (
                isinstance(data.get("teams"), list)
                or isinstance(data.get("virtual_teams"), list)
            ):
                return data
        except (OSError, json.JSONDecodeError):
            pass

    for fname in (VIRTUAL_TEAMS_FILENAME, VIRTUAL_SHORT_FILENAME):
        loaded = _load_virtual_file(contest_dir / fname)
        if loaded is not None:
            return loaded
    return None


def remap_virtual_teams_for_slots(
    virtual_teams: list[dict[str, Any]],
    cf_index_to_slot: dict[str, str],
) -> list[dict[str, Any]]:
    """Map `subs` and `solves` keyed by Codeforces index (`C`, `A`, ...) to PC^2 slots (`A`, `B`, ...)."""
    norm_map = {
        k.strip().upper(): v.strip().upper()
        for k, v in cf_index_to_slot.items()
        if k.strip() and v.strip()
    }
    if not norm_map:
        return []

    remapped: list[dict[str, Any]] = []
    for entry in virtual_teams:
        if not isinstance(entry, dict):
            continue
        team_name = str(entry.get("team") or "Virtual").strip()

        raw_subs = entry.get("subs")
        if isinstance(raw_subs, list):
            new_subs: list[dict[str, Any]] = []
            for sub in raw_subs:
                if not isinstance(sub, dict):
                    continue
                slot = norm_map.get(str(sub.get("problem") or "").strip().upper())
                if not slot:
                    continue
                new_subs.append(
                    {
                        "problem": slot,
                        "time": max(0, int(sub.get("time", 0))),
                        "verdict": str(sub.get("verdict") or "WA").strip().upper(),
                    }
                )
            if new_subs:
                remapped.append({"team": team_name, "subs": new_subs})
            continue

        raw_solves = entry.get("solves")
        if not isinstance(raw_solves, dict):
            continue
        new_solves: dict[str, dict[str, Any]] = {}
        for cf_key, solve_info in raw_solves.items():
            slot = norm_map.get(str(cf_key).strip().upper())
            if slot and isinstance(solve_info, dict):
                new_solves[slot] = {
                    "accepted": bool(solve_info.get("accepted", False)),
                    "time": max(0, int(solve_info.get("time", 0))),
                    "wrong": max(0, int(solve_info.get("wrong", 0))),
                }
        if new_solves:
            remapped.append({"team": team_name, "solves": new_solves})
    return remapped


def _decode_json_body(resp: Any) -> dict[str, Any] | None:
    if isinstance(getattr(resp, "json", None), dict):
        return resp.json
    body = str(getattr(resp, "body", "") or "").strip()
    if body.startswith("{"):
        try:
            parsed = json.loads(body)
            return parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            return None
    return None


async def _fetch_contest_status_submissions(
    server: CodeforcesBridgeServer,
    contest: DetectedContest,
    api_headers: dict[str, str],
    *,
    duration_seconds: int,
    allowed_problem_indices: set[str] | None,
    allowed_parties: list[dict[str, Any]] | None = None,
    max_pages: int = 20,
    on_log: Callable[[str], None] | None = None,
    on_progress: Callable[[float, str], None] | None = None,
) -> tuple[dict[tuple[str, str], dict[str, Any]], str]:
    """Fetch paginated `/api/contest.status` rows (+ per-handle fallback) for wrong & AC times."""
    all_rows: list[dict[str, Any]] = []
    seen_sub_ids: set[int] = set()
    page_size = 1000
    api_error = ""

    for page in range(max_pages):
        offset = page * page_size + 1
        pct_req = 0.15 + 0.60 * ((page + 0.4) / (page + 3.0))
        req_msg = f"Fetching /api/contest.status page {page + 1} (from #{offset})..."
        if on_progress is not None:
            on_progress(pct_req, req_msg)
        resp = await server.get(
            "/api/contest.status",
            params={
                "contestId": str(contest.contest_id),
                "from": str(offset),
                "count": str(page_size),
            },
            headers=api_headers,
            timeout_ms=60000,
        )
        payload = _decode_json_body(resp)
        if not resp.ok or not isinstance(payload, dict) or payload.get("status") != "OK":
            api_comment = (
                str(payload.get("comment") or "").strip() if isinstance(payload, dict) else ""
            )
            api_error = api_comment or str(resp.error or f"HTTP {resp.status}")
            break
        batch = payload.get("result")
        if not isinstance(batch, list) or not batch:
            break
        for item in batch:
            if not isinstance(item, dict):
                continue
            sid = int(item.get("id") or 0)
            if sid and sid in seen_sub_ids:
                continue
            if sid:
                seen_sub_ids.add(sid)
            all_rows.append(item)
        msg = f"Fetched {len(all_rows)} submission row(s) (page {page + 1})..."
        if on_log is not None:
            on_log(msg)
        if on_progress is not None:
            pct_done = 0.15 + 0.65 * ((page + 1) / (page + 3.0))
            on_progress(pct_done, msg)
        if len(batch) < page_size:
            break
        await asyncio.sleep(0.35)

    team_subs = parse_api_status_to_team_subs(
        all_rows,
        duration_seconds=duration_seconds,
        allowed_problem_indices=allowed_problem_indices,
    )

    # If post-contest PRACTICE upsolves flooded the newest global pages (or some participants
    # weren't matched yet), query /api/contest.status by handle for up to 30 unmatched handles.
    if allowed_parties and not api_error:
        lookup = _build_sub_lookup_index(team_subs)
        unmatched_handles: list[str] = []
        seen_h: set[str] = set()
        for party in allowed_parties:
            if any(k in lookup for k in _party_candidate_keys(party)):
                continue
            handles = _party_member_handles(party)
            if handles:
                h = handles[0]
                if h.lower() not in seen_h:
                    seen_h.add(h.lower())
                    unmatched_handles.append(h)

        if unmatched_handles and len(unmatched_handles) <= 30:
            tot_h = len(unmatched_handles)
            for h_idx, handle in enumerate(unmatched_handles, start=1):
                if on_progress is not None:
                    on_progress(
                        0.80 + 0.08 * (h_idx / tot_h),
                        f"Fetching submissions for {handle} ({h_idx}/{tot_h})...",
                    )
                h_resp = await server.get(
                    "/api/contest.status",
                    params={
                        "contestId": str(contest.contest_id),
                        "handle": handle,
                        "from": "1",
                        "count": "1000",
                    },
                    headers=api_headers,
                    timeout_ms=60000,
                )
                h_payload = _decode_json_body(h_resp)
                if (
                    h_resp.ok
                    and isinstance(h_payload, dict)
                    and h_payload.get("status") == "OK"
                    and isinstance(h_payload.get("result"), list)
                ):
                    for item in h_payload["result"]:
                        if not isinstance(item, dict):
                            continue
                        sid = int(item.get("id") or 0)
                        if sid and sid in seen_sub_ids:
                            continue
                        if sid:
                            seen_sub_ids.add(sid)
                        all_rows.append(item)
                await asyncio.sleep(0.25)

            team_subs = parse_api_status_to_team_subs(
                all_rows,
                duration_seconds=duration_seconds,
                allowed_problem_indices=allowed_problem_indices,
            )

    return team_subs, api_error


def _parse_cf_html_status_dt(raw: str) -> dt.datetime | None:
    text = " ".join(raw.replace("\xa0", " ").split()).strip()
    if not text:
        return None
    for fmt in ("%b/%d/%Y %H:%M", "%b/%d/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return dt.datetime.strptime(text, fmt).replace(tzinfo=dt.UTC)
        except ValueError:
            continue
    return None


def parse_html_status_to_team_subs(
    html_pages: list[str],
    *,
    allowed_team_handles: dict[str, str],
    allowed_problem_indices: set[str] | frozenset[str] | None = None,
    duration_seconds: int = 0,
    known_ac_anchors: dict[tuple[str, str], int] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Parse `<contest>/status/page/<N>` HTML rows into chronological `subs` per team name."""
    raw_events: list[tuple[dt.datetime, int, str, str, str]] = []
    seen_sids: set[int] = set()

    for page_html in html_pages:
        if not page_html or not page_html.strip():
            continue
        doc = lxml_html.fromstring(page_html)
        for row in doc.xpath('//table[contains(@class, "status-frame-datatable")]//tr[@data-submission-id]'):
            raw_sid = (row.get("data-submission-id") or "").strip()
            if not raw_sid.isdigit():
                continue
            sid = int(raw_sid)
            if sid in seen_sids:
                continue
            seen_sids.add(sid)

            tds = row.xpath("./td")
            if len(tds) < 6:
                continue
            sub_dt = _parse_cf_html_status_dt(tds[1].text_content())
            if sub_dt is None:
                continue

            party_cell = tds[2]
            party_txt = " ".join(party_cell.text_content().replace("\xa0", " ").split()).strip()
            matched_team = ""
            for a_prof in party_cell.xpath('.//a[contains(@href, "/profile/")]'):
                h_txt = " ".join(a_prof.text_content().split()).strip().lower()
                if h_txt in allowed_team_handles:
                    matched_team = allowed_team_handles[h_txt]
                    break
            if not matched_team and party_txt.lower() in allowed_team_handles:
                matched_team = allowed_team_handles[party_txt.lower()]
            if not matched_team:
                continue

            prob_links = tds[3].xpath('.//a[contains(@href, "/problem/")]')
            prob_idx = ""
            if prob_links:
                m_idx = re.search(r"/problem/([A-Za-z0-9]+)", prob_links[0].get("href") or "")
                if m_idx:
                    prob_idx = m_idx.group(1).upper()
            if not prob_idx:
                p_txt = " ".join(tds[3].text_content().split()).strip()
                m_p = re.match(r"^([A-Za-z][0-9]?)\b", p_txt)
                if m_p:
                    prob_idx = m_p.group(1).upper()
            if not prob_idx:
                continue
            if allowed_problem_indices and prob_idx not in allowed_problem_indices:
                continue

            verdict_spans = row.xpath('.//span[contains(@class, "submissionVerdictWrapper")]')
            raw_verdict = (
                verdict_spans[0].get("submissionverdict")
                or " ".join(verdict_spans[0].text_content().split())
                if verdict_spans
                else " ".join(tds[5].text_content().split())
            )
            upper_v = raw_verdict.strip().upper()
            v_short = _CF_VERDICT_TO_SHORT.get(upper_v)
            if not v_short:
                low_v = raw_verdict.lower()
                if "accepted" in low_v or "happy new year" in low_v or upper_v == "OK":
                    v_short = "AC"
                elif "wrong answer" in low_v:
                    v_short = "WA"
                elif "time limit" in low_v:
                    v_short = "TLE"
                elif "runtime error" in low_v:
                    v_short = "RE"
                elif "memory limit" in low_v:
                    v_short = "MLE"
                elif "idleness" in low_v:
                    v_short = "ILE"
                elif "presentation" in low_v:
                    v_short = "PE"
            if not v_short:
                continue

            raw_events.append((sub_dt, sid, matched_team, prob_idx, v_short))

    if not raw_events:
        return {}

    raw_events.sort(key=lambda item: (item[0], item[1]))

    # Infer exact contest start timestamp in display timezone using any known AC anchor
    start_dt: dt.datetime | None = None
    if known_ac_anchors:
        for sub_dt, _sid, tname, pidx, vshort in raw_events:
            if vshort == "AC" and (tname, pidx) in known_ac_anchors:
                ac_min = known_ac_anchors[(tname, pidx)]
                start_dt = sub_dt - dt.timedelta(minutes=ac_min)
                break
    if start_dt is None:
        start_dt = raw_events[0][0]

    duration_cap = (duration_seconds + 600) if duration_seconds > 0 else (24 * 3600)
    per_team_events: dict[str, list[tuple[int, int, str, str]]] = {}
    for sub_dt, sid, tname, pidx, vshort in raw_events:
        diff_sec = int((sub_dt - start_dt).total_seconds())
        if diff_sec < -60 or diff_sec > duration_cap:
            continue
        t_min = max(0, diff_sec // 60)
        per_team_events.setdefault(tname, []).append((t_min, sid, pidx, vshort))

    out: dict[str, list[dict[str, Any]]] = {}
    for tname, events in per_team_events.items():
        events.sort(key=lambda x: (x[0], x[1]))
        solved_p: set[str] = set()
        subs_list: list[dict[str, Any]] = []
        for t_min, _sid, pidx, vshort in events:
            if pidx in solved_p:
                continue
            subs_list.append({"problem": pidx, "time": t_min, "verdict": vshort})
            if vshort == "AC":
                solved_p.add(pidx)
        if subs_list:
            out[tname] = subs_list
    return out


async def _fetch_html_status_submissions(
    server: CodeforcesBridgeServer,
    contest: DetectedContest,
    *,
    allowed_team_handles: dict[str, str],
    allowed_problem_indices: set[str] | frozenset[str] | None,
    duration_seconds: int = 0,
    known_ac_anchors: dict[tuple[str, str], int] | None = None,
    max_pages: int = 5,
    on_log: Callable[[str], None] | None = None,
    on_progress: Callable[[float, str], None] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    base_path = (
        contest.base_path.rstrip("/")
        if contest.base_path.startswith("/")
        else f"/{contest.kind}/{contest.contest_id}"
    )
    pages: list[str] = []
    for pno in range(1, max_pages + 1):
        status_path = f"{base_path}/status" if pno == 1 else f"{base_path}/status/page/{pno}"
        if on_progress is not None:
            on_progress(
                0.78 + 0.10 * (pno / max_pages),
                f"Fetching HTML status page {pno}/{max_pages}...",
            )
        resp = await server.get(status_path, timeout_ms=60000)
        if not resp.ok or is_cloudflare_or_login_wall(resp.body, resp.status):
            break
        if "status-frame-datatable" not in resp.body:
            break
        pages.append(resp.body)
        if on_log is not None:
            on_log(f"Parsed status page {pno} ({status_path})...")
        if f"/status/page/{pno + 1}" not in resp.body:
            break
        await asyncio.sleep(0.25)

    return parse_html_status_to_team_subs(
        pages,
        allowed_team_handles=allowed_team_handles,
        allowed_problem_indices=allowed_problem_indices,
        duration_seconds=duration_seconds,
        known_ac_anchors=known_ac_anchors,
    )


def _contest_api_headers(contest: DetectedContest) -> tuple[str, dict[str, str]]:
    contest_url = contest.url or (
        f"{CF_BASE_URL}{contest.base_path}"
        if contest.base_path.startswith("/")
        else f"{CF_BASE_URL}/{contest.kind}/{contest.contest_id}"
    )
    api_headers: dict[str, str] = {"Accept": "*/*"}
    if contest.kind == "group" and contest_url:
        api_headers["Referer"] = f"{contest_url.rstrip('/')}/standings/groupmates/true"
    elif contest_url:
        api_headers["Referer"] = contest_url
    return contest_url, api_headers


def _summarize_subs_counts(virtual_teams: list[dict[str, Any]]) -> tuple[int, int, int]:
    sub_teams = 0
    total_subs = 0
    wrong_subs = 0
    for entry in virtual_teams:
        subs = entry.get("subs")
        if not isinstance(subs, list):
            continue
        sub_teams += 1
        total_subs += len(subs)
        wrong_subs += sum(
            1 for s in subs if isinstance(s, dict) and str(s.get("verdict") or "").upper() != "AC"
        )
    return sub_teams, total_subs, wrong_subs


def _extract_group_code(contest: DetectedContest) -> str:
    if contest.group_id:
        return contest.group_id.strip()
    m = re.match(r"^/group/([^/]+)", (contest.base_path or "").strip())
    if m:
        return m.group(1)
    m_url = re.search(r"/group/([^/]+)", (contest.url or "").strip())
    return m_url.group(1) if m_url else ""


def _standings_endpoints_for_contest(contest: DetectedContest) -> tuple[str, str, str]:
    """Return `(standings_path, data_standings_endpoint, referer_url)` for contest/gym/group."""
    group_code = _extract_group_code(contest)
    if contest.kind == "group" or group_code:
        if contest.base_path.startswith("/group/"):
            standings_path = f"{contest.base_path.rstrip('/')}/standings/groupmates/true"
        else:
            standings_path = f"/group/{group_code}/contest/{contest.contest_id}/standings/groupmates/true"
        data_endpoint = f"/group/{group_code}/data/standings"
        referer = f"{CF_BASE_URL}{standings_path}"
        return standings_path, data_endpoint, referer

    standings_path = (
        f"{contest.base_path.rstrip('/')}/standings"
        if contest.base_path.startswith("/")
        else f"/{contest.kind}/{contest.contest_id}/standings"
    )
    data_endpoint = "/data/standings"
    referer = f"{CF_BASE_URL}{standings_path}?showUnofficial=true"
    return standings_path, data_endpoint, referer


def _parse_contest_time_to_seconds(raw_time: str) -> int | None:
    """Parse `'HH:MM:SS'` or `'MM:SS'` into non-negative seconds."""
    parts = [p.strip() for p in str(raw_time or "").strip().split(":")]
    if not parts or not all(p.isdigit() for p in parts):
        return None
    nums = [int(p) for p in parts]
    if len(nums) == 3:
        return nums[0] * 3600 + nums[1] * 60 + nums[2]
    if len(nums) == 2:
        return nums[0] * 60 + nums[1]
    return None


def _parse_data_verdict_to_short(verdict_html: str) -> str | None:
    """Map HTML verdict snippet from Codeforces `data/standings` to short verdict code."""
    text = str(verdict_html or "").strip()
    if not text:
        return None
    try:
        plain = " ".join(lxml_html.fromstring(f"<span>{text}</span>").text_content().split()).strip()
    except Exception:  # noqa: BLE001
        plain = re.sub(r"<[^>]+>", " ", text).strip()
    low = plain.lower()
    if "compilation error" in low or "skipped" in low:
        return None
    if "accepted" in low or "happy new year" in low or "verdict-accepted" in text.lower():
        return "AC"
    if "wrong answer" in low:
        return "WA"
    if "time limit exceeded" in low:
        return "TLE"
    if "runtime error" in low:
        return "RE"
    if "memory limit exceeded" in low:
        return "MLE"
    if "idleness limit exceeded" in low:
        return "ILE"
    if "presentation error" in low:
        return "PE"
    if "hacked" in low or "challenged" in low:
        return "HACK"
    if "partial" in low:
        return "PART"
    if "rejected" in low:
        return "REJ"
    if "failed" in low:
        return "FAIL"
    if "verdict-rejected" in text.lower():
        return "WA"
    return None


def parse_data_standings_events(
    events: list[dict[str, Any]],
    *,
    allowed_problem_indices: set[str] | frozenset[str] | None = None,
) -> list[dict[str, Any]]:
    """Parse JSON list from Codeforces `POST /data/standings` (`participantId`) into `subs`."""
    parsed: list[tuple[int, int, str, str]] = []
    for item in events:
        if not isinstance(item, dict):
            continue
        ev_type = str(item.get("type") or "SUBMIT").strip().upper()
        if ev_type != "SUBMIT":
            continue

        sec = _parse_contest_time_to_seconds(str(item.get("contestTime") or ""))
        if sec is None or sec < 0:
            continue

        prob_html = str(item.get("problem") or "")
        prob_idx = ""
        m_href = re.search(r"/problem/([A-Za-z0-9]+)", prob_html)
        if m_href:
            prob_idx = m_href.group(1).upper()
        if not prob_idx:
            plain_p = re.sub(r"<[^>]+>", " ", prob_html).strip()
            m_txt = re.match(r"^([A-Za-z][0-9]?)\b", plain_p)
            if m_txt:
                prob_idx = m_txt.group(1).upper()
        if not prob_idx:
            continue
        if allowed_problem_indices and prob_idx not in allowed_problem_indices:
            continue

        vshort = _parse_data_verdict_to_short(str(item.get("verdict") or ""))
        if not vshort:
            continue

        sid = int(item.get("submissionId") or 0)
        parsed.append((sec, sid, prob_idx, vshort))

    parsed.sort(key=lambda row: (row[0], row[1]))
    solved_probs: set[str] = set()
    subs: list[dict[str, Any]] = []
    for sec, _sid, prob_idx, vshort in parsed:
        if prob_idx in solved_probs:
            continue
        subs.append(
            {
                "problem": prob_idx,
                "time": max(0, sec // 60),
                "verdict": vshort,
            }
        )
        if vshort == "AC":
            solved_probs.add(prob_idx)
    return subs


async def _fetch_html_standings_participants(
    server: CodeforcesBridgeServer,
    contest: DetectedContest,
    *,
    max_pages: int = 15,
    on_log: Callable[[str], None] | None = None,
    on_progress: Callable[[float, str], None] | None = None,
) -> tuple[list[str], list[dict[str, Any]], str]:
    """Fetch Codeforces HTML standings pages to gather non-upsolver `participantId` + `team`."""
    standings_path, _data_ep, referer = _standings_endpoints_for_contest(contest)
    fallback_indices = [p.index for p in contest.problems]
    all_participants: list[dict[str, Any]] = []
    seen_pids: set[str] = set()
    prob_indices: list[str] = []

    for page_no in range(1, max_pages + 1):
        if page_no == 1:
            ep = standings_path
        else:
            ep = f"{standings_path}/page/{page_no}"
        params = {"showUnofficial": "true"} if contest.kind != "group" else None
        if on_progress is not None:
            on_progress(
                0.08 + 0.12 * min(1.0, page_no / 3.0),
                f"Loading HTML standings page {page_no}...",
            )
        resp = await server.get(ep, params=params, timeout_ms=60000)
        if not resp.ok or is_cloudflare_or_login_wall(resp.body, resp.status):
            break
        if "standings" not in (resp.body or ""):
            break

        p_idx, page_parts = parse_standings_html_participants(
            resp.body, fallback_indices=fallback_indices
        )
        if not prob_indices and p_idx:
            prob_indices = p_idx
        new_added = 0
        for part in page_parts:
            pid = str(part.get("participant_id") or "").strip()
            if pid and pid in seen_pids:
                continue
            if pid:
                seen_pids.add(pid)
            all_participants.append(part)
            new_added += 1

        if on_log is not None and new_added:
            on_log(
                f"Standings page {page_no}: {len(all_participants)} eligible team(s) found."
            )
        if f"/page/{page_no + 1}" not in resp.body or not page_parts or new_added == 0:
            break
        await asyncio.sleep(0.20)

    return prob_indices or fallback_indices, all_participants, referer


async def _fetch_participants_data_standings(
    server: CodeforcesBridgeServer,
    contest: DetectedContest,
    participants: list[dict[str, Any]],
    *,
    allowed_problem_indices: set[str] | frozenset[str] | None,
    on_log: Callable[[str], None] | None = None,
    on_progress: Callable[[float, str], None] | None = None,
    on_team_progress: Callable[[int, int, str], None] | None = None,
) -> list[dict[str, Any]]:
    """Query `POST data/standings` per `participantId` for exact submission timelines."""
    _standings_path, data_endpoint, referer = _standings_endpoints_for_contest(contest)
    req_headers = {
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "X-Requested-With": "XMLHttpRequest",
        "Referer": referer,
    }

    total = len(participants)
    teams_out: list[dict[str, Any]] = []
    for idx, part in enumerate(participants, start=1):
        pid = str(part.get("participant_id") or "").strip()
        team_name = str(part.get("team") or "Virtual").strip()
        if on_team_progress is not None:
            on_team_progress(idx, total, team_name)
        if on_progress is not None:
            on_progress(
                idx / max(1, total),
                f"Virtual JSON: {idx}/{total} teams ({team_name})",
            )
        if not pid:
            continue

        resp = await server.post(
            data_endpoint,
            data={"participantId": pid},
            headers=req_headers,
            data_type="form",
            include_csrf=True,
            timeout_ms=30000,
        )
        raw_events: Any = getattr(resp, "json", None)
        if not isinstance(raw_events, list):
            body_txt = str(getattr(resp, "body", "") or "").strip()
            if body_txt.startswith("["):
                try:
                    raw_events = json.loads(body_txt)
                except json.JSONDecodeError:
                    raw_events = None
        if isinstance(raw_events, list):
            subs = parse_data_standings_events(
                raw_events,
                allowed_problem_indices=allowed_problem_indices,
            )
            if subs:
                teams_out.append({"team": team_name, "subs": subs})
        if idx < total:
            await asyncio.sleep(0.06)

    if on_log is not None:
        on_log(
            f"Fetched {len(teams_out)}/{total} team timeline(s) from {data_endpoint}."
        )
    return teams_out


def _write_standings_outputs(
    contest: DetectedContest,
    contest_dir: Path,
    *,
    source_used: str,
    prob_indices: list[str],
    virtual_teams: list[dict[str, Any]],
    api_result: dict[str, Any] | None = None,
    participants: list[dict[str, Any]] | None = None,
    status_error: str = "",
) -> dict[str, Any]:
    contest_dir.mkdir(parents=True, exist_ok=True)
    vt_payload = {"teams": virtual_teams}
    vt_text = json.dumps(vt_payload, indent=2, ensure_ascii=False) + "\n"
    (contest_dir / VIRTUAL_SHORT_FILENAME).write_text(vt_text, encoding="utf-8")
    (contest_dir / VIRTUAL_TEAMS_FILENAME).unlink(missing_ok=True)

    sub_teams, total_subs, wrong_subs = _summarize_subs_counts(virtual_teams)
    meta_payload: dict[str, Any] = {
        "contest_id": contest.contest_id,
        "kind": contest.kind,
        "group_id": contest.group_id,
        "title": contest.title,
        "source": source_used,
        "fetched_at": dt.datetime.now(dt.UTC).isoformat(),
        "team_count": len(virtual_teams),
        "total_participants": len(participants) if participants is not None else len(virtual_teams),
        "subs_team_count": sub_teams,
        "subs_count": total_subs,
        "wrong_subs_count": wrong_subs,
        "problem_indices": prob_indices,
        "teams": virtual_teams,
    }
    if status_error:
        meta_payload["status_error"] = status_error
    if participants is not None:
        meta_payload["participants"] = [
            {"participant_id": str(p.get("participant_id") or ""), "team": str(p.get("team") or "")}
            for p in participants
            if str(p.get("participant_id") or "").strip()
        ]
    if api_result is not None:
        meta_payload["api_result"] = api_result
    (contest_dir / STANDINGS_META_FILENAME).write_text(
        json.dumps(meta_payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return meta_payload


async def _fetch_standings_snapshot_raw(
    server: CodeforcesBridgeServer,
    contest: DetectedContest,
    *,
    on_log: Callable[[str], None] | None = None,
    on_progress: Callable[[float, str], None] | None = None,
) -> tuple[str, list[str], list[dict[str, Any]], dict[str, Any] | None, list[dict[str, Any]]]:
    """Fetch standings via HTML (`participantId` aware) first, falling back to API JSON."""
    fallback_indices = [p.index for p in contest.problems]

    html_indices, html_parts, _referer = await _fetch_html_standings_participants(
        server, contest, on_log=on_log, on_progress=on_progress
    )
    if html_parts:
        clean_teams = [
            {"team": p["team"], "solves": p["solves"]}
            for p in html_parts
        ]
        return ("html_standings", html_indices, clean_teams, None, html_parts)

    _contest_url, api_headers = _contest_api_headers(contest)
    msg = f"Fetching Codeforces API standings for {contest.kind} #{contest.contest_id}..."
    if on_log is not None:
        on_log(msg)
    if on_progress is not None:
        on_progress(0.50, msg)

    api_resp = await server.get(
        "/api/contest.standings",
        params={
            "contestId": str(contest.contest_id),
            "showUnofficial": "true",
        },
        headers=api_headers,
        timeout_ms=60000,
    )
    api_json = _decode_json_body(api_resp)
    if api_resp.ok and isinstance(api_json, dict) and api_json.get("status") == "OK":
        result = api_json.get("result") or {}
        if isinstance(result, dict):
            prob_indices, virtual_teams = parse_api_standings_to_virtual_teams(
                result,
                fallback_indices=fallback_indices,
            )
            return ("api", prob_indices, virtual_teams, result, [])

    api_comment = (
        str(api_json.get("comment") or "").strip() if isinstance(api_json, dict) else ""
    )
    reason = api_comment or str(api_resp.error or f"HTTP {api_resp.status}")
    raise RuntimeError(
        f"Could not fetch Codeforces standings for {contest.kind} #{contest.contest_id}: {reason}"
    )


async def fetch_contest_standings_snapshot(
    server: CodeforcesBridgeServer,
    contest: DetectedContest,
    contest_dir: Path,
    *,
    use_cache: bool = True,
    on_log: Callable[[str], None] | None = None,
    on_progress: Callable[[float, str], None] | None = None,
) -> dict[str, Any]:
    """Fetch Codeforces standings snapshot (`CONTESTANT`/`OUT_OF_COMPETITION`/`VIRTUAL`) without status details."""

    def log(msg: str) -> None:
        logger.info("%s", msg)
        if on_log is not None:
            on_log(msg)

    if use_cache:
        cached = load_cached_contest_standings(contest_dir)
        has_vt_file = (contest_dir / VIRTUAL_SHORT_FILENAME).is_file() or (
            contest_dir / VIRTUAL_TEAMS_FILENAME
        ).is_file()
        if cached is not None and has_vt_file:
            cnt = len(extract_standings_teams(cached))
            msg = f"Loaded cached standings ({cnt} virtual team(s))."
            log(msg)
            if on_progress is not None:
                on_progress(1.0, msg)
            return cached

    (
        source_used,
        prob_indices,
        virtual_teams,
        api_result,
        participants,
    ) = await _fetch_standings_snapshot_raw(
        server, contest, on_log=log, on_progress=on_progress
    )
    meta = _write_standings_outputs(
        contest,
        contest_dir,
        source_used=source_used,
        prob_indices=prob_indices,
        virtual_teams=virtual_teams,
        api_result=api_result,
        participants=participants or None,
    )
    done_msg = f"Saved {len(virtual_teams)} virtual team(s) ({source_used})."
    log(done_msg)
    if on_progress is not None:
        on_progress(1.0, done_msg)
    return meta


async def fetch_and_save_contest_standings_details(
    server: CodeforcesBridgeServer,
    contest: DetectedContest,
    contest_dir: Path,
    *,
    use_cache: bool = False,
    on_log: Callable[[str], None] | None = None,
    on_progress: Callable[[float, str], None] | None = None,
    on_team_progress: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    """Fetch exact per-participant wrong & accepted submission timestamps into `virtual.json`."""

    def log(msg: str) -> None:
        logger.info("%s", msg)
        if on_log is not None:
            on_log(msg)

    if use_cache:
        cached = load_cached_contest_standings(contest_dir)
        if cached is not None:
            sub_t, tot_s, _ = _summarize_subs_counts(extract_standings_teams(cached))
            if sub_t > 0:
                msg = f"Loaded cached Virtual JSON ({sub_t} team(s), {tot_s} subs)."
                log(msg)
                if on_progress is not None:
                    on_progress(1.0, msg)
                return cached

    cached_meta = load_cached_contest_standings(contest_dir)
    api_result = (
        cached_meta.get("api_result")
        if isinstance(cached_meta, dict) and isinstance(cached_meta.get("api_result"), dict)
        else None
    )
    prob_indices: list[str] = (
        list(cached_meta.get("problem_indices") or [])
        if isinstance(cached_meta, dict)
        else []
    )
    participants: list[dict[str, Any]] = [
        p
        for p in ((cached_meta.get("participants") or []) if isinstance(cached_meta, dict) else ())
        if isinstance(p, dict) and str(p.get("participant_id") or "").strip()
    ]
    fallback_indices = [p.index for p in contest.problems]

    if not participants and api_result is None:
        (
            _src,
            prob_indices,
            _raw_teams,
            api_result,
            participants,
        ) = await _fetch_standings_snapshot_raw(
            server, contest, on_log=log, on_progress=on_progress
        )

    allowed_probs = {
        idx.strip().upper()
        for idx in (prob_indices or fallback_indices)
        if idx.strip()
    } or None

    # Primary path: query Codeforces POST /data/standings (or /group/<gid>/data/standings) per participantId
    valid_parts = [p for p in participants if str(p.get("participant_id") or "").strip()]
    if valid_parts:
        teams_with_subs = await _fetch_participants_data_standings(
            server,
            contest,
            valid_parts,
            allowed_problem_indices=allowed_probs,
            on_log=log,
            on_progress=on_progress,
            on_team_progress=on_team_progress,
        )
        meta = _write_standings_outputs(
            contest,
            contest_dir,
            source_used="data/standings",
            prob_indices=prob_indices or fallback_indices,
            virtual_teams=teams_with_subs,
            api_result=api_result,
            participants=valid_parts,
        )
        sub_t = meta["subs_team_count"]
        tot_s = meta["subs_count"]
        wrong_s = meta["wrong_subs_count"]
        done_m = f"Virtual JSON ready: {sub_t}/{len(valid_parts)} teams ({tot_s} subs, {wrong_s} wrong)"
        log(done_m)
        if on_progress is not None:
            on_progress(1.0, done_m)
        return meta

    # Fallback path when no HTML participantIds exist (e.g. API-only contest): /api/contest.status -> HTML status
    if api_result is None:
        meta = _write_standings_outputs(
            contest,
            contest_dir,
            source_used="html",
            prob_indices=prob_indices or fallback_indices,
            virtual_teams=[],
            api_result=None,
        )
        if on_progress is not None:
            on_progress(1.0, "0 eligible participants found.")
        return meta

    contest_meta = api_result.get("contest") or {}
    duration_sec = (
        int(contest_meta.get("durationSeconds") or 0)
        if isinstance(contest_meta, dict)
        else 0
    )
    allowed_probs = {
        str(p.get("index") or "").strip().upper()
        for p in (api_result.get("problems") or [])
        if isinstance(p, dict) and str(p.get("index") or "").strip()
    } or {idx.strip().upper() for idx in (prob_indices or fallback_indices) if idx.strip()}

    allowed_parties: list[dict[str, Any]] = []
    handle_to_team_name: dict[str, str] = {}
    for row in api_result.get("rows") or []:
        if not isinstance(row, dict):
            continue
        party = row.get("party")
        if not isinstance(party, dict):
            continue
        ptype = str(party.get("participantType") or "").strip().upper()
        if ptype not in ALLOWED_STANDINGS_PARTICIPANT_TYPES:
            continue
        allowed_parties.append(party)
        tdisplay = _format_party_team_name(party)
        for h in _party_member_handles(party):
            handle_to_team_name[h.lower()] = tdisplay

    _contest_url, api_headers = _contest_api_headers(contest)
    team_subs_map: dict[tuple[str, str], dict[str, Any]] = {}
    status_err = ""
    if allowed_parties:
        team_subs_map, status_err = await _fetch_contest_status_submissions(
            server,
            contest,
            api_headers,
            duration_seconds=duration_sec,
            allowed_problem_indices=allowed_probs,
            allowed_parties=allowed_parties,
            on_log=log,
            on_progress=on_progress,
        )

    html_fallback_subs: dict[str, list[dict[str, Any]]] = {}
    if allowed_parties and not team_subs_map:
        if status_err:
            log(f"API status unavailable ({status_err}); trying HTML status page...")
        html_fallback_subs = await _fetch_html_status_submissions(
            server,
            contest,
            allowed_team_handles=handle_to_team_name,
            allowed_problem_indices=allowed_probs,
            duration_seconds=duration_sec,
            on_log=log,
            on_progress=on_progress,
        )

    if on_progress is not None:
        on_progress(0.92, "Building virtual.json timeline...")
    prob_indices, raw_teams = parse_api_standings_to_virtual_teams(
        api_result,
        fallback_indices=fallback_indices,
        team_subs_map=team_subs_map,
    )
    virtual_teams: list[dict[str, Any]] = []
    for t in raw_teams:
        base_n = str(t.get("team") or "")
        if isinstance(t.get("subs"), list):
            virtual_teams.append({"team": base_n, "subs": t["subs"]})
        elif base_n in html_fallback_subs:
            virtual_teams.append({"team": base_n, "subs": html_fallback_subs[base_n]})

    if not virtual_teams and status_err:
        raise RuntimeError(
            f"Could not fetch Codeforces status submissions ({status_err})"
        )

    total_eligible = len(allowed_parties) or len(virtual_teams)
    if on_team_progress is not None and total_eligible > 0:
        on_team_progress(len(virtual_teams), total_eligible, "")

    source_used = (
        "api+status"
        if team_subs_map
        else "api+html_status"
        if html_fallback_subs
        else "api"
    )
    meta = _write_standings_outputs(
        contest,
        contest_dir,
        source_used=source_used,
        prob_indices=prob_indices,
        virtual_teams=virtual_teams,
        api_result=api_result,
        participants=[{"participant_id": "", "team": _format_party_team_name(p)} for p in allowed_parties] or None,
        status_error=status_err if not (team_subs_map or html_fallback_subs) else "",
    )
    sub_teams = meta["subs_team_count"]
    total_subs = meta["subs_count"]
    wrong_subs = meta["wrong_subs_count"]
    done_msg = (
        f"Virtual JSON ready: {sub_teams}/{total_eligible} teams ({total_subs} subs, {wrong_subs} wrong)"
    )
    log(done_msg)
    if on_progress is not None:
        on_progress(1.0, done_msg)
    return meta


async def fetch_and_save_contest_standings(
    server: CodeforcesBridgeServer,
    contest: DetectedContest,
    contest_dir: Path,
    *,
    include_subs: bool = True,
    use_cache: bool = True,
    on_log: Callable[[str], None] | None = None,
    on_progress: Callable[[float, str], None] | None = None,
) -> dict[str, Any]:
    """Fetch Codeforces standings + detailed wrong/AC submission timelines into `<contest_dir>/virtual.json`."""
    if not include_subs:
        return await fetch_contest_standings_snapshot(
            server,
            contest,
            contest_dir,
            use_cache=use_cache,
            on_log=on_log,
            on_progress=on_progress,
        )

    if use_cache:
        cached = load_cached_contest_standings(contest_dir)
        has_vt_file = (contest_dir / VIRTUAL_SHORT_FILENAME).is_file() or (
            contest_dir / VIRTUAL_TEAMS_FILENAME
        ).is_file()
        if cached is not None and has_vt_file:
            cnt = len(extract_standings_teams(cached))
            msg = f"Loaded cached standings ({cnt} virtual team(s))."
            logger.info("%s", msg)
            if on_log is not None:
                on_log(msg)
            if on_progress is not None:
                on_progress(1.0, msg)
            return cached

    return await fetch_and_save_contest_standings_details(
        server,
        contest,
        contest_dir,
        use_cache=False,
        on_log=on_log,
        on_progress=on_progress,
    )
