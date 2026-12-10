"""
Search latency benchmark.

    python -m scripts.benchmark_search [--chunks 20000] [--dim 768] [--queries 20]

Builds a synthetic index of N chunks with random unit vectors (and short
code-like text so FTS5 has something to rank), then times, averaged over Q
queries after one warm-up:

  * semantic top-8 with each vector backend (numpy, sqlite-vec)
  * keyword top-40 (FTS5 + BM25)
  * hybrid end to end through backend.query.hybrid_search, embedding stubbed

Random vectors make the *latency* realistic (the work is the same whatever
the values are) but say nothing about retrieval *quality* - that is what
tests/eval measures. Results print as a table and as JSON (--json).
"""

import argparse
import asyncio
import json
import os
import platform
import statistics
import sys
import tempfile
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend import db_client, query as query_module  # noqa: E402
from backend.db_client import LocalVectorStore, SqliteVecStore, assign_chunk_ids, \
    sqlite_vec_available  # noqa: E402
from backend.query import SearchPlan, hybrid_search  # noqa: E402

WORDS = ("parse request token retry backoff cache user session config load save "
         "render route auth validate http client server queue worker index search").split()


def build(store, n: int, dim: int, rng) -> str:
    repo_id = store.ensure_repository(tempfile.gettempdir())
    batch_files = 200
    per_file = max(1, n // batch_files)
    made = 0
    for f in range(batch_files):
        rel = f"pkg{f % 20}/module_{f}.py"
        file_id = store.upsert_file(repo_id, rel, f"h{f}", "python")
        chunks, vecs = [], []
        for j in range(per_file):
            if made >= n:
                break
            w = rng.choice(WORDS, 3)
            name = f"{w[0]}_{w[1]}_{made}"
            chunk = {"symbol_name": name, "qualified_name": f"module_{f}.{name}",
                     "symbol_type": "function", "file_path": rel, "start_line": j * 10 + 1,
                     "end_line": j * 10 + 9, "language": "python",
                     "chunk_text": f"def {name}():\n    # {' '.join(rng.choice(WORDS, 12))}\n"
                                   f"    return {w[2]}", "content_hash": f"c{made}"}
            chunks.append(chunk)
            vecs.append(rng.standard_normal(dim).astype(np.float32))
            made += 1
        assign_chunk_ids(repo_id, rel, chunks)
        store.upsert_chunks(repo_id, file_id, chunks, vecs)
    return repo_id


def timed(fn, queries):
    fn(queries[0])  # warm-up
    samples = []
    for q in queries:
        t0 = time.perf_counter()
        fn(q)
        samples.append((time.perf_counter() - t0) * 1000)
    return samples


def summarise(samples):
    ordered = sorted(samples)
    p95 = ordered[min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))]
    return {"mean_ms": round(statistics.mean(samples), 1),
            "p50_ms": round(statistics.median(samples), 1), "p95_ms": round(p95, 1)}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--chunks", type=int, default=20000)
    ap.add_argument("--dim", type=int, default=768)
    ap.add_argument("--queries", type=int, default=20)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    rng = np.random.default_rng(42)
    backends = [("numpy", LocalVectorStore)]
    if sqlite_vec_available():
        backends.append(("sqlite-vec", SqliteVecStore))

    report = {"chunks": args.chunks, "dim": args.dim, "queries": args.queries,
              "machine": f"{platform.system()} {platform.machine()}, "
                         f"Python {platform.python_version()}, {os.cpu_count()} CPUs",
              "results": {}}
    vectors = [rng.standard_normal(args.dim).astype(np.float32) for _ in range(args.queries)]
    texts = [" ".join(rng.choice(WORDS, 3)) for _ in range(args.queries)]

    with tempfile.TemporaryDirectory() as tmp:
        for name, cls in backends:
            store = cls(os.path.join(tmp, name))
            t0 = time.perf_counter()
            repo_id = build(store, args.chunks, args.dim, np.random.default_rng(1))
            build_s = time.perf_counter() - t0
            report["results"][f"semantic top-8 ({name})"] = summarise(
                timed(lambda q: store.vector_search(q, repo_id, 8), vectors))
            if name == "numpy":
                report["build_s"] = round(build_s, 1)
                from backend.text import fts_match_expression
                report["results"]["keyword top-40 (FTS5)"] = summarise(timed(
                    lambda t: store.keyword_search(fts_match_expression(t), repo_id, 40), texts))

            # Hybrid end to end, with the query embedding stubbed.
            db_client._db_instance = store
            it = iter(vectors * 3)

            async def fake_embed(_text):
                return next(it)
            query_module.embed_query = fake_embed
            report["results"][f"hybrid top-8 ({name})"] = summarise(timed(
                lambda t: asyncio.run(hybrid_search(SearchPlan(t), repo_id, top_k=8)), texts))
            db_client._db_instance = None

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"{report['chunks']} chunks x {report['dim']} dims, {report['queries']} queries "
              f"({report['machine']}); index build {report.get('build_s')}s")
        print(f"{'operation':34} {'mean':>9} {'p50':>9} {'p95':>9}")
        for op, r in report["results"].items():
            print(f"{op:34} {r['mean_ms']:>7}ms {r['p50_ms']:>7}ms {r['p95_ms']:>7}ms")
    return report


if __name__ == "__main__":
    main()
