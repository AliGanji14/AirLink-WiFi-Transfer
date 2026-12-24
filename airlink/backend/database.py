"""SQLite database layer for AirLink.

Thread-safety: FastAPI runs synchronous endpoints in a threadpool, so a
single shared connection is accessed from several threads. All access is
serialized with a re-entrant lock, and commits are only issued inside write
transactions. Read-only helpers never commit.
"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional


SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA busy_timeout=5000;

CREATE TABLE IF NOT EXISTS devices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    device_type TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    is_paired INTEGER NOT NULL DEFAULT 0,
    pairing_code TEXT,
    pairing_code_expires TEXT,
    ip_address TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id INTEGER NOT NULL,
    token TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT,
    FOREIGN KEY(device_id) REFERENCES devices(id)
);

CREATE TABLE IF NOT EXISTS upload_sessions (
    session_id TEXT PRIMARY KEY,
    device_id INTEGER,
    filename TEXT NOT NULL,
    relative_path TEXT NOT NULL,
    total_size INTEGER NOT NULL,
    chunk_size INTEGER NOT NULL,
    received_chunks TEXT NOT NULL DEFAULT '[]',
    temp_path TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transfers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id INTEGER,
    direction TEXT NOT NULL,           -- 'upload' or 'download'
    filename TEXT NOT NULL,
    stored_path TEXT,
    total_size INTEGER NOT NULL,
    bytes_transferred INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,              -- 'pending','active','completed','failed','cancelled'
    sha256 TEXT,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    error_message TEXT,
    FOREIGN KEY(device_id) REFERENCES devices(id)
);

CREATE TABLE IF NOT EXISTS stored_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transfer_id INTEGER,
    filename TEXT NOT NULL,
    stored_path TEXT NOT NULL UNIQUE,
    size INTEGER NOT NULL,
    sha256 TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY(transfer_id) REFERENCES transfers(id)
);

CREATE INDEX IF NOT EXISTS idx_transfers_status ON transfers(status);
CREATE INDEX IF NOT EXISTS idx_transfers_device ON transfers(device_id);
CREATE INDEX IF NOT EXISTS idx_sessions_token ON sessions(token);
CREATE INDEX IF NOT EXISTS idx_stored_files_path ON stored_files(stored_path);
"""


class Database:
    """Thread-safe wrapper around a SQLite connection for AirLink."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._conn: Optional[sqlite3.Connection] = None
        self._lock = threading.RLock()

    def connect(self) -> None:
        """Open the database and apply the schema."""
        with self._lock:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(
                str(self.db_path), check_same_thread=False, timeout=10.0
            )
            self._conn.row_factory = sqlite3.Row
            self._conn.executescript(SCHEMA)
            # Migration for older databases missing the ip_address column.
            try:
                cols = [r[1] for r in self._conn.execute("PRAGMA table_info(devices)").fetchall()]
                if "ip_address" not in cols:
                    self._conn.execute("ALTER TABLE devices ADD COLUMN ip_address TEXT")
            except sqlite3.Error:
                pass
            self._conn.commit()

    def close(self) -> None:
        """Close the database connection."""
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None

    def _require_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("Database is not connected")
        return self._conn

    @contextmanager
    def cursor(self) -> Iterator[sqlite3.Cursor]:
        """Yield a cursor for a write operation; commit on success, rollback on error."""
        with self._lock:
            conn = self._require_conn()
            cur = conn.cursor()
            try:
                yield cur
                if conn.in_transaction:
                    conn.commit()
            except Exception:
                if conn.in_transaction:
                    conn.rollback()
                raise
            finally:
                cur.close()

    def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self.cursor() as cur:
            cur.execute(sql, params)
            return cur

    def executemany(self, sql: str, params: list) -> None:
        with self.cursor() as cur:
            cur.executemany(sql, params)

    def fetchone(self, sql: str, params: tuple = ()) -> Optional[sqlite3.Row]:
        """Run a read query without starting or committing a transaction."""
        with self._lock:
            conn = self._require_conn()
            cur = conn.cursor()
            try:
                cur.execute(sql, params)
                return cur.fetchone()
            finally:
                cur.close()

    def fetchall(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        """Run a read query without starting or committing a transaction."""
        with self._lock:
            conn = self._require_conn()
            cur = conn.cursor()
            try:
                cur.execute(sql, params)
                return cur.fetchall()
            finally:
                cur.close()
