"""SQLite connection and schema bootstrap for the single-host V0 runtime."""

from __future__ import annotations

import sqlite3
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "migrations" / "001_initial.sql"


def connect_database(path: str | Path, *, timeout: float = 5.0) -> sqlite3.Connection:
    """Open a V0 connection with the required SQLite safety pragmas.

    Foreign-key enforcement and the busy timeout are connection-local, so
    every Web or worker connection must be opened through this function.
    WAL mode is a database setting and is requested here for every connection.
    """
    connection = sqlite3.connect(
        str(path), timeout=timeout, check_same_thread=False, isolation_level=None
    )
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        connection.execute("PRAGMA journal_mode = WAL")
    except Exception:
        connection.close()
        raise
    return connection


def initialize_database(connection: sqlite3.Connection) -> None:
    """Apply the checked-in initial schema to an empty database."""
    if connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
    ).fetchone():
        return
    connection.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))


def open_initialized_database(path: str | Path) -> sqlite3.Connection:
    """Convenience entry point used by local commands and future processes."""
    connection = connect_database(path)
    try:
        initialize_database(connection)
    except Exception:
        connection.close()
        raise
    return connection
