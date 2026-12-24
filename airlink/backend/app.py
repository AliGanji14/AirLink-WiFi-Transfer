"""AirLink FastAPI application factory.

Wires together config, database, auth, storage, transfer engine, and
WebSocket manager, then mounts the API routes and static frontend.
"""

from __future__ import annotations

import asyncio
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from ..config import AppConfig
from .network import get_lan_ipv4
from .auth import AuthManager
from .database import Database
from .storage import StorageManager
from .transfer import TransferEngine
from .websocket_manager import WebSocketManager


def _frontend_dir() -> Path:
    """Locate the bundled frontend, working in dev and frozen builds."""
    here = Path(__file__).resolve().parent.parent  # .../airlink
    candidate = here / "frontend"
    if candidate.is_dir():
        return candidate
    # PyInstaller onefile: data is unpacked into sys._MEIPASS.
    if getattr(sys, "frozen", False):
        bundled = Path(sys._MEIPASS) / "airlink" / "frontend"
        if bundled.is_dir():
            return bundled
    return candidate


def create_app(config: AppConfig | None = None) -> FastAPI:
    """Build and configure the FastAPI application."""
    config = config or AppConfig()
    config.ensure_dirs()

    db = Database(config.db_path)
    db.connect()

    storage = StorageManager(config)
    auth = AuthManager(config, db)
    transfer = TransferEngine(config, storage, db)
    ws = WebSocketManager()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        loop = asyncio.get_running_loop()

        def progress_cb(progress) -> None:
            try:
                asyncio.run_coroutine_threadsafe(ws.send_progress(progress), loop)
            except Exception:
                pass

        transfer.set_progress_callback(progress_cb)
        try:
            yield
        finally:
            # Controlled shutdown: clean temporary uploads and close the DB.
            try:
                transfer.storage.cleanup_all_temp()
            except Exception:
                pass
            try:
                db.close()
            except Exception:
                pass

    app = FastAPI(title="AirLink", version="1.0.0", lifespan=lifespan)

    import time as _time
    app.state.started_at = _time.time()
    app.state.config = config
    app.state.db = db
    app.state.storage = storage
    app.state.auth = auth
    app.state.transfer = transfer
    app.state.ws = ws

    # CORS is permissive because the server is LAN-bound only: it is never
    # exposed to the public internet.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    from .api import auth as auth_api
    from .api import devices as devices_api
    from .api import files as files_api
    from .api import system as system_api
    from .api import transfers as transfers_api

    app.include_router(auth_api.router, prefix="/api")
    app.include_router(transfers_api.router, prefix="/api")
    app.include_router(files_api.router, prefix="/api")
    app.include_router(devices_api.router, prefix="/api")
    app.include_router(system_api.router, prefix="/api")

    # WebSocket endpoint for real-time progress broadcasts.
    @app.websocket("/ws")
    async def websocket_endpoint(websocket):
        # Allow localhost clients; LAN clients must present a valid token.
        client_host = websocket.client.host if websocket.client else ""
        is_local = client_host in ("127.0.0.1", "::1", "localhost", "testclient")
        token = websocket.query_params.get("token")
        if not is_local and (not token or auth.verify_session_token(token) is None):
            await websocket.close(code=1008)
            return
        await ws.connect(websocket)
        try:
            while True:
                await websocket.receive_text()
        except Exception:
            pass
        finally:
            await ws.disconnect(websocket)

    # Frontend routes: dashboard only from localhost, iPhone page for LAN.
    frontend_dir = _frontend_dir()

    @app.get("/")
    async def index(request: Request):
        from fastapi.responses import FileResponse
        client = request.client.host if request.client else ""
        if client in ("127.0.0.1", "::1", "localhost", "testclient"):
            return FileResponse(frontend_dir / "dashboard.html")
        return FileResponse(frontend_dir / "iphone.html")

    @app.get("/iphone")
    async def iphone_page():
        from fastapi.responses import FileResponse
        return FileResponse(frontend_dir / "iphone.html")

    @app.get("/guide")
    async def guide_page():
        """Step-by-step usage guide (works on host and LAN)."""
        from fastapi.responses import FileResponse
        return FileResponse(frontend_dir / "guide.html")

    @app.get("/dashboard")
    async def dashboard_page(request: Request):
        from fastapi.responses import FileResponse, JSONResponse
        client = request.client.host if request.client else ""
        if client not in ("127.0.0.1", "::1", "localhost", "testclient"):
            return JSONResponse(
                {"detail": "Dashboard is only available on the host machine"},
                status_code=403,
            )
        return FileResponse(frontend_dir / "dashboard.html")

    if frontend_dir.is_dir():
        app.mount("/static", StaticFiles(directory=str(frontend_dir)), name="static")

    return app
