"""System API: server status, QR code, firewall guide, configuration, shutdown."""

from __future__ import annotations

import io
import shutil
import socket
import threading
import time
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

from ... import __version__
from ..deps import Managers, get_managers
from ..network import WINDOWS_FIREWALL_INSTRUCTIONS, get_lan_ipv4
from .security import AuthContext, require_local
from .transfers import progress_to_dict

router = APIRouter(prefix="/system", tags=["system"])


@router.get("/status")
def system_status(
    request: Request,
    mgrs: Annotated[Managers, Depends(get_managers)],
    ctx: Annotated[AuthContext, Depends(require_local)],
):
    """Return dashboard status information (local dashboard only)."""
    config = mgrs.config
    ip = get_lan_ipv4()
    port = config.port

    try:
        usage = shutil.disk_usage(str(mgrs.storage.storage_root))
        free_bytes, total_bytes = usage.free, usage.total
    except OSError:
        free_bytes, total_bytes = mgrs.storage.free_space_bytes(), 0

    now = datetime.now(timezone.utc)
    devices = []
    paired_count = 0
    online_count = 0
    for row in mgrs.db.fetchall("SELECT * FROM devices ORDER BY last_seen DESC"):
        paired = bool(row["is_paired"])
        if paired:
            paired_count += 1
        online = False
        try:
            seen = datetime.fromisoformat(row["last_seen"])
            if seen.tzinfo is None:
                seen = seen.replace(tzinfo=timezone.utc)
            online = paired and (now - seen).total_seconds() <= 90
        except (ValueError, TypeError):
            pass
        if online:
            online_count += 1
        devices.append({
            "id": row["id"],
            "name": row["name"],
            "device_type": row["device_type"],
            "last_seen": row["last_seen"],
            "is_paired": paired,
            "ip_address": row["ip_address"],
            "online": online,
        })

    started_at = getattr(request.app.state, "started_at", time.time())
    active = [progress_to_dict(p) for p in mgrs.transfer.list_active()]

    # Current pending pairing code, if one was issued.
    pairing_row = mgrs.db.fetchone(
        "SELECT pairing_code FROM devices WHERE pairing_code IS NOT NULL AND is_paired = 0 "
        "ORDER BY last_seen DESC LIMIT 1"
    )

    return {
        "app": "AirLink",
        "version": __version__,
        "hostname": socket.gethostname(),
        "ip": ip,
        "port": port,
        "url": f"http://{ip}:{port}",
        "local_url": f"http://127.0.0.1:{port}",
        "uptime_seconds": round(time.time() - started_at, 1),
        "storage_path": str(mgrs.storage.storage_root),
        "free_bytes": free_bytes,
        "total_bytes": total_bytes,
        "devices": devices,
        "paired_count": paired_count,
        "online_count": online_count,
        "active_transfers": active,
        "pairing_code": pairing_row["pairing_code"] if pairing_row else None,
        "ws_connections": mgrs.ws.connection_count,
        "chunk_size": config.default_chunk_size,
        "max_file_size": config.max_file_size_bytes,
    }


@router.get("/qr")
def qr_code(
    mgrs: Annotated[Managers, Depends(get_managers)],
    ctx: Annotated[AuthContext, Depends(require_local)],
):
    """Render a QR code SVG pointing to the LAN URL for iPhone pairing."""
    import qrcode
    import qrcode.image.svg

    ip = get_lan_ipv4()
    url = f"http://{ip}:{mgrs.config.port}/"
    img = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, box_size=14, border=2)
    buffer = io.BytesIO()
    img.save(buffer)
    return Response(
        content=buffer.getvalue(),
        media_type="image/svg+xml",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/firewall")
def firewall_guide(
    mgrs: Annotated[Managers, Depends(get_managers)],
    ctx: Annotated[AuthContext, Depends(require_local)],
):
    """Return Windows Firewall setup instructions."""
    return {
        "port": mgrs.config.port,
        "instructions": WINDOWS_FIREWALL_INSTRUCTIONS.replace(
            "<PORT>", str(mgrs.config.port)
        ),
    }


@router.get("/config")
def public_config(
    mgrs: Annotated[Managers, Depends(get_managers)],
    ctx: Annotated[AuthContext, Depends(require_local)],
):
    """Return client-relevant configuration values."""
    return {
        "version": __version__,
        "port": mgrs.config.port,
        "chunk_size": mgrs.config.default_chunk_size,
        "max_file_size": mgrs.config.max_file_size_bytes,
        "session_expiry_seconds": mgrs.config.session_expiry_seconds,
        "pairing_code_length": mgrs.config.pairing_code_length,
    }


@router.post("/shutdown")
def shutdown_server(
    request: Request,
    mgrs: Annotated[Managers, Depends(get_managers)],
    ctx: Annotated[AuthContext, Depends(require_local)],
):
    """Request a controlled shutdown of the server (local dashboard only)."""
    callback = getattr(request.app.state, "shutdown_callback", None)
    if callback is not None:
        threading.Timer(0.4, callback).start()
        return {"status": "shutting down"}
    # Standalone mode (uvicorn CLI): interrupt the main thread so uvicorn
    # performs its graceful shutdown.
    try:
        import _thread
        threading.Timer(0.4, _thread.interrupt_main).start()
        return {"status": "shutting down"}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
