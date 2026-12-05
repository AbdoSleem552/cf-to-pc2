from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

CF_BASE_URL = "https://codeforces.com"

VERDICT_TO_BUCKET: dict[str, str] = {
    "OK": "AC",
    "WRONG_ANSWER": "WA",
    "TIME_LIMIT_EXCEEDED": "TLE",
    "RUNTIME_ERROR": "RE",
}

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


def sanitize_filename(name: str, fallback: str = "item") -> str:
    """Normalize arbitrary labels into safe filesystem directory/file names."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name).strip(" ._")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:100].rstrip(" ._") or fallback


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


def is_valid_submission_source(source: str | None) -> bool:
    """Return True when fetched submission source is non-empty and not an unavailable placeholder like 'N/A'."""
    if not source:
        return False
    stripped = source.strip()
    if not stripped:
        return False
    return stripped.lower() not in _UNAVAILABLE_SOURCE_MARKERS
