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


def test_hybrid_is_not_worse_than_either_half_at_recall5(report):
    modes = report["modes"]
    assert modes["hybrid"]["recall@5"] >= max(modes["semantic"]["recall@5"],
                                              modes["keyword"]["recall@5"])
