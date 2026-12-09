import json
import subprocess
import sys
from pathlib import Path

from .helpers import created

ROOT = Path(__file__).resolve().parents[1]


def cli(*args, data=b""):
    return subprocess.run(
        [sys.executable, "-m", "nitpick", *args],
        cwd=ROOT,
        input=data,
        capture_output=True,
        timeout=10,
        check=False,
    )


def test_file_and_stdin_json_match():
    file = cli("examples/cart.diff", "--json", "--config", ".nitpick.yml")
    stdin = cli("--json", data=(ROOT / "examples/cart.diff").read_bytes())
    assert file.returncode == stdin.returncode == 0
    assert json.loads(file.stdout) == json.loads(stdin.stdout)
    assert not file.stderr


def test_cli_errors_hide_raw_input():
    for data in [b"\xff", b"private invalid payload\n", b"x" * 262145]:
        result = cli(data=data)
        assert result.returncode == 2 and not result.stdout
        assert b"private invalid" not in result.stderr


def test_cli_renders_fixed_messages_and_skips():
    result = cli(
        data=(
            created("src/p.py", 'token = "made-up-secret-for-tests"') + created("a.lock", "a")
        ).encode()
    )
    assert result.returncode == 0
    assert b"src/p.py:1" in result.stdout and b"lockfile" in result.stdout
    assert b"made-up-secret-for-tests" not in result.stdout + result.stderr
