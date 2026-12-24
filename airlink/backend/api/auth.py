"""Authentication API routes: pairing, session, logout."""

from __future__ import annotations

import secrets
from datetime import datetime, timezone
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from ..deps import Managers, get_managers
from .security import AuthContext, client_ip, extract_token, require_auth, require_local

router = APIRouter(tags=["auth"])


# --------------------------------------------------------------------------- #
# Request / response models
# --------------------------------------------------------------------------- #
class PairingRequest(BaseModel):
    device_name: str = "iPhone"
    device_type: str = "iphone"


class PairingResponse(BaseModel):
    code: str
    expires_at: str


class VerifyRequest(BaseModel):
    code: str
    device_name: Optional[str] = None


class VerifyResponse(BaseModel):
    token: str
    device_id: int
    expires_at: str


class DeviceResponse(BaseModel):
    id: int
    name: str
    device_type: str
    last_seen: str | None = None
    is_paired: bool = False
    ip_address: str | None = None
    created_at: str | None = None


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #
@router.post("/pairing/code", response_model=PairingResponse, status_code=201)
def create_pairing_code(
    req: PairingRequest,
    mgrs: Annotated[Managers, Depends(get_managers)],
    ctx: Annotated[AuthContext, Depends(require_local)],
):
    """Issue a random pairing code for a device (dashboard only).

    The desktop dashboard displays this code; the iPhone enters it to pair.
    """
    try:
        result = mgrs.auth.create_pairing_code(req.device_name, req.device_type)
    except Exception as exc:  # pragma: no cover - defensive
        raise HTTPException(status_code=500, detail=str(exc))
    return PairingResponse(code=result.code, expires_at=result.expires_at)


@router.post("/pairing/verify", response_model=VerifyResponse)
def verify_pairing_code(
    req: VerifyRequest,
    request: Request,
    response: Response,
    mgrs: Annotated[Managers, Depends(get_managers)],
):
    """Verify a pairing code and issue a session token (LAN devices)."""
    code = req.code.strip().upper()
    now = datetime.now(timezone.utc).isoformat()
    # Scan pending codes with constant-time comparison.
    matched = None
    for candidate in mgrs.db.fetchall(
        "SELECT id, pairing_code, pairing_code_expires, name FROM devices "
        "WHERE pairing_code IS NOT NULL AND is_paired = 0"
    ):
        stored = candidate["pairing_code"] or ""
        if len(stored) == len(code) and secrets.compare_digest(stored, code):
            matched = candidate
            break
    if matched is None:
        raise HTTPException(status_code=400, detail="Invalid pairing code")

    try:
        expires = datetime.fromisoformat(matched["pairing_code_expires"])
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="Invalid pairing code")
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) > expires:
        raise HTTPException(status_code=400, detail="Pairing code expired")

    device_id = matched["id"]
    ip = client_ip(request)
    with mgrs.db.cursor() as cur:
        cur.execute(
            "UPDATE devices SET is_paired = 1, pairing_code = NULL, "
            "pairing_code_expires = NULL, last_seen = ?, ip_address = ?, name = ? "
            "WHERE id = ?",
            (now, ip, req.device_name or matched["name"], device_id),
        )

    token_data = mgrs.auth.create_session_token(device_id)
    # Cookie allows Safari navigation downloads (no Authorization header).
    response.set_cookie(
        key="airlink_token",
        value=token_data.token,
        httponly=True,
        samesite="lax",
        path="/",
        max_age=mgrs.config.session_expiry_seconds,
    )
    return VerifyResponse(
        token=token_data.token,
        device_id=token_data.device_id,
        expires_at=token_data.expires_at,
    )


@router.get("/device/me", response_model=DeviceResponse)
def get_my_device(
    mgrs: Annotated[Managers, Depends(get_managers)],
    ctx: Annotated[AuthContext, Depends(require_auth)],
):
    """Return the authenticated device's info."""
    if ctx.device_id is None:
        raise HTTPException(status_code=404, detail="No device associated with request")
    device = mgrs.auth.get_device(ctx.device_id)
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    return DeviceResponse(**device)


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    mgrs: Annotated[Managers, Depends(get_managers)],
):
    """Revoke the current session token and clear the cookie."""
    token = extract_token(request)
    if token:
        mgrs.auth.revoke_session(token)
    response.delete_cookie("airlink_token", path="/")
    return {"status": "logged out"}
