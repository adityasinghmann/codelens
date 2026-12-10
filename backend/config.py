import os


class Settings:
    """
    Environment-backed configuration.

    CODELENS_INDEX_PATH replaces the former VECTORAI_DB_PATH, which named a
    database this project does not use. The old variable is still honoured so
    an existing .env keeps working.
    """

    INDEX_PATH: str = os.getenv(
        "CODELENS_INDEX_PATH",
        os.getenv("VECTORAI_DB_PATH", "./.codelens_index"),
    )

    OLLAMA_HOST: str = os.getenv("OLLAMA_HOST", "http://localhost:11434")

    # Model used to embed both indexed chunks and incoming queries. Both sides
    # must use the same model for the vectors to be comparable at all.
    EMBED_MODEL: str = os.getenv("EMBED_MODEL", "nomic-embed-text")

    # Model used only for optional "explain" summaries. Previously hardcoded
    # at the call site in query.py.
    EXPLAIN_MODEL: str = os.getenv("EXPLAIN_MODEL", "mistral")

    CHUNK_SIZE: int = int(os.getenv("CHUNK_SIZE", "512"))
    TOP_K: int = int(os.getenv("TOP_K", "10"))

    # How many embedding requests may be in flight at once. Bounded on purpose:
    # Ollama is a single local process and unbounded concurrency degrades it
    # rather than helping.
    EMBED_CONCURRENCY: int = max(1, int(os.getenv("EMBED_CONCURRENCY", "4")))

    # Chunks handed to the embedder per batch.
    EMBED_BATCH_SIZE: int = max(1, int(os.getenv("EMBED_BATCH_SIZE", "20")))

    # Files larger than this are not indexed. Generated data files and vendored
    # bundles are the usual culprits, and they are rarely what anyone searches
    # for.
    MAX_FILE_BYTES: int = int(os.getenv("CODELENS_MAX_FILE_BYTES", str(1_000_000)))

    # Minified-file heuristic: average or maximum line length above these marks
    # a file as generated and it is skipped. See backend/file_filter.py.
    MINIFIED_AVG_LINE: int = int(os.getenv("CODELENS_MINIFIED_AVG_LINE", "300"))
    MINIFIED_MAX_LINE: int = int(os.getenv("CODELENS_MINIFIED_MAX_LINE", "10000"))

    # How long a write waits for a competing writer before giving up with a
    # clear IndexBusyError instead of a bare "database is locked".
    DB_BUSY_TIMEOUT_S: float = float(os.getenv("CODELENS_DB_BUSY_TIMEOUT", "10"))

    # How vector similarity is computed: "auto" uses sqlite-vec when the
    # extension loads and numpy otherwise; "numpy" or "sqlite-vec" force one.
    # Both are exact. See backend/db_client.py.
    VECTOR_BACKEND: str = os.getenv("CODELENS_VECTOR_BACKEND", "auto")

    # Host header names the API answers to. Anything else is refused, which
    # blocks DNS-rebinding attacks from web pages (see backend/main.py).
    # Extend with CODELENS_ALLOWED_HOSTS (comma-separated) only for a deliberate
    # setup such as a reverse proxy on the same machine.
    ALLOWED_HOSTS: frozenset = frozenset(
        {"127.0.0.1", "localhost", "[::1]"}
        | {h.strip().lower() for h in os.getenv("CODELENS_ALLOWED_HOSTS", "").split(",") if h.strip()}
    )
