"""
Parsing throughput benchmark.

    python -m scripts.benchmark_parse [--root .] [--rounds 10] [--json]

Times the CPU half of indexing - read a file, parse it with tree-sitter and cut
it into symbol chunks (backend.indexer.chunk_file) - over every git-tracked
source file under --root (this repository by default). Embedding is left out:
it depends on the model and the machine running Ollama, not on CodeLens.

Reports the median of --rounds passes, after one warm-up pass that loads the
grammars, as files, lines and chunks per second.
"""

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from backend.file_filter import SUPPORTED_EXTENSIONS  # noqa: E402
from backend.indexer import chunk_file  # noqa: E402


def source_files(root: str):
    tracked = subprocess.check_output(["git", "-C", root, "ls-files"], text=True).splitlines()
    return [os.path.join(root, f) for f in tracked
            if os.path.splitext(f)[1].lower() in SUPPORTED_EXTENSIONS]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--rounds", type=int, default=10)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    root = os.path.abspath(args.root)
    files = source_files(root)
    if not files:
        sys.exit(f"no supported source files tracked under {root}")
    lines = 0
    for path in files:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines += sum(1 for _ in fh)

    def one_pass():
        return sum(len(chunk_file(path, root, "benchmark").chunks) for path in files)

    chunks = one_pass()  # warm-up: grammar loading is a one-off cost
    samples = []
    for _ in range(args.rounds):
        t0 = time.perf_counter()
        one_pass()
        samples.append(time.perf_counter() - t0)
    median = statistics.median(samples)

    report = {"machine": f"{platform.system()} {platform.machine()}, "
                         f"Python {platform.python_version()}, {os.cpu_count()} CPUs",
              "files": len(files), "lines": lines, "chunks": chunks, "rounds": args.rounds,
              "median_s": round(median, 3),
              "files_per_s": round(len(files) / median),
              "lines_per_s": round(lines / median),
              "chunks_per_s": round(chunks / median)}
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"{report['files']} files, {report['lines']} lines, {report['chunks']} chunks "
              f"({report['machine']}); median of {args.rounds}: {report['median_s']}s")
        print(f"{report['files_per_s']} files/s · {report['lines_per_s']} lines/s · "
              f"{report['chunks_per_s']} chunks/s")
    return report


if __name__ == "__main__":
    main()
