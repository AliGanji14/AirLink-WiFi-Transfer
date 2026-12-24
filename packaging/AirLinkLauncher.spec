# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec: AirLinkLauncher.exe (Windows GUI, tkinter).

Build with:
    pyinstaller --clean packaging/AirLinkLauncher.spec
Output lands in dist/AirLinkLauncher/AirLinkLauncher.exe
"""

from PyInstaller.utils.hooks import collect_data_files, collect_submodules
import os

# Static web assets must be bundled so the FastAPI server can serve them.
datas = collect_data_files("airlink", includes=["frontend/**/*"]) or [
    ("airlink/frontend", "airlink/frontend"),
]

hiddenimports = (
    collect_submodules("uvicorn")
    + collect_submodules("uvicorn.protocols")
    + collect_submodules("uvicorn.loops")
    + collect_submodules("fastapi")
    + collect_submodules("starlette")
    + collect_submodules("jose")
    + collect_submodules("passlib")
    + collect_submodules("qrcode")
    + collect_submodules("websockets")
    + collect_submodules("multipart")
    + [
        "airlink",
        "airlink.config",
        "airlink.backend",
        "airlink.backend.app",
        "airlink.backend.auth",
        "airlink.backend.database",
        "airlink.backend.deps",
        "airlink.backend.network",
        "airlink.backend.storage",
        "airlink.backend.transfer",
        "airlink.backend.websocket_manager",
        "airlink.backend.api",
        "airlink.backend.api.auth",
        "airlink.backend.api.devices",
        "airlink.backend.api.files",
        "airlink.backend.api.security",
        "airlink.backend.api.system",
        "airlink.backend.api.transfers",
    ]
)

a = Analysis(
    [os.path.join(os.getcwd(), "packaging", "launcher_entry.py")],
    pathex=[os.getcwd()],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "tests", "PyInstaller"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="AirLinkLauncher",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,          # windowed GUI (no console window)
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=os.path.join(os.getcwd(), "packaging", "airlink.ico")
    if os.path.exists(os.path.join(os.getcwd(), "packaging", "airlink.ico")) else None,
)
