import difflib
import random

import pytest

from nitpick.diff import MAX_DIFF_BYTES, DiffError, parse_diff

from .helpers import created


def test_mixed_hunks_and_two_sided_coordinates():
    diff = (
        "--- a/p.py\n+++ b/p.py\n@@ -3,3 +3,4 @@ first\n same\n-old\n+new\n+extra\n end\n"
        "@@ -9 +10,2 @@ second\n nine\n+ten\n\\ No newline at end of file\n"
    )
    (patch,) = parse_diff(diff)
    assert [[(s.kind, s.old, s.new) for s in h] for h in patch.hunks] == [
        [(" ", 3, 3), ("-", 4, None), ("+", None, 4), ("+", None, 5), (" ", 5, 6)],
        [(" ", 9, 10), ("+", None, 11)],
    ]


def test_header_looking_lines_inside_hunk_are_source():
    (patch,) = parse_diff("--- a/f\n+++ b/f\n@@ -1 +1,2 @@\n--- old\n+++ new\n+@@ context\n")
    assert [(r.kind, r.text) for r in patch.hunks[0]] == [
        ("-", "-- old"),
        ("+", "++ new"),
        ("+", "@@ context"),
    ]


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_empty_ranges_and_line_endings(newline):
    (patch,) = parse_diff(created("new.txt", "", "added").replace("\n", newline))
    assert patch.old_path is None
    assert [r.new for r in patch.hunks[0]] == [1, 2]
    (deleted,) = parse_diff("--- a/old\n+++ /dev/null\n@@ -1 +0,0 @@\n-gone\n")
    assert deleted.new_path is None
    assert deleted.hunks[0][0].new is None


def test_quoted_unicode_rename_and_spaces():
    diff = (
        'diff --git "a/old caf\\303\\251.py" "b/new caf\\303\\251.py"\n'
        'similarity index 70%\nrename from "old caf\\303\\251.py"\n'
        'rename to "new caf\\303\\251.py"\n--- "a/old caf\\303\\251.py"\n'
        '+++ "b/new caf\\303\\251.py"\n@@ -1 +1 @@\n-old\n+new\n'
        "diff --git a/a b.txt b/a b.txt\nold mode 100644\nnew mode 100755\n"
    )
    renamed, unchanged = parse_diff(diff)
    assert (renamed.old_path, renamed.new_path) == ("old café.py", "new café.py")
    assert unchanged.new_path == "a b.txt" and not unchanged.hunks


def test_binary_payload_is_never_treated_as_text():
    diff = (
        "diff --git a/x b/x\nGIT binary patch\nliteral 20\n"
        "+++ not a file\n@@ not a hunk\n\n"
        "diff --git a/z b/z\n--- a/z\n+++ b/z\n@@ -1 +1 @@\n-a\n+b\n"
    )
    binary, text = parse_diff(diff)
    assert binary.binary and not binary.hunks
    assert text.hunks[0][1].text == "b"


@pytest.mark.parametrize(
    "bad",
    [
        "this is not a diff\n",
        "diff --cc f\n",
        "--- a/f\n",
        "--- a/f\n+++ b/f\n",
        "--- a/f\n+++ b/f\n@@ -1,2 +1 @@\n-a\n+b\n",
        "--- a/f\n+++ b/f\n@@ -1 +1 @@\n-a\n+b\n+overflow\n",
        "--- a/f\n+++ b/f\n@@ -0 +1 @@\n-a\n+b\n",
        "--- a/f\n+++ b/f\n@@ -1 +1 @@\n-a\n+b\n@@ -1 +1 @@\n-b\n+c\n",
        "--- a/f\n+++ b/f\n@@ bad @@\n-a\n+b\n",
        "--- /dev/null\n+++ b/f\n@@ -1 +1 @@\n-a\n+b\n",
        "diff --git a/p b/p\n--- a/x\n+++ b/p\n@@ -1 +1 @@\n-a\n+b\n",
        "diff --git a/p b/p\nindex ab..cd 100644\n",
        "diff --git a/p b/z\nrename from x\nrename to z\n",
        created("../outside", "data"),
        created("c:/bad", "data"),
        created("/host", "data"),
        created("a\\b", "data"),
        created("hid\u202ename", "data"),
        created("p", "x") * 2,
        created("bad", "\x00"),
        "é" * (MAX_DIFF_BYTES // 2 + 1),
    ],
)
def test_rejects_unreliable_diff(bad):
    with pytest.raises(DiffError):
        parse_diff(bad)


def test_seeded_line_mapping_against_known_file_versions():
    rng = random.Random(421)
    for _ in range(75):
        old = [f"value {n}\n" for n in range(rng.randrange(2, 80))]
        new = old.copy()
        for n in range(rng.randrange(1, 12)):
            i = rng.randrange(len(new) + 1)
            new[i : i + rng.randrange(4)] = [f"change {n}:{j}\n" for j in range(rng.randrange(4))]
        diff = "".join(difflib.unified_diff(old, new, "a/f", "b/f", n=rng.randrange(4)))
        if not diff:
            continue
        (patch,) = parse_diff(diff)
        for hunk in patch.hunks:
            for row in hunk:
                if row.new is not None:
                    assert new[row.new - 1].removesuffix("\n") == row.text
                if row.old is not None:
                    assert old[row.old - 1].removesuffix("\n") == row.text
