"""
Publish a benchmark's output from a GitHub Actions step.

    python -m scripts.some_benchmark | python -m scripts.ci_report "Title"

Copies stdin to the log, adds it to the run summary, and emits it as notices
(split, because GitHub cuts a notice off at 4 KB). Notices can be read through
the public API without signing in; logs and artifacts cannot.

Use it in steps with `shell: bash`, which sets pipefail: a failing benchmark
then still fails the step.
"""

import os
import sys

LIMIT = 3500


def parts(text: str, limit: int = LIMIT) -> list:
    """Split on line boundaries into pieces of at most `limit` characters."""
    out, current = [], ""
    for line in text.splitlines():
        line = line[:limit - 1]
        if current and len(current) + len(line) + 1 > limit:
            out.append(current)
            current = ""
        current += line + "\n"
    return out + [current] if current else out


def escape(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def main(argv=None) -> int:
    title = (argv or sys.argv[1:] or ["Benchmark"])[0]
    text = sys.stdin.read()
    print(text)
    if not text.strip():
        print(f"::error::{title}: no output")
        return 1
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(f"### {title}\n\n```\n{text.rstrip()}\n```\n\n")
    chunks = parts(text)
    for i, part in enumerate(chunks, 1):
        name = title if len(chunks) == 1 else f"{title} ({i}/{len(chunks)})"
        name = escape(name).replace(",", "%2C").replace(":", "%3A")
        print(f"::notice title={name}::{escape(part)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
