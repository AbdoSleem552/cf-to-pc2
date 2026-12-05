from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any
from urllib.parse import urljoin, urlparse

from lxml import html as lxml_html

CF_BASE_URL = "https://codeforces.com"


@dataclass
class ParsedTarget:
    """Normalized Codeforces contest, gym, or group target."""

    kind: str  # "contest" | "gym" | "group"
    contest_id: int
    group_id: str | None = None
    problem_index: str | None = None
    explicit_kind: bool = False

    @property
    def base_path(self) -> str:
        if self.kind == "group" and self.group_id:
            return f"/group/{self.group_id}/contest/{self.contest_id}"
        if self.kind == "gym":
            return f"/gym/{self.contest_id}"
        return f"/contest/{self.contest_id}"

    @property
    def url(self) -> str:
        return f"{CF_BASE_URL}{self.base_path}"

    def alternate_contest_or_gym(self) -> ParsedTarget | None:
        if self.kind == "contest":
            return ParsedTarget(
                kind="gym",
                contest_id=self.contest_id,
                problem_index=self.problem_index,
                explicit_kind=False,
            )
        if self.kind == "gym":
            return ParsedTarget(
                kind="contest",
                contest_id=self.contest_id,
                problem_index=self.problem_index,
                explicit_kind=False,
            )
        return None


@dataclass
class SampleTest:
    """Single sample input/output test case."""

    index: int
    input_text: str
    output_text: str


@dataclass
class DetectedProblem:
    """Metadata and optional full statement for a detected problem."""

    index: str
    name: str
    url: str
    time_limit: str = ""
    memory_limit: str = ""
    input_output: str = ""
    tags: list[str] = field(default_factory=list)
    rating: int | None = None
    samples: list[SampleTest] = field(default_factory=list)
    statement_html: str = ""
    statement_text: str = ""
    image_urls: list[str] = field(default_factory=list)

    @property
    def has_statement(self) -> bool:
        return bool(self.statement_html.strip() or self.statement_text.strip())

    def limits_summary(self) -> str:
        parts = [p for p in (self.time_limit, self.memory_limit) if p]
        return ", ".join(parts)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DetectedAttachment:
    """Contest/gym downloadable attachment or PDF statement."""

    title: str
    url: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DetectedContest:
    """Full detected contest or gym metadata, problems, and attachments."""

    contest_id: int
    kind: str
    title: str
    url: str
    base_path: str
    group_id: str | None = None
    problems: list[DetectedProblem] = field(default_factory=list)
    attachments: list[DetectedAttachment] = field(default_factory=list)
    source: str = "html"

    def to_dict(self) -> dict[str, Any]:
        return {
            "contest_id": self.contest_id,
            "kind": self.kind,
            "group_id": self.group_id,
            "title": self.title,
            "url": self.url,
            "base_path": self.base_path,
            "source": self.source,
            "problems": [p.to_dict() for p in self.problems],
            "attachments": [a.to_dict() for a in self.attachments],
        }


def sanitize_filename(name: str, fallback: str = "item") -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name).strip(" ._")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:100].rstrip(" ._") or fallback


def parse_contest_input(raw_input: str, kind_hint: str = "auto") -> ParsedTarget:
    """Parse a contest/gym ID or Codeforces URL into a normalized target."""
    text = raw_input.strip()
    if not text:
        raise ValueError("Please enter a Codeforces contest/gym ID or URL.")

    hint = kind_hint.strip().lower()
    if hint not in {"auto", "contest", "gym"}:
        hint = "auto"

    if re.fullmatch(r"\d+", text):
        cid = int(text)
        if hint == "auto":
            guessed = "gym" if cid >= 100000 else "contest"
            return ParsedTarget(kind=guessed, contest_id=cid, explicit_kind=False)
        return ParsedTarget(kind=hint, contest_id=cid, explicit_kind=True)

    candidate = text
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", candidate):
        if candidate.startswith("/"):
            candidate = f"{CF_BASE_URL}{candidate}"
        else:
            candidate = f"https://{candidate}"

    parsed = urlparse(candidate)
    path = parsed.path

    group_match = re.search(
        r"/group/([A-Za-z0-9]+)/contest/(\d+)(?:/problem/([A-Za-z0-9]+))?",
        path,
    )
    if group_match:
        return ParsedTarget(
            kind="group",
            group_id=group_match.group(1),
            contest_id=int(group_match.group(2)),
            problem_index=group_match.group(3),
            explicit_kind=True,
        )

    gym_match = re.search(r"/gym/(\d+)(?:/problem/([A-Za-z0-9]+))?", path)
    if gym_match:
        return ParsedTarget(
            kind="gym",
            contest_id=int(gym_match.group(1)),
            problem_index=gym_match.group(2),
            explicit_kind=True,
        )

    contest_match = re.search(r"/contest/(\d+)(?:/problem/([A-Za-z0-9]+))?", path)
    if contest_match:
        return ParsedTarget(
            kind="contest",
            contest_id=int(contest_match.group(1)),
            problem_index=contest_match.group(2),
            explicit_kind=True,
        )

    problemset_match = re.search(
        r"/problemset/problem/(\d+)/([A-Za-z0-9]+)", path
    )
    if problemset_match:
        cid = int(problemset_match.group(1))
        kind = "gym" if cid >= 100000 else "contest"
        return ParsedTarget(
            kind=kind,
            contest_id=cid,
            problem_index=problemset_match.group(2),
            explicit_kind=False,
        )

    raise ValueError(
        f"Could not extract a contest/gym ID or URL from: {raw_input!r}"
    )


def _has_class(cls: str) -> str:
    return f'contains(concat(" ", normalize-space(@class), " "), " {cls} ")'


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _strip_leading_label(el: Any, label_class: str) -> str:
    clone = lxml_html.fromstring(lxml_html.tostring(el))
    for lbl in clone.xpath(f".//*[{_has_class(label_class)}]"):
        lbl.drop_tree()
    return _clean_text(clone.text_content())


def _extract_pre_text(pre_el: Any) -> str:
    line_divs = pre_el.xpath(f".//div[{_has_class('test-example-line')}]")
    if line_divs:
        lines = ["".join(div.itertext()).rstrip("\r\n") for div in line_divs]
        result = "\n".join(lines).strip("\r\n")
        return result + "\n" if result else ""

    clone = lxml_html.fromstring(lxml_html.tostring(pre_el))
    for br in clone.xpath(".//br"):
        br.tail = "\n" + (br.tail or "")
    text = clone.text_content().replace("\r\n", "\n").replace("\r", "\n")
    text = text.strip("\n")
    return text + "\n" if text else ""


def is_cloudflare_or_login_wall(html_text: str, status: int) -> str | None:
    if status == 403 and (
        "Just a moment" in html_text
        or "cf-browser-verification" in html_text
        or "Checking your browser" in html_text
    ):
        return (
            "Cloudflare blocked the request. Open https://codeforces.com in your "
            "browser, complete any verification, and try again."
        )
    if (
        "name=\"handleOrEmail\"" in html_text
        and "table class=\"problems\"" not in html_text
        and "problem-statement" not in html_text
    ):
        return (
            "Codeforces requires you to be logged in to access this contest/gym. "
            "Log in on codeforces.com in Chrome and try again."
        )
    return None


def parse_contest_list_page(
    html_text: str, target: ParsedTarget
) -> tuple[str, list[DetectedProblem], list[DetectedAttachment]]:
    """Parse a Codeforces /contest/{id}, /gym/{id}, or /group/.../contest/{id} page."""
    doc = lxml_html.fromstring(html_text)

    title = ""
    sidebar_title_links = doc.xpath(
        '//div[@id="sidebar"]//table[contains(@class, "rtable")]//th//a'
    )
    if sidebar_title_links:
        title = _clean_text(sidebar_title_links[0].text_content())

    if not title:
        captions = doc.xpath('//div[contains(@class, "caption")]')
        for cap in captions:
            txt = _clean_text(cap.text_content())
            if txt and txt.lower() not in {"problems", "contest materials"}:
                title = txt
                break

    if not title:
        title_els = doc.xpath("//title")
        if title_els:
            raw_title = _clean_text(title_els[0].text_content())
            raw_title = re.sub(r"^Dashboard\s*-\s*", "", raw_title)
            raw_title = re.sub(r"\s*-\s*Codeforces\s*$", "", raw_title)
            title = raw_title

    if not title:
        title = f"{target.kind.title()} {target.contest_id}"

    problems: list[DetectedProblem] = []
    seen_indices: set[str] = set()
    rows = doc.xpath('//table[contains(@class, "problems")]//tr')
    for row in rows:
        if row.xpath("./th"):
            continue
        tds = row.xpath("./td")
        if len(tds) < 2:
            continue

        id_cell = tds[0]
        info_cell = tds[1]

        id_links = id_cell.xpath(".//a")
        index_text = _clean_text(
            id_links[0].text_content() if id_links else id_cell.text_content()
        )
        if not index_text or index_text in seen_indices:
            continue

        href = id_links[0].get("href", "") if id_links else ""
        name_links = info_cell.xpath('.//a[contains(@href, "/problem/")]')
        if not name_links:
            name_links = info_cell.xpath(".//a")
        name_text = (
            _clean_text(name_links[0].text_content()) if name_links else index_text
        )
        if not href and name_links:
            href = name_links[0].get("href", "")

        problem_url = (
            urljoin(CF_BASE_URL, href)
            if href
            else f"{target.url}/problem/{index_text}"
        )

        notice_els = info_cell.xpath('.//div[contains(@class, "notice")]')
        time_limit = ""
        memory_limit = ""
        input_output = ""
        if notice_els:
            notice_text = _clean_text(notice_els[0].text_content())
            io_divs = notice_els[0].xpath("./div")
            if io_divs:
                input_output = _clean_text(io_divs[0].text_content())
            limit_match = re.search(
                r"([\d.]+\s*seconds?)\s*,\s*(\d+\s*(?:megabytes?|MB|gigabytes?|GB))",
                notice_text,
                re.IGNORECASE,
            )
            if limit_match:
                time_limit = limit_match.group(1)
                memory_limit = limit_match.group(2)

        seen_indices.add(index_text)
        problems.append(
            DetectedProblem(
                index=index_text,
                name=name_text,
                url=problem_url,
                time_limit=time_limit,
                memory_limit=memory_limit,
                input_output=input_output,
            )
        )

    attachments: list[DetectedAttachment] = []
    seen_att_urls: set[str] = set()
    sidebar_links = doc.xpath('//div[@id="sidebar"]//a[@href]')
    for link in sidebar_links:
        href = (link.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:")):
            continue
        full_url = urljoin(CF_BASE_URL, href)
        lower_url = full_url.lower()
        is_attachment = (
            "/attachments/" in lower_url
            or lower_url.endswith((".pdf", ".zip", ".rar", ".7z", ".tar.gz", ".txt"))
        )
        if not is_attachment or full_url in seen_att_urls:
            continue
        seen_att_urls.add(full_url)
        link_title = _clean_text(link.text_content()) or full_url.rsplit("/", 1)[-1]
        attachments.append(DetectedAttachment(title=link_title, url=full_url))

    return title, problems, attachments


def _statement_to_markdown(
    stmt_el: Any,
    index: str,
    name: str,
    time_limit: str,
    memory_limit: str,
    input_output: str,
    samples: list[SampleTest],
) -> str:
    lines: list[str] = [f"# {index}. {name}", ""]
    meta_parts = []
    if time_limit:
        meta_parts.append(f"**Time Limit:** {time_limit}")
    if memory_limit:
        meta_parts.append(f"**Memory Limit:** {memory_limit}")
    if input_output:
        meta_parts.append(f"**I/O:** {input_output}")
    if meta_parts:
        lines.append(" | ".join(meta_parts))
        lines.append("")

    clone = lxml_html.fromstring(lxml_html.tostring(stmt_el))
    for selector in (
        './/div[contains(@class, "header")]',
        './/div[contains(@class, "sample-tests")]',
    ):
        for node in clone.xpath(selector):
            node.drop_tree()

    for section in clone.xpath("./div"):
        cls = section.get("class") or ""
        if "input-specification" in cls:
            lines.append("## Input")
        elif "output-specification" in cls:
            lines.append("## Output")
        elif "note" in cls:
            lines.append("## Note")

        section_titles = section.xpath('.//div[contains(@class, "section-title")]')
        for st in section_titles:
            st.drop_tree()

        for block in section.xpath("./p | ./ul | ./ol | ./pre | ./div"):
            tag = block.tag.lower()
            if tag == "pre":
                pre_txt = _extract_pre_text(block).rstrip("\n")
                if pre_txt:
                    lines.extend(["```", pre_txt, "```", ""])
            elif tag in {"ul", "ol"}:
                for i, li in enumerate(block.xpath("./li"), start=1):
                    prefix = f"{i}." if tag == "ol" else "-"
                    txt = _clean_text(li.text_content())
                    if txt:
                        lines.append(f"{prefix} {txt}")
                lines.append("")
            else:
                txt = _clean_text(block.text_content())
                if txt:
                    lines.append(txt)
                    lines.append("")

        direct_ps = section.xpath("./text()")
        direct_text = _clean_text(" ".join(direct_ps))
        if direct_text:
            lines.append(direct_text)
            lines.append("")

    if samples:
        lines.append("## Samples")
        lines.append("")
        for sample in samples:
            lines.append(f"### Sample {sample.index} Input")
            lines.append("```")
            lines.append(sample.input_text.rstrip("\n"))
            lines.append("```")
            lines.append(f"### Sample {sample.index} Output")
            lines.append("```")
            lines.append(sample.output_text.rstrip("\n"))
            lines.append("```")
            lines.append("")

    return "\n".join(lines).strip() + "\n"


def _parse_single_statement_element(
    stmt_el: Any,
    target: ParsedTarget,
    fallback_index: str | None = None,
) -> DetectedProblem | None:
    title_els = stmt_el.xpath('.//div[contains(@class, "header")]/div[contains(@class, "title")]')
    raw_title = _clean_text(title_els[0].text_content()) if title_els else ""

    index = fallback_index or ""
    name = raw_title
    title_match = re.match(r"^([A-Za-z0-9]+)\.\s*(.+)$", raw_title)
    if title_match:
        if not index:
            index = title_match.group(1)
        name = title_match.group(2).strip()

    if not index:
        return None
    if not name:
        name = index

    time_els = stmt_el.xpath('.//div[contains(@class, "time-limit")]')
    mem_els = stmt_el.xpath('.//div[contains(@class, "memory-limit")]')
    in_els = stmt_el.xpath('.//div[contains(@class, "input-file")]')
    out_els = stmt_el.xpath('.//div[contains(@class, "output-file")]')

    time_limit = _strip_leading_label(time_els[0], "property-title") if time_els else ""
    memory_limit = _strip_leading_label(mem_els[0], "property-title") if mem_els else ""
    in_spec = _strip_leading_label(in_els[0], "property-title") if in_els else ""
    out_spec = _strip_leading_label(out_els[0], "property-title") if out_els else ""
    if in_spec and out_spec:
        input_output = f"{in_spec} / {out_spec}"
    else:
        input_output = in_spec or out_spec

    samples: list[SampleTest] = []
    sample_blocks = stmt_el.xpath(f".//div[{_has_class('sample-test')}]")
    for block in sample_blocks:
        inputs = block.xpath(f".//div[{_has_class('input')}]//pre")
        outputs = block.xpath(f".//div[{_has_class('output')}]//pre")
        for in_pre, out_pre in zip(inputs, outputs, strict=False):
            samples.append(
                SampleTest(
                    index=len(samples) + 1,
                    input_text=_extract_pre_text(in_pre),
                    output_text=_extract_pre_text(out_pre),
                )
            )

    image_urls: list[str] = []
    seen_imgs: set[str] = set()
    for img in stmt_el.xpath(".//img[@src]"):
        src = (img.get("src") or "").strip()
        if not src or src.startswith("data:"):
            continue
        full_src = urljoin(f"{CF_BASE_URL}/", src)
        if full_src not in seen_imgs:
            seen_imgs.add(full_src)
            image_urls.append(full_src)

    stmt_html = lxml_html.tostring(stmt_el, encoding="unicode")
    stmt_md = _statement_to_markdown(
        stmt_el,
        index=index,
        name=name,
        time_limit=time_limit,
        memory_limit=memory_limit,
        input_output=input_output,
        samples=samples,
    )

    return DetectedProblem(
        index=index,
        name=name,
        url=f"{target.url}/problem/{index}",
        time_limit=time_limit,
        memory_limit=memory_limit,
        input_output=input_output,
        samples=samples,
        statement_html=stmt_html,
        statement_text=stmt_md,
        image_urls=image_urls,
    )


def parse_problems_statements_html(
    html_text: str,
    target: ParsedTarget,
    fallback_index: str | None = None,
) -> dict[str, DetectedProblem]:
    """Parse `/problems` multi-problem HTML or a single `/problem/{index}` page."""
    doc = lxml_html.fromstring(html_text)
    results: dict[str, DetectedProblem] = {}

    holders = doc.xpath('//div[contains(@class, "problemindexholder")]')
    if holders:
        for holder in holders:
            holder_idx = (holder.get("problemindex") or "").strip() or fallback_index
            stmt_els = holder.xpath('.//div[contains(@class, "problem-statement")]')
            if not stmt_els:
                continue
            parsed = _parse_single_statement_element(
                stmt_els[0], target, fallback_index=holder_idx
            )
            if parsed:
                results[parsed.index] = parsed
        return results

    stmt_els = doc.xpath('//div[contains(@class, "problem-statement")]')
    for stmt in stmt_els:
        parsed = _parse_single_statement_element(
            stmt, target, fallback_index=fallback_index
        )
        if parsed:
            results[parsed.index] = parsed

    return results


VERDICT_TO_BUCKET: dict[str, str] = {
    "OK": "AC",
    "WRONG_ANSWER": "WA",
    "TIME_LIMIT_EXCEEDED": "TLE",
    "RUNTIME_ERROR": "RE",
}


@dataclass
class SubmissionCandidate:
    """Metadata for one candidate Codeforces submission from status API or HTML."""

    submission_id: int
    problem_index: str
    verdict: str
    bucket: str
    language: str
    author: str = ""
    time_ms: int | None = None
    memory_bytes: int | None = None
    passed_test_count: int = 0
    url: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def language_to_extension(language: str) -> str:
    """Map a Codeforces programmingLanguage string to a source file extension."""
    low = language.lower()
    if "c++" in low or "g++" in low or "clang++" in low:
        return ".cpp"
    if re.search(r"\bgnu\s*c\b|\bc11\b|\bansi\s*c\b", low):
        return ".c"
    if "python" in low or "pypy" in low:
        return ".py"
    if "javascript" in low or "node" in low:
        return ".js"
    if "typescript" in low:
        return ".ts"
    if "java" in low:
        return ".java"
    if "kotlin" in low:
        return ".kt"
    if "rust" in low:
        return ".rs"
    if re.search(r"\bgo\b", low) or "golang" in low:
        return ".go"
    if "c#" in low or "mono" in low or ".net" in low:
        return ".cs"
    if "pascal" in low or "delphi" in low or "fpc" in low:
        return ".pas"
    if "ruby" in low:
        return ".rb"
    if "php" in low:
        return ".php"
    if "haskell" in low:
        return ".hs"
    if "scala" in low:
        return ".scala"
    return ".txt"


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


def parse_status_page_html(
    html_text: str, target: ParsedTarget
) -> list[SubmissionCandidate]:
    """Parse viewable submissions from Codeforces `<table class='status-frame-datatable'>`."""
    doc = lxml_html.fromstring(html_text)
    rows = doc.xpath('//table[contains(@class, "status-frame-datatable")]//tr')
    candidates: list[SubmissionCandidate] = []

    for row in rows:
        sub_links = row.xpath('.//a[contains(@href, "/submission/")]')
        if not sub_links:
            # Submissions without a hyperlink have hidden source code in Gym/contest.
            continue

        raw_id = row.get("data-submission-id") or _clean_text(sub_links[0].text_content())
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
                or _clean_text(verdict_spans[0].text_content())
            )
            verdict_full_text = _clean_text(verdict_spans[0].text_content())
        else:
            tds = row.xpath("./td")
            if len(tds) >= 6:
                verdict_full_text = _clean_text(tds[5].text_content())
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
        language = _clean_text(tds[4].text_content()) if len(tds) > 4 else ""
        author_links = row.xpath('.//a[contains(@href, "/profile/")]')
        author = _clean_text(author_links[0].text_content()) if author_links else ""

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


_UNAVAILABLE_SOURCE_MARKERS = frozenset(
    {
        "n/a",
        "none",
        "null",
        "source not available",
        "source is not available",
        "source code is not available",
        "source unavailable",
        "source is unavailable",
    }
)


def is_valid_submission_source(source: str | None) -> bool:
    """Return True when fetched submission source is non-empty and not an unavailable placeholder like 'N/A'."""
    if not source:
        return False
    stripped = source.strip()
    if not stripped:
        return False
    return stripped.lower() not in _UNAVAILABLE_SOURCE_MARKERS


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
