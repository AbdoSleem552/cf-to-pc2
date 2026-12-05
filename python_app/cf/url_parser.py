from __future__ import annotations

import re
from urllib.parse import urlparse

from .models import CF_BASE_URL, ParsedTarget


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


def is_cloudflare_or_login_wall(html_text: str, status: int) -> str | None:
    """Detect Cloudflare challenge or Codeforces login gate in an HTML response."""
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
        'name="handleOrEmail"' in html_text
        and 'table class="problems"' not in html_text
        and "problem-statement" not in html_text
    ):
        return (
            "Codeforces requires you to be logged in to access this contest/gym. "
            "Log in on codeforces.com in Chrome and try again."
        )
    return None
