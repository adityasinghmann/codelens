import os
import time
import json
import asyncio
import logging
import threading
from datetime import datetime
from contextlib import asynccontextmanager

import httpx

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import StreamingResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from typing import Literal

from pydantic import BaseModel, Field
from dotenv import load_dotenv

# Load explicitly before importing internal config
load_dotenv()

from backend import __version__, API_VERSION
from backend.config import Settings
from backend.db_client import get_db, repo_id_for, normalize_root, IndexBusyError, SCHEMA_VERSION
from backend.indexer import Indexer, chunk_file
from backend.query import run_query, EmbeddingModelMismatch, ExplainError, _chat
from backend.suggest import suggest as build_suggestions

logger = logging.getLogger(__name__)

# The last_repo.json sidecar is gone: the repositories table is the record of
# what has been indexed, and unlike the sidecar it can hold more than one.
global_indexer: Indexer | None = None

# repo_ids with an index run in flight. Two overlapping POST /index calls for
# the same repository previously raced on global_indexer and on each other's
# rows; the second is now rejected with 409. Different repositories may run
# concurrently - that falls out of the per-repo scoping and needs no queue.
_active_indexing: set[str] = set()
_active_lock = threading.Lock()

# repo_ids whose in-flight index should stop at the next file boundary. Set by
# POST /index/cancel, and when the client hangs up on the event stream.
_cancel_requested: set[str] = set()

def _model_listed(payload, model: str) -> bool:
    """Whether Ollama's /api/tags lists `model` (with or without a :tag)."""
    try:
        names = {m.get("name", "") for m in payload.get("models", [])}
    except AttributeError:
        return False
    base = model.split(":")[0]
    return any(n == model or n.split(":")[0] == base for n in names)


async def probe_ollama(timeout: float = 1.5) -> tuple[bool, str | None]:
    """
    Check that Ollama answers, without blocking the event loop.

    Both the health endpoint and lifespan startup previously called
    urllib.request.urlopen() inside async functions. That is a synchronous
    socket call: for the length of its timeout it blocked the whole event loop,
    so with Ollama down every /health request stalled every other request the
    server was handling.
    """
    ok, err, _ = await probe_ollama_models(timeout)
    return ok, err


async def probe_ollama_models(timeout: float = 1.5) -> tuple[bool, str | None, bool]:
    """(reachable, error, embedding model pulled)."""
    url = f"{Settings.OLLAMA_HOST}/api/tags"
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(url)
        try:
            pulled = _model_listed(resp.json(), Settings.EMBED_MODEL)
        except Exception:
            pulled = False
        return True, None, pulled
    except Exception as e:
        return False, str(e) or type(e).__name__, False


def probe_ollama_sync(timeout: float = 1.5) -> tuple[bool, str | None]:
    """
    Blocking probe for the index worker thread, which has no event loop of
    its own yet. Returns (embedding can be attempted, reason if not).
    """
    try:
        resp = httpx.get(f"{Settings.OLLAMA_HOST}/api/tags", timeout=timeout)
    except Exception as e:
        return False, f"Ollama is not reachable at {Settings.OLLAMA_HOST} ({e or type(e).__name__})"
    try:
        pulled = _model_listed(resp.json(), Settings.EMBED_MODEL)
    except Exception:
        pulled = False
    if not pulled:
        return False, (f"the embedding model {Settings.EMBED_MODEL!r} is not pulled "
                       f"(run `ollama pull {Settings.EMBED_MODEL}`)")
    return True, None


def validate_repo_path(raw: str) -> str:
    """
    Resolve and validate a caller-supplied repository path.

    Returns the normalised absolute path. Raises HTTPException(400) if it is
    empty, does not exist, or is not a directory. The previous code checked
    existence but never normalised, so the same repository reached the store
    under several spellings.
    """
    if not raw or not raw.strip():
        raise HTTPException(status_code=400, detail="repo_path must not be empty.")

    try:
        resolved = os.path.realpath(os.path.abspath(os.path.expanduser(raw.strip())))
    except (OSError, ValueError) as e:
        raise HTTPException(status_code=400, detail=f"repo_path could not be resolved: {e}")

    if not os.path.exists(resolved):
        raise HTTPException(status_code=400, detail=f"repo_path does not exist: {resolved}")
    if not os.path.isdir(resolved):
        raise HTTPException(status_code=400, detail=f"repo_path is not a directory: {resolved}")

    return resolved


@asynccontextmanager
async def lifespan(app: FastAPI):
    global global_indexer
    
    # Init DB explicitly to load resources safely
    db = get_db()
    
    # Log rather than print, and keep it ASCII: on Windows the console encoding
    # is cp1252 by default and a non-encodable character raised
    # UnicodeEncodeError from inside lifespan, which aborted application startup
    # entirely -- the backend never came up at all.
    logger.info("CodeLens backend starting")
    logger.info("Index path: %s", Settings.INDEX_PATH)
    logger.info("Total chunks in index: %d", db.count())

    reachable, err = await probe_ollama(timeout=2.0)
    if reachable:
        logger.info("Ollama status: online")
    else:
        logger.warning("Ollama status: offline (%s)", err)

    recent = db.most_recent_repository()
    if recent and os.path.isdir(recent["root_path"]):
        logger.info("Restoring live file watcher for: %s", recent["root_path"])
        global_indexer = Indexer(recent["root_path"])
        # start_watchdog() reports failure rather than raising; a backend
        # that cannot watch must still start and serve searches.
        global_indexer.start_watchdog()

    yield
    
    # Teardown: stop the watcher and its background index loop.
    if global_indexer is not None:
        global_indexer.stop_watchdog()

app = FastAPI(title="CodeLens", version=__version__, lifespan=lifespan)


@app.middleware("http")
async def require_loopback_host(request: Request, call_next):
    """
    Reject requests whose Host header is not a loopback name.

    Binding 127.0.0.1 stops other machines from connecting, but not a web page
    in the user's own browser: with DNS rebinding, evil.example resolves first
    to the attacker and then to 127.0.0.1, so the page's requests reach this
    server with `Host: evil.example:8000` and same-origin with the page - CORS
    never applies. Checking Host closes that hole. The extension and curl
    always send 127.0.0.1 or localhost.
    """
    host = (request.headers.get("host") or "").strip().lower()
    if host.startswith("["):                      # [::1]:8000
        name = host.split("]", 1)[0] + "]"
    else:
        name = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    if name not in Settings.ALLOWED_HOSTS:
        return JSONResponse(status_code=400, content={
            "error": "InvalidHost",
            "detail": f"Host {host!r} is not allowed; CodeLens only answers on loopback "
                      f"({', '.join(sorted(Settings.ALLOWED_HOSTS))}).",
        })
    return await call_next(request)


# The backend binds 127.0.0.1 and serves exactly one client: the extension's
# webview. VS Code webviews send Origin: vscode-webview://<uuid>, and requests
# from the extension host itself carry no Origin at all (and so are unaffected
# by CORS). allow_origins=["*"] on a loopback service let any web page the user
# visited probe and read this API; the regex below is the narrowest rule that
# still works for the real client.
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^vscode-webview://.*$",
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)

@app.exception_handler(IndexBusyError)
async def busy_handler(request: Request, exc: IndexBusyError):
    # 503: transient, and the detail says exactly what holds the lock.
    return JSONResponse(status_code=503, content={"error": "IndexBusyError", "detail": str(exc)})


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    status_code = 500
    if isinstance(exc, HTTPException):
        status_code = exc.status_code
    return JSONResponse(
        status_code=status_code,
        content={"error": type(exc).__name__, "detail": str(exc)}
    )

# ---------------------------------------------------------------------------
# API contract - the single source of truth.
#
# These models are what FastAPI validates against at runtime, so they cannot
# drift from the server's actual behaviour. extension/src/apiTypes.ts mirrors
# them for the TypeScript side and points back here; keep the two in step when
# changing anything below.
#
# The former shared/types.py and shared/types.ts declared a different, unused
# contract (workspace_path, include_patterns, exclude_patterns, IndexStatus)
# that no code on either side imported. They have been deleted.
# ---------------------------------------------------------------------------

class IndexRequest(BaseModel):
    """Body of POST /index."""
    repo_path: str
    force_reindex: bool = False


class QueryRequest(BaseModel):
    """Body of POST /query."""
    query: str
    top_k: int = Field(8, ge=1, le=20)
    explain: bool = False
    # "hybrid" (default) fuses semantic and keyword search; "semantic" and
    # "keyword" run one half. Without embeddings every mode runs as keyword.
    mode: Literal["hybrid", "semantic", "keyword"] = "hybrid"
    # Search-as-you-type: treat the final word as a prefix.
    live: bool = False
    # Which repository to search. Results are always scoped to exactly one
    # repository; when omitted the most recently indexed one is used.
    repo_path: str | None = None

    # Optional filters, applied in SQL before scoring.
    language: str | None = None
    path_prefix: str | None = None
    symbol_type: str | None = None


class QueryResult(BaseModel):
    """One search hit."""
    chunk_id: str = ""
    symbol_name: str
    qualified_name: str = ""
    symbol_type: str = ""
    parent_symbol: str | None = None
    file_path: str
    start_line: int
    end_line: int
    language: str
    chunk_text: str
    # Cosine similarity in [0, 1], or null when this chunk or the query has
    # no vector (keyword-only). A similarity, not a probability.
    score: float | None = None
    # The fused reciprocal-rank score that ordered the results; only
    # meaningful relative to other results of the same query.
    rank_score: float | None = None
    # Which search found it: semantic, keyword, both, or filter (a
    # filter-only query).
    match: Literal["semantic", "keyword", "both", "filter"] = "semantic"


class QueryResponse(BaseModel):
    """Body of the POST /query response."""
    results: list[QueryResult]
    explain_text: str | None = None
    query_ms: int
    total_indexed: int
    # What actually ran: hybrid, semantic, keyword, filter or none.
    mode: str = "hybrid"
    # Why the response is degraded, e.g. Ollama down. Empty when it is not.
    warnings: list[str] = []
    # Query tokens, for highlighting matches in the UI.
    terms: list[str] = []
    # Filters understood from the query string and the structured fields:
    # {"in": [...], "not_in": [...], "lang": [...], "kind": [...]}.
    filters: dict[str, list[str]] = {}


class StatusResponse(BaseModel):
    """Body of the GET /status response."""
    indexed_chunks: int
    last_indexed: str | None
    # Root of the repository these numbers describe, or null if none indexed.
    repo_path: str | None
    db_path: str
    embed_model: str
    watching: bool
    # Chunks of that repository with a vector; semantic search sees only these.
    embedded_chunks: int = 0
    indexed_files: int = 0
    # Why the watcher is not running, when it failed to start.
    watch_error: str | None = None
    schema_version: int = SCHEMA_VERSION
    # Size of the index directory on disk, in bytes.
    index_bytes: int = 0
    repositories: int = 0
    indexing: bool = False


class HealthResponse(BaseModel):
    """Body of the GET /health response."""
    # Identity. The extension adopts a server already on its port only if
    # these say it is a compatible CodeLens backend - not just anything that
    # answers /health.
    service: Literal["codelens"] = "codelens"
    version: str = __version__
    api_version: int = API_VERSION
    ollama: bool
    index: bool
    ollama_error: str | None = None
    # "hybrid" when Ollama answers and the embedding model is pulled,
    # otherwise "keyword_only". Search works in both.
    mode: Literal["hybrid", "keyword_only"] = "keyword_only"
    embed_model: str = ""
    embed_model_pulled: bool = False
    # How vector similarity is computed: "numpy" or "sqlite-vec".
    vector_backend: str = "numpy"

class RepoRequest(BaseModel):
    """Body of the endpoints that act on one repository."""
    repo_path: str


class ExplainRequest(BaseModel):
    """
    Body of POST /explain: one piece of code, explained on its own.

    No search is involved and no search filters are ever sent to the model.
    """
    code: str = Field(..., min_length=1, max_length=50_000)
    file_path: str = ""
    symbol_name: str = ""
    language: str = ""
    # The search that led here, if any, so the answer can relate to it.
    question: str | None = None


class ExplainResponse(BaseModel):
    explanation: str
    model: str
    explain_ms: int


class Suggestion(BaseModel):
    query: str
    why: str


class SuggestResponse(BaseModel):
    suggestions: list[Suggestion]
    languages: list[str]
    kinds: list[str]


def indexer_worker(repo_path: str, repo_id: str, force: bool,
                   q: asyncio.Queue, main_loop: asyncio.AbstractEventLoop):
    def send(event: dict | None):
        asyncio.run_coroutine_threadsafe(q.put(event), main_loop)

    try:
        indexer = Indexer(repo_path)
        db = get_db()

        if force:
            # Drop only THIS repository's files and chunks, then reset its
            # metadata so the model/dimension are re-derived from the rebuild.
            # Other repositories indexed by the same backend are untouched.
            db.clear_repository_content(indexer.repo_id)
            db.set_index_metadata(
                indexer.repo_id,
                embedding_model=Settings.EMBED_MODEL,
                embedding_dimension=0,
                status="rebuilding",
            )
            logger.info("Force reindex: cleared existing index for %s", repo_path)

        embeddable, reason = probe_ollama_sync()
        indexer.embedding_enabled = embeddable
        if not embeddable:
            # Not an error: the index is built for keyword search now and the
            # vectors are filled in by the first pass that can reach Ollama.
            send({"type": "notice", "message":
                  f"Indexing for keyword search only: {reason}. Semantic search "
                  f"turns on after the next index with Ollama available."})

        files = list(indexer.walk_repo())
        total_files = len(files)
        processed_files = 0
        processed_chunks = 0
        stored = skipped = failed = 0
        start_time = time.time()

        local_loop = asyncio.new_event_loop()
        asyncio.set_event_loop(local_loop)

        cancelled = False
        for file_path in files:
            if repo_id in _cancel_requested:
                cancelled = True
                break
            rel = os.path.relpath(file_path, repo_path)
            parsed = None
            try:
                unchanged = indexer.unchanged_chunks(file_path)
                if unchanged is not None:
                    processed_chunks += unchanged
                    skipped += unchanged
                else:
                    parsed = chunk_file(file_path, repo_path, indexer.repo_id)
                    rel = parsed.rel_path
                    processed_chunks += len(parsed.chunks)
                    counts = local_loop.run_until_complete(indexer.index_file(parsed))
                    stored += counts["stored"]
                    skipped += counts["skipped"]
                    failed += counts["failed"]
            except Exception as err:
                # A file that could not be parsed or stored at all counts as a
                # failure of every chunk it would have produced.
                failed += max(1, len(parsed.chunks) if parsed is not None else 1)
                send({"type": "error", "message": str(err), "file": rel})
            finally:
                # Count the file as processed even when it failed, so the
                # progress denominator and numerator stay in the same units and
                # the bar always reaches 100%.
                processed_files += 1
                send({
                    "type": "progress",
                    "file": rel,
                    "processed_files": processed_files,
                    "total_files": total_files,
                    "processed_chunks": processed_chunks,
                })

        local_loop.close()

        duration = int((time.time() - start_time) * 1000)
        if cancelled:
            # Everything processed so far is consistent and searchable: each
            # file is reconciled as a unit. The rest is picked up next time.
            db.set_index_metadata(indexer.repo_id, status="partial")
            send({"type": "cancelled", "processed_files": processed_files,
                  "total_files": total_files, "duration_ms": duration})
            return

        indexer.prune_missing(files)
        db.set_index_metadata(indexer.repo_id, status="ready")
        db.touch_repository(indexer.repo_id)

        global global_indexer
        if global_indexer is not None and global_indexer.repo_id != indexer.repo_id:
            global_indexer.stop_watchdog()
        global_indexer = indexer
        watching = global_indexer.start_watchdog()

        send({
            "type": "complete",
            "total_files": total_files,
            "processed_files": processed_files,
            "total_chunks": processed_chunks,
            # Real accumulated counts from the per-file diff. The previous
            # implementation hardcoded "skipped": 0 with a comment claiming it
            # was tracked elsewhere; it was not tracked at all.
            "stored": stored,
            "skipped": skipped,
            "failed": failed,
            "duration_ms": duration,
            # How much of the repository semantic search can see.
            "embedded_chunks": db.count_embedded(indexer.repo_id),
            "indexed_chunks": db.count(indexer.repo_id),
            "mode": "hybrid" if db.has_embeddings(indexer.repo_id) else "keyword_only",
            "skipped_files": indexer.last_skipped,
            # False when the watcher could not start: the index is complete
            # but will not follow edits. watch_error says why.
            "watching": watching,
            "watch_error": indexer.watch_error,
        })

    except Exception as e:
        logger.exception("Indexing failed for %s", repo_path)
        send({"type": "error", "message": str(e), "file": "system"})
    finally:
        with _active_lock:
            _active_indexing.discard(repo_id)
            _cancel_requested.discard(repo_id)
        send(None)


def resolve_repo_id(repo_path: str | None) -> str:
    """
    Work out which repository a query targets.

    Explicit repo_path wins. Without one, fall back to the most recently
    indexed repository so a single-repo setup keeps working. Either way the
    search is scoped to exactly one repo_id.
    """
    db = get_db()
    if repo_path:
        repo_id = repo_id_for(repo_path)
        if db.get_repository(repo_id) is None:
            raise HTTPException(
                status_code=400,
                detail=f"Repository has not been indexed yet: {repo_path}. Run indexing first.",
            )
        return repo_id

    recent = db.most_recent_repository()
    if recent is None:
        raise HTTPException(
            status_code=400,
            detail="No repository has been indexed yet. Run indexing first.",
        )
    return recent["repo_id"]


@app.post("/index")
async def api_index(req: IndexRequest):
    repo_path = validate_repo_path(req.repo_path)
    repo_id = repo_id_for(repo_path)

    # Reject a second concurrent index of the SAME repository. Two overlapping
    # runs raced on the module-level global_indexer and interleaved writes to
    # the same rows. Different repositories are allowed to proceed in parallel.
    with _active_lock:
        if repo_id in _active_indexing:
            raise HTTPException(
                status_code=409,
                detail=f"An index of this repository is already running: {req.repo_path}",
            )
        _active_indexing.add(repo_id)

    # Touch the store before streaming starts, so a locked index is a clean
    # 503 response rather than an error event in the middle of a 200 stream.
    try:
        get_db().ensure_repository(repo_path)
    except IndexBusyError:
        with _active_lock:
            _active_indexing.discard(repo_id)
        raise

    q: asyncio.Queue = asyncio.Queue()
    main_loop = asyncio.get_running_loop()

    t = threading.Thread(
        target=indexer_worker,
        args=(repo_path, repo_id, req.force_reindex, q, main_loop),
        daemon=True,
    )
    t.start()

    async def sse_gen():
        finished = False
        try:
            while True:
                event = await q.get()
                if event is None:
                    finished = True
                    break
                yield f"data: {json.dumps(event)}\n\n"
        finally:
            # The client hung up (window closed, user cancelled the
            # notification): stop the worker at the next file instead of
            # embedding a whole repository nobody is waiting for.
            if not finished:
                with _active_lock:
                    if repo_id in _active_indexing:
                        _cancel_requested.add(repo_id)

    return StreamingResponse(sse_gen(), media_type="text/event-stream")

@app.post("/query", response_model=QueryResponse)
async def api_query(req: QueryRequest):
    if not req.query.strip():
        raise HTTPException(status_code=400, detail="Query payload empty.")

    repo_id = resolve_repo_id(req.repo_path)

    start_time = time.time()
    db = get_db()

    try:
        data = await run_query(
            req.query,
            repo_id=repo_id,
            top_k=req.top_k,
            explain=req.explain,
            language=req.language,
            path_prefix=req.path_prefix,
            symbol_type=req.symbol_type,
            mode=req.mode,
            live=req.live,
        )
    except EmbeddingModelMismatch as e:
        # 409: the index is in a state incompatible with the request, and the
        # user has a concrete action (re-index). Not a 500.
        raise HTTPException(status_code=409, detail=str(e))

    query_ts = int((time.time() - start_time) * 1000)
    # Scoped to the repository actually searched, not the whole database.
    total_indexed = db.count(repo_id)

    logger.info(
        "Query: %r | repo %s | results: %d | %dms",
        req.query, repo_id[:8], len(data["results"]), query_ts,
    )

    return {
        "results": data["results"],
        "explain_text": data.get("explain_text"),
        "query_ms": query_ts,
        "total_indexed": total_indexed,
        "mode": data.get("mode", "hybrid"),
        "warnings": data.get("warnings", []),
        "terms": data.get("terms", []),
        "filters": data.get("filters", {}),
    }


@app.get("/status", response_model=StatusResponse)
async def api_status():
    db = get_db()

    # Report on the repository the watcher is attached to, falling back to the
    # most recently indexed one.
    if global_indexer is not None:
        repo = db.get_repository(global_indexer.repo_id)
    else:
        repo = db.most_recent_repository()

    watching = global_indexer is not None and global_indexer.watching
    return {
        "indexed_chunks": db.count(repo["repo_id"]) if repo else 0,
        "embedded_chunks": db.count_embedded(repo["repo_id"]) if repo else 0,
        "indexed_files": db.count_files(repo["repo_id"]) if repo else 0,
        "last_indexed": repo["updated_at"] if repo else None,
        "repo_path": repo["root_path"] if repo else None,
        "db_path": Settings.INDEX_PATH,
        "embed_model": Settings.EMBED_MODEL,
        "watching": watching,
        "watch_error": None if watching or global_indexer is None else global_indexer.watch_error,
        "index_bytes": _dir_size(Settings.INDEX_PATH),
        "repositories": len(db.list_repositories()),
        "indexing": bool(_active_indexing),
    }


def _dir_size(path: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


@app.post("/index/cancel")
async def api_index_cancel(req: RepoRequest):
    """Ask an in-flight index of this repository to stop at the next file."""
    repo_id = repo_id_for(validate_repo_path(req.repo_path))
    with _active_lock:
        running = repo_id in _active_indexing
        if running:
            _cancel_requested.add(repo_id)
    return {"cancelled": running}


@app.post("/clear")
async def api_clear(req: RepoRequest):
    """Forget one repository's index entirely. Other repositories are untouched."""
    global global_indexer
    repo_id = repo_id_for(validate_repo_path(req.repo_path))
    with _active_lock:
        if repo_id in _active_indexing:
            raise HTTPException(status_code=409, detail="An index of this repository is running; cancel it first.")
    if global_indexer is not None and global_indexer.repo_id == repo_id:
        global_indexer.stop_watchdog()
        global_indexer = None
    get_db().delete_repository(repo_id)
    return {"cleared": True}


@app.post("/clear_all")
async def api_clear_all():
    """Forget every repository. Used by "CodeLens: Clear All Data"."""
    global global_indexer
    with _active_lock:
        if _active_indexing:
            raise HTTPException(status_code=409, detail="An index is running; cancel it first.")
    if global_indexer is not None:
        global_indexer.stop_watchdog()
        global_indexer = None
    db = get_db()
    for repo in db.list_repositories():
        db.delete_repository(repo["repo_id"])
    return {"cleared": True}


@app.get("/repositories")
async def api_repositories():
    db = get_db()
    return {"repositories": [
        {**r, "indexed_chunks": db.count(r["repo_id"]),
         "embedded_chunks": db.count_embedded(r["repo_id"])}
        for r in db.list_repositories()]}


@app.get("/suggest", response_model=SuggestResponse)
async def api_suggest(repo_path: str | None = None):
    """Example queries built from this repository's own symbols."""
    db = get_db()
    repo_id = resolve_repo_id(repo_path)
    return build_suggestions(db, repo_id)


@app.post("/explain", response_model=ExplainResponse)
async def api_explain(req: ExplainRequest):
    """
    Explain one chunk or editor selection with the local chat model.

    503 with an actionable message when the model is unavailable - e.g.
    "model not pulled: run `ollama pull mistral`".
    """
    where = " ".join(p for p in (req.file_path, f"({req.symbol_name})" if req.symbol_name else "") if p)
    lang = f"{req.language} " if req.language and req.language not in {"text", "window"} else ""
    ask = (f"\n\nThe user was searching for: {req.question}. Say how this code relates to that."
           if req.question else "")
    messages = [
        {"role": "system", "content": "You explain code to a developer reading it for the first "
                                      "time. In 3-5 sentences say what it does, its inputs and "
                                      "outputs, and anything surprising. Plain text, no headings."},
        {"role": "user", "content": f"{lang}code{' from ' + where if where else ''}:\n\n"
                                    f"{req.code[:6000]}{ask}"},
    ]
    start = time.time()
    try:
        text = await _chat(messages)
    except ExplainError as e:
        raise HTTPException(status_code=503, detail=str(e))
    return {"explanation": text, "model": Settings.EXPLAIN_MODEL,
            "explain_ms": int((time.time() - start) * 1000)}


@app.get("/health", response_model=HealthResponse)
async def api_health():
    ollama_ok, ollama_err, pulled = await probe_ollama_models(timeout=1.5)

    db_ok = False
    db_dir = os.path.dirname(Settings.INDEX_PATH)
    if os.path.exists(Settings.INDEX_PATH) or (db_dir and os.path.exists(db_dir)):
        db_ok = True
        
    return {
        "ollama": ollama_ok,
        "index": db_ok,
        "ollama_error": ollama_err,
        "mode": "hybrid" if (ollama_ok and pulled) else "keyword_only",
        "embed_model": Settings.EMBED_MODEL,
        "embed_model_pulled": pulled,
        "vector_backend": getattr(get_db(), "vector_backend", "numpy"),
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("backend.main:app", host="127.0.0.1", port=8000)
