"""Strict, bounded parser for Git patches and ordinary unified diffs."""

import re
from dataclasses import dataclass

from .models import Line, Patch

MAX_DIFF_BYTES = 256 * 1024
HUNK = re.compile(r"@@ -(\d{1,9})(?:,(\d{1,9}))? \+(\d{1,9})(?:,(\d{1,9}))? @@(?: .*)?")
QUOTED = re.compile(r'"(?:[^"\\]|\\.)*"')
GIT_META = re.compile(
    r"(?:index [0-9a-f]+\.\.[0-9a-f]+(?: [0-7]{6})?|"
    r"(?:old mode|new mode|new file mode|deleted file mode) [0-7]{6}|"
    r"(?:dis)?similarity index (?:100|[1-9]?\d)%)"
)
NO_NEWLINE = "\\ No newline at end of file"


class DiffError(ValueError):
    """Input cannot be reviewed reliably. Messages never contain raw diff text."""


def _unquote(path: str) -> str:
    if not path.startswith('"'):
        return path
    if not QUOTED.fullmatch(path):
        raise DiffError("Malformed quoted path.")
    escapes = {'"': 34, "\\": 92, "a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13}
    data = bytearray()
    pos = 1
    while pos < len(path) - 1:
        char = path[pos]
        pos += 1
        if char != "\\":
            data.extend(char.encode())
        elif path[pos] in escapes:
            data.append(escapes[path[pos]])
            pos += 1
        else:
            octal = path[pos : pos + 3]
            if not re.fullmatch("[0-3][0-7]{2}", octal):
                raise DiffError("Unsupported path escape.")
            data.append(int(octal, 8))
            pos += 3
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise DiffError("File paths must use UTF-8.") from None


def _safe_path(path: str) -> str:
    if (
        not path.isprintable()
        or "\\" in path
        or re.match(r"^[A-Za-z]:", path)
        or any(part in {"", ".", ".."} for part in path.split("/"))
    ):
        raise DiffError("Unsupported or unsafe file path.")
    return path


def _marker(raw: str, prefix: str) -> str | None:
    path = _unquote(raw.split("\t", 1)[0])
    if path == "/dev/null":
        return None
    return _safe_path(path.removeprefix(prefix))


def _git_paths(header: str) -> tuple[str, str]:
    # Git can leave spaces unquoted. More than one plausible separator is ambiguous.
    if header.startswith('"'):
        first = QUOTED.match(header)
        if not first or header[first.end() : first.end() + 1] != " ":
            raise DiffError("Malformed Git file header.")
        old, new = first.group(), header[first.end() + 1 :]
    else:
        cuts = list(re.finditer(r' (?=b/|"b/)', header))
        if len(cuts) != 1:
            raise DiffError("Ambiguous or malformed Git file header.")
        cut = cuts[0].start()
        old, new = header[:cut], header[cut + 1 :]
    old, new = _unquote(old), _unquote(new)
    if not old.startswith("a/") or not new.startswith("b/"):
        raise DiffError("Expected Git's standard a/ and b/ path prefixes.")
    return _safe_path(old[2:]), _safe_path(new[2:])


def _hunk(rows: list[str], index: int, previous: tuple[int, int]):
    match = HUNK.fullmatch(rows[index])
    if not match:
        raise DiffError("Malformed or unsupported hunk header.")
    old, nold, new, nnew = (int(v) if v is not None else 1 for v in match.groups())
    begin = (old - bool(nold), new - bool(nnew))
    if begin[0] < previous[0] or begin[1] < previous[1]:
        raise DiffError("Overlapping, out-of-order or invalid hunk range.")
    if not (nold or nnew):
        raise DiffError("Empty hunk range.")
    end = (begin[0] + nold, begin[1] + nnew)
    lines = []
    index += 1
    while nold or nnew:
        if index >= len(rows) or not rows[index] or rows[index][0] not in " +-":
            raise DiffError("Truncated or malformed hunk body.")
        row = rows[index]
        kind = row[0]
        uses_old, uses_new = kind != "+", kind != "-"
        if (uses_old and not nold) or (uses_new and not nnew):
            raise DiffError("Hunk body exceeds its declared range.")
        lines.append(Line(kind, old if uses_old else None, new if uses_new else None, row[1:]))
        old += uses_old
        new += uses_new
        nold -= uses_old
        nnew -= uses_new
        index += 1
        if index < len(rows) and rows[index] == NO_NEWLINE:
            index += 1
    return lines, index, end


@dataclass
class _Section:
    patch: Patch
    git_paths: tuple[str, str] | None = None
    markers: bool = False
    metadata: bool = False
    end: tuple[int, int] = (0, 0)


def parse_diff(text: str) -> list[Patch]:
    if len(text) > MAX_DIFF_BYTES or len(text.encode("utf-8")) > MAX_DIFF_BYTES:
        raise DiffError("Diff exceeds 256 KiB.")
    if "\0" in text:
        raise DiffError("Expected a UTF-8 text diff.")
    rows = [row.removesuffix("\r") for row in text.split("\n")]
    if rows[-1] == "":
        rows.pop()
    sections: list[_Section] = []
    current = None
    i = 0
    while i < len(rows):
        row = rows[i]
        if row.startswith("diff --git "):
            paths = _git_paths(row[11:])
            current = _Section(Patch(*paths), paths)
            sections.append(current)
        elif row.startswith("--- "):
            if i + 1 >= len(rows) or not rows[i + 1].startswith("+++ "):
                raise DiffError("Expected a pair of file markers.")
            old, new = _marker(row[4:], "a/"), _marker(rows[i + 1][4:], "b/")
            if old is None and new is None:
                raise DiffError("A patch must identify a file.")
            if current and current.git_paths and not current.markers:
                if any(
                    p is not None and p != g
                    for p, g in zip((old, new), current.git_paths, strict=True)
                ):
                    raise DiffError("File markers disagree with the Git header.")
                current.patch.old_path, current.patch.new_path = old, new
            else:
                current = _Section(Patch(old, new))
                sections.append(current)
            current.markers = True
            i += 1
        elif row.startswith("@@") and current and current.markers:
            lines, i, current.end = _hunk(rows, i, current.end)
            if (current.patch.old_path is None and any(x.old is not None for x in lines)) or (
                current.patch.new_path is None and any(x.new is not None for x in lines)
            ):
                raise DiffError("Hunk ranges disagree with file creation or deletion.")
            current.patch.hunks.append(lines)
            continue
        elif current and current.git_paths and not current.markers:
            patch = current.patch
            if row == "GIT binary patch" or (
                row.startswith("Binary files ") and row.endswith(" differ")
            ):
                patch.binary = current.metadata = True
                i += 1
                if row == "GIT binary patch":
                    while i < len(rows) and not rows[i].startswith("diff --git "):
                        i += 1
                continue
            if GIT_META.fullmatch(row):
                if row.startswith("deleted file mode "):
                    patch.new_path = None
                if row.startswith("new file mode "):
                    patch.old_path = None
                patch.submodule |= "160000" in row.split()
                # An index alone is insufficient evidence of a complete patch.
                current.metadata |= not row.startswith("index ")
            elif row.startswith(("rename from ", "rename to ", "copy from ", "copy to ")):
                _, direction, name = row.split(" ", 2)
                if _safe_path(_unquote(name)) != current.git_paths[direction == "to"]:
                    raise DiffError("Rename or copy metadata disagrees with its header.")
                current.metadata = True
            else:
                raise DiffError("Unsupported Git metadata or missing file markers.")
        else:
            raise DiffError("Expected a unified diff with complete file headers and hunks.")
        i += 1
    seen = set()
    for section in sections:
        patch = section.patch
        if not patch.hunks and (section.markers or not section.metadata):
            raise DiffError("Incomplete file section.")
        identity = patch.new_path or patch.old_path
        if identity in seen:
            raise DiffError("Repeated file sections are ambiguous.")
        seen.add(identity)
    return [section.patch for section in sections]
