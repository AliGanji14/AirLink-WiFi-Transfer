"""Application configuration and default settings."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


def _app_root_dir() -> Path:
    """Return the writable directory that owns AirLink's data.

    In a frozen (PyInstaller) build this is the folder containing the
    executable; in development it is the repository root.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    # airlink/config.py -> airlink/ -> repo root
    return Path(__file__).resolve().parent.parent


APP_ROOT = _app_root_dir()

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
STORAGE_DIR = APP_ROOT / "AirLink Storage"
TEMP_DIR_NAME = ".airlink_tmp"
DB_DIR = APP_ROOT / ".airlink_data"

# ---------------------------------------------------------------------------
# Networking defaults
# ---------------------------------------------------------------------------
DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8765
PAIRING_CODE_LENGTH = 8
SESSION_TOKEN_EXPIRY_SECONDS = 2 * 60 * 60  # 2 hours

# ---------------------------------------------------------------------------
# Transfer limits
# ---------------------------------------------------------------------------
MAX_FILE_SIZE_BYTES = 20 * 1024 * 1024 * 1024  # 20 GB
DEFAULT_CHUNK_SIZE = 4 * 1024 * 1024  # 4 MB

# ---------------------------------------------------------------------------
# Security
# ---------------------------------------------------------------------------
SECRET_KEY_ENV = "AIRLINK_SECRET_KEY"


@dataclass
class AppConfig:
    """Runtime configuration for the AirLink server."""

    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    storage_path: Path = field(default_factory=lambda: STORAGE_DIR)
    temp_path: Optional[Path] = None
    db_path: Path = field(default_factory=lambda: DB_DIR / "airlink.db")
    secret_key: str = field(default_factory=lambda: _default_secret())
    pairing_code_length: int = PAIRING_CODE_LENGTH
    session_expiry_seconds: int = SESSION_TOKEN_EXPIRY_SECONDS
    max_file_size_bytes: int = MAX_FILE_SIZE_BYTES
    default_chunk_size: int = DEFAULT_CHUNK_SIZE

    def __post_init__(self) -> None:
        self.storage_path = Path(self.storage_path)
        self.db_path = Path(self.db_path)
        if self.temp_path is None:
            self.temp_path = self.storage_path / TEMP_DIR_NAME
        else:
            self.temp_path = Path(self.temp_path)

    def ensure_dirs(self) -> None:
        """Create required directories if they do not exist."""
        self.storage_path.mkdir(parents=True, exist_ok=True)
        self.temp_path.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)


def _default_secret() -> str:
    """Return a secret key from env or a persistent local one."""
    env = os.getenv(SECRET_KEY_ENV)
    if env:
        return env
    # Persist a generated key so tokens survive restarts.
    try:
        DB_DIR.mkdir(parents=True, exist_ok=True)
        key_file = DB_DIR / "secret.key"
        if key_file.exists():
            value = key_file.read_text(encoding="utf-8").strip()
            if value:
                return value
        import secrets
        value = secrets.token_urlsafe(48)
        key_file.write_text(value, encoding="utf-8")
        return value
    except OSError:
        import secrets
        return secrets.token_urlsafe(48)
