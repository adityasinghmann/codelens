"""Embedding failure handling, dimension derivation and model compatibility."""

import pytest

from backend.config import Settings
from backend.indexer import EmbeddingDimensionMismatch, Indexer
from backend.query import EmbeddingModelMismatch, run_query
from tests.conftest import FAKE_DIM

THREE_FUNCS = '''def one():
    return 1


def two():
    return 2


def three():
    return 3
'''


async def test_successful_embedding_stores_every_chunk(store, make_repo, index_repo):
    repo = make_repo({"m.py": THREE_FUNCS})
    indexer = Indexer(repo)
    counts = await index_repo(indexer, repo)

    assert counts["stored"] == 3
    assert counts["failed"] == 0
    assert store.count(indexer.repo_id) == 3


async def test_ollama_unavailable_stores_text_without_any_vector(
    store, make_repo, index_repo, fake_embedder
):
    """
    With embedding failing, every chunk is still stored - so keyword search
    works offline - but with NO vector. A zero vector must never be persisted
    in place of a real embedding.
    """
    fake_embedder.fail_all = True

    repo = make_repo({"m.py": THREE_FUNCS})
    indexer = Indexer(repo)
    counts = await index_repo(indexer, repo)

    assert counts["stored"] == 3
    assert counts["failed"] == 3
    assert store.count(indexer.repo_id) == 3
    assert store.count_embedded(indexer.repo_id) == 0
    assert not store.has_embeddings(indexer.repo_id)

    with store._conn() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM chunks WHERE embedding IS NOT NULL").fetchone()[0] == 0
    # No model was recorded, because no vector was ever produced.
    assert (store.get_index_metadata(indexer.repo_id) or {}).get("embedding_dimension") in (None, 0)


async def test_embedding_disabled_makes_no_embed_calls(
    store, make_repo, index_repo, embed_calls
):
    """An offline run must not wait out one Ollama timeout per chunk."""
    repo = make_repo({"m.py": THREE_FUNCS})
    indexer = Indexer(repo)
    indexer.embedding_enabled = False
    counts = await index_repo(indexer, repo)

    assert embed_calls == []
    assert counts == {"stored": 3, "skipped": 0, "deleted": 0, "failed": 3}


async def test_chunks_that_failed_are_retried_on_the_next_pass(
    store, make_repo, index_repo, fake_embedder
):
    """A chunk with no vector is backfilled on the next pass, not skipped."""
    fake_embedder.fail_all = True
    repo = make_repo({"m.py": THREE_FUNCS})
    indexer = Indexer(repo)
    await index_repo(indexer, repo)

    fake_embedder.fail_all = False
    counts = await index_repo(indexer, repo)

    assert counts["stored"] == 3
    assert counts["failed"] == 0
    assert store.count(indexer.repo_id) == 3
    assert store.count_embedded(indexer.repo_id) == 3

    # And once everything has a vector, the next pass touches nothing.
    again = await index_repo(indexer, repo)
    assert again == {"stored": 0, "skipped": 3, "deleted": 0, "failed": 0}


async def test_partial_failure_keeps_the_good_chunks(
    store, make_repo, index_repo, fake_embedder
):
    fake_embedder.fail_when = lambda text: "two" in text

    repo = make_repo({"m.py": THREE_FUNCS})
    indexer = Indexer(repo)
    counts = await index_repo(indexer, repo)

    assert counts["stored"] == 3
    assert counts["failed"] == 1

    with store._conn() as conn:
        embedded = sorted(r[0] for r in conn.execute(
            "SELECT symbol_name FROM chunks WHERE repo_id = ? AND embedding IS NOT NULL",
            (indexer.repo_id,)).fetchall())
        everything = sorted(r[0] for r in conn.execute(
            "SELECT symbol_name FROM chunks WHERE repo_id = ?", (indexer.repo_id,)).fetchall())
    assert embedded == ["one", "three"]
    assert everything == ["one", "three", "two"]


async def test_dimension_is_derived_from_the_model_not_hardcoded(
    store, make_repo, index_repo
):
    repo = make_repo({"m.py": THREE_FUNCS})
    indexer = Indexer(repo)
    await index_repo(indexer, repo)

    meta = store.get_index_metadata(indexer.repo_id)
    assert meta["embedding_dimension"] == FAKE_DIM
    assert meta["embedding_dimension"] != 768, "768 must not be assumed"
    assert meta["embedding_model"] == Settings.EMBED_MODEL


async def test_a_changed_vector_width_raises_instead_of_being_written(
    store, make_repo, index_repo, fake_embedder
):
    repo = make_repo({"m.py": THREE_FUNCS})
    indexer = Indexer(repo)
    await index_repo(indexer, repo)

    # The model changed underneath the index.
    fake_embedder.dim = FAKE_DIM + 16
    with open(f"{repo}/m.py", "w", encoding="utf-8") as handle:
        handle.write("def one():\n    return 111\n")

    with pytest.raises(EmbeddingDimensionMismatch) as excinfo:
        await index_repo(indexer, repo)

    message = str(excinfo.value)
    assert str(FAKE_DIM) in message
    assert str(FAKE_DIM + 16) in message
    assert "Re-index" in message


async def test_query_refuses_an_index_built_with_another_model(
    store, make_repo, index_repo
):
    repo = make_repo({"m.py": THREE_FUNCS})
    indexer = Indexer(repo)
    await index_repo(indexer, repo)

    store.set_index_metadata(indexer.repo_id, embedding_model="some-other-model")

    with pytest.raises(EmbeddingModelMismatch) as excinfo:
        await run_query("anything", repo_id=indexer.repo_id)

    message = str(excinfo.value)
    assert "some-other-model" in message
    assert Settings.EMBED_MODEL in message
    assert "Re-index" in message


async def test_query_succeeds_when_the_model_matches(
    store, make_repo, index_repo, monkeypatch
):
    from backend import query as query_module
    from tests.conftest import fake_vector

    repo = make_repo({"m.py": THREE_FUNCS})
    indexer = Indexer(repo)
    await index_repo(indexer, repo)

    class FakeResponse:
        embedding = fake_vector("search_query: two")

    class FakeClient:
        async def embeddings(self, model, prompt):
            return FakeResponse()

    monkeypatch.setattr(query_module, "_get_ollama_client", lambda: FakeClient())

    result = await run_query("two", repo_id=indexer.repo_id, top_k=3)
    assert result["results"]
    assert all(0.0 <= hit["score"] <= 1.0 for hit in result["results"])


async def test_scores_are_clamped_into_zero_to_one(store, make_repo, index_repo, monkeypatch):
    from backend import query as query_module
    from tests.conftest import fake_vector

    repo = make_repo({"m.py": THREE_FUNCS})
    indexer = Indexer(repo)
    await index_repo(indexer, repo)

    class FakeResponse:
        # Deliberately anti-correlated, to drive raw cosine negative.
        embedding = [-v for v in fake_vector("search_document: def one():\n    return 1\n")]

    class FakeClient:
        async def embeddings(self, model, prompt):
            return FakeResponse()

    monkeypatch.setattr(query_module, "_get_ollama_client", lambda: FakeClient())

    result = await run_query("anything", repo_id=indexer.repo_id, top_k=3)
    assert all(hit["score"] >= 0.0 for hit in result["results"])


async def test_explain_model_comes_from_config():
    assert Settings.EXPLAIN_MODEL
    assert hasattr(Settings, "EMBED_MODEL")
    assert hasattr(Settings, "OLLAMA_HOST")
