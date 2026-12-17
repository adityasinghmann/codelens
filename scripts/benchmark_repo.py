"""
Index a real repository and search it.

    python -m scripts.benchmark_repo PATH [--queries 200] [--json]

benchmark_search uses synthetic chunks; this runs the same steps the backend
runs for POST /index - walk, filter, parse, diff, store - over a real checkout,
in keyword-only mode (no embedding: that cost belongs to the model and the
machine running Ollama). It reports:

  * the first index, and a second pass over the unchanged tree
  * peak memory of this process, and the size of the index on disk
  * keyword search latency for symbols sampled from the repository, and how
    often searching for a symbol's exact name returns that name first

The sample is seeded, so two runs over the same commit ask the same queries.
"""

import argparse
import asyncio
import json
import os
import platform
import random
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from backend import db_client  # noqa: E402
from backend.db_client import make_store  # noqa: E402
from backend.indexer import Indexer, chunk_file  # noqa: E402
from backend.query import run_query  # noqa: E402
from scripts.benchmark_search import summarise  # noqa: E402


class PeakRss:
    """Samples this process's resident memory until stopped."""

    def __enter__(self):
        import psutil
        self._proc, self._done = psutil.Process(), threading.Event()
        self.mb = 0.0
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def _run(self):
        while not self._done.is_set():
            self.mb = max(self.mb, self._proc.memory_info().rss / 1048576)
            self._done.wait(0.02)

    def __exit__(self, *exc):
        self._done.set()
        self._thread.join(1)


async def index_all(indexer: Indexer) -> dict:
    """One pass over the tree, the way backend.main.indexer_worker does it."""
    totals = {"files": 0, "chunks": 0, "stored": 0}
    walked = list(indexer.walk_repo())
    for path in walked:
        totals["files"] += 1
        unchanged = indexer.unchanged_chunks(path)
        if unchanged is not None:
            totals["chunks"] += unchanged
            continue
        parsed = chunk_file(path, indexer.repo_path, indexer.repo_id)
        counts = await indexer.index_file(parsed)
        totals["chunks"] += len(parsed.chunks)
        totals["stored"] += counts["stored"]
    indexer.prune_missing(walked)
    return totals


def sample_symbols(store, repo_id: str, n: int) -> list:
    """Distinct function/class/method names of 6+ characters, seeded."""
    with store._read() as conn:
        names = sorted({r[0] for r in conn.execute(
            "SELECT DISTINCT symbol_name FROM chunks WHERE repo_id = ? "
            "AND symbol_type IN ('function', 'method', 'class')", (repo_id,)) if r[0]})
    names = [x for x in names if len(x) >= 6 and x.replace("_", "").isalnum()]
    return random.Random(42).sample(names, min(n, len(names)))


async def search_all(repo_id: str, names: list) -> tuple:
    if not names:
        return [], []
    await run_query(names[0], repo_id=repo_id, top_k=8, mode="keyword")  # warm-up
    samples, misses = [], []
    for name in names:
        t0 = time.perf_counter()
        data = await run_query(name, repo_id=repo_id, top_k=8, mode="keyword")
        samples.append((time.perf_counter() - t0) * 1000)
        top = data["results"][0]["symbol_name"] if data["results"] else None
        if top != name:
            misses.append(f"{name} -> {top}")
    return samples, misses


def count_lines(indexer: Indexer) -> int:
    total = 0
    for path in indexer.walk_repo():
        with open(path, encoding="utf-8", errors="replace") as fh:
            total += sum(1 for _ in fh)
    return total


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--queries", type=int, default=200)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.path)
    if not os.path.isdir(root):
        sys.exit(f"{root} is not a directory")

    with tempfile.TemporaryDirectory() as tmp:
        store = db_client._db_instance = make_store(tmp)
        try:
            indexer = Indexer(root)
            indexer.embedding_enabled = False
            with PeakRss() as rss:
                t0 = time.perf_counter()
                first = asyncio.run(index_all(indexer))
                index_s = time.perf_counter() - t0
            if not first["files"]:
                sys.exit(f"nothing to index under {root}")
            t0 = time.perf_counter()
            second = asyncio.run(index_all(indexer))
            again_s = time.perf_counter() - t0
            disk = sum(os.path.getsize(os.path.join(tmp, f)) for f in os.listdir(tmp))
            names = sample_symbols(store, indexer.repo_id, args.queries)
            samples, misses = asyncio.run(search_all(indexer.repo_id, names))
            report = {
                "repository": os.path.basename(root),
                "machine": f"{platform.system()} {platform.machine()}, "
                           f"Python {platform.python_version()}, {os.cpu_count()} CPUs",
                "files": first["files"], "lines": count_lines(indexer),
                "chunks": store.count(indexer.repo_id),
                "index_s": round(index_s, 1),
                "unchanged_pass_s": round(again_s, 1),
                "unchanged_pass_rewrote": second["stored"],
                "peak_rss_mb": round(rss.mb, 1),
                "index_mb": round(disk / 1048576, 1),
                "symbol_queries": len(names),
                "exact_name_first": round(1 - len(misses) / len(names), 3) if names else None,
                "misses": misses,
                "keyword_search": summarise(samples) if samples else None,
            }
        finally:
            db_client._db_instance = None

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        s = report["keyword_search"] or {}
        print(f"{report['repository']}: {report['files']} files, {report['lines']} lines, "
              f"{report['chunks']} chunks ({report['machine']})")
        print(f"first index {report['index_s']}s · unchanged pass {report['unchanged_pass_s']}s "
              f"({report['unchanged_pass_rewrote']} chunks rewritten) · "
              f"peak RSS {report['peak_rss_mb']} MB · index {report['index_mb']} MB")
        print(f"{report['symbol_queries']} exact-name queries: first result correct "
              f"{report['exact_name_first']}, p50 {s.get('p50_ms')} ms, p95 {s.get('p95_ms')} ms")
        for miss in report["misses"]:
            print(f"  not first: {miss}")
    return report


if __name__ == "__main__":
    import logging
    logging.disable(logging.WARNING)
    main()
