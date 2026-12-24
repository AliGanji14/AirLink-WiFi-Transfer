"""Unit tests: network, storage, transfer engine, auth primitives."""

from __future__ import annotations

import hashlib
import threading
from pathlib import Path

import pytest

from airlink.backend.network import get_lan_ipv4, is_port_available, is_private_ipv4
from airlink.backend.storage import StorageError, StorageManager
from airlink.backend.transfer import TransferError, TransferEngine
from airlink.config import AppConfig


# --------------------------------------------------------------------------- #
# Network manager
# --------------------------------------------------------------------------- #
def test_lan_ip_detected():
    ip = get_lan_ipv4()
    assert ip and ip != ""
    assert ip.count(".") == 3 or ip == "127.0.0.1"


def test_is_private_ipv4():
    assert is_private_ipv4("192.168.1.5")
    assert is_private_ipv4("10.0.0.2")
    assert is_private_ipv4("172.16.3.4")
    assert is_private_ipv4("127.0.0.1")
    assert not is_private_ipv4("8.8.8.8")


def test_port_availability():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.listen(1)
    # The bound port is occupied.
    assert not is_port_available("127.0.0.1", port)
    s.close()
    # After close it should be free (eventually).
    assert is_port_available("127.0.0.1", port)


# --------------------------------------------------------------------------- #
# Storage manager
# --------------------------------------------------------------------------- #
@pytest.fixture()
def storage(config: AppConfig) -> StorageManager:
    return StorageManager(config)


def test_sanitize_filename_removes_traversal(storage: StorageManager):
    assert storage.sanitize_filename("../../etc/passwd") == "passwd"
    assert storage.sanitize_filename("..\\..\\windows\\system32\\evil.dll") == "evil.dll"
    assert storage.sanitize_filename("C:\\Users\\victim\\secret.txt") == "secret.txt"
    assert storage.sanitize_filename("normal_photo.JPG") == "normal_photo.JPG"
    assert storage.sanitize_filename("") == "unnamed_file"
    assert storage.sanitize_filename("...") == "unnamed_file"


def test_sanitize_relative_path_blocks_traversal(storage: StorageManager):
    assert storage.sanitize_relative_path("a/b/c.txt") == "a/b/c.txt"
    assert storage.sanitize_relative_path("../../etc/passwd") == "etc/passwd"
    assert storage.sanitize_relative_path("a/../../b.txt") == "a/b.txt"
    assert storage.sanitize_relative_path("..") == "unnamed_file"


def test_safe_path_rejects_escape(storage: StorageManager, tmp_path: Path):
    with pytest.raises(StorageError):
        storage.safe_storage_path("../outside.txt")


def test_unique_storage_path_handles_collision(storage: StorageManager):
    p1 = storage.unique_storage_path("folder/photo.jpg")
    p1.parent.mkdir(parents=True, exist_ok=True)
    p1.write_bytes(b"x")
    p2 = storage.unique_storage_path("folder/photo.jpg")
    assert p2.name == "photo (1).jpg"
    p2.write_bytes(b"y")
    p3 = storage.unique_storage_path("folder/photo.jpg")
    assert p3.name == "photo (2).jpg"


def test_capacity_check(storage: StorageManager):
    assert storage.has_capacity(1024)
    huge = 10 ** 30
    assert not storage.has_capacity(huge)


def test_commit_temp_upload_moves_and_hashes(storage: StorageManager):
    temp = storage.safe_temp_path("sess1", "hello.txt")
    temp.parent.mkdir(parents=True, exist_ok=True)
    temp.write_bytes(b"hello airlink")
    stored = storage.commit_temp_upload(temp, "hello.txt")
    assert stored.filename == "hello.txt"
    assert stored.size == 13
    assert stored.sha256 == hashlib.sha256(b"hello airlink").hexdigest()
    assert not temp.exists()
    assert (storage.storage_root / "hello.txt").exists()


# --------------------------------------------------------------------------- #
# Transfer engine
# --------------------------------------------------------------------------- #
@pytest.fixture()
def engine(config: AppConfig, storage: StorageManager) -> TransferEngine:
    return TransferEngine(config, storage)


def test_chunked_upload_out_of_order(engine: TransferEngine):
    data = bytes(range(256)) * 4096  # 1 MiB
    chunk_size = 256 * 1024
    upload = engine.initiate_upload("sessA", "video.mov", len(data), chunk_size)
    assert upload.total_size == len(data)

    # Write chunks in reverse order to prove offset placement works.
    indices = list(range(4))
    for i in reversed(indices):
        start = i * chunk_size
        engine.write_chunk("sessA", i, data[start:start + chunk_size])

    result = engine.complete_upload("sessA")
    assert result["status"] == "completed"
    assert result["size"] == len(data)
    assert result["sha256"] == hashlib.sha256(data).hexdigest()
    stored = engine.storage.safe_storage_path(result["stored_path"])
    assert stored.read_bytes() == data


def test_upload_resume_after_partial(engine: TransferEngine):
    data = bytes(1024) * 300  # 300 KiB
    chunk_size = 100 * 1024
    engine.initiate_upload("sessB", "file.bin", len(data), chunk_size)
    engine.write_chunk("sessB", 0, data[:chunk_size])
    # Simulate re-initiation (client retry) — same id resumes.
    resumed = engine.initiate_upload("sessB", "file.bin", len(data), chunk_size)
    assert 0 in resumed.received_chunks
    engine.write_chunk("sessB", 1, data[chunk_size:2 * chunk_size])
    engine.write_chunk("sessB", 2, data[2 * chunk_size:])
    result = engine.complete_upload("sessB")
    assert result["sha256"] == hashlib.sha256(data).hexdigest()


def test_upload_incomplete_rejected(engine: TransferEngine):
    data = bytes(1024) * 200
    engine.initiate_upload("sessC", "file.bin", len(data), 100 * 1024)
    engine.write_chunk("sessC", 0, data[:100 * 1024])
    with pytest.raises(TransferError):
        engine.complete_upload("sessC")


def test_upload_sha_mismatch_rejected(engine: TransferEngine):
    data = b"exactly one chunk of data"
    engine.initiate_upload("sessD", "file.bin", len(data), 1024 * 1024)
    engine.write_chunk("sessD", 0, data)
    with pytest.raises(TransferError, match="SHA-256"):
        engine.complete_upload("sessD", expected_sha256="0" * 64)


def test_upload_cancel_cleans_temp(engine: TransferEngine):
    engine.initiate_upload("sessE", "file.bin", 5000, 1024)
    engine.cancel_upload("sessE")
    assert engine.get_upload_session("sessE") is None
    assert not engine.storage.safe_temp_path("sessE").exists()


def test_upload_invalid_params(engine: TransferEngine):
    with pytest.raises(TransferError):
        engine.initiate_upload("bad id with spaces", "f.bin", 100)
    with pytest.raises(TransferError):
        engine.initiate_upload("sessF", "f.bin", 0)
    with pytest.raises(TransferError):
        engine.initiate_upload("sessG", "f.bin", 10 ** 12 * 100)  # > max


def test_concurrent_uploads_thread_safe(engine: TransferEngine):
    data = bytes(1024) * 512
    chunk = 128 * 1024
    engine.initiate_upload("sessH", "conc.bin", len(data), chunk)
    errors = []

    def worker(idx: int) -> None:
        try:
            start = idx * chunk
            engine.write_chunk("sessH", idx, data[start:start + chunk])
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    result = engine.complete_upload("sessH")
    assert result["sha256"] == hashlib.sha256(data).hexdigest()


def test_download_range_streaming(engine: TransferEngine):
    data = bytes(range(256)) * 300
    engine.initiate_upload("sessI", "song.mp3", len(data), 1024 * 1024)
    engine.write_chunk("sessI", 0, data)
    engine.complete_upload("sessI")

    got = bytearray()
    for chunk in engine.iter_download("song.mp3", chunk_size=1000, start_byte=10, end_byte=500):
        got += chunk
    assert bytes(got) == data[10:501]

    got2 = bytearray()
    for chunk in engine.iter_download("song.mp3"):
        got2 += chunk
    assert bytes(got2) == data


def test_download_missing_file(engine: TransferEngine):
    with pytest.raises(TransferError):
        list(engine.iter_download("nope/missing.bin"))


def test_progress_events_emitted(engine: TransferEngine):
    events = []
    engine.set_progress_callback(events.append)
    data = bytes(1024) * 300
    engine.initiate_upload("sessJ", "prog.bin", len(data), 100 * 1024)
    for i in range(3):
        engine.write_chunk("sessJ", i, data[i * 100 * 1024:(i + 1) * 100 * 1024])
    assert len(events) >= 3
    last = events[-1]
    assert last.percent == 100.0
    assert last.status == "active"
    engine.complete_upload("sessJ")
    assert events[-1].status == "completed"
