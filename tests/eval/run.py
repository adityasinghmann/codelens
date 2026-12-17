"""
Retrieval-quality evaluation over this repository's own code.

    python -m tests.eval.run                    # deterministic stand-in embedder
    python -m tests.eval.run --embedder ollama  # the real configured model
    python -m tests.eval.run --sweep            # also sweep the RRF constants
    python -m tests.eval.run --json

Indexes the repository into a temporary index, runs every labelled query in
tests/eval/queries.py in three modes - semantic only, keyword only, hybrid -
and reports Recall@1, Recall@5, MRR@10 and latency for each.

Embedders
---------
  hash    A deterministic, offline stand-in: a signed feature-hashing
          bag of identifier sub-words. It is LEXICAL - it knows nothing about
          meaning - so its "semantic" column is a sanity check of the
          plumbing and of fusion, not a measure of a real model. CI uses it.
  ollama  The configured EMBED_MODEL via Ollama. This is the number that
          describes real semantic retrieval; run it locally with Ollama up.

The report always names the embedder, so the two are never confused.
"""

import argparse
import asyncio
import hashlib
import json
import os
import statistics
import sys
import tempfile
import time
from typing import Dict, List, Optional

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from backend import db_client, query as query_module  # noqa: E402
from backend.config import Settings  # noqa: E402
from backend.db_client import make_store  # noqa: E402
from backend.indexer import Indexer, chunk_file  # noqa: E402
from backend.query import parse_query, run_query  # noqa: E402
from backend.text import query_tokens, split_identifier  # noqa: E402
from tests.eval.queries import QUERIES as REPO_QUERIES  # noqa: E402

DEMO_ROOT = os.path.join(ROOT, "demo", "sample-repo")


def load_demo_queries():
    with open(os.path.join(ROOT, "demo", "queries.json"), encoding="utf-8") as fh:
        return [{k: q[k] for k in ("q", "cat", "expect")} for q in json.load(fh)["queries"]]


#: Which labelled set to run: "repo" (this codebase) or "demo" (the sample repo).
CORPORA = {
    "repo": (ROOT, ("backend", "extension/src"), lambda: REPO_QUERIES),
    "demo": (DEMO_ROOT, ("",), load_demo_queries),
}
QUERIES = REPO_QUERIES

HASH_DIM = 1024
MODES = ("semantic", "keyword", "hybrid")

#: Only the product code is indexed: tests, demo material and docs would add
#: legitimate but unlabelled competitors and make labels harder to keep honest.
EVAL_DIRS = ("backend", "extension/src")


def hash_embed(text: str) -> List[float]:
    """Signed feature hashing of identifier sub-words, sublinear tf, L2-normed."""
    vec = np.zeros(HASH_DIM, dtype=np.float32)
    words: List[str] = []
    for tok in query_tokens(text):
        words.append(tok)
        words.extend(p for p in split_identifier(tok) if len(p) > 1)
    for word in words:
        digest = hashlib.blake2b(word.encode(), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "little") % HASH_DIM
        sign = 1.0 if digest[4] & 1 else -1.0
        vec[idx] += sign
    vec = np.sign(vec) * np.log1p(np.abs(vec))
    norm = np.linalg.norm(vec)
    return (vec / norm).tolist() if norm else [0.0] * HASH_DIM


def install_hash_embedder() -> None:
    async def doc(self, text):
        return hash_embed(text)

    async def q(text):
        return hash_embed(text)

    Indexer._embed_text = doc  # type: ignore[assignment]
    query_module.embed_query = q  # type: ignore[assignment]


async def build_index(index_dir: str, root: str = ROOT, dirs=EVAL_DIRS) -> str:
    db_client._db_instance = make_store(index_dir)
    indexer = Indexer(root)
    files = [p for p in indexer.walk_repo()
             if os.path.relpath(p, root).replace(os.sep, "/").startswith(tuple(dirs))]
    for path in files:
        await indexer.index_file(chunk_file(path, root, indexer.repo_id))
    return indexer.repo_id


def first_hit(results: List[Dict], expect: List[str]) -> Optional[int]:
    """1-based rank of the first result matching any expected suffix."""
    for rank, r in enumerate(results, start=1):
        name = r.get("qualified_name") or ""
        if any(name == e or name.endswith("." + e) or name.endswith(e) for e in expect):
            return rank
    return None


async def evaluate(repo_id: str, modes=MODES, top_k: int = 10, queries=None) -> Dict:
    queries = queries if queries is not None else QUERIES
    report: Dict[str, Dict] = {}
    for mode in modes:
        ranks, latencies, per_cat = [], [], {}
        misses = []
        for item in queries:
            t0 = time.perf_counter()
            data = await run_query(item["q"], repo_id=repo_id, top_k=top_k, mode=mode)
            latencies.append((time.perf_counter() - t0) * 1000)
            rank = first_hit(data["results"], item["expect"])
            ranks.append(rank)
            per_cat.setdefault(item["cat"], []).append(rank)
            if rank is None or rank > 5:
                misses.append({"q": item["q"], "rank": rank,
                               "got": [r["qualified_name"] for r in data["results"][:3]]})
        report[mode] = {**metrics(ranks), **latency(latencies),
                        "by_category": {c: metrics(r) for c, r in per_cat.items()},
                        "misses": misses}
    return report


def metrics(ranks: List[Optional[int]]) -> Dict[str, float]:
    n = len(ranks) or 1
    return {
        "n": len(ranks),
        "recall@1": round(sum(1 for r in ranks if r == 1) / n, 3),
        "recall@5": round(sum(1 for r in ranks if r and r <= 5) / n, 3),
        "mrr@10": round(sum(1.0 / r for r in ranks if r) / n, 3),
    }


def latency(samples: List[float]) -> Dict[str, float]:
    ordered = sorted(samples)
    return {"p50_ms": round(statistics.median(ordered), 1),
            "p95_ms": round(ordered[min(len(ordered) - 1, int(0.95 * (len(ordered) - 1) + 0.5))], 1)}


async def sweep(repo_id: str, queries=None) -> List[Dict]:
    """Hybrid quality across RRF k and exact-symbol bonus values."""
    rows = []
    names = ("RRF_K", "EXACT_SYMBOL_BONUS", "EXACT_SPELLING_BONUS")
    original = {n: getattr(query_module, n) for n in names}
    try:
        for k in (10, 30, 60, 100):
            for bonus in (0.0, 0.01, 0.05):
                query_module.RRF_K, query_module.EXACT_SYMBOL_BONUS = k, bonus
                # Bonus 0 means no exact-name promotion at all; left on, the
                # spelling bonus would hide what the sweep is measuring.
                query_module.EXACT_SPELLING_BONUS = original["EXACT_SPELLING_BONUS"] if bonus else 0.0
                r = (await evaluate(repo_id, modes=("hybrid",), queries=queries))["hybrid"]
                rows.append({"rrf_k": k, "exact_bonus": bonus,
                             **{m: r[m] for m in ("recall@1", "recall@5", "mrr@10")}})
    finally:
        for n, value in original.items():
            setattr(query_module, n, value)
    return rows


async def main_async(args) -> Dict:
    if args.embedder == "hash":
        install_hash_embedder()
    root, dirs, load = CORPORA[getattr(args, "corpus", "repo")]
    queries = load()
    with tempfile.TemporaryDirectory() as tmp:
        repo_id = await build_index(tmp, root, dirs)
        store = db_client.get_db()
        out = {
            "corpus": getattr(args, "corpus", "repo"),
            "embedder": ("hash (deterministic lexical stand-in - NOT a semantic model)"
                         if args.embedder == "hash" else f"ollama:{Settings.EMBED_MODEL}"),
            "vector_backend": getattr(store, "vector_backend", "?"),
            "queries": len(queries),
            "indexed_chunks": store.count(repo_id),
            "embedded_chunks": store.count_embedded(repo_id),
            "modes": await evaluate(repo_id, queries=queries),
        }
        if args.sweep:
            out["sweep"] = await sweep(repo_id, queries)
        db_client._db_instance = None
    return out


def print_report(r: Dict) -> None:
    print(f"Corpus: {r['corpus']}   embedder: {r['embedder']}   vector backend: {r['vector_backend']}")
    print(f"{r['queries']} queries over {r['indexed_chunks']} chunks "
          f"({r['embedded_chunks']} embedded)\n")
    print(f"{'mode':10} {'R@1':>6} {'R@5':>6} {'MRR@10':>7} {'p50':>8} {'p95':>8}")
    for mode, m in r["modes"].items():
        print(f"{mode:10} {m['recall@1']:>6.3f} {m['recall@5']:>6.3f} {m['mrr@10']:>7.3f} "
              f"{m['p50_ms']:>6.1f}ms {m['p95_ms']:>6.1f}ms")
    print("\nRecall@5 by category:")
    cats = sorted({c for m in r["modes"].values() for c in m["by_category"]})
    print(f"{'':10} " + " ".join(f"{c:>9}" for c in cats))
    for mode, m in r["modes"].items():
        print(f"{mode:10} " + " ".join(f"{m['by_category'].get(c, {}).get('recall@5', 0):>9.3f}"
                                       for c in cats))
    if "sweep" in r:
        print("\nHybrid sweep:")
        print(f"{'rrf_k':>6} {'bonus':>6} {'R@1':>6} {'R@5':>6} {'MRR':>6}")
        for row in r["sweep"]:
            print(f"{row['rrf_k']:>6} {row['exact_bonus']:>6} {row['recall@1']:>6.3f} "
                  f"{row['recall@5']:>6.3f} {row['mrr@10']:>6.3f}")


def main(argv=None) -> Dict:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--embedder", choices=("hash", "ollama"), default="hash")
    ap.add_argument("--corpus", choices=tuple(CORPORA), default="repo",
                    help="repo: this codebase (44 queries); demo: demo/sample-repo (the demo queries)")
    ap.add_argument("--sweep", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--misses", action="store_true", help="list queries missing the top 5")
    args = ap.parse_args(argv)
    report = asyncio.run(main_async(args))
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print_report(report)
        if args.misses:
            for mode, m in report["modes"].items():
                for miss in m["misses"]:
                    print(f"[{mode}] {miss['q']!r} -> rank {miss['rank']}, got {miss['got']}")
    return report


if __name__ == "__main__":
    import logging
    logging.disable(logging.WARNING)
    main()
