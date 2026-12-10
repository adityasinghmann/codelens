"""
Local index store
-----------------
One SQLite file holds everything: chunk metadata, an FTS5 keyword index and
the embedding vectors. The tool needs zero external services and works fully
offline; the index can be copied, backed up or deleted.

Vector search is EXACT, not approximate. Every candidate row is scored; there
is no approximate-nearest-neighbour index, and the code should not be
described as ANN. Two implementations of the VectorStore Protocol
(backend/vector_store.py) live here and differ only in where the cosine is
computed:

    LocalVectorStore   numpy matrix-vector product (always available)
    SqliteVecStore     sqlite-vec's vec_distance_cosine() inside SQLite

Keyword search is FTS5 with BM25. Both are scoped by repo_id and narrowed by
the same SearchFilters before anything is scored.

Schema (version 3)
------------------
    repositories   one row per indexed repo, keyed by its resolved root path
    files          one row per indexed file, scoped to a repo
    chunks         one row per semantic code unit, scoped to a file and repo.
                   `embedding` is NULLABLE: a chunk is stored even when it
                   could not be embedded (Ollama down, model not pulled), so
                   keyword search still finds it. It is never a zero vector.
    chunks_fts     FTS5 external-content index over chunks, kept in sync by
                   triggers - so it changes in the same transaction as the
                   row, by construction, on every insert, update and delete.
    index_metadata per-repo embedding model / dimension / status

Identity is separated from change detection, which the previous single-table
schema conflated:

    chunk_id     = hash(repo_id, file_path, symbol_type, qualified_name[, n])
    content_hash = hash(chunk_text)

chunk_id deliberately excludes line numbers. Adding an import at the top of a
file shifts every symbol below it; line-based identity would change every
chunk_id and force a full re-embed of the file, defeating incremental
indexing. Lines are mutable metadata, updated in place on the existing row.
"""

import os
import hashlib
import sqlite3
import logging
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional, Iterable, Sequence, Tuple

import numpy as np

from backend.config import Settings
from backend.text import index_terms, symbol_key
from backend.vector_store import SearchFilters, VectorStore

try:  # optional: exact cosine inside SQLite
    import sqlite_vec  # type: ignore
except ImportError:  # pragma: no cover - exercised when the wheel is absent
    sqlite_vec = None

logger = logging.getLogger(__name__)

# Bump when the physical schema changes. On mismatch the index is dropped and
# rebuilt: it is a derived cache, never a source of truth.
SCHEMA_VERSION = 3

#: BM25 column weights for chunks_fts, in column order: an exact hit in a
#: symbol name is worth far more than the same word somewhere in a body.
BM25_WEIGHTS = (10.0, 4.0, 3.0, 2.0, 1.0)  # symbol, qualified, terms, path, body


# ---------------------------------------------------------------------------
# Identity helpers
# ---------------------------------------------------------------------------

def _sha1(*parts: str) -> str:
    h = hashlib.sha1()
    for part in parts:
        h.update(part.encode("utf-8"))
        h.update(b"\x00")  # unambiguous separator
    return h.hexdigest()


def display_root(path: str) -> str:
    """
    Resolved repository root with the user's original casing preserved.

    This is what gets stored and shown back. Identity uses normalize_root();
    displaying that would print a lowercased path on Windows, which looks wrong
    even though it is the correct key.
    """
    return os.path.realpath(os.path.abspath(path))


def normalize_root(path: str) -> str:
    """
    Canonical form of a repository root, used for identity only.

    Resolves symlinks and relative segments, then applies normcase so that on
    Windows C:\\Repo and c:\\repo are the same repository. This is what makes
    repo_id stable across however the user happened to type the path.
    """
    return os.path.normcase(display_root(path))


def repo_id_for(root_path: str) -> str:
    """Stable id for a repository, derived from its normalised root path."""
    return _sha1("repo", normalize_root(root_path))


def normalize_rel_path(rel_path: str) -> str:
    """
    Repository-relative path in a canonical, portable form.

    Always forward slashes: os.path.relpath yields backslashes on Windows, and
    storing those would make the same repository index differently depending on
    the host OS, and break jump-to-file across platforms.
    """
    return rel_path.replace(os.sep, "/").replace("\\", "/").lstrip("./")


def file_id_for(repo_id: str, rel_path: str) -> str:
    return _sha1("file", repo_id, normalize_rel_path(rel_path))


def chunk_id_for(
    repo_id: str,
    rel_path: str,
    symbol_type: str,
    qualified_name: str,
    ordinal: int = 0,
) -> str:
    """
    Stable identity for one semantic unit.

    Note what is absent: start_line and end_line. See the module docstring.

    `ordinal` disambiguates the rare case where qualified_name is not unique
    within a file (an overload, or two same-named symbols the parser could not
    tell apart). It is assigned by assign_chunk_ids in source order.
    """
    return _sha1("chunk", repo_id, normalize_rel_path(rel_path),
                 symbol_type, qualified_name, str(ordinal))


def assign_chunk_ids(repo_id: str, rel_path: str, chunks: List[Dict[str, Any]]) -> None:
    """
    Give every chunk in one file a stable chunk_id, in place.

    Chunks are keyed on (symbol_type, qualified_name). Where that collides
    within a file, an occurrence ordinal is appended in source order so the
    ids stay distinct and stable as long as the symbols keep their relative
    order.
    """
    seen: Dict[tuple, int] = {}
    for chunk in sorted(chunks, key=lambda c: (c.get("start_line", 0), c.get("end_line", 0))):
        qualified = chunk.get("qualified_name") or chunk.get("symbol_name", "")
        symbol_type = chunk.get("symbol_type", "unknown")
        key = (symbol_type, qualified)
        ordinal = seen.get(key, 0)
        seen[key] = ordinal + 1
        chunk["qualified_name"] = qualified
        chunk["symbol_type"] = symbol_type
        chunk["chunk_id"] = chunk_id_for(repo_id, rel_path, symbol_type, qualified, ordinal)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------

class IndexBusyError(RuntimeError):
    """
    A write could not begin because another connection holds the lock.

    sqlite3 reports this as a bare OperationalError("database is locked")
    raised from somewhere inside a `with conn:` block, which reads like a bug
    in the caller. This names the actual situation and what to do about it.
    """


_CHUNK_COLUMNS = ("chunk_id, symbol_name, qualified_name, symbol_type, parent_symbol, "
                  "file_path, start_line, end_line, language, chunk_text")


def _like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def filter_sql(filters: Optional[SearchFilters], alias: str = "c") -> tuple:
    """
    WHERE-clause fragment and parameters for a SearchFilters, over `alias`.

    Returns ("1", []) for no filters so callers can always AND it in.
    Every value is bound, never interpolated, and LIKE metacharacters in
    user-supplied paths are escaped so `in:%` matches nothing rather than
    everything.
    """
    if filters is None or filters.is_empty():
        return "1", []
    clauses: List[str] = []
    params: List[Any] = []
    # `in:x` names a directory (any depth: api/ and src/api/) or a file,
    # with or without its extension (in:backend/db_client). It never matches
    # a mere name prefix: in:backend must not match backendProcess.ts, and
    # in:api must not match apikeys/. '/' is prepended so the first segment
    # counts too; three patterns cover dir, exact file and file-sans-extension.
    one = (f"(('/' || lower({alias}.file_path)) LIKE ? ESCAPE '\\' OR "
           f"('/' || lower({alias}.file_path)) LIKE ? ESCAPE '\\' OR "
           f"('/' || lower({alias}.file_path)) LIKE ? ESCAPE '\\')")

    def path_params(value: str) -> List[str]:
        v = _like_escape(normalize_rel_path(value).strip("/").lower())
        return [f"%/{v}/%", f"%/{v}", f"%/{v}.%"]

    if filters.include_paths:
        clauses.append("(" + " OR ".join([one] * len(filters.include_paths)) + ")")
        for p in filters.include_paths:
            params += path_params(p)
    for p in filters.exclude_paths:
        clauses.append("NOT " + one)
        params += path_params(p)
    if filters.languages:
        clauses.append(f"{alias}.language IN ({','.join('?' * len(filters.languages))})")
        params += list(filters.languages)
    if filters.kinds:
        clauses.append(f"{alias}.symbol_type IN ({','.join('?' * len(filters.kinds))})")
        params += list(filters.kinds)
    if filters.path_prefix:
        # Anchored prefix, the original structured filter's semantics.
        clauses.append(f"{alias}.file_path LIKE ? ESCAPE '\\'")
        params.append(_like_escape(normalize_rel_path(filters.path_prefix)) + "%")
    return " AND ".join(clauses), params


class LocalVectorStore:
    """
    Chunk metadata, an FTS5 keyword index and embedding vectors in one local
    SQLite file.

    Vector scoring is a single numpy matrix-vector product over the candidate
    rows - exact cosine similarity, not an approximate index. The embedding
    width is whatever the configured model produces; it is not assumed.

    Implements the VectorStore Protocol structurally - there is no inheritance
    from it, so this module does not depend on how the interface is declared.
    """

    #: Reported by /health and /status.
    vector_backend = "numpy"

    def __init__(self, path: Optional[str] = None):
        self.path = path or Settings.INDEX_PATH
        os.makedirs(self.path, exist_ok=True)
        self.db_file = os.path.join(self.path, "codelens.db")
        self._init_schema()

    def _conn(self) -> sqlite3.Connection:
        # timeout: wait up to this long for a competing writer instead of
        # failing instantly with "database is locked".
        conn = sqlite3.connect(self.db_file, check_same_thread=False,
                               timeout=Settings.DB_BUSY_TIMEOUT_S)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _read(self):
        """
        A connection for reads that is CLOSED when the block ends.

        `with sqlite3.connect(...) as conn` only commits; it never closes. Read
        paths used that form, so every query left a connection open until the
        garbage collector found it. On Windows an open handle locks the file,
        which surfaced as index directories that could not be deleted (Clear
        All Data, temp indexes in tests). Every read now closes explicitly.
        """
        return _ReadCtx(self._conn())

    def _write(self):
        """
        A connection with the write transaction already begun.

        BEGIN IMMEDIATE takes the write lock up front, so lock contention fails
        here, with a clear IndexBusyError, instead of half-way through a batch
        of statements as an OperationalError that hides the cause.
        """
        conn = self._conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as e:
            conn.close()
            if "locked" in str(e).lower() or "busy" in str(e).lower():
                raise IndexBusyError(
                    f"The CodeLens index at {self.db_file} is locked by another process "
                    f"(waited {Settings.DB_BUSY_TIMEOUT_S:.0f}s). Close other CodeLens "
                    f"backends using the same index, or try again."
                ) from e
            raise IndexBusyError(f"Could not start a write transaction on {self.db_file}: {e}") from e
        return _WriteTx(conn)

    # -- schema ------------------------------------------------------------

    def _init_schema(self):
        """
        Create the schema, rebuilding it if it was written by an older version.

        CREATE TABLE IF NOT EXISTS alone would silently leave an incompatible
        database in place. The index is a rebuildable cache, so a version
        mismatch drops and recreates it and tells the user to re-index.
        """
        with self._read() as conn:
            found = conn.execute("PRAGMA user_version").fetchone()[0]

            has_tables = conn.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name IN "
                "('chunks','files','repositories','index_metadata')"
            ).fetchone()[0]

            if has_tables and found != SCHEMA_VERSION:
                logger.warning(
                    "Index schema version %s does not match %s; dropping and rebuilding "
                    "the index. Re-index your repositories to restore search.",
                    found or "0 (pre-versioning)", SCHEMA_VERSION,
                )
                for trigger in ("chunks_ai", "chunks_ad", "chunks_au"):
                    conn.execute(f"DROP TRIGGER IF EXISTS {trigger}")
                for table in ("chunks_fts", "chunks", "files", "index_metadata", "repositories"):
                    conn.execute(f"DROP TABLE IF EXISTS {table}")

            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS repositories (
                    repo_id    TEXT PRIMARY KEY,
                    root_path  TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS files (
                    file_id      TEXT PRIMARY KEY,
                    repo_id      TEXT NOT NULL,
                    path         TEXT NOT NULL,
                    content_hash TEXT,
                    language     TEXT,
                    indexed_at   TEXT,
                    FOREIGN KEY (repo_id) REFERENCES repositories(repo_id) ON DELETE CASCADE,
                    UNIQUE (repo_id, path)
                );

                -- `id` is an integer alias for the rowid so chunks_fts can use
                -- it as its content_rowid. Identity is still chunk_id; the
                -- upsert is ON CONFLICT(chunk_id) DO UPDATE, which keeps `id`
                -- stable (INSERT OR REPLACE would delete and re-insert).
                CREATE TABLE IF NOT EXISTS chunks (
                    id             INTEGER PRIMARY KEY AUTOINCREMENT,
                    chunk_id       TEXT NOT NULL UNIQUE,
                    file_id        TEXT NOT NULL,
                    repo_id        TEXT NOT NULL,
                    symbol_name    TEXT,
                    qualified_name TEXT,
                    symbol_type    TEXT,
                    parent_symbol  TEXT,
                    file_path      TEXT NOT NULL,
                    start_line     INTEGER,
                    end_line       INTEGER,
                    language       TEXT,
                    chunk_text     TEXT,
                    content_hash   TEXT NOT NULL,
                    search_terms   TEXT NOT NULL DEFAULT '',
                    symbol_key     TEXT NOT NULL DEFAULT '',
                    qualified_key  TEXT NOT NULL DEFAULT '',
                    embedding      BLOB,
                    FOREIGN KEY (file_id) REFERENCES files(file_id) ON DELETE CASCADE,
                    FOREIGN KEY (repo_id) REFERENCES repositories(repo_id) ON DELETE CASCADE
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
                    symbol_name, qualified_name, search_terms, file_path, chunk_text,
                    content='chunks', content_rowid='id',
                    tokenize='porter unicode61'
                );

                -- External-content FTS: the triggers ARE the synchronisation.
                -- Each fires inside the statement's own transaction, so the
                -- keyword index cannot drift from the rows it describes.
                CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
                    INSERT INTO chunks_fts(rowid, symbol_name, qualified_name, search_terms,
                                           file_path, chunk_text)
                    VALUES (new.id, new.symbol_name, new.qualified_name, new.search_terms,
                            new.file_path, new.chunk_text);
                END;
                CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
                    INSERT INTO chunks_fts(chunks_fts, rowid, symbol_name, qualified_name,
                                           search_terms, file_path, chunk_text)
                    VALUES ('delete', old.id, old.symbol_name, old.qualified_name,
                            old.search_terms, old.file_path, old.chunk_text);
                END;
                -- Only the indexed columns: moving a chunk's lines or filling
                -- in its vector must not re-tokenise it.
                CREATE TRIGGER IF NOT EXISTS chunks_au
                AFTER UPDATE OF symbol_name, qualified_name, search_terms, file_path, chunk_text
                ON chunks BEGIN
                    INSERT INTO chunks_fts(chunks_fts, rowid, symbol_name, qualified_name,
                                           search_terms, file_path, chunk_text)
                    VALUES ('delete', old.id, old.symbol_name, old.qualified_name,
                            old.search_terms, old.file_path, old.chunk_text);
                    INSERT INTO chunks_fts(rowid, symbol_name, qualified_name, search_terms,
                                           file_path, chunk_text)
                    VALUES (new.id, new.symbol_name, new.qualified_name, new.search_terms,
                            new.file_path, new.chunk_text);
                END;

                CREATE TABLE IF NOT EXISTS index_metadata (
                    repo_id             TEXT PRIMARY KEY,
                    embedding_model     TEXT,
                    embedding_dimension INTEGER,
                    schema_version      INTEGER,
                    status              TEXT,
                    updated_at          TEXT,
                    FOREIGN KEY (repo_id) REFERENCES repositories(repo_id) ON DELETE CASCADE
                );

                -- Indexes on the columns actually queried.
                CREATE INDEX IF NOT EXISTS idx_chunks_repo     ON chunks(repo_id);
                CREATE INDEX IF NOT EXISTS idx_chunks_file     ON chunks(file_id);
                CREATE INDEX IF NOT EXISTS idx_chunks_repo_fp  ON chunks(repo_id, file_path);
                CREATE INDEX IF NOT EXISTS idx_chunks_repo_sym ON chunks(repo_id, symbol_key);
                CREATE INDEX IF NOT EXISTS idx_files_repo      ON files(repo_id, path);
                """
            )
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            conn.commit()

    def fts_integrity_check(self) -> None:
        """
        Raise if chunks_fts disagrees with the chunks table.

        FTS5's own 'integrity-check' command, which for an external-content
        table verifies the index against the content rows.
        """
        with self._read() as conn:
            conn.execute("INSERT INTO chunks_fts(chunks_fts, rank) VALUES ('integrity-check', 1)")

    # -- repositories ------------------------------------------------------

    def ensure_repository(self, root_path: str) -> str:
        """Register a repository (idempotent) and return its repo_id."""
        repo_id = repo_id_for(root_path)
        # Identity is case-folded; the stored path keeps the user's casing.
        display = display_root(root_path)
        now = _now()
        with self._write() as conn:
            conn.execute(
                "INSERT INTO repositories (repo_id, root_path, created_at, updated_at) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(repo_id) DO UPDATE SET updated_at = excluded.updated_at",
                (repo_id, display, now, now),
            )
        return repo_id

    def get_repository(self, repo_id: str) -> Optional[Dict[str, Any]]:
        with self._read() as conn:
            row = conn.execute(
                "SELECT repo_id, root_path, created_at, updated_at FROM repositories WHERE repo_id = ?",
                (repo_id,),
            ).fetchone()
        if not row:
            return None
        return {"repo_id": row[0], "root_path": row[1], "created_at": row[2], "updated_at": row[3]}

    def list_repositories(self) -> List[Dict[str, Any]]:
        with self._read() as conn:
            rows = conn.execute(
                "SELECT repo_id, root_path, created_at, updated_at FROM repositories ORDER BY updated_at DESC"
            ).fetchall()
        return [
            {"repo_id": r[0], "root_path": r[1], "created_at": r[2], "updated_at": r[3]}
            for r in rows
        ]

    def most_recent_repository(self) -> Optional[Dict[str, Any]]:
        """Replaces the last_repo.json sidecar."""
        repos = self.list_repositories()
        return repos[0] if repos else None

    def touch_repository(self, repo_id: str) -> None:
        with self._write() as conn:
            conn.execute("UPDATE repositories SET updated_at = ? WHERE repo_id = ?", (_now(), repo_id))

    def delete_repository(self, repo_id: str) -> None:
        """Remove one repository and everything under it. Never touches others."""
        with self._write() as conn:
            conn.execute("DELETE FROM chunks WHERE repo_id = ?", (repo_id,))
            conn.execute("DELETE FROM files WHERE repo_id = ?", (repo_id,))
            conn.execute("DELETE FROM index_metadata WHERE repo_id = ?", (repo_id,))
            conn.execute("DELETE FROM repositories WHERE repo_id = ?", (repo_id,))

    def clear_repository_content(self, repo_id: str) -> None:
        """Drop a repository's files and chunks but keep the repository row."""
        with self._write() as conn:
            conn.execute("DELETE FROM chunks WHERE repo_id = ?", (repo_id,))
            conn.execute("DELETE FROM files WHERE repo_id = ?", (repo_id,))

    # -- files -------------------------------------------------------------

    def upsert_file(self, repo_id: str, rel_path: str, content_hash: str,
                    language: str = "") -> str:
        rel = normalize_rel_path(rel_path)
        file_id = file_id_for(repo_id, rel)
        with self._write() as conn:
            conn.execute(
                "INSERT INTO files (file_id, repo_id, path, content_hash, language, indexed_at) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(file_id) DO UPDATE SET "
                "  content_hash = excluded.content_hash, "
                "  language     = excluded.language, "
                "  indexed_at   = excluded.indexed_at",
                (file_id, repo_id, rel, content_hash, language, _now()),
            )
        return file_id

    def get_file(self, repo_id: str, rel_path: str) -> Optional[Dict[str, Any]]:
        rel = normalize_rel_path(rel_path)
        with self._read() as conn:
            row = conn.execute(
                "SELECT file_id, path, content_hash, language, indexed_at "
                "FROM files WHERE repo_id = ? AND path = ?",
                (repo_id, rel),
            ).fetchone()
        if not row:
            return None
        return {"file_id": row[0], "path": row[1], "content_hash": row[2],
                "language": row[3], "indexed_at": row[4]}

    def list_files(self, repo_id: str) -> List[Dict[str, Any]]:
        with self._read() as conn:
            rows = conn.execute(
                "SELECT file_id, path, content_hash, language, indexed_at FROM files WHERE repo_id = ?",
                (repo_id,),
            ).fetchall()
        return [
            {"file_id": r[0], "path": r[1], "content_hash": r[2], "language": r[3], "indexed_at": r[4]}
            for r in rows
        ]

    def delete_file(self, repo_id: str, rel_path: str) -> None:
        """Remove a file and its chunks from one repository."""
        rel = normalize_rel_path(rel_path)
        with self._write() as conn:
            conn.execute("DELETE FROM chunks WHERE repo_id = ? AND file_path = ?", (repo_id, rel))
            conn.execute("DELETE FROM files WHERE repo_id = ? AND path = ?", (repo_id, rel))

    # -- chunks ------------------------------------------------------------

    def get_chunks_for_file(self, file_id: str) -> Dict[str, Dict[str, Any]]:
        """
        Stored chunks for one file, keyed by chunk_id.

        Used by the incremental diff, so it returns content_hash, line numbers
        and whether a vector exists - but deliberately not the vectors.
        """
        with self._read() as conn:
            rows = conn.execute(
                "SELECT chunk_id, content_hash, start_line, end_line, symbol_name, "
                "       qualified_name, symbol_type, embedding IS NOT NULL "
                "FROM chunks WHERE file_id = ?",
                (file_id,),
            ).fetchall()
        return {
            r[0]: {
                "chunk_id": r[0], "content_hash": r[1], "start_line": r[2], "end_line": r[3],
                "symbol_name": r[4], "qualified_name": r[5], "symbol_type": r[6],
                "has_embedding": bool(r[7]),
            }
            for r in rows
        }

    @staticmethod
    def _blob(embedding: Optional[Sequence[float]]) -> Optional[bytes]:
        if embedding is None:
            return None
        vec = np.asarray(embedding, dtype=np.float32)
        if vec.size == 0 or not np.any(vec):
            # A zero vector is never a real embedding. Storing one would
            # silently poison search; store "no vector" instead.
            return None
        return vec.tobytes()

    def upsert_chunks(self, repo_id: str, file_id: str,
                      chunks: Sequence[Dict[str, Any]],
                      embeddings: Sequence[Optional[Sequence[float]]]) -> None:
        """
        Insert or update chunks keyed by chunk_id.

        An embedding may be None: the chunk is still stored, with no vector,
        so keyword search can find it before (or without) Ollama.

        There is no UNIQUE constraint on content_hash: two byte-identical
        functions in different files are two distinct chunks and both survive.
        """
        if not chunks:
            return
        rows = []
        for meta, emb in zip(chunks, embeddings):
            symbol = meta.get("symbol_name", "") or ""
            qualified = meta.get("qualified_name", symbol) or symbol
            rel = normalize_rel_path(meta.get("file_path", ""))
            text = meta.get("chunk_text", "") or ""
            rows.append((
                meta["chunk_id"], file_id, repo_id, symbol, qualified,
                meta.get("symbol_type", ""), meta.get("parent_symbol"), rel,
                meta.get("start_line", 0), meta.get("end_line", 0),
                meta.get("language", ""), text, meta["content_hash"],
                index_terms(symbol, qualified, rel, text),
                symbol_key(symbol), symbol_key(qualified),
                self._blob(emb),
            ))
        with self._write() as conn:
            conn.executemany(
                "INSERT INTO chunks "
                "(chunk_id, file_id, repo_id, symbol_name, qualified_name, symbol_type, "
                " parent_symbol, file_path, start_line, end_line, language, chunk_text, "
                " content_hash, search_terms, symbol_key, qualified_key, embedding) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(chunk_id) DO UPDATE SET "
                "  file_id = excluded.file_id, repo_id = excluded.repo_id, "
                "  symbol_name = excluded.symbol_name, qualified_name = excluded.qualified_name, "
                "  symbol_type = excluded.symbol_type, parent_symbol = excluded.parent_symbol, "
                "  file_path = excluded.file_path, start_line = excluded.start_line, "
                "  end_line = excluded.end_line, language = excluded.language, "
                "  chunk_text = excluded.chunk_text, content_hash = excluded.content_hash, "
                "  search_terms = excluded.search_terms, symbol_key = excluded.symbol_key, "
                "  qualified_key = excluded.qualified_key, embedding = excluded.embedding",
                rows,
            )

    def set_embeddings(self, items: Sequence[Tuple[str, Sequence[float]]]) -> None:
        rows = [(self._blob(vec), cid) for cid, vec in items]
        rows = [r for r in rows if r[0] is not None]
        if not rows:
            return
        with self._write() as conn:
            conn.executemany("UPDATE chunks SET embedding = ? WHERE chunk_id = ?", rows)

    def update_chunk_lines(self, updates: Iterable[Dict[str, Any]]) -> None:
        """
        Move an unchanged chunk's line numbers without touching its embedding.

        This is the whole point of keeping lines out of chunk_id: an edit above
        a function shifts it, and that must not cost a re-embed.
        """
        rows = [(u["start_line"], u["end_line"], u["chunk_id"]) for u in updates]
        if not rows:
            return
        with self._write() as conn:
            conn.executemany(
                "UPDATE chunks SET start_line = ?, end_line = ? WHERE chunk_id = ?", rows
            )

    def delete_chunks(self, chunk_ids: Sequence[str]) -> None:
        if not chunk_ids:
            return
        with self._write() as conn:
            conn.executemany("DELETE FROM chunks WHERE chunk_id = ?", [(c,) for c in chunk_ids])

    # -- metadata ----------------------------------------------------------

    def set_index_metadata(self, repo_id: str, embedding_model: Optional[str] = None,
                           embedding_dimension: Optional[int] = None,
                           status: Optional[str] = None) -> None:
        existing = self.get_index_metadata(repo_id) or {}
        model = embedding_model if embedding_model is not None else existing.get("embedding_model")
        dim = embedding_dimension if embedding_dimension is not None else existing.get("embedding_dimension")
        state = status if status is not None else existing.get("status")
        with self._write() as conn:
            conn.execute(
                "INSERT INTO index_metadata "
                "(repo_id, embedding_model, embedding_dimension, schema_version, status, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(repo_id) DO UPDATE SET "
                "  embedding_model = excluded.embedding_model, "
                "  embedding_dimension = excluded.embedding_dimension, "
                "  schema_version = excluded.schema_version, "
                "  status = excluded.status, "
                "  updated_at = excluded.updated_at",
                (repo_id, model, dim, SCHEMA_VERSION, state, _now()),
            )

    def get_index_metadata(self, repo_id: str) -> Optional[Dict[str, Any]]:
        with self._read() as conn:
            row = conn.execute(
                "SELECT embedding_model, embedding_dimension, schema_version, status, updated_at "
                "FROM index_metadata WHERE repo_id = ?",
                (repo_id,),
            ).fetchone()
        if not row:
            return None
        return {"embedding_model": row[0], "embedding_dimension": row[1],
                "schema_version": row[2], "status": row[3], "updated_at": row[4]}

    # -- read path: vectors --------------------------------------------------

    def _cosine(self, conn: sqlite3.Connection, query_vec: np.ndarray, where: str,
                params: List[Any]) -> Tuple[List[str], np.ndarray]:
        """
        Exact cosine similarity of every candidate row that has a vector.

        Reads only (chunk_id, embedding) - never chunk_text - so scoring does
        not drag every chunk's source through Python. Overridden by
        SqliteVecStore to compute the same number inside SQLite.
        """
        rows = conn.execute(
            f"SELECT c.chunk_id, c.embedding FROM chunks c "
            f"WHERE {where} AND c.embedding IS NOT NULL", params
        ).fetchall()
        width = len(query_vec)
        ids, blobs = [], []
        for chunk_id, blob in rows:
            # A row whose width does not match the query cannot be scored. That
            # only happens if the model changed without a re-index; the query
            # layer refuses that case up front, so skip defensively here.
            if len(blob) != width * 4:
                continue
            ids.append(chunk_id)
            blobs.append(blob)
        if not ids:
            return [], np.zeros(0, dtype=np.float32)
        matrix = np.frombuffer(b"".join(blobs), dtype=np.float32).reshape(len(ids), width)
        norms = np.linalg.norm(matrix, axis=1)
        norms = np.where(norms == 0, 1.0, norms)
        return ids, (matrix @ query_vec) / norms

    @staticmethod
    def _unit(embedding: Sequence[float]) -> Optional[np.ndarray]:
        vec = np.asarray(embedding, dtype=np.float32)
        norm = float(np.linalg.norm(vec))
        if norm == 0:
            return None
        return vec / norm

    def vector_search(self, embedding: Sequence[float], repo_id: str, k: int,
                      filters: Optional[SearchFilters] = None) -> List[Tuple[str, float]]:
        """
        Exact top-k by cosine similarity within ONE repository.

        np.argpartition selects the top k in linear time and only those k are
        sorted - a full argsort of N scores to keep 8 was measured as wasted
        work in an earlier commit.
        """
        query_vec = self._unit(embedding)
        if query_vec is None or k <= 0:
            return []
        clause, params = filter_sql(filters)
        with self._read() as conn:
            ids, scores = self._cosine(conn, query_vec, f"c.repo_id = ? AND {clause}",
                                       [repo_id, *params])
        if not ids:
            return []
        k = min(k, len(scores))
        if k < len(scores):
            candidates = np.argpartition(scores, -k)[-k:]
        else:
            candidates = np.arange(len(scores))
        top = candidates[np.argsort(scores[candidates])[::-1]]
        return [(ids[i], float(scores[i])) for i in top]

    def vector_scores(self, embedding: Sequence[float],
                      chunk_ids: Sequence[str]) -> Dict[str, float]:
        query_vec = self._unit(embedding)
        if query_vec is None or not chunk_ids:
            return {}
        placeholders = ",".join("?" * len(chunk_ids))
        with self._read() as conn:
            ids, scores = self._cosine(conn, query_vec, f"c.chunk_id IN ({placeholders})",
                                       list(chunk_ids))
        return {cid: float(score) for cid, score in zip(ids, scores)}

    def search(self, embedding: Sequence[float], repo_id: str, top_k: int = 10,
               language: Optional[str] = None, path_prefix: Optional[str] = None,
               symbol_type: Optional[str] = None,
               filters: Optional[SearchFilters] = None) -> List[Dict[str, Any]]:
        """
        Semantic-only search: score, then hydrate only the winners.

        Two phases so the scoring query never selects chunk_text; the second
        query reads exactly top_k rows.
        """
        merged = SearchFilters.from_legacy(language, path_prefix, symbol_type).merged(filters)
        hits = self.vector_search(embedding, repo_id, top_k, merged)
        if not hits:
            return []
        rows = self.get_chunks([cid for cid, _ in hits])
        results = []
        for cid, score in hits:
            row = rows.get(cid)
            if row is None:
                continue  # deleted between the two queries
            results.append({**row, "score": score})
        return results

    # -- read path: keywords and listings -----------------------------------

    def keyword_search(self, match: str, repo_id: str, k: int,
                       filters: Optional[SearchFilters] = None) -> List[Tuple[str, float]]:
        if not match or k <= 0:
            return []
        clause, params = filter_sql(filters)
        weights = ", ".join(str(w) for w in BM25_WEIGHTS)
        with self._read() as conn:
            try:
                rows = conn.execute(
                    f"SELECT c.chunk_id, bm25(chunks_fts, {weights}) AS rank "
                    f"FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid "
                    f"WHERE chunks_fts MATCH ? AND c.repo_id = ? AND {clause} "
                    f"ORDER BY rank LIMIT ?",
                    [match, repo_id, *params, k],
                ).fetchall()
            except sqlite3.OperationalError as e:
                # Every token is quoted by fts_match_expression, so this should
                # not happen; never let a keyword quirk fail the whole query.
                logger.warning("Keyword search failed for %r: %s", match, e)
                return []
        return [(r[0], float(r[1])) for r in rows]

    def exact_symbols(self, key: str, repo_id: str, k: int,
                      filters: Optional[SearchFilters] = None) -> List[str]:
        if not key or k <= 0:
            return []
        clause, params = filter_sql(filters)
        if "." in key:
            cond = "(c.qualified_key = ? OR c.qualified_key LIKE ? ESCAPE '\\')"
            cond_params = [key, "%." + _like_escape(key)]
        else:
            cond = "c.symbol_key = ?"
            cond_params = [key]
        with self._read() as conn:
            rows = conn.execute(
                f"SELECT c.chunk_id FROM chunks c WHERE c.repo_id = ? AND {cond} AND {clause} "
                f"ORDER BY c.file_path, c.start_line LIMIT ?",
                [repo_id, *cond_params, *params, k],
            ).fetchall()
        return [r[0] for r in rows]

    def list_chunks(self, repo_id: str, k: int,
                    filters: Optional[SearchFilters] = None) -> List[str]:
        clause, params = filter_sql(filters)
        with self._read() as conn:
            rows = conn.execute(
                f"SELECT c.chunk_id FROM chunks c WHERE c.repo_id = ? AND {clause} "
                f"ORDER BY c.file_path, c.start_line LIMIT ?",
                [repo_id, *params, k],
            ).fetchall()
        return [r[0] for r in rows]

    def get_chunks(self, chunk_ids: Sequence[str]) -> Dict[str, Dict[str, Any]]:
        if not chunk_ids:
            return {}
        out: Dict[str, Dict[str, Any]] = {}
        ids = list(dict.fromkeys(chunk_ids))
        with self._read() as conn:
            # SQLite caps bound parameters; batch to stay well under it.
            for start in range(0, len(ids), 500):
                batch = ids[start:start + 500]
                rows = conn.execute(
                    f"SELECT {_CHUNK_COLUMNS} FROM chunks WHERE chunk_id IN ({','.join('?' * len(batch))})",
                    batch,
                ).fetchall()
                for r in rows:
                    out[r[0]] = {
                        "chunk_id": r[0], "symbol_name": r[1], "qualified_name": r[2],
                        "symbol_type": r[3], "parent_symbol": r[4], "file_path": r[5],
                        "start_line": r[6], "end_line": r[7], "language": r[8],
                        "chunk_text": r[9],
                    }
        return out

    def has_embeddings(self, repo_id: str) -> bool:
        with self._read() as conn:
            return conn.execute(
                "SELECT 1 FROM chunks WHERE repo_id = ? AND embedding IS NOT NULL LIMIT 1",
                (repo_id,),
            ).fetchone() is not None

    def count_embedded(self, repo_id: Optional[str] = None) -> int:
        with self._read() as conn:
            if repo_id:
                return conn.execute(
                    "SELECT COUNT(*) FROM chunks WHERE repo_id = ? AND embedding IS NOT NULL",
                    (repo_id,),
                ).fetchone()[0]
            return conn.execute(
                "SELECT COUNT(*) FROM chunks WHERE embedding IS NOT NULL").fetchone()[0]

    def symbol_names(self, repo_id: str, limit: int) -> List[Tuple[str, str, str, str]]:
        with self._read() as conn:
            rows = conn.execute(
                "SELECT symbol_name, symbol_type, language, file_path FROM chunks "
                "WHERE repo_id = ? LIMIT ?",
                (repo_id, limit),
            ).fetchall()
        return [(r[0] or "", r[1] or "", r[2] or "", r[3] or "") for r in rows]

    def count(self, repo_id: Optional[str] = None) -> int:
        with self._read() as conn:
            if repo_id:
                return conn.execute(
                    "SELECT COUNT(*) FROM chunks WHERE repo_id = ?", (repo_id,)
                ).fetchone()[0]
            return conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]

    def count_files(self, repo_id: Optional[str] = None) -> int:
        with self._read() as conn:
            if repo_id:
                return conn.execute(
                    "SELECT COUNT(*) FROM files WHERE repo_id = ?", (repo_id,)
                ).fetchone()[0]
            return conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]


class _ReadCtx:
    """Context manager: commit (for the schema setup), then always close."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def __enter__(self) -> sqlite3.Connection:
        return self.conn

    def __exit__(self, exc_type, exc, tb) -> bool:
        try:
            if exc_type is None and self.conn.in_transaction:
                self.conn.commit()
        finally:
            self.conn.close()
        return False


class _WriteTx:
    """Context manager: commit on success, roll back on error, always close."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def __enter__(self) -> sqlite3.Connection:
        return self.conn

    def __exit__(self, exc_type, exc, tb) -> bool:
        try:
            if exc_type is None:
                self.conn.commit()
            else:
                self.conn.rollback()
        finally:
            self.conn.close()
        return False


def sqlite_vec_available() -> bool:
    """
    Whether the sqlite-vec extension can actually be loaded here.

    Importing the wheel is not enough: some Python builds (notably the macOS
    system Python) compile sqlite3 without extension loading.
    """
    if sqlite_vec is None:
        return False
    try:
        conn = sqlite3.connect(":memory:")
        try:
            conn.enable_load_extension(True)
            sqlite_vec.load(conn)
            conn.enable_load_extension(False)
            conn.execute("SELECT vec_version()").fetchone()
        finally:
            conn.close()
        return True
    except Exception as e:  # AttributeError, OperationalError, ...
        logger.info("sqlite-vec unavailable (%s); using numpy for vector search", e)
        return False


class SqliteVecStore(LocalVectorStore):
    """
    The same store, with cosine similarity computed inside SQLite by
    sqlite-vec's vec_distance_cosine() instead of in numpy.

    Still EXACT, exhaustive search: every candidate row is scored. sqlite-vec
    also offers a vec0 virtual table with its own KNN; it is not used here,
    because KNN-then-filter loses results whenever a filter excludes some of
    the k nearest, and the filters must apply before ranking. Computing the
    distance in the same SELECT as the WHERE clause gets that for free.

    What this buys over numpy: the embeddings never cross into Python, and
    top-k is an ORDER BY ... LIMIT in C. Whether that is faster is measured,
    not assumed - see scripts/benchmark_search.py and the README.
    """

    vector_backend = "sqlite-vec"

    def _conn(self) -> sqlite3.Connection:
        conn = super()._conn()
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
        return conn

    def _cosine(self, conn: sqlite3.Connection, query_vec: np.ndarray, where: str,
                params: List[Any]) -> Tuple[List[str], np.ndarray]:
        rows = conn.execute(
            f"SELECT c.chunk_id, 1.0 - vec_distance_cosine(c.embedding, ?) FROM chunks c "
            f"WHERE {where} AND c.embedding IS NOT NULL AND length(c.embedding) = ?",
            [query_vec.tobytes(), *params, len(query_vec) * 4],
        ).fetchall()
        rows = [r for r in rows if r[1] is not None]
        return [r[0] for r in rows], np.asarray([r[1] for r in rows], dtype=np.float32)

    def vector_search(self, embedding: Sequence[float], repo_id: str, k: int,
                      filters: Optional[SearchFilters] = None) -> List[Tuple[str, float]]:
        query_vec = self._unit(embedding)
        if query_vec is None or k <= 0:
            return []
        clause, params = filter_sql(filters)
        with self._read() as conn:
            rows = conn.execute(
                f"SELECT c.chunk_id, vec_distance_cosine(c.embedding, ?) AS d FROM chunks c "
                f"WHERE c.repo_id = ? AND {clause} AND c.embedding IS NOT NULL "
                f"AND length(c.embedding) = ? AND d IS NOT NULL "
                f"ORDER BY d ASC LIMIT ?",
                [query_vec.tobytes(), repo_id, *params, len(query_vec) * 4, k],
            ).fetchall()
        return [(r[0], 1.0 - float(r[1])) for r in rows]


def make_store(path: Optional[str] = None, backend: Optional[str] = None) -> VectorStore:
    """
    Build the configured store. backend is "auto" (sqlite-vec when it loads,
    else numpy), "sqlite-vec" or "numpy"; default from CODELENS_VECTOR_BACKEND.
    """
    choice = (backend or Settings.VECTOR_BACKEND).lower()
    if choice in ("auto", "sqlite-vec") and sqlite_vec_available():
        return SqliteVecStore(path)
    if choice == "sqlite-vec":
        logger.warning("CODELENS_VECTOR_BACKEND=sqlite-vec but the extension cannot be "
                       "loaded; falling back to numpy")
    return LocalVectorStore(path)


# Singleton - one store per process.
_db_instance: Optional[VectorStore] = None


def get_db() -> VectorStore:
    global _db_instance
    if _db_instance is None:
        _db_instance = make_store()
    return _db_instance


def reset_db_singleton() -> None:
    """Drop the cached store. Used by tests that point at a temp directory."""
    global _db_instance
    _db_instance = None
