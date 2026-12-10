Nitpick
=======

Nitpick reviews unified diffs for likely bugs, security risks, style issues, performance problems, and missing test changes. Its current release includes a local CLI and a browser demo that use the same offline review engine.
<img width="2758" height="1560" alt="image" src="https://github.com/user-attachments/assets/0551374e-803c-414f-afc1-737acf344b0b" />



Features
--------

-   Paste a diff or enter a **public** GitHub pull request URL in the dashboard.
-   Map findings to added lines in the diff and include a suggested fix.
-   Check for recognizable secrets, Python mutable defaults, disabled TLS verification, `None` comparisons, unnecessary `list(range(...))` loops, and source changes without a matching test-file change.
-   Skip common generated files, lockfiles, and paths configured in `.nitpick.yml`. Group low-severity findings in a summary.
-   View bundled clean and faulty diffs, plus three static AI review examples.

**Status:** The GitHub App, automatic PR comments, live AI review, and Render deployment are planned. This release does not call an AI provider.

Run locally on Windows
----------------------

Install Python 3.12. Open Git Bash in the repository folder on a drive with free space:

```
py -3.12 -m venv .venv
source .venv/Scripts/activate
python -m pip install --no-cache-dir -r requirements.txt
python -m nitpick.web
```

Open **<http://127.0.0.1:8000>**. The cart sample loads automatically. Click **Run review**, or choose **Load sample → Clean change**. Press `Ctrl+C` to stop the server. On later runs, activate `.venv` and run `python -m nitpick.web` again.

To review from the terminal:

```
python -m nitpick examples/cart.diff
python -m nitpick examples/cart.diff --json --config .nitpick.yml
git diff --cached --no-ext-diff --no-color | python -m nitpick
```

There is no Docker or frontend build step. Local paste reviews need no accounts or API keys. A public PR URL requires GitHub access.

Stack and design
----------------

| Component | Technology |
| --- | --- |
| Diff parser and offline rules | Python 3.12, standard-library AST and regular expressions |
| API | FastAPI, Uvicorn, httpx |
| Dashboard | Plain HTML, CSS, JavaScript |
| Config | PyYAML and `.nitpick.yml` |
| Storage foundation | Local SQLite, optional Turso-compatible hosted SQL |
| Quality checks | pytest, Ruff |

The parser tracks old and new line numbers across diff hunks. A finding is displayed only if it points to an actual added line. Submitted code is never executed. The database includes internal delivery and job primitives for the planned GitHub integration, but the dashboard does not post reviews.

Tests
-----

```
python -m pip install --no-cache-dir -r requirements-dev.txt
python -m pytest -q
python -m ruff check .
python -m ruff format --check .
```

The Phase 2 archive was tested on Linux with Python 3.12.14. **127 tests passed**, and Ruff checks passed. The UI was checked in headless Chromium at desktop and mobile widths. GitHub and hosted-database responses were mocked in tests. Native Windows operation and live external integrations remain unverified.
