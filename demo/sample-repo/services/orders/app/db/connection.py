import queue
import sqlite3
import threading


class ConnectionPool:
    """A fixed-size pool of database connections shared between request threads."""

    def __init__(self, dsn: str, size: int = 5):
        self._pool: "queue.Queue[sqlite3.Connection]" = queue.Queue(maxsize=size)
        self._lock = threading.Lock()
        for _ in range(size):
            self._pool.put(sqlite3.connect(dsn, check_same_thread=False))

    def acquire(self, timeout: float = 5.0) -> sqlite3.Connection:
        """Borrow a connection, waiting up to timeout seconds for one to be free."""
        return self._pool.get(timeout=timeout)

    def release(self, conn: sqlite3.Connection) -> None:
        self._pool.put(conn)


_pool = None


def get_connection() -> sqlite3.Connection:
    """The process-wide pool, created on first use."""
    global _pool
    if _pool is None:
        _pool = ConnectionPool(":memory:")
    return _pool.acquire()
