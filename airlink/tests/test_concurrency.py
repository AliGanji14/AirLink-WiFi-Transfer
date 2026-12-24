"""Regression tests: concurrent database and API access.

Reproduces the crash where a shared SQLite connection was hit from multiple
threads at once (`SystemError: error return without exception set` /
`cannot commit - no transaction is active`) and verifies it is fixed.
"""

from __future__ import annotations

import concurrent.futures
import threading
from pathlib import Path

from fastapi.testclient import TestClient

from airlink.backend.database import Database


def test_database_concurrent_reads_and_writes(tmp_path: Path):
    db = Database(tmp_path / "stress.db")
    db.connect()
    try:
        db.execute(
            "INSERT INTO devices (name, device_type, last_seen, created_at) VALUES (?, ?, ?, ?)",
            ("iPhone", "iphone", "now", "now"),
        )
        errors: list[str] = []

        def worker(worker_id: int) -> None:
            try:
                for i in range(150):
                    db.fetchone("SELECT * FROM devices LIMIT 1")
                    db.fetchall("SELECT * FROM devices")
                    db.execute(
                        "UPDATE devices SET last_seen = ? WHERE id = 1",
                        (f"w{worker_id}-{i}",),
                    )
            except Exception as exc:  # pragma: no cover - failure path
                errors.append(f"{type(exc).__name__}: {exc}")

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert errors == []
    finally:
        db.close()


def test_database_fetch_does_not_require_transaction(tmp_path: Path):
    """Reads must never call commit (crashed on Python builds that reject it)."""
    db = Database(tmp_path / "read.db")
    db.connect()
    try:
        db.execute(
            "INSERT INTO devices (name, device_type, last_seen, created_at) VALUES (?, ?, ?, ?)",
            ("iPhone", "iphone", "now", "now"),
        )
        for _ in range(50):
            row = db.fetchone("SELECT * FROM devices LIMIT 1")
            assert row is not None
            rows = db.fetchall("SELECT * FROM devices")
            assert len(rows) == 1
    finally:
        db.close()


def test_api_concurrent_authenticated_requests(client: TestClient, paired_token: str):
    """Many parallel authenticated calls trigger verify_session_token + record_seen."""
    headers = {"Authorization": f"Bearer {paired_token}"}
    errors: list[str] = []

    def call(i: int) -> None:
        try:
            for _ in range(8):
                r1 = client.get("/api/devices/me", headers=headers)
                assert r1.status_code == 200, r1.text
                r2 = client.get("/api/files", headers=headers)
                assert r2.status_code == 200, r2.text
        except Exception as exc:  # pragma: no cover - failure path
            errors.append(f"{type(exc).__name__}: {exc}")

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        list(pool.map(call, range(10)))

    assert errors == []


def test_api_concurrent_transfer_history(client: TestClient, paired_token: str):
    headers = {"Authorization": f"Bearer {paired_token}"}
    errors: list[str] = []

    def call(i: int) -> None:
        try:
            for _ in range(5):
                r = client.get("/api/transfers/history?limit=10", headers=headers)
                assert r.status_code == 200, r.text
        except Exception as exc:  # pragma: no cover
            errors.append(f"{type(exc).__name__}: {exc}")

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(call, range(8)))

    assert errors == []
