"""Storage manager: safe file persistence, collision handling, and cleanup.

All file operations are rooted under the configured storage directory.
Directory traversal is blocked by resolving paths and ensuring they stay
within the storage root.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ..config import AppConfig


class StorageError(Exception):
    """Raised when a storage operation fails."""


@dataclass
class StoredFile:
    """A file safely stored under the destination folder."""

    stored_path: Path
    filename: str
    size: int
    sha256: str
    relative_path: str


class StorageManager:
    """Handles writing, reading, and removing transferred files."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.storage_root = config.storage_path.resolve()
        self.temp_root = config.temp_path.resolve()
        self.storage_root.mkdir(parents=True, exist_ok=True)
        self.temp_root.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ #
    # Path safety
    # ------------------------------------------------------------------ #
    def _safe_path(self, root: Path, *parts: str) -> Path:
        """Resolve ``parts`` under ``root`` and reject traversal attempts."""
        target = (root / Path(*parts)).resolve()
        try:
            target.relative_to(root)
        except ValueError as exc:
            raise StorageError(
                f"Unsafe path detected (traversal blocked): {target}"
            ) from exc
        return target

    def safe_storage_path(self, *parts: str) -> Path:
        """Return a safe path under the storage root."""
        return self._safe_path(self.storage_root, *parts)

    def safe_temp_path(self, *parts: str) -> Path:
        """Return a safe path under the temporary transfer root."""
        return self._safe_path(self.temp_root, *parts)

    # ------------------------------------------------------------------ #
    # Filename handling
    # ------------------------------------------------------------------ #
    @staticmethod
    def sanitize_filename(filename: str) -> str:
        """Strip directory components and unsafe characters from a name."""
        base = os.path.basename(filename.replace("\\", "/"))
        # Remove dangerous characters but keep common punctuation.
        safe = "".join(c for c in base if c not in '<>:"/\\|?*' and ord(c) >= 32)
        safe = safe.strip().strip(".")
        if not safe:
            safe = "unnamed_file"
        return safe

    def sanitize_relative_path(self, relative_path: str) -> str:
        """Normalize a user-supplied relative path into a safe relative path.

        Each component is sanitized individually; '.', '..', and empty
        components are dropped so traversal is impossible.
        """
        parts = []
        for raw in relative_path.replace("\\", "/").split("/"):
            part = raw.strip()
            if not part or part in (".", ".."):
                continue
            parts.append(self.sanitize_filename(part))
        if not parts:
            parts = ["unnamed_file"]
        return "/".join(parts)

    def unique_storage_path(self, relative_path: str) -> Path:
        """Return a non-colliding storage path for a relative path."""
        target = self.safe_storage_path(relative_path)
        if not target.exists():
            return target
        stem = Path(relative_path).stem
        suffix = Path(relative_path).suffix
        parent = target.parent
        counter = 1
        while True:
            candidate = parent / f"{stem} ({counter}){suffix}"
            if not candidate.exists():
                return candidate
            counter += 1

    # ------------------------------------------------------------------ #
    # Capacity checks
    # ------------------------------------------------------------------ #
    def free_space_bytes(self, path: Optional[Path] = None) -> int:
        """Return free bytes on the drive holding ``path``."""
        check = path or self.storage_root
        try:
            usage = shutil.disk_usage(str(check))
            return usage.free
        except OSError:
            return 0

    def has_capacity(self, size: int) -> bool:
        """Return True if there is room for ``size`` more bytes."""
        return self.free_space_bytes() >= size

    # ------------------------------------------------------------------ #
    # Read / write
    # ------------------------------------------------------------------ #
    def read_file(self, relative_path: str, chunk_size: int = 64 * 1024):
        """Yield file chunks for streaming downloads."""
        path = self.safe_storage_path(relative_path)
        if not path.is_file():
            raise StorageError(f"File not found: {relative_path}")
        with open(path, "rb") as f:
            while True:
                chunk = f.read(chunk_size)
                if not chunk:
                    break
                yield chunk

    def compute_sha256(self, path: Path) -> str:
        """Compute SHA-256 of a file on disk."""
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()

    def remove(self, relative_path: str) -> bool:
        """Remove a stored file. Returns True if something was removed."""
        path = self.safe_storage_path(relative_path)
        try:
            if path.is_file():
                path.unlink()
                return True
            return False
        except OSError:
            return False

    # ------------------------------------------------------------------ #
    # Temporary upload staging
    # ------------------------------------------------------------------ #
    def create_temp_upload(self, session_id: str, filename: str) -> Path:
        """Create a unique temp file path for an in-progress upload."""
        safe_name = self.sanitize_filename(filename)
        return self.safe_temp_path(session_id, safe_name)

    def commit_temp_upload(self, temp_path: Path, relative_storage_path: str) -> StoredFile:
        """Move a finished temp upload into the storage root."""
        final_path = self.unique_storage_path(relative_storage_path)
        final_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(temp_path), str(final_path))
        sha = self.compute_sha256(final_path)
        size = final_path.stat().st_size
        return StoredFile(
            stored_path=final_path,
            filename=final_path.name,
            size=size,
            sha256=sha,
            relative_path=str(final_path.relative_to(self.storage_root)),
        )

    def cleanup_temp(self, session_id: str) -> None:
        """Remove all temp files for a session."""
        session_dir = self.safe_temp_path(session_id)
        if session_dir.exists():
            shutil.rmtree(session_dir, ignore_errors=True)

    def cleanup_all_temp(self) -> None:
        """Remove all temporary upload files."""
        if self.temp_root.exists():
            shutil.rmtree(self.temp_root, ignore_errors=True)
        self.temp_root.mkdir(parents=True, exist_ok=True)
