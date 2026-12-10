"""Hardening (phase 2.7) and the explain / suggest endpoints (phase 2.5)."""

import threading

import pytest

from backend import main as main_module
from backend import query as query_module
from backend.db_client import IndexBusyError
from backend.indexer import Indexer
from tests.test_api import SAMPLE, client, sse_events  # noqa: F401  (fixtures)


# -- Host header / DNS rebinding ------------------------------------------------

@pytest.mark.parametrize("host", ["127.0.0.1:8000", "localhost:8000", "[::1]:8000",
                                  "localhost", "127.0.0.1"])
def test_loopback_hosts_are_answered(client, host):
    assert client.get("/health", headers={"host": host}).status_code == 200


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8000", "127.0.0.1.nip.io:8000",
                                  "localhost.evil.example", ""])
def test_rebinding_hosts_are_refused(client, host):
    response = client.get("/health", headers={"host": host})
    assert response.status_code == 400
    assert response.json()["error"] == "InvalidHost"


# -- identity ---------------------------------------------------------------------

def test_health_identifies_the_service(client):
    from backend import API_VERSION, __version__
    body = client.get("/health").json()
    assert body["service"] == "codelens"
    assert body["version"] == __version__
    assert body["api_version"] == API_VERSION


# -- watcher failure ------------------------------------------------------------------

def test_a_watcher_that_cannot_start_is_reported_not_fatal(store, make_repo, monkeypatch):
    repo = make_repo({"a.py": "def a(): pass\n"})
    indexer = Indexer(repo)

    def boom(*a, **k):
        raise OSError("inotify watch limit reached")
    monkeypatch.setattr("backend.indexer.Observer.schedule", boom)

    assert indexer.start_watchdog() is False
    assert indexer.watching is False
    assert indexer.observer is None and indexer.worker is None
    assert "inotify" in indexer.watch_error


def test_index_completes_and_reports_watching_false(client, make_repo):
    repo = make_repo({"m.py": SAMPLE})
    complete = sse_events(client.post("/index", json={"repo_path": repo}))[-1]
    assert complete["type"] == "complete"
    assert complete["watching"] is False
    status = client.get("/status").json()
    assert status["watching"] is False


# -- cancel ---------------------------------------------------------------------------

def test_cancel_stops_at_the_next_file(client, make_repo, monkeypatch):
    import asyncio
    from tests.conftest import fake_vector

    started, release = threading.Event(), threading.Event()

    async def slow(self, text):
        started.set()
        await asyncio.get_running_loop().run_in_executor(None, release.wait, 10)
        return fake_vector(text)
    monkeypatch.setattr(Indexer, "_embed_text", slow)

    repo = make_repo({f"m{i}.py": f"def f{i}(): pass\n" for i in range(6)})
    out = {}
    worker = threading.Thread(target=lambda: out.setdefault(
        "events", sse_events(client.post("/index", json={"repo_path": repo}))))
    worker.start()
    assert started.wait(10)
    assert client.post("/index/cancel", json={"repo_path": repo}).json() == {"cancelled": True}
    release.set()
    worker.join(20)

    last = out["events"][-1]
    assert last["type"] == "cancelled"
    assert last["processed_files"] < 6
    # The guard is released and a new index can run.
    assert client.post("/index/cancel", json={"repo_path": repo}).json() == {"cancelled": False}
    assert sse_events(client.post("/index", json={"repo_path": repo}))[-1]["type"] == "complete"


# -- clear ---------------------------------------------------------------------------

def test_clear_forgets_one_repository_only(client, make_repo, store):
    a, b = make_repo({"a.py": SAMPLE}), make_repo({"b.py": SAMPLE})
    sse_events(client.post("/index", json={"repo_path": a}))
    sse_events(client.post("/index", json={"repo_path": b}))
    assert client.post("/clear", json={"repo_path": a}).json() == {"cleared": True}
    repos = client.get("/repositories").json()["repositories"]
    assert [r["root_path"] for r in repos] == [main_module.os.path.realpath(b)]
    assert client.post("/clear_all").json() == {"cleared": True}
    assert client.get("/repositories").json()["repositories"] == []


# -- busy -----------------------------------------------------------------------------

def test_a_locked_index_is_a_clear_503(client, store, monkeypatch, make_repo):
    def locked(*a, **k):
        raise IndexBusyError("The CodeLens index at x is locked by another process")
    monkeypatch.setattr(type(store), "ensure_repository", locked)
    response = client.post("/index", json={"repo_path": make_repo({"a.py": SAMPLE})})
    assert response.status_code == 503
    assert "locked by another process" in response.json()["detail"]


def test_write_transaction_errors_name_the_real_cause(store):
    import sqlite3
    blocker = sqlite3.connect(store.db_file, timeout=0)
    blocker.execute("BEGIN IMMEDIATE")
    try:
        from backend.config import Settings
        original = Settings.DB_BUSY_TIMEOUT_S
        Settings.DB_BUSY_TIMEOUT_S = 0.2
        with pytest.raises(IndexBusyError) as excinfo:
            store.ensure_repository("/tmp/elsewhere")
        assert "locked by another process" in str(excinfo.value)
    finally:
        Settings.DB_BUSY_TIMEOUT_S = original
        blocker.rollback()
        blocker.close()


# -- explain ----------------------------------------------------------------------------

def test_explain_sends_code_but_never_search_filters(client, monkeypatch):
    seen = []

    async def fake_chat(messages):
        seen.append(messages)
        return "It validates a token."
    monkeypatch.setattr(main_module, "_chat", fake_chat)

    body = client.post("/explain", json={
        "code": "def validate(t):\n    return bool(t)", "file_path": "auth.py",
        "symbol_name": "validate", "language": "python",
        "question": "token checks"}).json()
    assert body["explanation"] == "It validates a token."
    prompt = seen[0][1]["content"]
    assert "def validate" in prompt and "auth.py" in prompt and "token checks" in prompt


def test_explain_reports_an_unpulled_model_actionably(client, monkeypatch):
    class Boom:
        async def chat(self, model, messages):
            raise RuntimeError(f"model '{model}' not found, try pulling it first")
    monkeypatch.setattr(query_module, "_get_ollama_client", lambda: Boom())
    response = client.post("/explain", json={"code": "x = 1"})
    assert response.status_code == 503
    assert "ollama pull" in response.json()["detail"]


def test_explain_mode_on_query_strips_filters(client, make_repo, monkeypatch):
    seen = []

    async def fake_explain(question, results):
        seen.append(question)
        return "ok"
    monkeypatch.setattr(query_module, "explain_results", fake_explain)
    repo = make_repo({"m.py": SAMPLE})
    sse_events(client.post("/index", json={"repo_path": repo}))
    body = client.post("/query", json={"query": "alpha in:m -in:tests lang:py", "repo_path": repo,
                                       "explain": True, "mode": "keyword"}).json()
    assert body["explain_text"] == "ok"
    assert seen == ["alpha"]


# -- suggest -------------------------------------------------------------------------------

def test_suggestions_come_from_the_repository(client, make_repo):
    repo = make_repo({
        "kernels/matmul.cu": "__global__ void tiledMatmulKernel(float* a) {}\n",
        "kernels/reduce.cu": "__global__ void blockReduceSum(float* a) {}\n"
                             "__device__ float warpReduceSum(float v) { return v; }\n",
        "tests/test_x.py": "def test_something_unrelated(): pass\n",
    })
    sse_events(client.post("/index", json={"repo_path": repo}))
    body = client.get("/suggest", params={"repo_path": repo}).json()
    queries = [s["query"] for s in body["suggestions"]]
    assert any("matmul" in q or "reduce" in q for q in queries), queries
    assert not any("unrelated" in q for q in queries)  # tests are not suggested
    assert any(q.startswith("in:kernels") for q in queries)
    assert "cuda" in body["languages"]
