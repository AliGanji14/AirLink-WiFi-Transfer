"""Transfer engine: chunked/resumable uploads, streaming, downloads.

Design:
- Uploads are split into chunks stored at fixed offsets in a temp file, so
  chunks may arrive out of order and an interrupted upload can be resumed.
- Chunk metadata is persisted in SQLite so resume survives a server restart.
- Large files are never loaded into memory: chunks cap in-memory buffers and
  downloads are streamed in chunks.
- SHA-256 is computed from the final file on disk at completion time and is
  compared with the client-provided digest when present.
- Progress events flow through a callback (wired to WebSocket broadcasts).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator, Optional

from ..config import AppConfig
from .database import Database
from .storage import StorageManager, StorageError

SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class TransferError(Exception):
    """Raised when a transfer operation fails."""


@dataclass
class TransferProgress:
    """Snapshot of transfer progress at a point in time."""

    transfer_id: str
    direction: str  # 'upload' or 'download'
    filename: str
    total_size: int
    bytes_transferred: int
    percent: float
    speed_bps: float
    eta_seconds: Optional[float]
    status: str  # 'pending','active','completed','failed','cancelled'
    error: Optional[str] = None
    sha256: Optional[str] = None


@dataclass
class UploadSession:
    """In-memory state for an active chunked upload."""

    session_id: str
    filename: str
    relative_path: str
    total_size: int
    chunk_size: int
    temp_path: Path
    device_id: Optional[int]
    received_chunks: set[int] = field(default_factory=set)
    received_bytes: int = 0
    started_at: float = field(default_factory=time.time)
    last_progress_at: float = field(default_factory=time.time)
    last_progress_bytes: int = 0
    cancelled: bool = False
    completed: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)


class TransferEngine:
    """Orchestrates resumable uploads and streaming downloads."""

    def __init__(
        self, config: AppConfig, storage: StorageManager, db: Optional[Database] = None
    ) -> None:
        self.config = config
        self.storage = storage
        self.db = db
        self._uploads: dict[str, UploadSession] = {}
        self._uploads_lock = threading.Lock()
        self._progress_callback: Optional[Callable[[TransferProgress], None]] = None
        self._recover_sessions()

    # ------------------------------------------------------------------ #
    # Progress callback
    # ------------------------------------------------------------------ #
    def set_progress_callback(
        self, callback: Optional[Callable[[TransferProgress], None]]
    ) -> None:
        self._progress_callback = callback

    def _emit(self, progress: TransferProgress) -> None:
        if self._progress_callback is not None:
            try:
                self._progress_callback(progress)
            except Exception:
                pass

    # ------------------------------------------------------------------ #
    # Session recovery after restart
    # ------------------------------------------------------------------ #
    def _recover_sessions(self) -> None:
        """Reload active upload sessions from the database on startup."""
        if self.db is None:
            return
        try:
            rows = self.db.fetchall(
                "SELECT * FROM upload_sessions WHERE status = 'active'"
            )
        except Exception:
            return
        for row in rows:
            temp_path = Path(row["temp_path"])
            if not temp_path.exists():
                self.db.execute(
                    "UPDATE upload_sessions SET status = 'expired' WHERE session_id = ?",
                    (row["session_id"],),
                )
                continue
            try:
                received = set(json.loads(row["received_chunks"] or "[]"))
            except json.JSONDecodeError:
                received = set()
            received_bytes = min(
                max((c + 1) * row["chunk_size"] for c in received), row["total_size"]
            ) if received else 0
            session = UploadSession(
                session_id=row["session_id"],
                filename=row["filename"],
                relative_path=row["relative_path"],
                total_size=row["total_size"],
                chunk_size=row["chunk_size"],
                temp_path=temp_path,
                device_id=row["device_id"],
                received_chunks=received,
                received_bytes=received_bytes,
            )
            with self._uploads_lock:
                self._uploads[session.session_id] = session

    def _persist_session(self, upload: UploadSession) -> None:
        if self.db is None:
            return
        now = datetime.now(timezone.utc).isoformat()
        self.db.execute(
            "INSERT INTO upload_sessions "
            "(session_id, device_id, filename, relative_path, total_size, chunk_size, "
            " received_chunks, temp_path, status, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?) "
            "ON CONFLICT(session_id) DO UPDATE SET "
            " received_chunks = excluded.received_chunks, updated_at = excluded.updated_at",
            (
                upload.session_id,
                upload.device_id,
                upload.filename,
                upload.relative_path,
                upload.total_size,
                upload.chunk_size,
                json.dumps(sorted(upload.received_chunks)),
                str(upload.temp_path),
                now,
                now,
            ),
        )

    def _mark_session_status(self, session_id: str, status: str) -> None:
        if self.db is None:
            return
        try:
            self.db.execute(
                "UPDATE upload_sessions SET status = ?, updated_at = ? WHERE session_id = ?",
                (status, datetime.now(timezone.utc).isoformat(), session_id),
            )
        except Exception:
            pass

    # ------------------------------------------------------------------ #
    # Upload: initiate / resume
    # ------------------------------------------------------------------ #
    def initiate_upload(
        self,
        session_id: str,
        filename: str,
        total_size: int,
        chunk_size: Optional[int] = None,
        relative_path: Optional[str] = None,
        device_id: Optional[int] = None,
    ) -> UploadSession:
        """Create or resume a chunked upload session."""
        if not SESSION_ID_RE.match(session_id):
            raise TransferError("Invalid upload session id")
        if total_size <= 0:
            raise TransferError("Invalid total size")
        if total_size > self.config.max_file_size_bytes:
            raise TransferError("File exceeds maximum allowed size")
        chunk_size = chunk_size or self.config.default_chunk_size
        if chunk_size <= 0 or chunk_size > 64 * 1024 * 1024:
            raise TransferError("Invalid chunk size")

        safe_name = self.storage.sanitize_filename(filename)
        safe_rel = self.storage.sanitize_relative_path(relative_path or safe_name)

        with self._uploads_lock:
            existing = self._uploads.get(session_id)
        if existing is not None:
            if existing.total_size != total_size or existing.filename != safe_name:
                raise TransferError("Upload session id already in use with different file")
            return existing

        # Check for a persisted session from before a restart.
        if self.db is not None:
            row = self.db.fetchone(
                "SELECT * FROM upload_sessions WHERE session_id = ? AND status = 'active'",
                (session_id,),
            )
            if row and Path(row["temp_path"]).exists():
                try:
                    received = set(json.loads(row["received_chunks"] or "[]"))
                except json.JSONDecodeError:
                    received = set()
                upload = UploadSession(
                    session_id=session_id,
                    filename=row["filename"],
                    relative_path=row["relative_path"],
                    total_size=row["total_size"],
                    chunk_size=row["chunk_size"],
                    temp_path=Path(row["temp_path"]),
                    device_id=row["device_id"],
                    received_chunks=received,
                    received_bytes=min(
                        max((c + 1) * row["chunk_size"] for c in received), row["total_size"]
                    ) if received else 0,
                )
                with self._uploads_lock:
                    self._uploads[session_id] = upload
                return upload

        if not self.storage.has_capacity(total_size):
            raise TransferError("Insufficient storage capacity")

        temp_path = self.storage.safe_temp_path(session_id, safe_name)
        temp_path.parent.mkdir(parents=True, exist_ok=True)

        upload = UploadSession(
            session_id=session_id,
            filename=safe_name,
            relative_path=safe_rel,
            total_size=total_size,
            chunk_size=chunk_size,
            temp_path=temp_path,
            device_id=device_id,
        )
        with self._uploads_lock:
            self._uploads[session_id] = upload
        self._persist_session(upload)
        return upload

    def get_upload_session(self, session_id: str) -> Optional[UploadSession]:
        with self._uploads_lock:
            return self._uploads.get(session_id)

    # ------------------------------------------------------------------ #
    # Upload: write a chunk
    # ------------------------------------------------------------------ #
    def write_chunk(
        self, session_id: str, chunk_index: int, data: bytes
    ) -> TransferProgress:
        """Write one chunk to the temp file at its offset (out-of-order safe)."""
        upload = self.get_upload_session(session_id)
        if upload is None:
            raise TransferError(f"Unknown upload session: {session_id}")
        if upload.cancelled or upload.completed:
            raise TransferError("Upload session is not active")
        if chunk_index < 0:
            raise TransferError("Invalid chunk index")
        if len(data) == 0:
            raise TransferError("Empty chunk")

        offset = chunk_index * upload.chunk_size
        if offset >= upload.total_size:
            raise TransferError("Chunk index out of range")
        if offset + len(data) > upload.total_size:
            raise TransferError("Chunk exceeds declared total size")

        now = time.time()
        with upload.lock:
            if chunk_index in upload.received_chunks:
                progress = self._build_progress(upload, now)
                self._emit(progress)
                return progress

            mode = "r+b" if upload.temp_path.exists() else "w+b"
            with open(upload.temp_path, mode) as f:
                f.seek(offset)
                f.write(data)
                f.flush()
                os.fsync(f.fileno())

            upload.received_chunks.add(chunk_index)
            upload.received_bytes = min(
                upload.total_size,
                upload.received_bytes + len(data),
            )

        self._persist_session(upload)
        progress = self._build_progress(upload, now)
        self._emit(progress)
        return progress

    # ------------------------------------------------------------------ #
    # Upload: complete / commit
    # ------------------------------------------------------------------ #
    def complete_upload(
        self, session_id: str, expected_sha256: Optional[str] = None
    ) -> dict:
        """Finalize an upload: verify completeness and SHA-256, commit to storage."""
        upload = self.get_upload_session(session_id)
        if upload is None:
            raise TransferError(f"Unknown upload session: {session_id}")
        if upload.cancelled:
            self.storage.cleanup_temp(session_id)
            self._mark_session_status(session_id, "cancelled")
            raise TransferError("Upload was cancelled")

        with upload.lock:
            # Verify every chunk offset up to total_size was received.
            if upload.received_bytes < upload.total_size:
                missing = upload.total_size - upload.received_bytes
                raise TransferError(f"Upload incomplete: {missing} bytes missing")

            disk_size = upload.temp_path.stat().st_size if upload.temp_path.exists() else 0
            if disk_size < upload.total_size:
                raise TransferError("Upload incomplete: temp file shorter than declared size")
            # Truncate any trailing bytes beyond declared size (should not happen).
            if disk_size > upload.total_size:
                with open(upload.temp_path, "r+b") as f:
                    f.truncate(upload.total_size)

        # Compute hash from the final temp file (handles out-of-order chunks).
        digest = self.storage.compute_sha256(upload.temp_path)
        if expected_sha256 and expected_sha256.lower() != digest.lower():
            self._mark_session_status(session_id, "failed")
            raise TransferError("SHA-256 verification failed")

        stored = self.storage.commit_temp_upload(upload.temp_path, upload.relative_path)
        upload.completed = True
        self._mark_session_status(session_id, "completed")

        progress = TransferProgress(
            transfer_id=session_id,
            direction="upload",
            filename=stored.filename,
            total_size=stored.size,
            bytes_transferred=stored.size,
            percent=100.0,
            speed_bps=0.0,
            eta_seconds=0.0,
            status="completed",
            sha256=digest,
        )
        self._emit(progress)
        with self._uploads_lock:
            self._uploads.pop(session_id, None)
        return {
            "status": "completed",
            "filename": stored.filename,
            "stored_path": stored.relative_path,
            "size": stored.size,
            "sha256": digest,
        }

    def cancel_upload(self, session_id: str) -> None:
        """Cancel an upload and remove its temp file."""
        upload = self.get_upload_session(session_id)
        if upload is None:
            return
        upload.cancelled = True
        with self._uploads_lock:
            self._uploads.pop(session_id, None)
        self.storage.cleanup_temp(session_id)
        self._mark_session_status(session_id, "cancelled")
        self._emit(TransferProgress(
            transfer_id=session_id,
            direction="upload",
            filename=upload.filename,
            total_size=upload.total_size,
            bytes_transferred=upload.received_bytes,
            percent=0.0,
            speed_bps=0.0,
            eta_seconds=None,
            status="cancelled",
        ))

    # ------------------------------------------------------------------ #
    # Download streaming with Range support
    # ------------------------------------------------------------------ #
    def iter_download(
        self,
        relative_path: str,
        chunk_size: Optional[int] = None,
        start_byte: int = 0,
        end_byte: Optional[int] = None,
    ) -> Iterator[bytes]:
        """Yield byte chunks for a download within an optional range."""
        chunk_size = chunk_size or self.config.default_chunk_size
        path = self.storage.safe_storage_path(relative_path)
        if not path.is_file():
            raise TransferError(f"File not found: {relative_path}")

        file_size = path.stat().st_size
        start_byte = max(0, start_byte)
        if end_byte is None or end_byte >= file_size:
            end_byte = file_size - 1
        if start_byte > end_byte:
            return

        remaining = end_byte - start_byte + 1
        with open(path, "rb") as f:
            f.seek(start_byte)
            while remaining > 0:
                data = f.read(min(chunk_size, remaining))
                if not data:
                    break
                yield data
                remaining -= len(data)

    def get_download_info(self, relative_path: str) -> dict:
        """Return metadata for a download (size, range support, hash)."""
        try:
            path = self.storage.safe_storage_path(relative_path)
        except StorageError as exc:
            raise TransferError(str(exc)) from exc
        if not path.is_file():
            raise TransferError(f"File not found: {relative_path}")
        size = path.stat().st_size
        return {
            "filename": path.name,
            "size": size,
            "relative_path": relative_path,
            "sha256": self.storage.compute_sha256(path),
            "supports_range": True,
        }

    # ------------------------------------------------------------------ #
    # Progress reporting helpers
    # ------------------------------------------------------------------ #
    def report_progress(self, progress: TransferProgress) -> None:
        """Public hook so routes can emit progress (e.g. downloads)."""
        self._emit(progress)

    def list_active(self) -> list[TransferProgress]:
        """Snapshot of all active upload sessions."""
        now = time.time()
        with self._uploads_lock:
            sessions = list(self._uploads.values())
        return [self._build_progress(s, now) for s in sessions]

    # ------------------------------------------------------------------ #
    # Internal helpers
    # ------------------------------------------------------------------ #
    def _build_progress(self, upload: UploadSession, now: float) -> TransferProgress:
        elapsed = max(now - upload.started_at, 1e-6)
        overall_speed = upload.received_bytes / elapsed
        # Instantaneous speed over the last window.
        window = max(now - upload.last_progress_at, 1e-6)
        last_window_speed = max(0.0, (upload.received_bytes - upload.last_progress_bytes) / window)
        speed = last_window_speed if upload.received_bytes > upload.last_progress_bytes else overall_speed
        if upload.received_bytes > upload.last_progress_bytes:
            upload.last_progress_at = now
            upload.last_progress_bytes = upload.received_bytes
        remaining = upload.total_size - upload.received_bytes
        eta = (remaining / speed) if speed > 0 else None
        percent = (upload.received_bytes / upload.total_size) * 100.0
        status = "completed" if upload.completed else ("cancelled" if upload.cancelled else "active")
        return TransferProgress(
            transfer_id=upload.session_id,
            direction="upload",
            filename=upload.filename,
            total_size=upload.total_size,
            bytes_transferred=upload.received_bytes,
            percent=round(percent, 2),
            speed_bps=round(speed, 2),
            eta_seconds=round(eta, 1) if eta is not None else None,
            status=status,
        )
