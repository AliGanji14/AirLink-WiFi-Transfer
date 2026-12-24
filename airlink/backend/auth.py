"""Authentication and device pairing for AirLink.

- Random pairing codes displayed on the desktop dashboard.
- iPhone submits the pairing code to prove possession of the dashboard.
- Session tokens (JWT) expire after a configurable window.
- Tokens are validated on every authenticated request.
"""

from __future__ import annotations

import secrets
import string
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from jose import JWTError, jwt
from passlib.context import CryptContext

from ..config import AppConfig
from .database import Database

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

ALGORITHM = "HS256"
TOKEN_TYPE_ACCESS = "access"


@dataclass
class PairingResult:
    code: str
    expires_at: str


@dataclass
class SessionToken:
    token: str
    device_id: int
    expires_at: str


class AuthManager:
    """Manages pairing codes, device registration, and session tokens."""

    def __init__(self, config: AppConfig, db: Database) -> None:
        self.config = config
        self.db = db
        self.secret_key = config.secret_key

    # ------------------------------------------------------------------ #
    # Pairing codes
    # ------------------------------------------------------------------ #
    def generate_pairing_code(self) -> str:
        """Generate a random alphanumeric pairing code."""
        alphabet = string.ascii_uppercase + string.digits
        return "".join(secrets.choice(alphabet) for _ in range(self.config.pairing_code_length))

    def create_pairing_code(self, device_name: str, device_type: str) -> PairingResult:
        """Register (or re-use) a device and issue a pairing code.

        The pairing code is stored with an expiry. The iPhone submits this
        code to complete pairing and receive a session token.
        """
        code = self.generate_pairing_code()
        expires_at = datetime.now(timezone.utc) + timedelta(minutes=10)
        expires_iso = expires_at.isoformat()

        now_iso = datetime.now(timezone.utc).isoformat()
        with self.db.cursor() as cur:
            cur.execute(
                "SELECT id FROM devices WHERE name = ? AND device_type = ?",
                (device_name, device_type),
            )
            row = cur.fetchone()
            if row:
                device_id = row["id"]
                cur.execute(
                    "UPDATE devices SET pairing_code = ?, pairing_code_expires = ?, "
                    "last_seen = ?, is_paired = 0 WHERE id = ?",
                    (code, expires_iso, now_iso, device_id),
                )
            else:
                cur.execute(
                    "INSERT INTO devices (name, device_type, last_seen, is_paired, "
                    "pairing_code, pairing_code_expires, created_at) "
                    "VALUES (?, ?, ?, 0, ?, ?, ?)",
                    (device_name, device_type, now_iso, code, expires_iso, now_iso),
                )
                device_id = cur.lastrowid

        return PairingResult(code=code, expires_at=expires_iso)

    def verify_pairing_code(self, device_id: int, code: str) -> bool:
        """Verify a submitted pairing code against the stored one."""
        now_iso = datetime.now(timezone.utc).isoformat()
        row = self.db.fetchone(
            "SELECT pairing_code, pairing_code_expires, is_paired FROM devices WHERE id = ?",
            (device_id,),
        )
        if not row:
            return False
        if row["is_paired"]:
            return True
        if row["pairing_code"] != code:
            return False
        try:
            expires = datetime.fromisoformat(row["pairing_code_expires"])
        except ValueError:
            return False
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) > expires:
            return False
        with self.db.cursor() as cur:
            cur.execute(
                "UPDATE devices SET is_paired = 1, last_seen = ? WHERE id = ?",
                (now_iso, device_id),
            )
        return True

    # ------------------------------------------------------------------ #
    # Session tokens
    # ------------------------------------------------------------------ #
    def create_session_token(self, device_id: int) -> SessionToken:
        """Issue a signed JWT session token for a paired device."""
        now = datetime.now(timezone.utc)
        expires = now + timedelta(seconds=self.config.session_expiry_seconds)
        payload = {
            "sub": str(device_id),
            "type": TOKEN_TYPE_ACCESS,
            "iat": int(now.timestamp()),
            "exp": int(expires.timestamp()),
        }
        token = jwt.encode(payload, self.secret_key, algorithm=ALGORITHM)
        with self.db.cursor() as cur:
            cur.execute(
                "INSERT INTO sessions (device_id, token, created_at, expires_at) "
                "VALUES (?, ?, ?, ?)",
                (device_id, token, now.isoformat(), expires.isoformat()),
            )
        return SessionToken(token=token, device_id=device_id, expires_at=expires.isoformat())

    def verify_session_token(self, token: str) -> Optional[int]:
        """Validate a JWT and return the device id, or None if invalid."""
        try:
            payload = jwt.decode(token, self.secret_key, algorithms=[ALGORITHM])
        except JWTError:
            return None
        if payload.get("type") != TOKEN_TYPE_ACCESS:
            return None
        device_id_str = payload.get("sub")
        if device_id_str is None:
            return None
        try:
            device_id = int(device_id_str)
        except (TypeError, ValueError):
            return None
        # Ensure a matching session row exists and is not revoked.
        row = self.db.fetchone(
            "SELECT id, revoked_at FROM sessions WHERE token = ? AND device_id = ?",
            (token, device_id),
        )
        if not row or row["revoked_at"] is not None:
            return None
        return device_id

    def revoke_session(self, token: str) -> None:
        """Revoke a session token (logout / controlled shutdown)."""
        with self.db.cursor() as cur:
            cur.execute(
                "UPDATE sessions SET revoked_at = ? WHERE token = ?",
                (datetime.now(timezone.utc).isoformat(), token),
            )

    # ------------------------------------------------------------------ #
    # Device helpers
    # ------------------------------------------------------------------ #
    def get_device(self, device_id: int) -> Optional[dict]:
        row = self.db.fetchone(
            "SELECT id, name, device_type, last_seen, is_paired, created_at "
            "FROM devices WHERE id = ?",
            (device_id,),
        )
        return dict(row) if row else None

    def record_seen(self, device_id: int, ip_address: Optional[str] = None) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self.db.cursor() as cur:
            if ip_address:
                cur.execute(
                    "UPDATE devices SET last_seen = ?, ip_address = ? WHERE id = ?",
                    (now_iso, ip_address, device_id),
                )
            else:
                cur.execute(
                    "UPDATE devices SET last_seen = ? WHERE id = ?",
                    (now_iso, device_id),
                )
