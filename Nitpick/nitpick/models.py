"""Values shared by the parser, rules and presentation layer."""

from dataclasses import dataclass, field
from enum import StrEnum


class Severity(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class Category(StrEnum):
    BUG = "bug"
    SECURITY = "security"
    STYLE = "style"
    MISSING_TEST = "missing-test"
    PERFORMANCE = "performance"


@dataclass(frozen=True, slots=True)
class Line:
    kind: str
    old: int | None
    new: int | None
    text: str = field(repr=False)


@dataclass(slots=True)
class Patch:
    old_path: str | None
    new_path: str | None
    hunks: list[list[Line]] = field(default_factory=list, repr=False)
    binary: bool = False
    submodule: bool = False


@dataclass(frozen=True, slots=True)
class Finding:
    file: str
    line: int
    severity: Severity
    category: Category
    rule_id: str
    message: str
    suggested_fix: str


@dataclass(frozen=True, slots=True)
class Skip:
    file: str
    reason: str


@dataclass(slots=True)
class Report:
    layer: str = "A"
    files_seen: int = 0
    files_reviewed: int = 0
    python_hunks_skipped: int = 0
    skipped: list[Skip] = field(default_factory=list)
    inline: list[Finding] = field(default_factory=list)
    summary: list[Finding] = field(default_factory=list)
    omitted_inline: int = 0
    omitted_summary: int = 0
