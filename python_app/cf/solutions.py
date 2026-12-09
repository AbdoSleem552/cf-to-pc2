from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger("cf_bridge.solutions")
_EXPECTED_EXTENSION_VERSION = "1.1.0"

from .cf_parser import (
    CF_BASE_URL,
    VERDICT_TO_BUCKET,
    DetectedContest,
    ParsedTarget,
    SubmissionCandidate,
    extract_status_submission_ids,
    is_cloudflare_or_login_wall,
    is_valid_submission_source,
    language_to_extension,
    parse_status_page_html,
    parse_submission_source_html,
)
from .dumper import PipelineStep, ProblemContext, SkipStep
from .models import ExtensionResponse
from .server import CodeforcesBridgeServer

TARGET_BUCKETS: tuple[str, ...] = ("AC", "WA", "TLE", "RE")
_BUCKET_TO_CF_VERDICT: dict[str, str] = {
    "AC": "OK",
    "WA": "WRONG_ANSWER",
    "TLE": "TIME_LIMIT_EXCEEDED",
    "RE": "RUNTIME_ERROR",
}


def _extract_status_form_tokens(html_text: str) -> tuple[str | None, str | None]:
    """Extract `_tta` and `csrf_token` hidden inputs from a Codeforces status page."""
    tta_match = (
        re.search(
            r'name=["\']_tta["\'][^>]*value=["\']([^"\']+)["\']',
            html_text,
            re.IGNORECASE,
        )
        or re.search(
            r'value=["\']([^"\']+)["\'][^>]*name=["\']_tta["\']',
            html_text,
            re.IGNORECASE,
        )
    )
    csrf_match = (
        re.search(
            r'name=["\']csrf_token["\'][^>]*value=["\']([^"\']+)["\']',
            html_text,
            re.IGNORECASE,
        )
        or re.search(
            r'value=["\']([^"\']+)["\'][^>]*name=["\']csrf_token["\']',
            html_text,
            re.IGNORECASE,
        )
    )
    return (
        tta_match.group(1).strip() if tta_match else None,
        csrf_match.group(1).strip() if csrf_match else None,
    )


@dataclass
class SolutionDumpConfig:
    """How many solutions to dump per verdict bucket and optional language filter."""

    ac_count: int = 2
    wa_count: int = 2
    tle_count: int = 2
    re_count: int = 2
    languages: list[str] | None = None
    max_status_pages: int = 6
    request_delay_s: float = 1.2

    def target_counts(self) -> dict[str, int]:
        return {
            "AC": max(0, self.ac_count),
            "WA": max(0, self.wa_count),
            "TLE": max(0, self.tle_count),
            "RE": max(0, self.re_count),
        }


def _matches_language_filter(language: str, filters: list[str] | None) -> bool:
    if not filters:
        return True
    ext = language_to_extension(language).lstrip(".").lower()
    low = language.lower()
    for token in filters:
        clean = token.strip().lower().lstrip(".")
        if not clean or clean in {"any", "all", "*"}:
            return True
        if clean == ext or clean in low:
            return True
        if clean in {"cpp", "c++"} and ext == "cpp":
            return True
        if clean in {"py", "python"} and ext == "py":
            return True
    return False


def _candidate_priority(cand: SubmissionCandidate) -> tuple[int, int, int]:
    ext = language_to_extension(cand.language)
    lang_rank = 0 if ext == ".cpp" else 1 if ext == ".py" else 2
    # Prefer WA/TLE/RE submissions that passed at least 1 test (e.g. failed after samples).
    passed_rank = 0 if cand.passed_test_count >= 1 else 1
    return (passed_rank, lang_rank, -cand.passed_test_count)


def _submit_source_endpoints(base_path: str) -> list[str]:
    """Return AJAX submitSource endpoint(s), prioritizing `/group/<id>/data/submitSource`."""
    group_match = re.match(r"^(/group/[A-Za-z0-9]+)(?:/|$)", base_path.strip())
    if group_match:
        return [f"{group_match.group(1)}/data/submitSource", "/data/submitSource"]
    return ["/data/submitSource"]


def _parse_api_json(resp: ExtensionResponse) -> dict[str, Any] | None:
    if isinstance(resp.json, dict):
        return resp.json
    raw = resp.body.lstrip()
    if raw.startswith("{"):
        try:
            parsed = json.loads(resp.body)
        except json.JSONDecodeError:
            return None
        if isinstance(parsed, dict):
            return parsed
    return None


def _parse_contest_status_rows(
    rows: list[Any], contest: DetectedContest, seen_ids: set[int]
) -> list[SubmissionCandidate]:
    """Convert Codeforces `contest.status` API objects into `SubmissionCandidate`s."""
    contest_url = contest.url or f"{CF_BASE_URL}{contest.base_path}"
    out: list[SubmissionCandidate] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        verdict = str(item.get("verdict") or "")
        bucket = VERDICT_TO_BUCKET.get(verdict)
        if bucket is None:
            continue
        sub_id = int(item.get("id") or 0)
        if sub_id <= 0 or sub_id in seen_ids:
            continue
        prob_obj = item.get("problem") or {}
        prob_idx = str(prob_obj.get("index") or "").strip()
        if not prob_idx:
            continue
        author_obj = item.get("author") or {}
        members = author_obj.get("members") or []
        author = (
            str(members[0].get("handle") or "")
            if members
            else str(author_obj.get("teamName") or "")
        )
        seen_ids.add(sub_id)
        out.append(
            SubmissionCandidate(
                submission_id=sub_id,
                problem_index=prob_idx,
                verdict=verdict,
                bucket=bucket,
                language=str(item.get("programmingLanguage") or ""),
                author=author,
                time_ms=item.get("timeConsumedMillis"),
                memory_bytes=item.get("memoryConsumedBytes"),
                passed_test_count=int(item.get("passedTestCount") or 0),
                url=f"{contest_url}/submission/{sub_id}",
            )
        )
    return out


class SolutionFetcher:
    """Fetches and dumps AC/WA/TLE/RE submissions for a contest or gym."""

    def __init__(self, server: CodeforcesBridgeServer) -> None:
        self.server = server
        self._contest_pool_cache: dict[tuple[str, int], list[SubmissionCandidate]] = {}
        self._contest_pool_from_api: dict[tuple[str, int], bool] = {}
        self._request_delay_s: float = 1.2
        self._last_request_at: float = 0.0

    def invalidate_contest_cache(self, contest: DetectedContest) -> None:
        """Clear any in-memory submission pool cached for `contest`."""
        cache_key = (contest.base_path, contest.contest_id)
        self._contest_pool_cache.pop(cache_key, None)
        self._contest_pool_from_api.pop(cache_key, None)

    async def get_contest_candidates(
        self,
        contest: DetectedContest,
        target: ParsedTarget,
        *,
        problem_index: str | None = None,
        needed_buckets: tuple[str, ...] | None = None,
        force_refresh: bool = False,
        max_status_pages: int = 6,
        on_log: Callable[[str], None] | None = None,
    ) -> list[SubmissionCandidate]:
        cache_key = (contest.base_path, contest.contest_id)
        if not force_refresh and cache_key in self._contest_pool_cache:
            cached = self._contest_pool_cache[cache_key]
            from_api = self._contest_pool_from_api.get(cache_key, False)
            idx_norm = problem_index.strip().upper() if problem_index else ""
            has_problem = not idx_norm or any(
                c.problem_index.strip().upper() == idx_norm for c in cached
            )
            if cached and (from_api or has_problem):
                return cached

        def log(msg: str) -> None:
            logger.info("%s", msg)
            if on_log:
                on_log(msg)

        candidates: list[SubmissionCandidate] = []
        seen_ids: set[int] = set()
        api_succeeded = False

        # 1. Fast Codeforces API lookup (for group contests, requires manager role
        # and the group standings referer when calling /api/contest.status).
        contest_url = contest.url or (
            f"{CF_BASE_URL}{contest.base_path}" if contest.base_path.startswith("/") else ""
        )
        api_headers: dict[str, str] = {"Accept": "*/*"}
        if contest.kind == "group" and contest_url:
            api_headers["Referer"] = f"{contest_url.rstrip('/')}/standings/groupmates/true"
        elif contest_url:
            api_headers["Referer"] = contest_url

        log(f"Querying /api/contest.status for {contest.kind} #{contest.contest_id}...")
        api_resp = await self._request_with_backoff(
            "GET",
            "/api/contest.status",
            params={
                "contestId": str(contest.contest_id),
                "from": "1",
                "count": "5000",
            },
            headers=api_headers,
            timeout_ms=60000,
        )
        api_json = _parse_api_json(api_resp)
        if (
            api_resp.ok
            and isinstance(api_json, dict)
            and api_json.get("status") == "OK"
        ):
            api_succeeded = True
            rows = api_json.get("result") or []
            candidates.extend(_parse_contest_status_rows(rows, contest, seen_ids))
            log(f"Found {len(candidates)} candidate submission(s) via CF API ({len(rows)} row(s)).")
        else:
            comment = (
                str(api_json.get("comment") or "").strip()
                if isinstance(api_json, dict)
                else ""
            )
            detail = (
                comment
                or api_resp.error
                or api_resp.status_text
                or "unexpected response"
            )
            log(
                f"/api/contest.status unavailable "
                f"(HTTP {api_resp.status}, via {api_resp.executed_in}): {detail}"
            )
            client_info = self.server.status_dict().get("client_info") or {}
            ext_ver = str(client_info.get("version") or "")
            if ext_ver and ext_ver != _EXPECTED_EXTENSION_VERSION:
                log(
                    f"Extension v{ext_ver} connected (expected v{_EXPECTED_EXTENSION_VERSION}); "
                    "reload the unpacked extension in Chrome/Edge to enable Referer injection."
                )
            if contest.kind == "group":
                log(
                    "Note: /api/contest.status for group contests requires manager access "
                    "in the group and an active Codeforces login in your browser."
                )

        # 2. HTML status fallback when /api/contest.status is unavailable.
        if not api_succeeded:
            idx_clean = problem_index.strip() if problem_index else ""
            primary_status_path = (
                f"{contest.base_path}/status/{idx_clean}"
                if idx_clean
                else f"{contest.base_path}/status"
            )
            buckets_to_fetch = tuple(
                b for b in (needed_buckets or TARGET_BUCKETS) if b in _BUCKET_TO_CF_VERDICT
            )
            filtered_cands, used_filter = await self._scan_filtered_html_status(
                primary_status_path,
                target,
                seen_ids,
                frame_problem_index=idx_clean or "anyProblem",
                buckets=buckets_to_fetch or TARGET_BUCKETS,
                max_status_pages=max_status_pages,
                log=log,
            )
            candidates.extend(filtered_cands)

            if not used_filter:
                raw_total = 0
                if idx_clean:
                    prob_cands, raw_total = await self._scan_html_status_pages(
                        f"{contest.base_path}/status/{idx_clean}",
                        target,
                        seen_ids,
                        max_status_pages,
                        log,
                    )
                    candidates.extend(prob_cands)
                if not idx_clean or raw_total == 0:
                    gen_cands, _ = await self._scan_html_status_pages(
                        f"{contest.base_path}/status",
                        target,
                        seen_ids,
                        max_status_pages,
                        log,
                    )
                    candidates.extend(gen_cands)

        if api_succeeded:
            if candidates:
                self._contest_pool_cache[cache_key] = candidates
                self._contest_pool_from_api[cache_key] = True
            else:
                self.invalidate_contest_cache(contest)
        elif candidates:
            existing = list(self._contest_pool_cache.get(cache_key) or [])
            by_id = {c.submission_id: c for c in existing}
            for cand in candidates:
                by_id[cand.submission_id] = cand
            self._contest_pool_cache[cache_key] = list(by_id.values())
            self._contest_pool_from_api[cache_key] = False
        elif cache_key not in self._contest_pool_cache:
            self.invalidate_contest_cache(contest)
        return candidates

    async def _scan_filtered_html_status(
        self,
        status_path: str,
        target: ParsedTarget,
        seen_ids: set[int],
        *,
        frame_problem_index: str,
        buckets: tuple[str, ...],
        max_status_pages: int,
        log: Callable[[str], None],
    ) -> tuple[list[SubmissionCandidate], bool]:
        """Switch Codeforces status filter per verdict via `setupSubmissionFilter` POST."""
        collected: list[SubmissionCandidate] = []
        status_ref = f"{CF_BASE_URL}{status_path}"
        init_resp = await self._request_with_backoff(
            "GET",
            status_path,
            headers={"Referer": status_ref},
            timeout_ms=20000,
        )
        if not init_resp.ok or not init_resp.body:
            return collected, False
        wall = is_cloudflare_or_login_wall(init_resp.body, init_resp.status)
        if wall:
            log(wall)
            return collected, False

        tta_val, csrf_val = _extract_status_form_tokens(init_resp.body)
        for cand in parse_status_page_html(init_resp.body, target):
            if cand.submission_id not in seen_ids:
                seen_ids.add(cand.submission_id)
                collected.append(cand)

        def _build_filter_payload(cf_verdict: str) -> dict[str, str]:
            payload: dict[str, str] = {
                "action": "setupSubmissionFilter",
                "frameProblemIndex": frame_problem_index,
                "verdictName": cf_verdict,
                "programTypeForInvoker": "anyProgramTypeForInvoker",
                "comparisonType": "NOT_USED",
                "judgedTestCount": "",
                "participantTypeName": "anyParticipantType",
                "participantSubstring": "",
            }
            if tta_val:
                payload["_tta"] = tta_val
            if csrf_val:
                payload["csrf_token"] = csrf_val
            return payload

        any_filter_ok = False
        for bucket in buckets:
            cf_verdict = _BUCKET_TO_CF_VERDICT[bucket]
            log(f"Filtering {status_path} by verdict={cf_verdict}...")
            resp = await self._request_with_backoff(
                "POST",
                status_path,
                data=_build_filter_payload(cf_verdict),
                headers={"Referer": status_ref},
                data_type="form",
                include_csrf=True,
                timeout_ms=20000,
            )
            if not resp.ok or not resp.body:
                continue
            f_wall = is_cloudflare_or_login_wall(resp.body, resp.status)
            if f_wall:
                log(f_wall)
                break
            any_filter_ok = True
            new_tta, new_csrf = _extract_status_form_tokens(resp.body)
            if new_tta:
                tta_val = new_tta
            if new_csrf:
                csrf_val = new_csrf

            bucket_found = 0
            for cand in parse_status_page_html(resp.body, target):
                if cand.submission_id not in seen_ids:
                    seen_ids.add(cand.submission_id)
                    collected.append(cand)
                if cand.bucket == bucket:
                    bucket_found += 1

            # Paginate page 2+ only if page 1 didn't yield enough for this bucket.
            if bucket_found < 3 and max_status_pages > 1:
                extra, _ = await self._scan_html_status_pages(
                    status_path,
                    target,
                    seen_ids,
                    min(max_status_pages, 3),
                    log,
                    start_page=2,
                )
                collected.extend(extra)

        if any_filter_ok:
            with contextlib.suppress(Exception):
                await self._paced_request(
                    "POST",
                    status_path,
                    data=_build_filter_payload("anyVerdict"),
                    headers={"Referer": status_ref},
                    data_type="form",
                    include_csrf=True,
                    timeout_ms=10000,
                )
        return collected, any_filter_ok

    async def _scan_html_status_pages(
        self,
        base_status_path: str,
        target: ParsedTarget,
        seen_ids: set[int],
        max_status_pages: int,
        log: Callable[[str], None],
        *,
        start_page: int = 1,
    ) -> tuple[list[SubmissionCandidate], int]:
        collected: list[SubmissionCandidate] = []
        seen_raw_ids: set[int] = set()
        for page in range(max(1, start_page), max(1, max_status_pages) + 1):
            status_path = (
                base_status_path if page == 1 else f"{base_status_path}/page/{page}"
            )
            log(f"Scanning HTML status page {page}: {status_path}...")
            page_resp = await self._request_with_backoff("GET", status_path)
            if not page_resp.ok or not page_resp.body:
                break
            wall = is_cloudflare_or_login_wall(page_resp.body, page_resp.status)
            if wall:
                log(wall)
                break
            raw_ids = extract_status_submission_ids(page_resp.body)
            if raw_ids and all(rid in seen_raw_ids for rid in raw_ids):
                break
            seen_raw_ids.update(raw_ids)
            parsed = parse_status_page_html(page_resp.body, target)
            if not raw_ids and not parsed:
                break
            for cand in parsed:
                if cand.submission_id not in seen_ids:
                    seen_ids.add(cand.submission_id)
                    collected.append(cand)
        return collected, len(seen_raw_ids)

    def select_problem_candidates(
        self,
        pool: list[SubmissionCandidate],
        problem_index: str,
        config: SolutionDumpConfig,
    ) -> dict[str, list[SubmissionCandidate]]:
        idx_norm = problem_index.strip().upper()
        grouped: dict[str, list[SubmissionCandidate]] = {b: [] for b in TARGET_BUCKETS}

        for cand in pool:
            if cand.problem_index.strip().upper() != idx_norm:
                continue
            if not _matches_language_filter(cand.language, config.languages):
                continue
            if cand.bucket in grouped:
                grouped[cand.bucket].append(cand)

        for bucket in TARGET_BUCKETS:
            grouped[bucket].sort(key=_candidate_priority)

        return grouped

    async def _paced_request(
        self,
        method: str,
        endpoint: str,
        *,
        data: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        data_type: str = "auto",
        include_csrf: bool = False,
        timeout_ms: int = 15000,
    ) -> ExtensionResponse:
        if self._request_delay_s > 0 and self._last_request_at > 0:
            elapsed = time.monotonic() - self._last_request_at
            remaining = self._request_delay_s - elapsed
            if remaining > 0:
                await asyncio.sleep(remaining)
        try:
            return await self.server.request(
                endpoint,
                method=method,
                data=data,
                params=params,
                headers=headers,
                data_type=data_type,
                include_csrf=include_csrf,
                timeout_ms=timeout_ms,
            )
        finally:
            self._last_request_at = time.monotonic()

    async def _request_with_backoff(
        self,
        method: str,
        endpoint: str,
        *,
        data: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        data_type: str = "auto",
        include_csrf: bool = False,
        timeout_ms: int = 15000,
    ) -> ExtensionResponse:
        resp = await self._paced_request(
            method,
            endpoint,
            data=data,
            params=params,
            headers=headers,
            data_type=data_type,
            include_csrf=include_csrf,
            timeout_ms=timeout_ms,
        )
        for backoff_s in (2.5, 5.0, 10.0):
            if resp.status not in {429, 503}:
                break
            logger.warning(
                "Codeforces returned HTTP %s on %s; waiting %.1fs before retry...",
                resp.status,
                endpoint,
                backoff_s,
            )
            await asyncio.sleep(backoff_s)
            resp = await self._paced_request(
                method,
                endpoint,
                data=data,
                params=params,
                headers=headers,
                data_type=data_type,
                include_csrf=include_csrf,
                timeout_ms=timeout_ms,
            )
        return resp

    async def fetch_submission_source(
        self,
        base_path: str,
        candidate: SubmissionCandidate,
    ) -> str | None:
        base_clean = base_path.rstrip("/")
        prob_suffix = f"/{candidate.problem_index.strip()}" if candidate.problem_index.strip() else ""
        status_ref = (
            f"{CF_BASE_URL}{base_clean}/status{prob_suffix}"
            if base_clean.startswith("/")
            else CF_BASE_URL
        )
        ajax_headers = {
            "Referer": status_ref,
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "X-Requested-With": "XMLHttpRequest",
        }
        # 1. Try fast AJAX endpoint with CSRF token (group path first for group contests).
        for endpoint in _submit_source_endpoints(base_clean):
            ajax_resp = await self._request_with_backoff(
                "POST",
                endpoint,
                data={"submissionId": str(candidate.submission_id)},
                headers=ajax_headers,
                data_type="form",
                include_csrf=True,
                timeout_ms=15000,
            )
            ajax_json = _parse_api_json(ajax_resp)
            if (
                ajax_resp.ok
                and isinstance(ajax_json, dict)
                and isinstance(ajax_json.get("source"), str)
            ):
                normalized = (
                    ajax_json["source"].replace("\r\n", "\n").replace("\r", "\n")
                )
                if is_valid_submission_source(normalized):
                    return normalized

        # 2. Fallback to full submission HTML page.
        sub_path = f"{base_clean}/submission/{candidate.submission_id}"
        html_resp = await self._request_with_backoff(
            "GET", sub_path, headers={"Referer": status_ref}, timeout_ms=15000
        )
        if html_resp.ok and html_resp.body:
            return parse_submission_source_html(html_resp.body)
        return None

    async def dump_solutions_for_problem(
        self,
        contest: DetectedContest,
        target: ParsedTarget,
        problem_index: str,
        problem_dir: Path,
        *,
        config: SolutionDumpConfig | None = None,
        force_refresh: bool = False,
        on_log: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        cfg = config or SolutionDumpConfig()
        self._request_delay_s = max(0.0, float(cfg.request_delay_s))

        def log(msg: str) -> None:
            if on_log:
                on_log(msg)

        targets = cfg.target_counts()
        needed_buckets = tuple(b for b in TARGET_BUCKETS if targets[b] > 0)
        pool = await self.get_contest_candidates(
            contest,
            target,
            problem_index=problem_index,
            needed_buckets=needed_buckets or TARGET_BUCKETS,
            force_refresh=force_refresh,
            max_status_pages=cfg.max_status_pages,
            on_log=log,
        )
        grouped = self.select_problem_candidates(pool, problem_index, cfg)

        solutions_dir = problem_dir / "solutions"
        solutions_dir.mkdir(parents=True, exist_ok=True)

        dumped_records: list[dict[str, Any]] = []
        saved_files: list[str] = []
        counts: dict[str, int] = {b: 0 for b in TARGET_BUCKETS}

        for bucket in TARGET_BUCKETS:
            needed = targets[bucket]
            if needed <= 0:
                continue
            bucket_candidates = grouped[bucket]
            if not bucket_candidates:
                log(f"No {bucket} candidates found for problem {problem_index}.")
                continue

            bucket_dir = solutions_dir / bucket
            bucket_dir.mkdir(parents=True, exist_ok=True)
            for existing in bucket_dir.iterdir():
                if existing.is_file():
                    try:
                        txt = existing.read_text(encoding="utf-8", errors="replace")
                        if not is_valid_submission_source(txt):
                            existing.unlink(missing_ok=True)
                    except OSError:
                        pass

            # Try plenty of candidates in case multiple gym submissions return 'N/A' / hidden source.
            max_tries = max(needed * 25, needed + 40)
            for cand in bucket_candidates[:max_tries]:
                if counts[bucket] >= needed:
                    break
                source = await self.fetch_submission_source(contest.base_path, cand)
                if not is_valid_submission_source(source):
                    log(
                        f"Skipped {bucket} submission {cand.submission_id} "
                        "(source unavailable / N/A); trying another..."
                    )
                    continue
                assert source is not None

                ext = language_to_extension(cand.language)
                filename = f"{cand.submission_id}{ext}"
                out_path = bucket_dir / filename
                out_path.write_text(
                    source if source.endswith("\n") else source + "\n",
                    encoding="utf-8",
                )

                rel_file = f"{bucket}/{filename}"
                rel_problem_file = f"solutions/{rel_file}"
                saved_files.append(rel_problem_file)
                counts[bucket] += 1
                dumped_records.append(
                    {
                        "submission_id": cand.submission_id,
                        "verdict": cand.verdict,
                        "bucket": bucket,
                        "language": cand.language,
                        "file": rel_file,
                        "author": cand.author,
                        "time_ms": cand.time_ms,
                        "memory_bytes": cand.memory_bytes,
                        "passed_test_count": cand.passed_test_count,
                        "url": cand.url,
                    }
                )
                log(
                    f"Saved {rel_problem_file} ({cand.language}, passed {cand.passed_test_count})"
                )

        manifest = {
            "contest_id": contest.contest_id,
            "kind": contest.kind,
            "problem_index": problem_index,
            "updated_at": dt.datetime.now().astimezone().isoformat(),
            "counts": counts,
            "solutions": dumped_records,
        }
        manifest_path = solutions_dir / "manifest.json"
        manifest_path.write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        saved_files.append("solutions/manifest.json")

        return {
            "counts": counts,
            "total": len(dumped_records),
            "manifest_path": str(manifest_path),
            "saved_files": saved_files,
        }


def make_dump_solutions_pipeline_step(
    server: CodeforcesBridgeServer,
    *,
    config: SolutionDumpConfig | None = None,
    fetcher: SolutionFetcher | None = None,
) -> PipelineStep:
    """Create a PipelineStep that dumps AC/WA/TLE/RE solutions into `<problem_dir>/solutions/`."""
    shared_fetcher = fetcher or SolutionFetcher(server)

    async def _step_dump_solutions(ctx: ProblemContext) -> str:
        def _log(msg: str) -> None:
            ctx.emit_chat("tool", msg, step_label="Dump Solutions")

        res = await shared_fetcher.dump_solutions_for_problem(
            ctx.contest,
            ctx.target,
            ctx.problem.index,
            ctx.problem_dir,
            config=config,
            on_log=_log,
        )
        for rel in res["saved_files"]:
            if rel not in ctx.flow.saved_files:
                ctx.flow.saved_files.append(rel)

        total = int(res["total"])
        c = res["counts"]
        summary = f"AC:{c['AC']} WA:{c['WA']} TLE:{c['TLE']} RE:{c['RE']}"
        if total == 0:
            raise SkipStep(
                "No viewable AC/WA/TLE/RE sources found (enable Coach Mode on Gym if hidden)"
            )

        ctx.emit_chat(
            "step",
            f"Saved {total} solution(s) ({summary}) in solutions/",
            step_label="Dump Solutions",
            force_emit=True,
        )
        return summary

    return PipelineStep("dump_solutions", "Dump Solutions", _step_dump_solutions)
