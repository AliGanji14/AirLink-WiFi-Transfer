"""WebSocket manager for real-time transfer progress updates.

Connected clients (desktop dashboard and iPhone) subscribe to transfer
progress events. The manager broadcasts progress snapshots to all subscribers.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Set

from fastapi import WebSocket, WebSocketDisconnect

logger = logging.getLogger("airlink.websocket")


class WebSocketManager:
    """Manages active WebSocket connections and broadcasts JSON messages."""

    def __init__(self) -> None:
        self._connections: Set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            self._connections.add(websocket)
        logger.info("WebSocket connected (%d total)", len(self._connections))

    async def disconnect(self, websocket: WebSocket) -> None:
        async with self._lock:
            self._connections.discard(websocket)
        logger.info("WebSocket disconnected (%d total)", len(self._connections))

    async def broadcast(self, message: dict) -> None:
        """Send a JSON message to every connected client.

        Dead connections are removed automatically.
        """
        payload = json.dumps(message, default=str)
        async with self._lock:
            targets = list(self._connections)
        dead: list[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_text(payload)
            except Exception:
                dead.append(ws)
        if dead:
            async with self._lock:
                for ws in dead:
                    self._connections.discard(ws)

    async def send_progress(self, progress) -> None:
        """Broadcast a TransferProgress object to all clients."""
        await self.broadcast({
            "type": "transfer_progress",
            "transfer_id": progress.transfer_id,
            "direction": progress.direction,
            "filename": progress.filename,
            "total_size": progress.total_size,
            "bytes_transferred": progress.bytes_transferred,
            "percent": progress.percent,
            "speed_bps": progress.speed_bps,
            "eta_seconds": progress.eta_seconds,
            "status": progress.status,
            "error": progress.error,
            "sha256": progress.sha256,
        })

    @property
    def connection_count(self) -> int:
        return len(self._connections)
