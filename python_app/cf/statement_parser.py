from __future__ import annotations

import re
from typing import Any
from urllib.parse import urljoin

from lxml import html as lxml_html

from .models import (
    CF_BASE_URL,
    DetectedAttachment,
    DetectedProblem,
    ParsedTarget,
    SampleTest,
)


def has_css_class(cls: str) -> str:
    """Build an XPath predicate matching an exact CSS class token."""
    return f'contains(concat(" ", normalize-space(@class), " "), " {cls} ")'


def clean_text(text: str) -> str:
    """Collapse arbitrary runs of whitespace into single spaces."""
    return re.sub(r"\s+", " ", text).strip()


def _strip_leading_label(el: Any, label_class: str) -> str:
    clone = lxml_html.fromstring(lxml_html.tostring(el))
    for lbl in clone.xpath(f".//*[{has_css_class(label_class)}]"):
        lbl.drop_tree()
    return clean_text(clone.text_content())


def _extract_pre_text(pre_el: Any) -> str:
    line_divs = pre_el.xpath(f".//div[{has_css_class('test-example-line')}]")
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
        title = clean_text(sidebar_title_links[0].text_content())

    if not title:
        captions = doc.xpath('//div[contains(@class, "caption")]')
        for cap in captions:
            txt = clean_text(cap.text_content())
            if txt and txt.lower() not in {"problems", "contest materials"}:
                title = txt
                break

    if not title:
        title_els = doc.xpath("//title")
        if title_els:
            raw_title = clean_text(title_els[0].text_content())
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
        index_text = clean_text(
            id_links[0].text_content() if id_links else id_cell.text_content()
        )
        if not index_text or index_text in seen_indices:
            continue

        href = id_links[0].get("href", "") if id_links else ""
        name_links = info_cell.xpath('.//a[contains(@href, "/problem/")]')
        if not name_links:
            name_links = info_cell.xpath(".//a")
        name_text = (
            clean_text(name_links[0].text_content()) if name_links else index_text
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
            notice_text = clean_text(notice_els[0].text_content())
            io_divs = notice_els[0].xpath("./div")
            if io_divs:
                input_output = clean_text(io_divs[0].text_content())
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
        link_title = clean_text(link.text_content()) or full_url.rsplit("/", 1)[-1]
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
                    txt = clean_text(li.text_content())
                    if txt:
                        lines.append(f"{prefix} {txt}")
                lines.append("")
            else:
                txt = clean_text(block.text_content())
                if txt:
                    lines.append(txt)
                    lines.append("")

        direct_ps = section.xpath("./text()")
        direct_text = clean_text(" ".join(direct_ps))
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
    raw_title = clean_text(title_els[0].text_content()) if title_els else ""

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
    sample_blocks = stmt_el.xpath(f".//div[{has_css_class('sample-test')}]")
    for block in sample_blocks:
        inputs = block.xpath(f".//div[{has_css_class('input')}]//pre")
        outputs = block.xpath(f".//div[{has_css_class('output')}]//pre")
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
