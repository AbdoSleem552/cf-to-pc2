from __future__ import annotations

import re
import sys
from collections.abc import Callable
from pathlib import Path

_BUNDLE_ROOT = (
    Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    if bool(getattr(sys, "frozen", False))
    else Path(__file__).resolve().parent.parent
)
PROMPTS_DIR = _BUNDLE_ROOT / "prompts"

ChatEventCallback = Callable[[str, str, bool], None]  # (role, text, append_to_last)

TRANSIENT_BUSY_MARKERS = (
    "429",
    "502",
    "503",
    "504",
    "busy",
    "resource_exhausted",
    "resource exhausted",
    "rate limit",
    "rate_limit",
    "quota",
    "overload",
    "overloaded",
    "capacity",
    "unavailable",
    "try again",
    "too many requests",
    "temporarily",
    "timeout",
    "timed out",
    "connection reset",
    "broken pipe",
    "internal error",
)

DAILY_QUOTA_MARKERS = (
    "per day",
    "perday",
    "free_tier_requests",
    "freetier",
    "generate_content_free_tier_requests",
    "generaterequestsperday",
    "plan and billing details",
)


def list_prompts(prompts_dir: Path | None = None) -> list[str]:
    """List available prompt template names under `prompts/`."""
    root = prompts_dir or PROMPTS_DIR
    if not root.exists():
        return []
    return sorted(
        p.stem
        for p in root.iterdir()
        if p.is_file()
        and p.suffix.lower() in {".md", ".txt"}
        and p.name.lower() != "readme.md"
    )


def load_prompt(prompt_name: str, prompts_dir: Path | None = None) -> str:
    """Load raw markdown prompt instructions by name or filename."""
    root = prompts_dir or PROMPTS_DIR
    clean = prompt_name.strip()
    if not clean:
        raise ValueError("Prompt name must not be empty.")

    candidates = [
        root / clean,
        root / f"{clean}.md",
        root / f"{clean}.txt",
    ]
    for path in candidates:
        if path.is_file():
            return path.read_text(encoding="utf-8")

    available = ", ".join(list_prompts(root)) or "(none)"
    raise FileNotFoundError(
        f"Prompt {prompt_name!r} not found in {root}. Available prompts: {available}"
    )


def is_daily_quota_exhausted_error(exc: BaseException) -> bool:
    """Return True when Gemini API rejects due to daily/free-tier quota exhaustion."""
    parts = [type(exc).__name__, str(exc)]
    cause = getattr(exc, "__cause__", None)
    if cause is not None:
        parts.extend([type(cause).__name__, str(cause)])
    combined = " ".join(parts).lower()
    if any(marker in combined for marker in DAILY_QUOTA_MARKERS):
        return True
    delay_match = re.search(r"retry\s*delay[:=\s]+(\d+)s", combined)
    if delay_match and int(delay_match.group(1)) >= 300:
        return True
    hour_match = re.search(r"retry in\s+(\d+)\s*h", combined)
    return bool(hour_match and int(hour_match.group(1)) >= 1)


def is_transient_busy_error(exc: BaseException) -> bool:
    """Return True when an exception looks like a short-lived busy/rate-limit error."""
    if is_daily_quota_exhausted_error(exc):
        return False
    parts = [type(exc).__name__, str(exc)]
    cause = getattr(exc, "__cause__", None)
    if cause is not None:
        parts.extend([type(cause).__name__, str(cause)])
    combined = " ".join(parts).lower()
    return any(marker in combined for marker in TRANSIENT_BUSY_MARKERS)
