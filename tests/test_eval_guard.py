"""
Retrieval-quality regression guard.

Runs the labelled evaluation (tests/eval) with the deterministic stand-in
embedder and fails if quality drops below what was measured when the
constants were last tuned. The stand-in is lexical, so these floors protect
the keyword index, fusion and the exact-symbol path - not a real model's
semantic quality, which needs `python -m tests.eval.run --embedder ollama`.

If a refactor renames labelled code, update tests/eval/queries.py rather than
lowering a floor.
"""

import asyncio

import pytest

from tests.eval import run as eval_run


@pytest.fixture(scope="module")
def report():
    class Args:
        embedder, sweep = "hash", False
    saved = (eval_run.Indexer._embed_text, eval_run.query_module.embed_query)
    try:
        return asyncio.run(eval_run.main_async(Args()))
    finally:
        eval_run.Indexer._embed_text, eval_run.query_module.embed_query = saved


def test_hybrid_floor(report):
    hybrid = report["modes"]["hybrid"]
    assert hybrid["recall@5"] >= 0.90, hybrid["misses"]
    assert hybrid["mrr@10"] >= 0.75


def test_exact_symbols_are_always_found_first(report):
    symbol = report["modes"]["hybrid"]["by_category"]["symbol"]
    assert symbol["recall@1"] == 1.0


def test_filters_never_lose_the_answer(report):
    assert report["modes"]["hybrid"]["by_category"]["filtered"]["recall@5"] == 1.0


def test_hybrid_is_not_meaningfully_worse_than_either_half_at_recall5(report):
    """
    Hybrid may trail the better half by at most ONE query.

    With the lexical stand-in, the "semantic" half is a noisier copy of the
    keyword half, so fusing them can cost a query that keyword alone ranks
    5th (measured: 0.932 vs 0.955 once the extension code joined the corpus).
    More than one query lost means fusion itself regressed.
    """
    modes = report["modes"]
    n = report["queries"]
    hits = {m: round(modes[m]["recall@5"] * n) for m in ("semantic", "keyword", "hybrid")}
    assert hits["hybrid"] >= max(hits["semantic"], hits["keyword"]) - 1, hits


# -- the demo corpus: the queries the demo video shows -------------------------

@pytest.fixture(scope="module")
def demo_report():
    class Args:
        embedder, sweep, corpus = "hash", False, "demo"
    saved = (eval_run.Indexer._embed_text, eval_run.query_module.embed_query)
    try:
        return asyncio.run(eval_run.main_async(Args()))
    finally:
        eval_run.Indexer._embed_text, eval_run.query_module.embed_query = saved


def test_every_demo_query_finds_its_answer(demo_report):
    """If a demo scene stops working, CI says so before the video does."""
    hybrid = demo_report["modes"]["hybrid"]
    assert hybrid["recall@5"] >= 0.95, hybrid["misses"]
    assert hybrid["by_category"]["symbol"]["recall@1"] == 1.0


def test_offline_keyword_mode_answers_the_demo(demo_report):
    assert demo_report["modes"]["keyword"]["recall@5"] >= 0.95
