"""Prepare sanitized old/new/context lines before any future chunking or provider call."""

import re
from dataclasses import dataclass

from .models import Line, Patch

MASK = "[REDACTED]"
TOKEN = re.compile(
    r"(?:\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[0-9A-Za-z_-]{35}|gsk_[A-Za-z0-9]{20,}|"
    r"xox[baprs]-[A-Za-z0-9-]{12,}|sk-(?:proj-|ant-)?[A-Za-z0-9_-]{16,})"
    r"|\bBearer[ \t]+[A-Za-z0-9._~+/-]{12,}|\bhttps?://[^\s/@:]+:[^\s/@]+@)",
    re.IGNORECASE | re.ASCII,
)
ASSIGN = re.compile(
    r"""(?ix)\b(?:[a-z0-9]+[_-]){0,4}(?:api[_-]?key|access[_-]?token|auth[_-]?token|client[_-]?secret|"""
    r"""secret[_-]?access[_-]?key|private[_-]?key|"""
    r"""secret[_-]?key|secret|password|passwd|token)\b["']?\s*[:=]\s*"""
    r"""(?:"([^"\n]{4,})"|'([^'\n]{4,})'|([A-Za-z0-9_+./=-]{8,})(?=\s*(?:$|[,;\#}])) )"""
)
PLACEHOLDERS = {"password", "changeme", "redacted", "placeholder", "example", "none", "null"}
PEM_BEGIN = re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----")
PEM_END = re.compile(r"-----END (?:[A-Z0-9]+ )*PRIVATE KEY-----")
BASE64_FRAGMENT = re.compile(r"""[ \t'"]*[A-Za-z0-9+/]{24,}={0,2}[ \t'",]*""")


def credential_signal(text: str) -> str | None:
    if TOKEN.search(text):
        return "credential"
    uncertain = False
    for match in ASSIGN.finditer(text):
        value = next(group for group in match.groups() if group is not None)
        if (
            value.lower() not in PLACEHOLDERS
            and not value.startswith(("$", "<", "{", "%"))
            and not value.startswith(("os.environ", "process.env."))
        ):
            if match.group(3) and re.fullmatch(r"[A-Za-z_]\w*(?:\.\w+)*", value):
                # A bare value could be a variable reference. Scrub without a finding.
                uncertain = True
            else:
                return "credential"
    return "uncertain" if uncertain else None


def sensitive_path(path: str) -> bool:
    return bool(credential_signal(path) or PEM_BEGIN.search(path) or PEM_END.search(path))


@dataclass(frozen=True, slots=True)
class Sanitized:
    line: Line
    secret: str | None


def _pem_masks(rows: list[Line], exclude: str) -> tuple[set[int], set[int]]:
    masked: set[int] = set()
    known: set[int] = set()
    opened = False
    start = 0
    for i, line in enumerate(rows):
        if line.kind == exclude:
            continue
        if PEM_BEGIN.search(line.text):
            opened = True
        closes = bool(PEM_END.search(line.text))
        if opened or closes:
            masked.add(i)
            known.add(i)
        if closes:
            if not opened:
                # Diff begins partway through a key. Hide earlier lines on this side too.
                masked.update(j for j in range(start, i) if rows[j].kind != exclude)
            opened = False
            start = i + 1
    return masked, known


def sanitize(patch: Patch) -> list[list[Sanitized]]:
    """Retain coordinates only. Never include hunk headers or filenames in provider input."""
    rows = [line for hunk in patch.hunks for line in hunk]
    old_mask, old_known = _pem_masks(rows, "+")
    new_mask, new_known = _pem_masks(rows, "-")
    masked = old_mask | new_mask
    known = old_known | new_known
    result = []
    offset = 0
    for hunk in patch.hunks:
        clean = []
        for line in hunk:
            secret = None
            hide = offset in masked
            if offset in known:
                secret = "private-key"
            elif signal := credential_signal(line.text):
                hide = True
                if signal == "credential":
                    secret = signal
            elif BASE64_FRAGMENT.fullmatch(line.text):
                # An isolated fragment may be ordinary encoded data. Redact without accusing.
                hide = True
            clean.append(
                Sanitized(Line(line.kind, line.old, line.new, MASK if hide else line.text), secret)
            )
            offset += 1
        result.append(clean)
    return result
