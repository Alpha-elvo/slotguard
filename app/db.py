"""
Database connection helper.

Every connection made anywhere in this app goes through get_connection().
This is the ONE place WAL mode and busy_timeout get set -- deliberately
centralized so there's a single source of truth to point to when defending
the concurrency model (see docs/architecture.md sections 4 and 6 for what
these pragmas do and do not guarantee).
"""
import os
import sqlite3

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "data", "slotguard.db")


def get_connection(db_path: str = DB_PATH) -> sqlite3.Connection:
    """
    Open a new connection with the pragmas this app depends on.

    - journal_mode=WAL: allows readers to run concurrently with a writer
      (see docs/architecture.md section 6 -- this does NOT mean concurrent
      writers; SQLite still allows only one writer at a time).
    - busy_timeout=5000: if a write is momentarily blocked by another writer,
      wait up to 5s instead of failing immediately with "database is locked".
    - foreign_keys=ON: SQLite disables FK enforcement by default per-connection.
    """
    conn = sqlite3.connect(db_path, timeout=5.0)
    # isolation_level=None puts the connection in autocommit mode, meaning
    # sqlite3 will NOT silently insert its own BEGIN before writes. This
    # gives booking.py full manual control to issue BEGIN IMMEDIATE
    # explicitly -- required for the concurrency-safety argument to hold
    # (see docs/architecture.md section 4 and app/booking.py).
    conn.isolation_level = None
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: str = DB_PATH, schema_path: str = None) -> None:
    """Create tables from schema.sql if they don't already exist."""
    if schema_path is None:
        schema_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                    "schema.sql")
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = get_connection(db_path)
    try:
        with open(schema_path, "r") as f:
            conn.executescript(f.read())
        conn.commit()
    finally:
        conn.close()
