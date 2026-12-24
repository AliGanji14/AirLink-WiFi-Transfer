"""Files API: browse stored files, Range downloads, ZIP folder downloads."""

from __future__ import annotations

import mimetypes
import os
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

from ..deps import Managers, get_managers
from ..storage import StorageError
from ..transfer import TransferProgress
from .security import AuthContext, require_auth
from .transfers import record_transfer

router = APIRouter(prefix="/files", tags=["files"])


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _is_within_temp(path: Path, temp_root: Path) -> bool:
    try:
        path.relative_to(temp_root)
        return True
    except ValueError:
        return False


def _parse_range(header: str, file_size: int) -> Optional[tuple[int, int]]:
    """Parse a single-range `Range: bytes=start-end` header.

    Returns (start, end) inclusive, or None if header is absent/unparseable.
    Raises ValueError for an unsatisfiable range.
    """
    header = header.strip()
    if not header.lower().startswith("bytes="):
        return None
    spec = header[6:].split(",")[0].strip()
    if "-" not in spec:
        return None
    start_s, end_s = spec.split("-", 1)
    try:
        if start_s == "":
            # Suffix range: last N bytes.
            suffix = int(end_s)
            if suffix <= 0:
                raise ValueError("Invalid suffix range")
            start = max(0, file_size - suffix)
            end = file_size - 1
        else:
            start = int(start_s)
            end = int(end_s) if end_s else file_size - 1
    except ValueError:
        return None
    if start < 0 or start >= file_size or end < start:
        raise ValueError("Range not satisfiable")
    end = min(end, file_size - 1)
    return start, end


def _content_disposition(filename: str) -> str:
    ascii_name = filename.encode("ascii", "ignore").decode("ascii") or "download"
    ascii_name = ascii_name.replace('"', "")
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"


# --------------------------------------------------------------------------- #
# Listing
# --------------------------------------------------------------------------- #
@router.get("")
def list_files(
    mgrs: Annotated[Managers, Depends(get_managers)],
    ctx: Annotated[AuthContext, Depends(require_auth)],
):
    """List all stored files under the destination folder."""
    root = mgrs.storage.storage_root
    temp_root = mgrs.storage.temp_root

    sha_map: dict[str, str] = {}
    try:
        for row in mgrs.db.fetchall("SELECT stored_path, sha256 FROM stored_files"):
            if row["sha256"]:
                sha_map[row["stored_path"]] = row["sha256"]
    except Exception:
        pass

    files = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if _is_within_temp(path, temp_root):
            continue
        rel = path.relative_to(root).as_posix()
        # Hide our own temp/db artifacts.
        if rel.split("/")[0].startswith(".airlink"):
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        files.append({
            "path": rel,
            "name": path.name,
            "size": stat.st_size,
            "modified": datetime.fromtimestamp(
                stat.st_mtime, timezone.utc
            ).isoformat(),
            "sha256": sha_map.get(rel),
            "is_dir": False,
        })

    # Build folder summaries as well so the UI can offer folder downloads.
    folders: dict[str, dict] = {}
    for f in files:
        parts = f["path"].split("/")
        for i in range(1, len(parts)):
            folder_path = "/".join(parts[:i])
            entry = folders.setdefault(folder_path, {
                "path": folder_path,
                "name": parts[i - 1],
                "file_count": 0,
                "total_size": 0,
                "modified": f["modified"],
            })
            entry["file_count"] += 1
            entry["total_size"] += f["size"]
            if f["modified"] > entry["modified"]:
                entry["modified"] = f["modified"]

    free_bytes = mgrs.storage.free_space_bytes()
    return {
        "files": files,
        "folders": sorted(folders.values(), key=lambda x: x["path"]),
        "count": len(files),
        "storage": {
            "free_bytes": free_bytes,
            "total_bytes": _disk_total(mgrs.storage.storage_root),
        },
    }


def _disk_total(path: Path) -> int:
    try:
        import shutil
        return shutil.disk_usage(str(path)).total
    except OSError:
        return 0


# --------------------------------------------------------------------------- #
# Download (Range-aware, with progress + history)
# --------------------------------------------------------------------------- #
@router.get("/download/{path:path}")
def download_file(
    path: str,
    request: Request,
    mgrs: Annotated[Managers, Depends(get_managers)],
    ctx: Annotated[AuthContext, Depends(require_auth)],
):
    """Stream a stored file with HTTP Range support and progress events."""
    try:
        file_path = mgrs.storage.safe_storage_path(path)
    except StorageError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="File not found")

    rel = file_path.relative_to(mgrs.storage.storage_root).as_posix()
    file_size = file_path.stat().st_size
    filename = file_path.name

    range_header = request.headers.get("range")
    status_code = 200
    start, end = 0, file_size - 1
    if range_header:
        try:
            parsed = _parse_range(range_header, file_size)
        except ValueError:
            return Response(
                status_code=416,
                headers={"Content-Range": f"bytes */{file_size}"},
            )
        if parsed is not None:
            start, end = parsed
            status_code = 206

    content_length = max(0, end - start + 1) if file_size > 0 else 0
    media_type = mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"

    # History row for this download.
    transfer_id = record_transfer(
        mgrs,
        device_id=ctx.device_id,
        direction="download",
        filename=filename,
        stored_path=rel,
        total_size=content_length,
        bytes_transferred=0,
        status="active",
    )

    chunk_size = mgrs.config.default_chunk_size
    identity = f"dl-{transfer_id}"

    def stream():
        sent = 0
        started = time.time()
        last_emit = 0.0
        try:
            with open(file_path, "rb") as f:
                f.seek(start)
                remaining = content_length
                while remaining > 0:
                    data = f.read(min(chunk_size, remaining))
                    if not data:
                        break
                    yield data
                    sent += len(data)
                    remaining -= len(data)
                    now = time.time()
                    if now - last_emit >= 0.15 or remaining == 0:
                        last_emit = now
                        elapsed = max(now - started, 1e-6)
                        speed = sent / elapsed
                        eta = (remaining / speed) if speed > 0 else None
                        total = max(content_length, 1)
                        mgrs.transfer.report_progress(TransferProgress(
                            transfer_id=identity,
                            direction="download",
                            filename=filename,
                            total_size=content_length,
                            bytes_transferred=sent,
                            percent=round(sent / total * 100.0, 2),
                            speed_bps=round(speed, 2),
                            eta_seconds=round(eta, 1) if eta is not None else None,
                            status="active",
                        ))
        finally:
            completed = sent >= content_length
            mgrs.db.execute(
                "UPDATE transfers SET bytes_transferred = ?, status = ?, completed_at = ? "
                "WHERE id = ?",
                (
                    sent,
                    "completed" if completed else "cancelled",
                    datetime.now(timezone.utc).isoformat() if completed else None,
                    transfer_id,
                ),
            )
            mgrs.transfer.report_progress(TransferProgress(
                transfer_id=identity,
                direction="download",
                filename=filename,
                total_size=content_length,
                bytes_transferred=sent,
                percent=round(sent / max(content_length, 1) * 100.0, 2),
                speed_bps=0.0,
                eta_seconds=0.0 if completed else None,
                status="completed" if completed else "cancelled",
            ))

    headers = {
        "Accept-Ranges": "bytes",
        "Content-Disposition": _content_disposition(filename),
        "Content-Length": str(content_length),
    }
    if status_code == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"

    return StreamingResponse(
        stream(),
        status_code=status_code,
        media_type=media_type,
        headers=headers,
    )


@router.get("/info/{path:path}")
def file_info(
    path: str,
    mgrs: Annotated[Managers, Depends(get_managers)],
    ctx: Annotated[AuthContext, Depends(require_auth)],
):
    """Return metadata for a single stored file."""
    try:
        info = mgrs.transfer.get_download_info(path)
    except Exception as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return info


@router.delete("/delete/{path:path}")
def delete_file(
    path: str,
    mgrs: Annotated[Managers, Depends(get_managers)],
    ctx: Annotated[AuthContext, Depends(require_local)],
):
    """Delete a stored file (local dashboard only)."""
    try:
        removed = mgrs.storage.remove(path)
    except StorageError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not removed:
        raise HTTPException(status_code=404, detail="File not found")
    # Keep history but mark the stored file row as gone.
    with mgrs.db.cursor() as cur:
        cur.execute("DELETE FROM stored_files WHERE stored_path = ?", (path,))
    return {"status": "deleted", "path": path}


# --------------------------------------------------------------------------- #
# ZIP packaging
# --------------------------------------------------------------------------- #
def _collect_zip_entries(root: Path, selected: list[str]) -> list[tuple[Path, str]]:
    """Expand selected files/folders into (absolute_path, archive_name) pairs."""
    entries: list[tuple[Path, str]] = []
    seen: set[str] = set()
    for rel in selected:
        rel_clean = rel.replace("\\", "/").strip("/")
        if not rel_clean or ".." in rel_clean.split("/"):
            continue
        target = (root / rel_clean).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            continue
        if target.is_file():
            arcname = target.relative_to(root).as_posix()
            if arcname not in seen:
                seen.add(arcname)
                entries.append((target, arcname))
        elif target.is_dir():
            for sub in sorted(target.rglob("*")):
                if sub.is_file():
                    arcname = sub.relative_to(root).as_posix()
                    if arcname not in seen:
                        seen.add(arcname)
                        entries.append((sub, arcname))
    return entries


@router.get("/zip")
def zip_download(
    request: Request,
    mgrs: Annotated[Managers, Depends(get_managers)],
    ctx: Annotated[AuthContext, Depends(require_auth)],
    path: Annotated[list[str], Query()] = [],
    name: Optional[str] = Query(default=None),
):
    """Package selected files/folders into a ZIP and stream it as a download."""
    if not path:
        raise HTTPException(status_code=400, detail="Select at least one file or folder")

    root = mgrs.storage.storage_root
    entries = _collect_zip_entries(root, path)
    if not entries:
        raise HTTPException(status_code=404, detail="No files found for the selection")

    zip_name = mgrs.storage.sanitize_filename(
        name or f"AirLink-{datetime.now().strftime('%Y%m%d-%H%M%S')}.zip"
    )
    if not zip_name.lower().endswith(".zip"):
        zip_name += ".zip"

    temp_root = mgrs.storage.temp_root
    temp_root.mkdir(parents=True, exist_ok=True)
    fd, zip_path_str = tempfile.mkstemp(prefix="airlink_zip_", suffix=".zip", dir=str(temp_root))
    os.close(fd)
    zip_path = Path(zip_path_str)

    try:
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
            for file_path, arcname in entries:
                zf.write(file_path, arcname=arcname)
    except Exception as exc:
        zip_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"Failed to create ZIP: {exc}")

    zip_size = zip_path.stat().st_size
    transfer_id = record_transfer(
        mgrs,
        device_id=ctx.device_id,
        direction="download",
        filename=zip_name,
        stored_path=None,
        total_size=zip_size,
        bytes_transferred=zip_size,
        status="completed",
    )

    def cleanup() -> None:
        zip_path.unlink(missing_ok=True)

    return FileResponse(
        path=str(zip_path),
        media_type="application/zip",
        filename=zip_name,
        headers={"Content-Disposition": _content_disposition(zip_name)},
        background=BackgroundTask(cleanup),
    )
