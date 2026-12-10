"""numpy and sqlite-vec must agree: same rankings, same scores, same filters."""

import inspect

import numpy as np
import pytest

from backend.db_client import (LocalVectorStore, SqliteVecStore, assign_chunk_ids, make_store,
                               sqlite_vec_available)
from backend.vector_store import SearchFilters, VectorStore

pytestmark = pytest.mark.skipif(not sqlite_vec_available(),
                                reason="sqlite-vec extension cannot be loaded here")


def fill(store, root, n=300, dim=48, seed=7):
    rng = np.random.default_rng(seed)
    repo_id = store.ensure_repository(root)
    for i in range(n):
        rel = f"{'tests' if i % 5 == 0 else 'src'}/m{i % 17}.py"
        chunk = {"symbol_name": f"f{i}", "qualified_name": f"m.f{i}",
                 "symbol_type": "method" if i % 3 else "function", "file_path": rel,
                 "start_line": i, "end_line": i + 1, "language": "python",
                 "chunk_text": f"def f{i}(): pass", "content_hash": f"h{i}"}
        assign_chunk_ids(repo_id, rel, [chunk])
        file_id = store.upsert_file(repo_id, rel, "fh", "python")
        store.upsert_chunks(repo_id, file_id, [chunk], [rng.standard_normal(dim)])
    return repo_id, rng


def test_both_backends_return_identical_rankings(tmp_path):
    a = LocalVectorStore(str(tmp_path / "a"))
    b = SqliteVecStore(str(tmp_path / "b"))
    root = str(tmp_path)
    repo_a, rng = fill(a, root)
    repo_b, _ = fill(b, root)
    for _ in range(10):
        q = rng.standard_normal(48)
        for filters in (None, SearchFilters(exclude_paths=["tests"], kinds=["method"])):
            ra = a.vector_search(q, repo_a, 15, filters)
            rb = b.vector_search(q, repo_b, 15, filters)
            assert [c for c, _ in ra] == [c for c, _ in rb]
            np.testing.assert_allclose([s for _, s in ra], [s for _, s in rb], atol=1e-5)
        ids = [c for c, _ in a.vector_search(q, repo_a, 40)]
        sa, sb = a.vector_scores(q, ids), b.vector_scores(q, ids)
        assert set(sa) == set(sb)
        for cid in sa:
            assert sa[cid] == pytest.approx(sb[cid], abs=1e-5)


def test_mismatched_width_rows_are_skipped_not_scored(tmp_path):
    store = SqliteVecStore(str(tmp_path / "i"))
    repo_id, _ = fill(store, str(tmp_path), n=5, dim=8)
    assert store.vector_search(np.ones(16), repo_id, 5) == []


def test_sqlite_vec_store_conforms_to_the_protocol(tmp_path):
    store = SqliteVecStore(str(tmp_path / "i"))
    assert isinstance(store, VectorStore)
    for name, member in inspect.getmembers(VectorStore, predicate=inspect.isfunction):
        if name.startswith("_"):
            continue
        assert list(inspect.signature(getattr(SqliteVecStore, name)).parameters) == \
            list(inspect.signature(member).parameters), name


def test_backend_selection(tmp_path):
    assert make_store(str(tmp_path / "a"), "numpy").vector_backend == "numpy"
    assert make_store(str(tmp_path / "b"), "auto").vector_backend == "sqlite-vec"
    assert make_store(str(tmp_path / "c"), "sqlite-vec").vector_backend == "sqlite-vec"
