MIGRATIONS = [
    "CREATE TABLE IF NOT EXISTS orders (id TEXT PRIMARY KEY, customer_id TEXT, status TEXT, "
    "created_at TEXT DEFAULT CURRENT_TIMESTAMP)",
    "CREATE INDEX IF NOT EXISTS idx_orders_customer ON orders(customer_id, created_at)",
    "CREATE TABLE IF NOT EXISTS refunds (id TEXT PRIMARY KEY, order_id TEXT, amount TEXT)",
]


def run_migrations(conn) -> int:
    """Apply schema migrations that have not run yet; returns how many ran."""
    conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER)")
    current = conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_version").fetchone()[0]
    for version, statement in enumerate(MIGRATIONS[current:], start=current + 1):
        conn.execute(statement)
        conn.execute("INSERT INTO schema_version VALUES (?)", (version,))
    return len(MIGRATIONS) - current
