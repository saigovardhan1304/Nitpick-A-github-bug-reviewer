import json
from dataclasses import asdict

import pytest

from nitpick.diff import parse_diff
from nitpick.engine import review
from nitpick.redaction import MASK, credential_signal, sanitize

from .helpers import created

# Construct nonfunctional fixtures. Never copy real account credentials into tests.
TOKEN = "ghp_" + "q" * 36
BEGIN = "-----BEGIN " + "RSA PRIVATE KEY-----"
END = "-----END " + "RSA PRIVATE KEY-----"


@pytest.mark.parametrize(
    "value",
    [
        TOKEN,
        "github_pat_" + "a" * 40,
        "AKIA" + "A" * 16,
        "gsk_" + "A" * 32,
        "sk-proj-" + "a" * 30,
        "AIza" + "B" * 35,
        "Bearer " + "x" * 20,
        "https://test:demoonly@host.invalid",
        'password = "unit-test-secret"',
        '{"client_secret": "synthetic-fixture-42"}',
    ],
)
def test_recognized_literal_is_masked_without_echo(value):
    (p,) = parse_diff(created("example.txt", value))
    (sanitized,) = sanitize(p)[0]
    assert sanitized.line.text == MASK
    findings = review(created("example.txt", value)).inline
    assert len(findings) == 1 and findings[0].line == 1
    assert value not in json.dumps(asdict(findings[0]))


def test_redacts_all_diff_sides_but_reports_only_added_lines():
    diff = f"--- a/f\n+++ b/f\n@@ -1,2 +1,2 @@\n {TOKEN}\n-{TOKEN}\n+{TOKEN}\n"
    entries = sanitize(parse_diff(diff)[0])[0]
    assert [entry.line.text for entry in entries] == [MASK] * 3
    assert [f.line for f in review(diff).inline] == [2]


def test_multiline_private_key_crosses_hunks_without_revealing_content():
    diff = (
        f"--- a/f\n+++ b/f\n@@ -3,2 +3,3 @@\n {BEGIN}\n body\n+ADDED-FIRST\n"
        f"@@ -20,2 +21,3 @@\n middle\n+ADDED-LAST\n {END}\n"
    )
    chunks = sanitize(parse_diff(diff)[0])
    assert len(chunks) == 2
    assert all(entry.line.text == MASK for h in chunks for entry in h)
    assert [f.line for f in review(diff).inline] == [5, 22]


def test_deleted_key_does_not_mask_new_unrelated_lines():
    diff = f"--- a/f\n+++ b/f\n@@ -1,3 +1,1 @@\n-{BEGIN}\n-OLDKEY\n-{END}\n+public text\n"
    entries = sanitize(parse_diff(diff)[0])[0]
    assert [e.line.text for e in entries] == [MASK, MASK, MASK, "public text"]
    assert not review(diff).inline


def test_orphaned_closing_key_and_isolated_base64_are_scrubbed():
    diff = created("f", "short-tail", END, "Q" * 40)
    hunk = sanitize(parse_diff(diff)[0])[0]
    assert [e.line.text for e in hunk] == [MASK] * 3
    assert hunk[2].secret is None


def test_many_key_body_lines_get_one_location():
    report = review(created("key.txt", BEGIN, *["material"] * 15, END))
    assert [f.line for f in report.inline] == [1]


def test_sensitive_filename_is_never_echoed_in_report():
    report = review(created(TOKEN + ".txt", "test"))
    assert report.skipped[0].reason == "sensitive-filename"
    assert TOKEN not in json.dumps(asdict(report))


@pytest.mark.parametrize(
    "line",
    ['api_key = os.environ["KEY"]', 'password = "\u0024{PASSWORD}"', 'token = "placeholder"'],
)
def test_handle_ordinary_references(line):
    assert credential_signal(line) is None


def test_unknown_bare_reference_redacted_without_secret_finding():
    diff = created("src.txt", "token = response.token")
    (entry,) = sanitize(parse_diff(diff)[0])[0]
    assert entry.line.text == MASK and entry.secret is None
    assert not review(diff).inline


def test_prefixed_environment_variable_is_detected():
    diff = created("settings.env", 'AWS_SECRET_ACCESS_KEY="fictional-material-for-testing"')
    assert review(diff).inline[0].rule_id == "secret.credential"
    assert sanitize(parse_diff(diff)[0])[0][0].line.text == MASK
