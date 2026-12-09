"""Read a bounded UTF-8 diff from a file or stdin."""

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from .config import MAX_CONFIG_BYTES, Config, load_config
from .diff import MAX_DIFF_BYTES
from .engine import review


def read_text(path: Path | None, limit: int) -> str:
    if path is None:
        data = sys.stdin.buffer.read(limit + 1)
    else:
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"Input exceeds {limit} bytes.")
    return data.decode("utf-8-sig")


def main() -> int:
    parser = argparse.ArgumentParser(description="Review a unified diff locally with Nitpick.")
    parser.add_argument("diff", nargs="?", type=Path, help="UTF-8 diff file (default: stdin)")
    parser.add_argument("--config", type=Path, help="Explicit path to a trusted .nitpick.yml")
    parser.add_argument("--json", action="store_true", help="Print machine-readable results")
    args = parser.parse_args()
    try:
        config = load_config(read_text(args.config, MAX_CONFIG_BYTES)) if args.config else Config()
        report = review(read_text(args.diff, MAX_DIFF_BYTES), config)
    except UnicodeDecodeError:
        print("Nitpick: input must use UTF-8.", file=sys.stderr)
        return 2
    except OSError:
        print("Nitpick: could not read the input file.", file=sys.stderr)
        return 2
    except ValueError as err:
        print(f"Nitpick: {err}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(asdict(report), indent=2))
        return 0
    print(f"Layer A | files reviewed: {report.files_reviewed}/{report.files_seen}")
    for heading, findings in [("Inline", report.inline), ("Summary", report.summary)]:
        if findings:
            print(f"\n{heading}")
            for finding in findings:
                print(
                    f"  {finding.file}:{finding.line} [{finding.severity}/{finding.category}] "
                    f"{finding.message}\n    {finding.suggested_fix}"
                )
    if not report.inline and not report.summary:
        print("No findings from enabled rules on the analyzed lines.")
    for skip in report.skipped:
        print(f"Skipped {skip.file} ({skip.reason})")
    if report.python_hunks_skipped:
        print(f"Python hunks without syntax analysis: {report.python_hunks_skipped}")
    if report.omitted_inline or report.omitted_summary:
        print(
            f"Additional findings omitted: {report.omitted_inline} inline, "
            f"{report.omitted_summary} summary"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
