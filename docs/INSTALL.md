# AirLink — Installation Guide

AirLink transfers files between your Windows 11 PC and iPhone over your local
Wi-Fi. No internet, no cloud, no USB cable, and no iPhone app required.

---

## Option A — Use the prebuilt executable (recommended)

1. Download **`AirLinkLauncher.exe`** from the project's GitHub **Releases**
   page (or build it yourself — see the last section of this guide).
2. Copy the file to any folder on your PC and double-click it. A small
   launcher window appears.
3. Click **Browse…**, pick the folder where you want received files to be
   stored, enter a port (8765 by default), then click **Start AirLink**.
4. The dashboard opens automatically in your default browser.

That's it. Nothing installs, nothing starts at Windows boot.

> You must have Python available **only** if you build from source
> (Option B). The `.exe` is fully self-contained.

---

## Option B — Run from source

### 1. Install Python 3.10+

Download Python 3.10 or newer (3.14 works) from <https://python.org>.
During installation, tick **"Add python.exe to PATH"**.

### 2. Get the source

Keep the project folder (`AirLink`) in a stable location, e.g.
`C:\Users\You\AirLink`.

### 3. Install dependencies

Open **Command Prompt** in the `AirLink` folder and run:

```bat
pip install -r requirements.txt
```

### 4. Start AirLink

```bat
python -m airlink.launcher
```

The launcher window appears; pick a storage folder and click **Start AirLink**.

---

## Windows Firewall (required for iPhone access)

If your iPhone cannot connect, allow the port through the firewall:

1. Open **Windows Defender Firewall with Advanced Security**.
2. **Inbound Rules** → **New Rule…** → **Port**.
3. Select **TCP**, specific local ports: **8765** (or your chosen port).
4. **Allow the connection**, enable **Private** profile (and Public if you
   use untrusted Wi-Fi).
5. Name it **AirLink** and finish.

If you run from source, alternatively allow `python.exe` through
"Allow an app through Windows Firewall".

On the dashboard, **Settings → Windows Firewall** shows these steps with
your exact port.

---

## Connecting your iPhone

1. Make sure the iPhone is on the **same Wi-Fi router** as the PC.
2. Open the **Camera** app on the iPhone and point it at the QR code on the
   dashboard — tap the notification to open AirLink.
   *Or* open Safari and enter `http://<PC-IP>:<port>` (shown under
   **Address** on the dashboard).
3. Enter the 8-character **pairing code** shown on the dashboard.
4. Done — the iPhone shows the Send / Receive / Activity screens.

---

## Running the automated tests

Install the development dependencies (this includes `pytest` and `httpx`),
then run the test suite:

```bat
pip install -r requirements-dev.txt
python -m pytest airlink/tests -q
```

Expected output: **46 passed** (network, storage security, transfer engine,
and full API round-trips).

---

## Building the Windows executable yourself

Install the development dependencies (this includes PyInstaller), then run:

```bat
pip install -r requirements-dev.txt
python packaging/build.py
```

Output: `dist/AirLinkLauncher.exe` (single file, ~36 MB).
