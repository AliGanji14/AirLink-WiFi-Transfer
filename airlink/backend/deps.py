"""Shared FastAPI dependencies for AirLink."""

from __future__ import annotations

from fastapi import Request

from .auth import AuthManager
from .database import Database
from .storage import StorageManager
from .transfer import TransferEngine
from .websocket_manager import WebSocketManager


class Managers:
    """Container exposing the shared managers on app.state."""

    def __init__(
        self,
        auth: AuthManager,
        db: Database,
        storage: StorageManager,
        transfer: TransferEngine,
        ws: WebSocketManager,
        config,
    ) -> None:
        self.auth = auth
        self.db = db
        self.storage = storage
        self.transfer = transfer
        self.ws = ws
        self.config = config


def get_managers(request: Request) -> Managers:
    state = request.app.state
    return Managers(
        auth=state.auth,
        db=state.db,
        storage=state.storage,
        transfer=state.transfer,
        ws=state.ws,
        config=state.config,
    )
