from __future__ import annotations

import re
from urllib.parse import urljoin

from lxml import html as lxml_html

from .models import (
    CF_BASE_URL,
    VERDICT_TO_BUCKET,
    ParsedTarget,
    SubmissionCandidate,
    is_valid_submission_source,
)
from .statement_parser import clean_text


def verdict_text_to_code(raw_verdict: str) -> str:
    """Normalize HTML verdict text or attribute into Codeforces API verdict code."""
    text = raw_verdict.strip()
    upper = text.upper()
    if upper in VERDICT_TO_BUCKET:
        return upper
    low = text.lower()
    if "accepted" in low or low == "ok" or "happy new year" in low:
        return "OK"
    if "wrong answer" in low:
        return "WRONG_ANSWER"
    if "time limit exceeded" in low:
        return "TIME_LIMIT_EXCEEDED"
    if "runtime error" in low:
        return "RUNTIME_ERROR"
    if "memory limit exceeded" in low:
        return "MEMORY_LIMIT_EXCEEDED"
    if "compilation error" in low:
        return "COMPILATION_ERROR"
    return upper or "UNKNOWN"


def extract_status_submission_ids(html_text: str) -> list[int]:
    """Return all raw `data-submission-id` values from a Codeforces status table."""
    if not html_text or not html_text.strip():
        return []
    doc = lxml_html.fromstring(html_text)
    rows = doc.xpath('//table[contains(@class, "status-frame-datatable")]//tr[@data-submission-id]')
    ids: list[int] = []
    for row in rows:
        raw_id = (row.get("data-submission-id") or "").strip()
        if raw_id.isdigit():
            ids.append(int(raw_id))
    return ids


def parse_status_page_html(
    html_text: str, target: ParsedTarget
) -> list[SubmissionCandidate]:
    """Parse viewable submissions from Codeforces `<table class='status-frame-datatable'>`."""
    doc = lxml_html.fromstring(html_text)
    rows = doc.xpath('//table[contains(@class, "status-frame-datatable")]//tr')
    candidates: list[SubmissionCandidate] = []

    for row in rows:
        sub_links = row.xpath(
            './/a[contains(@href, "/submission/") or contains(@class, "view-source")]'
        )
        if not sub_links:
            # Submissions without a hyperlink have hidden source code in Gym/contest.
            continue

        raw_id = row.get("data-submission-id") or clean_text(sub_links[0].text_content())
        id_match = re.search(r"(\d+)", raw_id or "")
        if not id_match:
            continue
        sub_id = int(id_match.group(1))

        prob_links = row.xpath('.//a[contains(@href, "/problem/")]')
        if not prob_links:
            continue
        prob_href = prob_links[0].get("href") or ""
        idx_match = re.search(r"/problem/([A-Za-z0-9]+)", prob_href)
        if not idx_match:
            continue
        prob_index = idx_match.group(1)

        verdict_spans = row.xpath(
            './/span[contains(@class, "submissionVerdictWrapper")]'
        )
        raw_verdict = ""
        verdict_full_text = ""
        if verdict_spans:
            raw_verdict = (
                verdict_spans[0].get("submissionverdict")
                or clean_text(verdict_spans[0].text_content())
            )
            verdict_full_text = clean_text(verdict_spans[0].text_content())
        else:
            tds = row.xpath("./td")
            if len(tds) >= 6:
                verdict_full_text = clean_text(tds[5].text_content())
                raw_verdict = verdict_full_text

        verdict_code = verdict_text_to_code(raw_verdict)
        bucket = VERDICT_TO_BUCKET.get(verdict_code)
        if bucket is None:
            continue

        passed_tests = 0
        test_match = re.search(
            r"(?:on\s+test|on\s+pretest)\s+(\d+)", verdict_full_text, re.IGNORECASE
        )
        if test_match:
            passed_tests = max(0, int(test_match.group(1)) - 1)
        elif bucket == "AC":
            passed_tests = 1

        tds = row.xpath("./td")
        language = clean_text(tds[4].text_content()) if len(tds) > 4 else ""
        author_links = row.xpath('.//a[contains(@href, "/profile/")]')
        author = clean_text(author_links[0].text_content()) if author_links else ""

        time_ms: int | None = None
        if len(tds) > 6:
            tm_match = re.search(
                r"(\d+)\s*ms", tds[6].text_content(), re.IGNORECASE
            )
            if tm_match:
                time_ms = int(tm_match.group(1))

        memory_bytes: int | None = None
        if len(tds) > 7:
            mem_match = re.search(
                r"(\d+)\s*(KB|MB)", tds[7].text_content(), re.IGNORECASE
            )
            if mem_match:
                val = int(mem_match.group(1))
                memory_bytes = (
                    val * 1024 * 1024
                    if mem_match.group(2).upper() == "MB"
                    else val * 1024
                )

        sub_href = sub_links[0].get("href") or ""
        sub_url = urljoin(CF_BASE_URL, sub_href) if sub_href else f"{target.url}/submission/{sub_id}"

        candidates.append(
            SubmissionCandidate(
                submission_id=sub_id,
                problem_index=prob_index,
                verdict=verdict_code,
                bucket=bucket,
                language=language,
                author=author,
                time_ms=time_ms,
                memory_bytes=memory_bytes,
                passed_test_count=passed_tests,
                url=sub_url,
            )
        )

    return candidates


def parse_submission_source_html(html_text: str) -> str | None:
    """Extract submission source code from `<pre id='program-source-text'>`."""
    if not html_text or not html_text.strip():
        return None
    doc = lxml_html.fromstring(html_text)
    pres = doc.xpath('//pre[@id="program-source-text"]')
    if not pres:
        return None
    source = pres[0].text_content()
    source = source.replace("\r\n", "\n").replace("\r", "\n")
    return source if is_valid_submission_source(source) else None
