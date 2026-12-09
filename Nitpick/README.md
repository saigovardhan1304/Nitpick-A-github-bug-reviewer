# Nitpick

Nitpick reviews a unified diff and reports bugs, security risks, style issues, missing-test signals, and performance problems on changed lines.

## Open the dashboard on Windows

1. Extract the Phase 2 ZIP on a drive with space. The examples below assume the extracted folder containing this README is `D:\Projects\Nitpick`.
2. Open Git Bash and run the commands below. If you already have a working Phase 1 virtual environment in this folder, reuse it and skip the `venv` creation line. Install this phase's requirements either way.

```bash
cd /d/Projects/Nitpick
mkdir -p .tmp
export TMP="$(cygpath -w "$PWD/.tmp")"
export TEMP="$TMP"
py -3.12 -m venv .venv
source .venv/Scripts/activate
python -m pip install --no-cache-dir -r requirements.txt
python -m nitpick.web
```

3. Leave the terminal running. Open **[http://127.0.0.1:8000](http://127.0.0.1:8000)** in Chrome or Edge. The cart sample opens automatically with two inline findings and two summary items.
4. Click **Run review** to analyze the editable diff. Expand **Low-severity summary**. Choose **Load sample → Clean change** to see a two-file patch with zero findings. **AI examples** opens three saved reviews of synthetic code written by ChatGPT during development.
5. Press **Ctrl+C** in Git Bash to stop the server. Next time, activate the existing environment and run `python -m nitpick.web`. The page needs its running Python server. If port 8000 is busy, run `python -m uvicorn nitpick.web:app --host 127.0.0.1 --port 8001 --no-access-log --no-proxy-headers` and visit port 8001.

The dashboard, paste mode, samples, and local database require no account or key. Only the first dependency installation and the optional public GitHub PR lookup need internet access. The pinned 64-bit Windows Python 3.12 runtime wheels total 3,728,085 downloaded bytes in this build. The virtual environment and unpacked files take additional space. pytest and Ruff are optional development dependencies. The distribution contains plain HTML, CSS and JavaScript with no Node installation, frontend build, external fonts, CDNs or Docker requirement.

If the Windows Python launcher is unavailable, check that `python --version` reports 3.12 and use `python -m venv .venv`.

## Review from Git Bash

```bash
python -m nitpick examples/cart.diff
python -m nitpick examples/clean.diff
python -m nitpick examples/cart.diff --json --config .nitpick.yml
git -C /d/Projects/my-repo diff --cached --no-ext-diff --no-color | python -m nitpick
```

Change the last example's repository path to yours. The CLI returns 0 after a completed review and 2 for invalid inputs. The browser and CLI share the same Python review engine.

## Service and storage

| Endpoint | Purpose |
|---|---|
| `GET /` | Local dashboard |
| `POST /api/review/diff` | Review a UTF-8 unified diff sent as `text/plain` |
| `POST /api/review/pr` | Review a canonical public GitHub PR URL sent as `text/plain` |
| `GET /api/samples/cart` or `/api/samples/clean` | Included diff and a report calculated from that fixture at startup |
| `GET /health` | Web process liveness |
| `GET /ready` | Durable storage readiness, 200 or 503. Probe result cached for 15 seconds. |
| `GET /metrics` | Aggregate JSON counters for this process, without PR URLs, diff text, or identities |

The dashboard uses the balanced rule set. GitHub reads are anonymous and go to a fixed API hostname. Redirects, query strings, fragments, third-party domains and compressed responses are rejected. A GitHub outage or rate limit can affect URL mode while paste mode continues working. GitHub credentials and provider keys are unnecessary for every public route. Application review events log JSON containing counts and status. The local launcher disables HTTP access logging.

Use a single web process. Reviews are limited to 8 per client and 40 globally per minute, with four concurrent reviews. Public PR lookups also have a separate budget of 8 per client and 20 globally per hour. The app bounds incoming text and streamed downloads and applies timeouts. It uses the connection's client address. The local launcher ignores forwarding headers. A future deployment must configure its trusted reverse proxy precisely to distinguish clients. These **public demo** limits and metrics reset on restart. Owner AI quotas in Phase 4 will use durable reservations.

**SQLite is the default.** With the documented commands, open `/ready` once to initialize `data/nitpick.db` under the project folder. Typing or submitting a diff does not create a review-history record. To use another location, set the one database setting before starting Python.

```bash
export DATABASE_URL='sqlite:///D:/NitpickData/state.db'
```

**Turso is optional for local development.** The hosted form is `libsql://DATABASE-ORG.turso.io?authToken=YOUR_DATABASE_TOKEN`. Set that whole value as a secret in the service environment. The adapter sends the token only in an HTTPS authorization header. Never paste a real URL containing your token into chat, commit it, or put it in a public shell example. When `RENDER=true`, the service requires a hosted database for durable operations. A missing or invalid URL makes those operations unavailable, while the rules-only demo continues to work.

Turso advertises a free plan with no credit card. Verify that your account remains on Free, its current storage and row-read/write allowances, and its inactivity policy before connecting a real database. No hosted database or payment method is required to try this ZIP. The eventual Render deployment belongs to Phase 5. [Turso pricing](https://turso.tech/pricing) · [Turso SQL over HTTP](https://docs.turso.tech/sdk/http/reference) · [GitHub pull request API](https://docs.github.com/en/rest/pulls/pulls#get-a-pull-request)

The internal ledger records a delivery and enqueues its logical job in one SQL statement via a trigger. A unique key combines repository ID, PR number, base SHA, head SHA and review mode. Distinct delivery IDs can reference one job. Workers compete using a conditional SQL update. An expired analysis lease can be reclaimed. A job in the posting state cannot be automatically reclaimed through that path. Database errors yield no claim. Phase 3 connects these primitives to authenticated GitHub webhooks. The internal ledger has no public HTTP write endpoint.

## Verify the phase

```bash
python -m pip install --no-cache-dir -r requirements-dev.txt
python -m pytest -q
python -m ruff check .
python -m ruff format --check .
```

Development requirements include all runtime dependencies. Install that file by itself when you want both the reviewer and tests. The ZIP excludes the virtual environment, installed packages and caches.

## How a review works

```mermaid
flowchart TD
    D["Unified diff"] --> P["Check size and parse hunks"]
    P --> S["Select eligible files"]
    S --> R["Detect secrets and redact text"]
    S --> A["Analyze Python syntax"]
    S --> T["Match changed test files"]
    R --> V["Validate added-line locations"]
    A --> V
    T --> V
    V --> O["Rank, deduplicate and cap findings"]
```

The file markers identify the old and new paths. A hunk header establishes two line counters. Each addition advances the new counter, each deletion advances the old one, and context advances both. The parser checks the declared counts, file boundaries and hunk ordering before returning a result. It supports ordinary unified diffs, two-sided Git patches, new and deleted files, renames, quoted UTF-8 filenames, binary records, and CRLF input. A patch with a malformed hunk fails as a whole. Combined merge diffs, non-UTF-8 paths, ambiguous Git path headers, email wrappers and custom Git header prefixes are outside this version's input format.

The shared Python entry point is `nitpick.engine.review(diff, config)`. It returns a report with `inline`, `summary`, skipped files, syntax coverage and omitted-finding counts. Each finding contains the requested file, new-side line, severity, category, message and suggested fix, plus a stable rule ID. The presentation step rejects candidates outside the parser's added-line map and deduplicates by file, line and rule ID.

| Category | Phase 1 checks |
|---|---|
| Bug | List, dictionary or set literals used as Python function defaults |
| Security | Recognizable credential shapes and literal assignments, private-key material, and direct requests/httpx calls that set TLS verification to false |
| Style | Equality or inequality comparisons against None. Strict mode also checks multiple statements on one line |
| Performance | A Python for-loop that materializes list(range(...)) solely to iterate |
| Missing test | A changed Python behavior with no matching test-file change in the supplied diff |

The AST operates on the new-side text of each complete hunk and uses context to interpret additions. It never imports a module from the patch, runs a shell command from it, resolves symbols, or installs dependencies from the reviewed project. Syntax analysis is bounded to 32,768 characters and at most 800 tokens per hunk. If the hunk is incomplete Python or exceeds a parser bound, the report increments `python_hunks_skipped` and still scans its text for secrets. This favors an explicit coverage gap over guessing at a code fragment.

## Configuration and limits

Pass a trusted local config explicitly with `--config .nitpick.yml`. Without that option the CLI uses balanced defaults. The planned GitHub integration will fetch config from the trusted base revision.

```yaml
strictness: balanced
ignore_paths:
  - "docs/fixtures/**"
  - "**/snapshots/**"
```

Relaxed mode suppresses low-severity findings. Balanced includes the standard rules. Strict also enables the multiple-statements rule. Paths match from the repository root using forward slashes. A single star matches within a component. A standalone double star matches zero or more components. Invalid or duplicate config fields fail validation.

| Limit | Behavior |
|---|---|
| 256 KiB per diff | Reject oversize input before analysis. The CLI also bounds bytes read from disk or stdin. |
| 30 eligible files | Review in patch order and disclose the rest. Skip the missing-test inference when the file cap is reached. |
| 8 inline plus 8 summary entries | Rank by severity, path, line and rule. Report the omitted counts. This phase enforces per-review limits. Cross-revision caps need the durable GitHub job store. |
| 8 KiB of YAML, up to 32 globs | Accept only strictness and ignore paths. Reject explicit tags, aliases and anchors. |

Skipped files include lockfiles, binaries, submodules, common generated paths and files with a recognized generated header visible near the top. Deleted files and rename-only patches have no added-line location. File exclusions apply to every rule, including secret detection.

## Privacy and limitations

**Do not submit private or proprietary code to the public demo or any AI provider.** Paste mode analyzes the diff inside the Python web process. PR URL mode also fetches the public diff from GitHub. The three AI examples are static. Reports use fixed messages and omit source excerpts. Free AI providers may retain or use submitted prompts once an owner explicitly enables a future live review.

The redactor processes both sides across all hunks of a file before any future chunking. It replaces whole lines so a finding never has to repeat a detected credential. It tracks PEM boundaries separately for old and new text, including boundaries in context and deletions. Some ambiguous values are masked without creating a finding. Credential recognition relies on patterns. Custom encodings, split strings, short fragments with no visible key boundary and unfamiliar token formats can escape detection.

Missing-test feedback uses conventional basenames such as `cart.py` and `tests/test_cart.py` or `cart_test.py`. It cannot establish coverage from existing tests or unconventional filenames. An unrelated test with the same basename can suppress a finding. A pasted diff can omit entire files without any visible formatting error. Validated coordinates describe the supplied patch. Linking a result to an actual GitHub revision belongs to the GitHub phase.

## Verification and remaining phases

The offline suite runs on Python 3.12 with no credentials. Phase 2 covers the public routes, real file-backed SQLite, database outages, atomic rollback, duplicate deliveries, simultaneous claims and simulated restart. Turso's HTTPS protocol and public GitHub fetching are exercised with mocked upstream services. Linux Python 3.12.14 ran all 127 pytest cases, Ruff lint and format checks. The test client emits one upstream deprecation warning about its httpx integration.

The UI was exercised in headless Chromium at desktop and mobile widths with a live local FastAPI server. Checks covered edited input, both samples, error messages, the low-severity summary, PR URL validation, and navigation to saved AI examples. All browser assets came from the local server. Windows wheels were verified for CPython 3.12 x64. Native Windows, real Turso, real GitHub PR fetches, Render deployment, GitHub App installation and live AI remain unverified here.

The sample patches exercise behavior. Precision, recall and false-positive rate will be measured separately on labeled synthetic fixtures in Phase 4. A presentation of a saved AI example is not evidence of a provider call.

| Phase | Scope |
|---|---|
| 3 | Signed GitHub webhooks, installation authentication, allowlist, background recovery, owner verification, publication and replay |
| 4 | Owner-only AI, durable provider budgets, fallback, sanitized chunking and synthetic evaluation |
| 5 | Render deployment checklist, CI, final threat model, two-minute demo and portfolio materials |

Private repositories are a future extension with AI disabled for private code. This release runs locally. No GitHub App or Render service was registered.

## Check your understanding

1. If GitHub rate-limits the URL input, which input can still run a fresh review?
2. Why can the dashboard serve a pasted diff when durable storage is down?
3. Two delivery IDs refer to the same PR revision and mode. What prevents two workers from claiming the job?

<details>
<summary>Show answers</summary>

1. Paste diff. The engine can analyze the supplied text locally.
2. A pasted review has no publication or AI quota side effects and needs no database write. The ledger must obtain a durable claim before background work can proceed.
3. Both deliveries map to one unique job key. Only one conditional update can acquire its active lease.

</details>
