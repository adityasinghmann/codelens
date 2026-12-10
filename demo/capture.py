"""
Capture real search results for the demo.

    python demo/capture.py [--port 8799] [--out demo/out/capture.json]

Starts the real CodeLens backend (as a subprocess, with a throwaway index),
indexes demo/sample-repo over HTTP, runs every query in demo/queries.json
through POST /query - as the extension would - plus Explain and Find Similar,
and writes the responses, timings and counts to capture.json.

Nothing is invented: the renderer (demo/render) draws only what is in that
file. If Ollama is running with the embedding model pulled, the capture is
hybrid; if not, it is keyword-only, and capture.json says so (health.mode),
so the video shows the keyword badge rather than pretending.
"""

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SAMPLE = os.path.join(HERE, "sample-repo")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Backend:
    def __init__(self, port: int, index_dir: str):
        self.base = f"http://127.0.0.1:{port}"
        env = {**os.environ, "CODELENS_INDEX_PATH": index_dir, "PYTHONUNBUFFERED": "1"}
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1",
             "--port", str(port)], cwd=ROOT, env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def wait(self, timeout: float = 60) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                self.get("/health")
                return
            except Exception:
                time.sleep(0.2)
        raise RuntimeError("backend did not start")

    def get(self, path: str):
        with urllib.request.urlopen(self.base + path, timeout=30) as r:
            return json.loads(r.read())

    def post(self, path: str, body: dict, timeout: float = 600):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            return {"_status": e.code, **json.loads(e.read() or b"{}")}
        if path == "/index":
            return [json.loads(line[6:]) for line in raw.decode().split("\n\n") if line.startswith("data: ")]
        return json.loads(raw)

    def stop(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(10)
        except subprocess.TimeoutExpired:
            self.proc.kill()


def chunk_text_for(results, file_path, symbol):
    for r in results:
        if r["file_path"] == file_path and r["symbol_name"] == symbol:
            return r
    return None


def locate(backend, repo, captured, file_path, symbol):
    """A chunk by file and symbol: from captured results, else an exact-name lookup."""
    for q in captured:
        found = chunk_text_for(q["response"].get("results", []), file_path, symbol)
        if found:
            return found
    lookup = backend.post("/query", {"query": f"{symbol} in:{file_path}", "repo_path": repo,
                                     "top_k": 5, "mode": "keyword"})
    return chunk_text_for(lookup.get("results", []), file_path, symbol)


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--out", default=os.path.join(HERE, "out", "capture.json"))
    args = ap.parse_args(argv)

    with open(os.path.join(HERE, "queries.json"), encoding="utf-8") as fh:
        spec = json.load(fh)

    # Index a copy so the capture never writes into the checked-in tree, and
    # so paths in the output are the same on every machine.
    work = tempfile.mkdtemp(prefix="codelens-demo-")
    repo = os.path.join(work, "acme-orders")
    shutil.copytree(SAMPLE, repo)
    backend = Backend(args.port or free_port(), os.path.join(work, "index"))
    try:
        backend.wait()
        health = backend.get("/health")
        t0 = time.time()
        events = backend.post("/index", {"repo_path": repo})
        index_wall_ms = int((time.time() - t0) * 1000)

        out = {
            "captured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "health": health,
            "index": {"events": [e for e in events if e["type"] != "progress"],
                      "progress": [e for e in events if e["type"] == "progress"],
                      "wall_ms": index_wall_ms},
            "status": backend.get("/status"),
            "suggest": backend.get(f"/suggest?repo_path={urllib.request.quote(repo)}"),
            "queries": [],
            "files": {},
        }

        for item in spec["queries"]:
            body = {"query": item["q"], "repo_path": repo, "top_k": 8}
            response = backend.post("/query", body)
            out["queries"].append({**item, "response": response})
            # Typing frames show live results as the query is typed.
            if item.get("scene"):
                live = []
                words = item["q"].split(" ")
                for n in range(1, len(words) + 1):
                    partial = " ".join(words[:n])
                    live.append({"text": partial, "response": backend.post(
                        "/query", {**body, "query": partial, "live": True})})
                out["queries"][-1]["live"] = live

        # Explain: the real /explain response, success or the real error.
        ex = spec["explain"]
        target = locate(backend, repo, out["queries"], ex["file"], ex["symbol"])
        if target:
            t1 = time.time()
            explain = backend.post("/explain", {"code": target["chunk_text"], "file_path": target["file_path"],
                                                "symbol_name": target["symbol_name"], "language": target["language"]})
            out["explain"] = {"target": target, "response": explain, "wall_ms": int((time.time() - t1) * 1000)}

        # Find Similar: the code itself as the query, as the extension does.
        sim = spec["similar"]
        source = locate(backend, repo, out["queries"], sim["file"], sim["symbol"])
        if source:
            mode = "semantic" if health.get("mode") == "hybrid" else "keyword"
            similar = backend.post("/query", {"query": source["chunk_text"][:1500], "repo_path": repo,
                                              "top_k": 9, "mode": mode})
            similar["results"] = [r for r in similar.get("results", [])
                                  if not (r["file_path"] == source["file_path"]
                                          and r["start_line"] == source["start_line"])][:8]
            out["similar"] = {"source": source, "response": similar}

        # Source files that scenes open in the editor pane.
        for rel in {ex["file"], sim["file"], "gateway/ratelimit/limiter.go", "web/src/api/auth.ts"}:
            with open(os.path.join(repo, rel), encoding="utf-8") as fh:
                out["files"][rel] = fh.read()
        out["repo_name"] = "acme-orders"
    finally:
        backend.stop()
        shutil.rmtree(work, ignore_errors=True)

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1)
    print(f"mode={out['health']['mode']} chunks={out['status']['indexed_chunks']} "
          f"queries={len(out['queries'])} -> {args.out}")
    return out


if __name__ == "__main__":
    main()
