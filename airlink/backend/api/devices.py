"""Device API: paired device list, presence, and unpairing."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from ..deps import Managers, get_managers
from .security import AuthContext, require_auth, require_local

router = APIRouter(prefix="/devices", tags=["devices"])

ONLINE_THRESHOLD_SECONDS = 90


def _device_dict(row, now: datetime) -> dict:
    last_seen = row["last_seen"]
    online = False
    try:
        seen_dt = datetime.fromisoformat(last_seen)
        if seen_dt.tzinfo is None:
            seen_dt = seen_dt.replace(tzinfo=timezone.utc)
        online = (now - seen_dt).total_seconds() <= ONLINE_THRESHOLD_SECONDS
    except (ValueError, TypeError):
        online = False
    return {
        "id": row["id"],
        "name": row["name"],
        "device_type": row["device_type"],
        "last_seen": last_seen,
        "is_paired": bool(row["is_paired"]),
        "ip_address": row["ip_address"],
        "online": online and bool(row["is_paired"]),
        "created_at": row["created_at"],
    }


@router.get("")
def list_devices(
    mgrs: Annotated[Managers, Depends(get_managers)],
    ctx: Annotated[AuthContext, Depends(require_local)],
):
    """List all known devices (local dashboard only)."""
    now = datetime.now(timezone.utc)
    rows = mgrs.db.fetchall("SELECT * FROM devices ORDER BY last_seen DESC")
    return {"devices": [_device_dict(r, now) for r in rows]}


@router.get("/me")
def current_device(
    mgrs: Annotated[Managers, Depends(get_managers)],
    ctx: Annotated[AuthContext, Depends(require_auth)],
):
    """Return information about the calling device (used by the iPhone UI)."""
    if ctx.device_id is None:
        return {"local": True, "device": None}
    device = mgrs.auth.get_device(ctx.device_id)
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    return {
        "local": False,
        "device": {
            "id": device["id"],
            "name": device["name"],
            "device_type": device["device_type"],
            "last_seen": device["last_seen"],
            "is_paired": bool(device["is_paired"]),
            "online": True,
        },
    }


@router.delete("/{device_id}")
def unpair_device(
    device_id: int,
    mgrs: Annotated[Managers, Depends(get_managers)],
    ctx: Annotated[AuthContext, Depends(require_local)],
):
    """Unpair a device and revoke all of its sessions (local dashboard only)."""
    device = mgrs.auth.get_device(device_id)
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    now = datetime.now(timezone.utc).isoformat()
    with mgrs.db.cursor() as cur:
        cur.execute(
            "UPDATE devices SET is_paired = 0, pairing_code = NULL, "
            "pairing_code_expires = NULL WHERE id = ?",
            (device_id,),
        )
        cur.execute(
            "UPDATE sessions SET revoked_at = ? WHERE device_id = ? AND revoked_at IS NULL",
            (now, device_id),
        )
    return {"status": "unpaired", "device_id": device_id}
