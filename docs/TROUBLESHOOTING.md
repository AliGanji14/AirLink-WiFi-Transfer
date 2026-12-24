# AirLink — Troubleshooting

## Symptom → Fix

### The iPhone cannot open the AirLink page
1. Confirm both devices are on the **same Wi-Fi network** (same router).
2. In the launcher, check the **LAN address** — it must be a `192.168.x.x` /
   `10.x.x.x` address, not `127.0.0.1`.
3. Allow the port in **Windows Firewall** (see Settings → Windows Firewall on
   the dashboard or `docs/INSTALL.md`). This is the most common cause.
4. If you use a guest/hotspot network or "AP isolation" is enabled on the
   router, devices cannot see each other — turn off AP isolation or use the
   main network.

### "Port is already in use"
Another program is using the port. Change the **Port** field in the launcher
and restart.

### The pairing code does not work
- Codes **expire after ~10 minutes** and are consumed on first use. Click
  **New code** on the dashboard and try again.
- Make sure the code in Safari matches the code on the dashboard exactly.

### iPhone was paired but can't connect again
Session tokens expire after **2 hours**. Re-enter a fresh pairing code. If the
device is listed on the dashboard's **Devices** page, you can **Unpair** it
first for a clean re-pair.

### Upload fails mid-way
- Keep the iPhone screen awake during large transfers.
- Uploads are **resumable**: retry the file and it resumes from where it
  stopped (chunks already received on the PC are not re-sent).
- Check the destination drive has free space (shown on the dashboard).

### Photos/Videos open but stay at 0% on the PC
Large video files take time to transfer over Wi-Fi; progress updates per
chunk. Give it a moment. The **active transfers** list on the dashboard shows
the live speed.

### "SHA-256 verification failed"
The transfer was corrupted. Re-send the file. (Verification runs automatically
on every completed transfer.)

### Folder button does nothing
Folder picking (`webkitdirectory`) is only supported by newer iOS Safari /
Files integrations. Fall back to **Files** and multi-select, or choose the
folder's contents manually.

### Dashboard opens but looks broken (white page / missing styles)
Hard-refresh: hold **Ctrl+F5** in the browser. Then clear the site's cache
(Settings → Privacy → Website Data).

### Server stopped but files are missing
Files already stored in the destination folder are kept. Only **temporary
in-progress** upload data is cleaned on stop.

### Windows SmartScreen warning on the .exe
The executable is unsigned (home-built). Click **More info → Run anyway**.
Build it yourself with `python packaging/build.py` if you prefer.

---
## Still stuck?
- Reinstall dependencies: `pip install -r requirements.txt`.
- Confirm Python version: `python --version` (3.10+).
- Install development dependencies and run the tests to check your setup:
  `pip install -r requirements-dev.txt` then `python -m pytest airlink/tests -q`
  (should report **46 passed**).
- Rebuild the executable: `python packaging/build.py`.
