"""
Hybrid retrieval (phase 2.1) and Ollama-optional operation (phase 2.2).

Keyword search over FTS5, its synchronisation with the chunks table,
reciprocal-rank fusion, the exact-symbol bonus, and every degraded path:
no embeddings yet, Ollama down at query time, embedding disabled at index.
"""

import pytest

from backend import query as query_module
from backend.db_client import assign_chunk_ids
from backend.indexer import Indexer
from backend.query import (EXACT_SPELLING_BONUS, EXACT_SYMBOL_BONUS, RRF_K, SearchPlan, collapse, hybrid_search,
                           run_query)
from backend.text import (fts_match_expression, index_terms, query_tokens, split_identifier,
                          symbol_key)
from backend.vector_store import SearchFilters
from tests.conftest import fake_vector

SERVICE = '''def parseHTTPRequest(raw):
    """Turn raw bytes into a request object."""
    return raw


def retry_with_backoff(fn, attempts=3):
    """Call fn again after a failure, waiting longer each time."""
    for i in range(attempts):
        try:
            return fn()
        except Exception:
            pass


def validate_token(token):
    """Check a bearer token's signature and expiry."""
    return bool(token)


def render_page(template):
    """Unrelated: produces HTML."""
    return template
'''

TESTS = '''def test_validate_token():
    assert validate_token("x")
'''


@pytest.fixture
def indexed(store, make_repo, index_repo):
    async def _go(files=None, enabled=True):
        repo = make_repo(files or {"app/service.py": SERVICE, "tests/test_service.py": TESTS})
        indexer = Indexer(repo)
        indexer.embedding_enabled = enabled
        await index_repo(indexer, repo)
        return indexer
    return _go


def stub_query_vector(monkeypatch, text_or_none):
    """Make embed_query return fake_vector(text), or raise if None."""
    async def fake(text):
        if text_or_none is None:
            raise query_module.EmbeddingUnavailable("connection refused")
        return fake_vector(text_or_none)
    monkeypatch.setattr(query_module, "embed_query", fake)


def names(data):
    return [r["symbol_name"] for r in data["results"]]


# -- text helpers -----------------------------------------------------------

def test_identifier_splitting():
    assert split_identifier("parseHTTPRequest") == ["parse", "http", "request"]
    assert split_identifier("retry_with_backoff") == ["retry", "with", "backoff"]
    assert split_identifier("XMLParser2") == ["xml", "parser", "2"]


def test_index_terms_only_from_compounds():
    terms = index_terms("parseHTTPRequest plain words")
    assert terms.split() == ["parse", "http", "request"]


def test_symbol_key_folds_naming_styles():
    assert symbol_key("validate_token") == symbol_key("validateToken") == symbol_key("ValidateToken")
    assert symbol_key("auth.Service.validate_token") == "auth.service.validatetoken"


def test_query_tokens_drop_stopwords_and_split_compounds():
    assert query_tokens("where do we parseHTTP the request") == ["parsehttp", "parse", "http", "request"]


@pytest.mark.parametrize("hostile", ['c++', 'NOT', 'a OR', '"unbalanced', 'x AND (y', '*', 'NEAR('])
def test_match_expressions_are_always_literal(store, hostile):
    """Every token is quoted: FTS syntax in user input can never raise."""
    repo_id = store.ensure_repository("/tmp/x")
    expr = fts_match_expression(hostile)
    if expr:
        store.keyword_search(expr, repo_id, 10)  # must not raise


def test_prefix_only_on_the_last_word_while_typing():
    assert fts_match_expression("retry back", prefix_last=True) == '"retry" OR "back"*'
    assert fts_match_expression("retry back ", prefix_last=True) == '"retry" OR "back"'
    assert fts_match_expression("retry back") == '"retry" OR "back"'


# -- FTS synchronisation ----------------------------------------------------

async def test_fts_stays_in_sync_through_every_write_path(store, indexed, make_repo, index_repo):
    indexer = await indexed()
    store.fts_integrity_check()
    assert names(await hybrid_search(SearchPlan("backoff"), indexer.repo_id, mode="keyword")) \
        == ["retry_with_backoff"]

    # Edit: the old body must disappear from the keyword index, the new appear.
    path = f"{indexer.repo_path}/app/service.py"
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(SERVICE.replace("waiting longer each time", "exponential jitter schedule"))
    await index_repo(indexer, indexer.repo_path)
    store.fts_integrity_check()
    assert names(await hybrid_search(SearchPlan("jitter"), indexer.repo_id, mode="keyword")) \
        == ["retry_with_backoff"]
    assert names(await hybrid_search(SearchPlan("longer"), indexer.repo_id, mode="keyword")) == []

    # Line shift only: no FTS change needed, still consistent.
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("import os\nimport sys\n" + open(path, encoding="utf-8").read())
    await index_repo(indexer, indexer.repo_path)
    store.fts_integrity_check()

    # Delete the file.
    indexer.remove_file(path)
    store.fts_integrity_check()
    assert names(await hybrid_search(SearchPlan("jitter"), indexer.repo_id, mode="keyword")) == []

    # Force-clear the repository.
    store.clear_repository_content(indexer.repo_id)
    store.fts_integrity_check()
    with store._conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM chunks_fts").fetchone()[0] == 0


async def test_backfilling_vectors_does_not_disturb_fts(store, indexed, make_repo, index_repo):
    indexer = await indexed(enabled=False)
    indexer.embedding_enabled = True
    counts = await index_repo(indexer, indexer.repo_path)
    assert counts["failed"] == 0 and counts["stored"] > 0
    store.fts_integrity_check()


# -- keyword search ----------------------------------------------------------

async def test_camel_case_is_findable_by_its_words(indexed):
    indexer = await indexed()
    data = await hybrid_search(SearchPlan("http request"), indexer.repo_id, mode="keyword")
    assert names(data)[0] == "parseHTTPRequest"


async def test_keyword_filters_apply_before_ranking(indexed):
    indexer = await indexed()
    plan = SearchPlan("validate_token", SearchFilters(exclude_paths=["tests"]))
    data = await hybrid_search(plan, indexer.repo_id, mode="keyword")
    assert {r["file_path"] for r in data["results"]} == {"app/service.py"}


# -- fusion -------------------------------------------------------------------

async def test_exact_symbol_match_is_promoted_to_the_top(indexed, monkeypatch):
    indexer = await indexed()
    # The query vector deliberately points at a *different* function, so the
    # semantic half ranks render_page first.
    stub_query_vector(monkeypatch, "irrelevant")
    data = await hybrid_search(SearchPlan("validateToken"), indexer.repo_id)
    assert data["results"][0]["symbol_name"] == "validate_token"
    assert data["results"][0]["file_path"] == "app/service.py"
    assert data["mode"] == "hybrid"


@pytest.mark.parametrize("query", ["_flush", "flush", "Flush", "__flush__"])
@pytest.mark.parametrize("mode", ["keyword", "hybrid"])
async def test_the_spelling_that_was_typed_comes_first(indexed, monkeypatch, query, mode):
    """All four fold to the same key; `_flush` used to return `flush` first."""
    indexer = await indexed({"buf.py": (
        "def flush(x):\n    return x\n\n\n"
        "def _flush(x):\n    return flush(x) or flush(x)\n\n\n"
        "class Flush:\n    size = 1\n\n\n"
        "def __flush__(x):\n    return _flush(flush(x))\n")})
    stub_query_vector(monkeypatch, "an unrelated vector")
    data = await run_query(query, repo_id=indexer.repo_id, mode=mode)
    assert names(data)[0] == query
    assert set(names(data)) >= {"flush", "_flush", "Flush", "__flush__"}, "the others stay findable"


def test_exact_bonus_beats_first_place_in_both_lists():
    assert EXACT_SYMBOL_BONUS > 2.0 / (RRF_K + 1)
    assert EXACT_SPELLING_BONUS > 2 / (RRF_K + 1)


async def test_every_result_carries_cosine_and_rank_and_match(indexed, monkeypatch):
    indexer = await indexed()
    stub_query_vector(monkeypatch, "anything")
    data = await hybrid_search(SearchPlan("token signature"), indexer.repo_id, top_k=10)
    assert data["results"]
    for r in data["results"]:
        # Even keyword-only hits are given their cosine when a vector exists.
        assert r["score"] is not None and 0.0 <= r["score"] <= 1.0
        assert r["rank_score"] > 0
        assert r["match"] in {"semantic", "keyword", "both"}
        assert "confidence" not in r
    ranks = [r["rank_score"] for r in data["results"]]
    assert ranks == sorted(ranks, reverse=True)
    assert any(r["match"] == "both" for r in data["results"])


# -- degraded paths ----------------------------------------------------------

async def test_no_embeddings_yet_answers_with_keywords_and_says_so(indexed, monkeypatch):
    indexer = await indexed(enabled=False)
    called = []

    async def never(text):
        called.append(text)
        raise AssertionError("must not embed when the index has no vectors")
    monkeypatch.setattr(query_module, "embed_query", never)

    data = await hybrid_search(SearchPlan("retry backoff"), indexer.repo_id)
    assert names(data)[0] == "retry_with_backoff"
    assert data["mode"] == "keyword"
    assert data["warnings"] and "No embeddings yet" in data["warnings"][0]
    assert all(r["score"] is None and r["match"] == "keyword" for r in data["results"])
    assert called == []


async def test_ollama_down_at_query_time_falls_back_to_keywords(indexed, monkeypatch):
    indexer = await indexed()
    stub_query_vector(monkeypatch, None)
    data = await run_query("retry backoff", repo_id=indexer.repo_id)
    assert names(data)[0] == "retry_with_backoff"
    assert data["mode"] == "keyword"
    assert "Semantic search unavailable" in data["warnings"][0]


async def test_semantic_mode_alone(indexed, monkeypatch):
    indexer = await indexed()
    # Aim the query vector exactly at validate_token's own text.
    with_text = {r["symbol_name"]: r["chunk_text"] for r in
                 (await hybrid_search(SearchPlan("validate"), indexer.repo_id,
                                      mode="keyword"))["results"]}
    stub_query_vector(monkeypatch, with_text["validate_token"])
    data = await hybrid_search(SearchPlan("unrelated words"), indexer.repo_id, mode="semantic")
    assert data["mode"] == "semantic"
    assert data["results"][0]["symbol_name"] == "validate_token"
    assert data["results"][0]["score"] == pytest.approx(1.0, abs=1e-5)
    assert all(r["match"] == "semantic" for r in data["results"])


# -- collapse -----------------------------------------------------------------

def test_overlapping_windows_collapse_to_the_better_ranked():
    def w(start, end, path="a.txt"):
        return {"file_path": path, "symbol_type": "window", "start_line": start, "end_line": end}
    out = collapse([w(1, 40), w(31, 70), w(61, 100), w(1, 40, "b.txt")])
    assert [(r["file_path"], r["start_line"]) for r in out] == \
        [("a.txt", 1), ("a.txt", 31), ("a.txt", 61), ("b.txt", 1)]
    out = collapse([w(1, 40), w(5, 44)])
    assert len(out) == 1


def test_container_and_leaf_are_both_kept():
    cls = {"file_path": "a.py", "symbol_type": "class", "start_line": 1, "end_line": 50}
    meth = {"file_path": "a.py", "symbol_type": "method", "start_line": 5, "end_line": 10}
    assert len(collapse([cls, meth])) == 2


# -- store -------------------------------------------------------------------

def test_zero_vectors_are_stored_as_no_vector(store, tmp_path):
    repo_id = store.ensure_repository(str(tmp_path))
    file_id = store.upsert_file(repo_id, "a.py", "h", "python")
    chunk = {"symbol_name": "f", "qualified_name": "a.f", "symbol_type": "function",
             "file_path": "a.py", "start_line": 1, "end_line": 2, "language": "python",
             "chunk_text": "def f(): pass", "content_hash": "x"}
    assign_chunk_ids(repo_id, "a.py", [chunk])
    store.upsert_chunks(repo_id, file_id, [chunk], [[0.0] * 8])
    assert store.count(repo_id) == 1
    assert store.count_embedded(repo_id) == 0
