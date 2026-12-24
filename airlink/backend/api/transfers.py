"""Transfer API routes: resumable chunked uploads, streaming uploads, history."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from ..deps import Managers, get_managers
from ..transfer import SESSION_ID_RE, TransferError, TransferProgress
from .security import AuthContext, require_auth

router = APIRouter(prefix="/transfers", tags=["transfers"])


# --------------------------------------------------------------------------- #
# Models
# --------------------------------------------------------------------------- #
class UploadInitRequest(BaseModel):
    upload_id: Optional[str] = None
    filename: str
    total_size: int = Field(gt=0)
    chunk_size: Optional[int] = Field(default=None, gt=0)
    relative_path: Optional[str] = None


class UploadInitResponse(BaseModel):
    session_id: str
    filename: str
    relative_path: str
    total_size: int
    chunk_size: int
    received_chunks: list[int]


class CompleteRequest(BaseModel):
    sha256: Optional[str] = None


class ProgressResponse(BaseModel):
    transfer_id: str
    direction: str
    filename: str
    total_size: int
    bytes_transferred: int
    percent: float
    speed_bps: float
    eta_seconds: Optional[float]
    status: str
    error: Optional[str] = None


def progress_to_dict(p: TransferProgress) -> dict:
    return {
        "transfer_id": p.transfer_id,
        "direction": p.direction,
        "filename": p.filename,
        "total_size": p.total_size,
        "bytes_transferred": p.bytes_transferred,
        "percent": p.percent,
        "speed_bps": p.speed_bps,
        "eta_seconds": p.eta_seconds,
        "status": p.status,
        "error": p.error,
        "sha256": p.sha256,
    }


def record_transfer(
    mgrs: Managers,
    *,
    device_id: Optional[int],
    direction: str,
    filename: str,
    stored_path: Optional[str],
    total_size: int,
    bytes_transferred: int,
    status: str,
    sha256: Optional[str] = None,
    started_at: Optional[float] = None,
    error_message: Optional[str] = None,
) -> int:
    """Insert a transfer history row and return its id."""
    now = datetime.now(timezone.utc).isoformat()
    with mgrs.db.cursor() as cur:
        cur.execute(
            "INSERT INTO transfers (device_id, direction, filename, stored_path, "
            "total_size, bytes_transferred, status, sha256, started_at, completed_at, "
            "error_message) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                device_id,
                direction,
                filename,
                stored_path,
                total_size,
                bytes_transferred,
                status,
                sha256,
                now,
                now if status in ("completed", "failed", "cancelled") else None,
                error_message,
            ),
        )
        return cur.lastrowid


# --------------------------------------------------------------------------- #
# Chunked upload endpoints
# --------------------------------------------------------------------------- #
@router.post("/upload/init", response_model=UploadInitResponse)
def upload_init(
    req: UploadInitRequest,
    mgrs: Annotated[Managers, Depends(get_managers)],
    ctx: Annotated[AuthContext, Depends(require_auth)],
):
    """Create or resume a chunked upload session."""
    session_id = req.upload_id or uuid.uuid4().hex
    if not SESSION_ID_RE.match(session_id):
        raise HTTPException(status_code=400, detail="Invalid upload id")
    try:
        upload = mgrs.transfer.initiate_upload(
            session_id=session_id,
            filename=req.filename,
            total_size=req.total_size,
            chunk_size=req.chunk_size,
            relative_path=req.relative_path,
            device_id=ctx.device_id,
        )
    except TransferError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return UploadInitResponse(
        session_id=upload.session_id,
        filename=upload.filename,
        relative_path=upload.relative_path,
        total_size=upload.total_size,
        chunk_size=upload.chunk_size,
        received_chunks=sorted(upload.received_chunks),
    )


@router.put("/upload/{session_id}/chunk/{chunk_index}", response_model=ProgressResponse)
async def upload_chunk(
    session_id: str,
    chunk_index: int,
    request: Request,
    mgrs: Annotated[Managers, Depends(get_managers)],
    ctx: Annotated[AuthContext, Depends(require_auth)],
):
    """Upload one chunk of data as the raw request body."""
    upload = mgrs.transfer.get_upload_session(session_id)
    if upload is None:
        raise HTTPException(status_code=404, detail="Upload session not found")
    if ctx.device_id is not None and upload.device_id not in (None, ctx.device_id):
        raise HTTPException(status_code=403, detail="Upload belongs to another device")

    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > upload.chunk_size:
                raise HTTPException(status_code=413, detail="Chunk larger than chunk_size")
        except ValueError:
            pass

    data = await request.body()
    if len(data) > upload.chunk_size:
        raise HTTPException(status_code=413, detail="Chunk larger than chunk_size")
    try:
        progress = mgrs.transfer.write_chunk(session_id, chunk_index, data)
    except TransferError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return ProgressResponse(**progress_to_dict(progress))


@router.post("/upload/{session_id}/complete")
def upload_complete(
    session_id: str,
    req: CompleteRequest,
    mgrs: Annotated[Managers, Depends(get_managers)],
    ctx: Annotated[AuthContext, Depends(require_auth)],
):
    """Finalize an upload, verify integrity, and commit it to storage."""
    upload = mgrs.transfer.get_upload_session(session_id)
    if upload is None:
        raise HTTPException(status_code=404, detail="Upload session not found")
    if ctx.device_id is not None and upload.device_id not in (None, ctx.device_id):
        raise HTTPException(status_code=403, detail="Upload belongs to another device")

    try:
        result = mgrs.transfer.complete_upload(session_id, req.sha256)
    except TransferError as exc:
        record_transfer(
            mgrs,
            device_id=ctx.device_id,
            direction="upload",
            filename=upload.filename,
            stored_path=None,
            total_size=upload.received_bytes,
            bytes_transferred=upload.received_bytes,
            status="failed",
            error_message=str(exc),
        )
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Upload finalization failed: {exc}")

    transfer_id = record_transfer(
        mgrs,
        device_id=ctx.device_id,
        direction="upload",
        filename=result["filename"],
        stored_path=result["stored_path"],
        total_size=result["size"],
        bytes_transferred=result["size"],
        status="completed",
        sha256=result["sha256"],
    )
    with mgrs.db.cursor() as cur:
        cur.execute(
            "INSERT INTO stored_files (transfer_id, filename, stored_path, size, sha256, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(stored_path) DO UPDATE SET size=excluded.size, sha256=excluded.sha256, "
            "transfer_id=excluded.transfer_id",
            (
                transfer_id,
                result["filename"],
                result["stored_path"],
                result["size"],
                result["sha256"],
                datetime.now(timezone.utc).isoformat(),
            ),
        )
    result["transfer_id"] = transfer_id
    return result


@router.delete("/upload/{session_id}")
def upload_cancel(
    session_id: str,
    mgrs: Annotated[Managers, Depends(get_managers)],
    ctx: Annotated[AuthContext, Depends(require_auth)],
):
    """Cancel an in-progress upload and remove its temp data."""
    upload = mgrs.transfer.get_upload_session(session_id)
    if upload is None:
        raise HTTPException(status_code=404, detail="Upload session not found")
    if ctx.device_id is not None and upload.device_id not in (None, ctx.device_id):
        raise HTTPException(status_code=403, detail="Upload belongs to another device")
    mgrs.transfer.cancel_upload(session_id)
    return {"status": "cancelled"}


# --------------------------------------------------------------------------- #
# Streaming upload endpoint (single request, incremental disk writes)
# --------------------------------------------------------------------------- #
@router.post("/upload/stream")
async def upload_stream(
    request: Request,
    mgrs: Annotated[Managers, Depends(get_managers)],
    ctx: Annotated[AuthContext, Depends(require_auth)],
    filename: str = Query(...),
    relative_path: Optional[str] = Query(default=None),
):
    """Stream a whole file into temporary storage without loading it in memory.

    Requires Content-Length or X-File-Size. Chunks are flushed to disk as they
    arrive, reusing the resumable upload engine for progress reporting.
    """
    total_size = 0
    for header in ("x-file-size", "content-length"):
        value = request.headers.get(header)
        if value:
            try:
                total_size = int(value)
            except ValueError:
                total_size = 0
            if total_size > 0:
                break
    if total_size <= 0:
        raise HTTPException(
            status_code=400,
            detail="Content-Length or X-File-Size header is required for streaming upload",
        )

    session_id = uuid.uuid4().hex
    try:
        upload = mgrs.transfer.initiate_upload(
            session_id=session_id,
            filename=filename,
            total_size=total_size,
            relative_path=relative_path,
            device_id=ctx.device_id,
        )
    except TransferError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    buffer = bytearray()
    chunk_index = 0
    received = 0
    try:
        async for part in request.stream():
            if not part:
                continue
            buffer.extend(part)
            received += len(part)
            while len(buffer) >= upload.chunk_size:
                data = bytes(buffer[: upload.chunk_size])
                del buffer[: upload.chunk_size]
                mgrs.transfer.write_chunk(session_id, chunk_index, data)
                chunk_index += 1
        if buffer:
            mgrs.transfer.write_chunk(session_id, chunk_index, bytes(buffer))
            chunk_index += 1
    except TransferError as exc:
        mgrs.transfer.cancel_upload(session_id)
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        mgrs.transfer.cancel_upload(session_id)
        raise HTTPException(status_code=500, detail=f"Streaming upload failed: {exc}")

    if received != total_size:
        mgrs.transfer.cancel_upload(session_id)
        raise HTTPException(
            status_code=400,
            detail=f"Received {received} bytes, expected {total_size}",
        )

    try:
        result = mgrs.transfer.complete_upload(session_id)
    except TransferError as exc:
        record_transfer(
            mgrs,
            device_id=ctx.device_id,
            direction="upload",
            filename=filename,
            stored_path=None,
            total_size=total_size,
            bytes_transferred=received,
            status="failed",
            error_message=str(exc),
        )
        raise HTTPException(status_code=400, detail=str(exc))

    transfer_id = record_transfer(
        mgrs,
        device_id=ctx.device_id,
        direction="upload",
        filename=result["filename"],
        stored_path=result["stored_path"],
        total_size=result["size"],
        bytes_transferred=result["size"],
        status="completed",
        sha256=result["sha256"],
    )
    with mgrs.db.cursor() as cur:
        cur.execute(
            "INSERT INTO stored_files (transfer_id, filename, stored_path, size, sha256, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(stored_path) DO UPDATE SET size=excluded.size, sha256=excluded.sha256, "
            "transfer_id=excluded.transfer_id",
            (
                transfer_id,
                result["filename"],
                result["stored_path"],
                result["size"],
                result["sha256"],
                datetime.now(timezone.utc).isoformat(),
            ),
        )
    result["transfer_id"] = transfer_id
    return result


# --------------------------------------------------------------------------- #
# Monitoring / history
# --------------------------------------------------------------------------- #
@router.get("/active")
def active_transfers(
    mgrs: Annotated[Managers, Depends(get_managers)],
    ctx: Annotated[AuthContext, Depends(require_auth)],
):
    """List active upload sessions with progress snapshots."""
    with mgrs.transfer._uploads_lock:
        sessions = list(mgrs.transfer._uploads.values())
    items = []
    for upload in sessions:
        if not ctx.is_local and ctx.device_id is not None and upload.device_id not in (None, ctx.device_id):
            continue
        items.append(progress_to_dict(mgrs.transfer._build_progress(upload, __import__("time").time())))
    return {"transfers": items}


@router.get("/history")
def transfer_history(
    mgrs: Annotated[Managers, Depends(get_managers)],
    ctx: Annotated[AuthContext, Depends(require_auth)],
    limit: int = Query(default=100, ge=1, le=500),
):
    """Return transfer history (newest first)."""
    if ctx.is_local:
        rows = mgrs.db.fetchall(
            "SELECT t.*, d.name AS device_name FROM transfers t "
            "LEFT JOIN devices d ON d.id = t.device_id "
            "ORDER BY t.id DESC LIMIT ?",
            (limit,),
        )
    else:
        rows = mgrs.db.fetchall(
            "SELECT t.*, d.name AS device_name FROM transfers t "
            "LEFT JOIN devices d ON d.id = t.device_id "
            "WHERE t.device_id = ? ORDER BY t.id DESC LIMIT ?",
            (ctx.device_id, limit),
        )
    return {"transfers": [dict(r) for r in rows]}
