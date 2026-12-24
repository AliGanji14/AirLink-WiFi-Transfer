# AirLink 📡

**Bidirectional local Wi-Fi file transfer between a Windows 11 PC and an iPhone — no internet, no cloud, no USB cable, and no app to install on the iPhone.**

AirLink turns your Windows PC into a tiny local file server. Scan a QR code with your iPhone's camera, enter a one-time pairing code, and move photos, videos, and documents in both directions over your home Wi-Fi — byte-for-byte, with resumable transfers and SHA-256 verification.

<p align="center">
  <img src="airlink/frontend/images/dashboard.png" alt="AirLink desktop dashboard" width="640">
  &nbsp;
  <img src="airlink/frontend/images/iphone-send.png" alt="AirLink iPhone send screen" width="190">
</p>

---

## Features

| Area | Details |
| ---- | ------- |
| **Launcher** | Minimal Tkinter panel: storage picker, port, start/stop, status, LAN IP, open browser. Never auto-starts at boot. |
| **Backend** | FastAPI + Uvicorn + WebSocket. SQLite for devices, sessions, history, and resumable upload state. |
| **Transfer engine** | Chunked resumable uploads (out-of-order safe), streaming downloads with HTTP Range, SHA-256 verification, retry, concurrency, cancellation, speed/ETA, temp cleanup. |
| **Security** | Random 8-character pairing codes, time-limited session tokens, path-traversal protection, size limits, LAN-only binding, localhost-only dashboard. |
| **Dashboard** | QR code, pairing code, connected devices, live transfers, history, file browser, storage status, firewall guide, light/dark mode. |
| **iPhone UI** | Photos, videos, files, and folder pickers; send with progress and cancel; receive files plus ZIP folder downloads; activity log; resume support. |
| **Guide** | Built-in step-by-step English guide with real screenshots: open the **Guide** tab in the dashboard or visit `/guide`. |
| **Design** | Apple-inspired, responsive, Safari-friendly, light + dark themes. |

---

## Requirements

- **Windows 11** (the launcher is a Windows executable; the server also runs from source on Windows)
- **iPhone** with Safari on the **same Wi-Fi network** as the PC
- For running from source: **Python 3.10+**

No internet connection is needed after installation; devices only need to reach each other on the local network.

---

## Quick start

### Option A — prebuilt executable (recommended)

1. Download the latest **`AirLinkLauncher.exe`** from the **Releases** page.
2. Double-click it, choose a **storage folder**, and click **Start AirLink**.
3. The dashboard opens in your browser — scan the **QR code** with your iPhone Camera and enter the **pairing code**.

### Option B — run from source

```bat
pip install -r requirements.txt
python -m airlink.launcher
```

Then pick a storage folder in the launcher and click **Start AirLink**.

---

## Using AirLink

1. Make sure your iPhone and PC are on the **same Wi-Fi**.
2. Start AirLink and choose where received files should be saved.
3. On the dashboard, scan the **QR code** with your iPhone (or open the displayed address in Safari).
4. Enter the 8-character **pairing code** to connect.
5. **Send → Photos / Videos / Files / Folder → Send All** to move files from iPhone to PC.
6. Open **Receive** on the iPhone to download PC files (single files, multi-select ZIP, or a whole folder as ZIP).

The full step-by-step walkthrough with screenshots is built into the app:
dashboard **Guide** tab or `/guide`.

---

## How it works

- The **launcher** (Tkinter) only controls the local server — it never becomes a full desktop app or starts at boot.
- The **backend** (FastAPI + Uvicorn) binds to the local network and serves the dashboard to the host machine and the mobile interface to paired devices.
- Uploads are split into **chunks** with resume state persisted in SQLite; chunks may arrive out of order and are assembled at fixed offsets.
- Downloads stream from disk with **HTTP Range** support.
- Every completed transfer is verified with **SHA-256**; transfers report live progress, speed, and ETA over **WebSocket**.

---

## Project structure

```
AirLink/
├── airlink/
│   ├── launcher/          # Tkinter control panel
│   ├── backend/           # FastAPI app, routes, engine, storage, auth, WebSocket
│   ├── frontend/          # dashboard.html, iphone.html, guide.html, css/, js/, images/
│   ├── tests/             # 46 automated tests
│   └── config.py          # settings & paths
├── packaging/             # PyInstaller spec + build script + icon
├── docs/                  # Installation, user guide, troubleshooting
├── requirements.txt       # runtime dependencies
├── requirements-dev.txt   # testing + packaging dependencies
├── install.bat            # one-click setup & test script (Windows)
└── pyproject.toml         # pytest configuration
```

Build output (`dist/`), virtual environments, caches, and runtime data are ignored by git.

---

## Security & privacy

- The server is designed for the **local network only** and never calls the internet.
- The **dashboard and pairing-code creation** are restricted to the host machine (`127.0.0.1`).
- Each paired device gets a **time-limited session token**; devices can be unpaired from the dashboard.
- Pairing codes are random, expire after a few minutes, and are single-use.
- All file paths are validated: directory traversal is blocked and filename collisions are resolved automatically.
- The JWT signing key is generated on first run and stored locally in `.airlink_data/secret.key` — it is never committed to git. You can supply your own with the `AIRLINK_SECRET_KEY` environment variable.
- Runtime data (`.airlink_data/`, `AirLink Storage/`, `.airlink_tmp/`) is git-ignored.

---

## Testing

```bat
pip install -r requirements-dev.txt
python -m pytest airlink/tests -q
```

**46 tests** cover the network/storage helpers, the transfer engine, concurrent database access, and the full HTTP API (pairing, uploads, Range downloads, ZIP, history, guide assets).

---

## Building the executable

```bat
pip install -r requirements-dev.txt
python packaging/build.py
```

Output: `dist/AirLinkLauncher.exe` (single file, ~36 MB).

---

## Documentation

- [Installation guide](docs/INSTALL.md)
- [User guide](docs/USER_GUIDE.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)

---

## License

No license has been chosen yet.
