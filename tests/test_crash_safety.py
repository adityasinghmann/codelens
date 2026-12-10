"""
Crash safety (phase 4.3): kill -9 an indexing process mid-run, then prove the
index is intact and the next run completes it.

WAL mode plus one transaction per write means a hard kill can lose only the
statement in flight, never corrupt what was committed - but "should" is not
"does", so this kills a real process and inspects the result.
"""

import os
import signal
import subprocess
import sys
import sqlite3
import textwrap
import time

import pytest

from backend.db_client import LocalVectorStore

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="uses SIGKILL")

WORKER = textwrap.dedent('''
    import asyncio, os, sys, time
    sys.path.insert(0, sys.argv[3])
    os.environ["CODELENS_INDEX_PATH"] = sys.argv[2]
    from backend import db_client
    from backend.indexer import Indexer, chunk_file
    from tests.conftest import fake_vector

    async def slow_embed(self, text):
        await asyncio.sleep(0.01)          # give the parent time to kill us mid-run
        return fake_vector(text)
    Indexer._embed_text = slow_embed

    async def main():
        db_client._db_instance = db_client.LocalVectorStore(sys.argv[2])
        ix = Indexer(sys.argv[1])
        for n, path in enumerate(ix.walk_repo()):
            await ix.index_file(chunk_file(path, sys.argv[1], ix.repo_id))
            print(n, flush=True)
    asyncio.run(main())
''')


def test_hard_kill_mid_index_leaves_a_consistent_index(tmp_path, make_repo):
    repo = make_repo({f"pkg/m{i:03}.py": "\n\n".join(
        f"def f{i}_{j}(x):\n    return x + {j}" for j in range(6)) for i in range(60)})
    index = str(tmp_path / "idx")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    script = tmp_path / "worker.py"
    script.write_text(WORKER)

    proc = subprocess.Popen([sys.executable, str(script), repo, index, root],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=root)
    # Wait until a handful of files are in, then kill without warning.
    seen = 0
    deadline = time.time() + 60
    while seen < 8 and time.time() < deadline:
        line = proc.stdout.readline()
        if not line:
            break
        seen += 1
    assert seen >= 8, proc.stderr.read()
    proc.send_signal(signal.SIGKILL)
    proc.wait(timeout=10)

    # 1. SQLite itself is undamaged.
    conn = sqlite3.connect(os.path.join(index, "codelens.db"))
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    conn.close()

    # 2. The keyword index agrees with the rows, and every stored file is whole:
    #    each file has either all 6 of its functions or none.
    store = LocalVectorStore(index)
    store.fts_integrity_check()
    repo_id = store.list_repositories()[0]["repo_id"]
    with store._conn() as c:
        per_file = c.execute("SELECT file_path, COUNT(*) FROM chunks GROUP BY file_path").fetchall()
    assert per_file, "nothing was committed before the kill"
    assert all(count == 6 for _, count in per_file), per_file
    partial = store.count(repo_id)

    # 3. A normal run afterwards completes the job.
    import asyncio
    from backend import db_client
    from backend.indexer import Indexer, chunk_file
    from tests.conftest import fake_vector

    async def finish():
        db_client._db_instance = store
        ix = Indexer(repo)

        async def fast(self, text):
            return fake_vector(text)
        Indexer._embed_text = fast
        for path in ix.walk_repo():
            await ix.index_file(chunk_file(path, repo, ix.repo_id))
        return ix

    original = Indexer._embed_text
    try:
        asyncio.run(finish())
    finally:
        Indexer._embed_text = original
        db_client._db_instance = None
    assert partial < 360
    assert store.count(repo_id) == 360
    assert store.count_embedded(repo_id) == 360
    store.fts_integrity_check()
