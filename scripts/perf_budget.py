"""
Performance budgets, enforced in CI.

    python -m scripts.perf_budget                 # measure and compare to perf/budgets.json
    python -m scripts.perf_budget --write-baseline  # record this machine's numbers as the baseline

Measures four things a user feels:

  cold_start_ms      spawn the backend (venv already built) until /health answers
  reindex_edit_ms    re-index one edited file in a 200-file repository
  query_p95_ms       hybrid top-8 p95 over 20,000 chunks x 768 dims
  rss_idle_mb        backend resident memory after startup, nothing indexed
  rss_indexing_mb    peak backend resident memory while indexing 200 files

A metric fails when it is more than TOLERANCE (20%) worse than the baseline,
with a small absolute slack (SLACK) so a 2 ms measurement does not fail on
0.5 ms of timer noise.
The baseline in perf/budgets.json says which machine produced it; CI runners
differ from laptops, so re-record it with --write-baseline on the runner that
enforces it when it moves there.
"""

import argparse
import asyncio
import json
import os
import platform
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

BUDGETS = os.path.join(ROOT, "perf", "budgets.json")
TOLERANCE = 0.20
#: Absolute slack added to every limit, by unit suffix.
SLACK = {"_ms": 5.0, "_mb": 5.0}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def make_repo(root: str, files: int = 200, funcs: int = 8) -> None:
    for i in range(files):
        d = os.path.join(root, f"pkg{i % 10}")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, f"mod_{i}.py"), "w", encoding="utf-8") as fh:
            for j in range(funcs):
                fh.write(f"def handler_{i}_{j}(request, retries={j}):\n"
                         f"    \"\"\"Process request {j} with retry and backoff.\"\"\"\n"
                         f"    return request + {j}\n\n\n")


def wait_health(port: int, timeout: float = 60.0) -> float:
    start = time.perf_counter()
    while time.perf_counter() - start < timeout:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as r:
                if r.status == 200:
                    return (time.perf_counter() - start) * 1000
        except Exception:
            time.sleep(0.05)
    raise RuntimeError("backend did not become healthy")


def backend_metrics() -> dict:
    import psutil
    out = {}
    with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "repo")
        make_repo(repo)
        port = free_port()
        env = {**os.environ, "CODELENS_INDEX_PATH": os.path.join(tmp, "idx"),
               "OLLAMA_HOST": "http://127.0.0.1:9"}  # unreachable on purpose: keyword mode
        t0 = time.perf_counter()
        proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "backend.main:app",
                                 "--host", "127.0.0.1", "--port", str(port)],
                                cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            wait_health(port)
            out["cold_start_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            ps = psutil.Process(proc.pid)
            time.sleep(0.5)
            out["rss_idle_mb"] = round(ps.memory_info().rss / 1048576, 1)

            peak = [ps.memory_info().rss]
            done = [False]

            def sample():
                while not done[0]:
                    try:
                        peak[0] = max(peak[0], ps.memory_info().rss)
                    except psutil.Error:
                        return
                    time.sleep(0.02)
            import threading
            sampler = threading.Thread(target=sample, daemon=True)
            sampler.start()
            req = urllib.request.Request(f"http://127.0.0.1:{port}/index", method="POST",
                                         data=json.dumps({"repo_path": repo}).encode(),
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=300) as r:
                r.read()
            done[0] = True
            sampler.join(1)
            out["rss_indexing_mb"] = round(peak[0] / 1048576, 1)
        finally:
            proc.terminate()
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()
    return out


def reindex_metric() -> dict:
    from backend import db_client
    from backend.db_client import make_store
    from backend.indexer import Indexer, chunk_file
    from tests.eval.run import hash_embed

    async def embed(self, text):
        return hash_embed(text)
    Indexer._embed_text = embed

    with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "repo")
        make_repo(repo)
        db_client._db_instance = make_store(os.path.join(tmp, "idx"))
        ix = Indexer(repo)

        async def go():
            for p in ix.walk_repo():
                await ix.index_file(chunk_file(p, repo, ix.repo_id))
            target = os.path.join(repo, "pkg3", "mod_13.py")
            samples = []
            for k in range(7):
                with open(target, "a", encoding="utf-8") as fh:
                    fh.write(f"def added_{k}():\n    return {k}\n\n\n")
                t = time.perf_counter()
                await ix.reindex_file_async(target)
                samples.append((time.perf_counter() - t) * 1000)
            return statistics.median(samples)
        try:
            return {"reindex_edit_ms": round(asyncio.run(go()), 1)}
        finally:
            db_client._db_instance = None


def query_metric() -> dict:
    from scripts.benchmark_search import main as bench
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):
        report = bench(["--json", "--queries", "20"])
    hybrid = [v for k, v in report["results"].items() if k.startswith("hybrid")]
    return {"query_p95_ms": max(h["p95_ms"] for h in hybrid)}


def measure() -> dict:
    metrics = {}
    metrics.update(backend_metrics())
    metrics.update(reindex_metric())
    metrics.update(query_metric())
    return metrics


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write-baseline", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    import logging
    logging.disable(logging.WARNING)

    metrics = measure()
    machine = f"{platform.system()} {platform.machine()}, {os.cpu_count()} CPUs, Python {platform.python_version()}"
    if args.write_baseline:
        os.makedirs(os.path.dirname(BUDGETS), exist_ok=True)
        with open(BUDGETS, "w", encoding="utf-8") as fh:
            json.dump({"machine": machine, "tolerance": TOLERANCE, "baseline": metrics}, fh, indent=2)
            fh.write("\n")
        print(json.dumps(metrics, indent=2))
        return 0

    with open(BUDGETS, encoding="utf-8") as fh:
        budgets = json.load(fh)
    tol = budgets.get("tolerance", TOLERANCE)
    failed = False
    rows = []
    for key, base in budgets["baseline"].items():
        now = metrics.get(key)
        slack = next((v for suffix, v in SLACK.items() if key.endswith(suffix)), 0.0)
        limit = base * (1 + tol) + slack
        ok = now is not None and now <= limit
        failed |= not ok
        rows.append((key, base, now, limit, ok))
    if args.json:
        print(json.dumps({"machine": machine, "metrics": metrics, "ok": not failed}, indent=2))
    else:
        print(f"Baseline: {budgets['machine']}\nThis run: {machine}\n")
        print(f"{'metric':18} {'baseline':>10} {'now':>10} {'limit':>10}")
        for key, base, now, limit, ok in rows:
            print(f"{key:18} {base:>10} {now:>10} {limit:>10.1f}  {'ok' if ok else 'OVER BUDGET'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
