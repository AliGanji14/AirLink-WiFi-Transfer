"""Shared pytest fixtures for AirLink tests."""

from __future__ import annotations

import hashlib
import os
import socket
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from airlink.config import AppConfig
from airlink.backend.app import create_app


@pytest.fixture()
def config(tmp_path: Path) -> AppConfig:
    """Isolated per-test configuration (own storage + database)."""
    cfg = AppConfig(
        port=18901,
        storage_path=tmp_path / "storage",
        db_path=tmp_path / "test.db",
    )
    # Small chunk size so multi-chunk uploads are exercised.
    cfg.default_chunk_size = 256 * 1024
    return cfg


@pytest.fixture()
def client(config: AppConfig):
    """TestClient with a fresh AirLink app."""
    app = create_app(config)
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def paired_token(client: TestClient) -> str:
    """Create a pairing code, verify it, and return the session token."""
    resp = client.post("/api/pairing/code", json={"device_name": "Test iPhone", "device_type": "iphone"})
    assert resp.status_code == 201, resp.text
    code = resp.json()["code"]
    resp = client.post("/api/pairing/verify", json={"code": code, "device_name": "Test iPhone"})
    assert resp.status_code == 200, resp.text
    return resp.json()["token"]


@pytest.fixture()
def auth_headers(paired_token: str) -> dict:
    return {"Authorization": f"Bearer {paired_token}"}


def make_payload(size: int, seed: int = 42) -> bytes:
    """Deterministic pseudo-random bytes of the requested size."""
    import random
    rng = random.Random(seed)
    buf = bytearray(rng.randbytes(min(size, 1 << 20)))
    while len(buf) < size:
        buf += buf[: min(size - len(buf), len(buf))]
    return bytes(buf[:size])


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
