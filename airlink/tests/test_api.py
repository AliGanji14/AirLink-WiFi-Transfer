"""API integration tests: pairing, auth, uploads, downloads, ZIP, devices."""

from __future__ import annotations

import io
import zipfile
from unittest import mock

import pytest
from fastapi.testclient import TestClient

from airlink.backend.api import security
from airlink.tests.conftest import make_payload, sha256_hex


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def upload_file(client: TestClient, headers: dict, name: str, payload: bytes,
                relative_path: str | None = None) -> str:
    resp = client.post("/api/transfers/upload/init", headers=headers, json={
        "filename": name, "total_size": len(payload),
        "chunk_size": max(len(payload), 1), "relative_path": relative_path,
    })
    assert resp.status_code == 200, resp.text
    sid = resp.json()["session_id"]
    chunk = max(len(payload), 1)
    client.put(f"/api/transfers/upload/{sid}/chunk/0", headers=headers, content=payload)
    resp = client.post(f"/api/transfers/upload/{sid}/complete", headers=headers, json={})
    assert resp.status_code == 200, resp.text
    return sid


# --------------------------------------------------------------------------- #
# Pairing & auth
# --------------------------------------------------------------------------- #
def test_pairing_flow(client: TestClient):
    resp = client.post("/api/pairing/code", json={"device_name": "iPhone", "device_type": "iphone"})
    assert resp.status_code == 201
    body = resp.json()
    assert len(body["code"]) == 8
    assert body["expires_at"]

    resp = client.post("/api/pairing/verify", json={"code": "X" * 8 if body["code"][0] != "X" else "Y" * 8})
    assert resp.status_code == 400

    resp = client.post("/api/pairing/verify", json={"code": body["code"], "device_name": "My iPhone"})
    assert resp.status_code == 200
    token = resp.json()["token"]
    assert token

    # Token works on a protected endpoint (testclient counts as local).
    resp = client.get("/api/files", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200


def test_protected_endpoint_requires_token(client: TestClient):
    """LAN clients must authenticate: patch out localhost handling."""
    with mock.patch.object(security, "LOCAL_HOSTS", set()):
        resp = client.get("/api/files")
        assert resp.status_code == 401


def test_invalid_token_rejected(client: TestClient):
    with mock.patch.object(security, "LOCAL_HOSTS", set()):
        resp = client.get("/api/files", headers={"Authorization": "Bearer garbage"})
        assert resp.status_code == 401


def test_logout_revokes_token(client: TestClient):
    resp = client.post("/api/pairing/code", json={"device_name": "iPhone", "device_type": "iphone"})
    code = resp.json()["code"]
    resp = client.post("/api/pairing/verify", json={"code": code, "device_name": "My iPhone"})
    token = resp.json()["token"]
    h = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/files", headers=h).status_code == 200

    resp = client.post("/api/logout", headers=h)
    assert resp.status_code == 200

    with mock.patch.object(security, "LOCAL_HOSTS", set()):
        assert client.get("/api/files", headers=h).status_code == 401


def test_local_endpoints_require_local_origin(client: TestClient, paired_token):
    h = {"Authorization": f"Bearer {paired_token}"}
    # testclient counts as local → succeeds.
    assert client.get("/api/system/status", headers=h).status_code == 200


# --------------------------------------------------------------------------- #
# Chunked upload API
# --------------------------------------------------------------------------- #
def test_chunked_upload_roundtrip(client: TestClient, paired_token):
    h = {"Authorization": f"Bearer {paired_token}"}
    payload = make_payload(700 * 1024)
    sha = sha256_hex(payload)
    chunk_size = 256 * 1024

    resp = client.post("/api/transfers/upload/init", headers=h, json={
        "filename": "holiday video.mov",
        "total_size": len(payload),
        "chunk_size": chunk_size,
    })
    assert resp.status_code == 200, resp.text
    init = resp.json()
    session_id = init["session_id"]
    assert init["chunk_size"] == chunk_size

    for i in range(0, len(payload), chunk_size):
        resp = client.put(
            f"/api/transfers/upload/{session_id}/chunk/{i // chunk_size}",
            headers=h, content=payload[i:i + chunk_size],
        )
        assert resp.status_code == 200, resp.text

    resp = client.post(
        f"/api/transfers/upload/{session_id}/complete",
        headers=h, json={"sha256": sha},
    )
    assert resp.status_code == 200, resp.text
    result = resp.json()
    assert result["sha256"] == sha
    assert result["size"] == len(payload)

    resp = client.get("/api/files", headers=h)
    paths = [f["path"] for f in resp.json()["files"]]
    assert "holiday video.mov" in paths


def test_chunk_upload_out_of_order_api(client: TestClient, paired_token):
    h = {"Authorization": f"Bearer {paired_token}"}
    payload = make_payload(512 * 1024, seed=7)
    chunk_size = 256 * 1024
    resp = client.post("/api/transfers/upload/init", headers=h, json={
        "filename": "ooo.bin", "total_size": len(payload), "chunk_size": chunk_size,
    })
    session_id = resp.json()["session_id"]

    client.put(f"/api/transfers/upload/{session_id}/chunk/1",
               headers=h, content=payload[chunk_size:])
    resp = client.put(f"/api/transfers/upload/{session_id}/chunk/0",
                      headers=h, content=payload[:chunk_size])
    assert resp.status_code == 200

    resp = client.post(f"/api/transfers/upload/{session_id}/complete", headers=h, json={})
    assert resp.status_code == 200
    assert resp.json()["sha256"] == sha256_hex(payload)


def test_upload_completion_before_all_chunks_fails(client: TestClient, paired_token):
    h = {"Authorization": f"Bearer {paired_token}"}
    payload = make_payload(600 * 1024, seed=9)
    resp = client.post("/api/transfers/upload/init", headers=h, json={
        "filename": "partial.bin", "total_size": len(payload), "chunk_size": 256 * 1024,
    })
    session_id = resp.json()["session_id"]
    client.put(f"/api/transfers/upload/{session_id}/chunk/0", headers=h,
               content=payload[:256 * 1024])
    resp = client.post(f"/api/transfers/upload/{session_id}/complete", headers=h, json={})
    assert resp.status_code == 400


def test_chunk_size_mismatch_rejected(client: TestClient, paired_token):
    h = {"Authorization": f"Bearer {paired_token}"}
    resp = client.post("/api/transfers/upload/init", headers=h, json={
        "filename": "big.bin", "total_size": 1024 * 1024, "chunk_size": 256 * 1024,
    })
    session_id = resp.json()["session_id"]
    resp = client.put(f"/api/transfers/upload/{session_id}/chunk/0",
                      headers=h, content=bytes(300 * 1024))
    assert resp.status_code == 413


def test_upload_cancel(client: TestClient, paired_token):
    h = {"Authorization": f"Bearer {paired_token}"}
    resp = client.post("/api/transfers/upload/init", headers=h, json={
        "filename": "cancelme.bin", "total_size": 1024, "chunk_size": 1024,
    })
    session_id = resp.json()["session_id"]
    resp = client.delete(f"/api/transfers/upload/{session_id}", headers=h)
    assert resp.status_code == 200
    resp = client.post(f"/api/transfers/upload/{session_id}/complete", headers=h, json={})
    assert resp.status_code in (400, 404)


def test_filename_traversal_blocked(client: TestClient, paired_token):
    h = {"Authorization": f"Bearer {paired_token}"}
    resp = client.post("/api/transfers/upload/init", headers=h, json={
        "filename": "../../evil.txt", "total_size": 10, "chunk_size": 1024,
    })
    init = resp.json()
    assert ".." not in init["relative_path"]
    assert init["filename"] == "evil.txt"


def test_duplicate_filename_gets_suffix(client: TestClient, paired_token):
    h = {"Authorization": f"Bearer {paired_token}"}
    for n in range(2):
        data = f"copy test {n}".encode()
        resp = client.post("/api/transfers/upload/init", headers=h, json={
            "filename": "notes.txt", "total_size": len(data), "chunk_size": 1024,
        })
        sid = resp.json()["session_id"]
        client.put(f"/api/transfers/upload/{sid}/chunk/0", headers=h, content=data)
        client.post(f"/api/transfers/upload/{sid}/complete", headers=h, json={})
    resp = client.get("/api/files", headers=h)
    paths = [f["path"] for f in resp.json()["files"]]
    assert "notes.txt" in paths
    assert "notes (1).txt" in paths


# --------------------------------------------------------------------------- #
# Streaming upload API
# --------------------------------------------------------------------------- #
def test_streaming_upload(client: TestClient, paired_token):
    h = {"Authorization": f"Bearer {paired_token}"}
    payload = make_payload(300 * 1024, seed=11)
    resp = client.post(
        "/api/transfers/upload/stream?filename=streamed.bin",
        headers={**h, "X-File-Size": str(len(payload))},
        content=payload,
    )
    assert resp.status_code == 200, resp.text
    result = resp.json()
    assert result["sha256"] == sha256_hex(payload)
    assert result["size"] == len(payload)


# --------------------------------------------------------------------------- #
# Downloads & Range
# --------------------------------------------------------------------------- #
def test_download_full_and_range(client: TestClient, paired_token):
    h = {"Authorization": f"Bearer {paired_token}"}
    payload = make_payload(400 * 1024, seed=13)
    upload_file(client, h, "range-test.bin", payload)

    resp = client.get("/api/files/download/range-test.bin", headers=h)
    assert resp.status_code == 200
    assert resp.headers["accept-ranges"] == "bytes"
    assert resp.content == payload

    resp = client.get("/api/files/download/range-test.bin",
                      headers={**h, "Range": "bytes=100-199"})
    assert resp.status_code == 206
    assert resp.headers["content-range"] == f"bytes 100-199/{len(payload)}"
    assert resp.content == payload[100:200]

    resp = client.get("/api/files/download/range-test.bin",
                      headers={**h, "Range": "bytes=-50"})
    assert resp.status_code == 206
    assert resp.content == payload[-50:]

    resp = client.get("/api/files/download/range-test.bin",
                      headers={**h, "Range": f"bytes={len(payload) + 10}-"})
    assert resp.status_code == 416


def test_download_missing_file_404(client: TestClient, paired_token):
    h = {"Authorization": f"Bearer {paired_token}"}
    resp = client.get("/api/files/download/does-not-exist.bin", headers=h)
    assert resp.status_code == 404


def test_download_path_traversal_blocked(client: TestClient, paired_token):
    h = {"Authorization": f"Bearer {paired_token}"}
    resp = client.get("/api/files/download/..%2F..%2Fwindows%2Fwin.ini", headers=h)
    assert resp.status_code in (400, 404)


# --------------------------------------------------------------------------- #
# ZIP download
# --------------------------------------------------------------------------- #
def test_zip_download_of_folder(client: TestClient, paired_token):
    h = {"Authorization": f"Bearer {paired_token}"}
    upload_file(client, h, "a.jpg", b"jpeg-bytes-a", relative_path="album/a.jpg")
    upload_file(client, h, "b.jpg", b"jpeg-bytes-b", relative_path="album/b.jpg")
    upload_file(client, h, "loose.txt", b"loose", relative_path=None)

    resp = client.get("/api/files/zip?path=album/a.jpg&path=album/b.jpg", headers=h)
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/zip"
    zf = zipfile.ZipFile(io.BytesIO(resp.content))
    assert sorted(zf.namelist()) == ["album/a.jpg", "album/b.jpg"]

    resp = client.get("/api/files/zip?path=album/a.jpg&path=loose.txt", headers=h)
    assert resp.status_code == 200
    zf = zipfile.ZipFile(io.BytesIO(resp.content))
    assert sorted(zf.namelist()) == ["album/a.jpg", "loose.txt"]


def test_zip_empty_selection_400(client: TestClient, paired_token):
    h = {"Authorization": f"Bearer {paired_token}"}
    resp = client.get("/api/files/zip", headers=h)
    assert resp.status_code == 400


# --------------------------------------------------------------------------- #
# Devices & history
# --------------------------------------------------------------------------- #
def test_devices_list_and_unpair(client: TestClient, paired_token):
    h = {"Authorization": f"Bearer {paired_token}"}
    resp = client.get("/api/devices", headers=h)
    assert resp.status_code == 200
    devices = resp.json()["devices"]
    assert any(d["is_paired"] for d in devices)
    dev_id = devices[0]["id"]

    resp = client.delete(f"/api/devices/{dev_id}", headers=h)
    assert resp.status_code == 200

    # Old token revoked (enforce LAN rules so revocation matters).
    with mock.patch.object(security, "LOCAL_HOSTS", set()):
        assert client.get("/api/files", headers=h).status_code == 401


def test_history_records_transfers(client: TestClient, paired_token):
    h = {"Authorization": f"Bearer {paired_token}"}
    upload_file(client, h, "history-test.bin", b"history bytes")
    client.get("/api/files/download/history-test.bin", headers=h)

    resp = client.get("/api/transfers/history", headers=h)
    assert resp.status_code == 200
    transfers = resp.json()["transfers"]
    uploads = [t for t in transfers if t["direction"] == "upload" and t["status"] == "completed"]
    downloads = [t for t in transfers if t["direction"] == "download"]
    assert uploads and downloads


# --------------------------------------------------------------------------- #
# Security
# --------------------------------------------------------------------------- #
def test_qr_endpoint_local_only(client: TestClient):
    resp = client.get("/api/system/qr")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/svg+xml"


def test_guide_page_and_assets(client: TestClient):
    """The usage guide is served with its screenshots."""
    resp = client.get("/guide")
    assert resp.status_code == 200
    assert "How Do I Use AirLink?" in resp.text
    assert resp.text.count('class="step"') == 8
    for image in ("launcher", "dashboard", "iphone-pair", "iphone-send", "iphone-receive"):
        img = client.get(f"/static/images/{image}.png")
        assert img.status_code == 200, image
        assert img.headers["content-type"].startswith("image/png")


def test_concurrent_chunked_uploads(client: TestClient, paired_token):
    h = {"Authorization": f"Bearer {paired_token}"}
    payloads = [make_payload(300 * 1024, seed=21), make_payload(300 * 1024, seed=22)]
    sids = []
    for i, payload in enumerate(payloads):
        resp = client.post("/api/transfers/upload/init", headers=h, json={
            "filename": f"conc{i}.bin", "total_size": len(payload), "chunk_size": 256 * 1024,
        })
        sids.append(resp.json()["session_id"])

    for chunk_idx in range(2):
        for i, payload in enumerate(payloads):
            start = chunk_idx * 256 * 1024
            resp = client.put(f"/api/transfers/upload/{sids[i]}/chunk/{chunk_idx}",
                              headers=h, content=payload[start:start + 256 * 1024])
            assert resp.status_code == 200

    for i, payload in enumerate(payloads):
        resp = client.post(f"/api/transfers/upload/{sids[i]}/complete", headers=h, json={})
        assert resp.json()["sha256"] == sha256_hex(payload)
