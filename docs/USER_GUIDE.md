# AirLink — User Guide

> **What you need:** a Windows 11 PC, an iPhone with Safari, and both devices
> connected to the **same Wi-Fi router**. No internet, no cloud, no USB cable,
> and no app installation on the iPhone.

---

## 1. Starting AirLink

1. Double-click **AirLinkLauncher.exe** (or run `python -m airlink.launcher`).
2. Click **Browse…** and choose the destination folder for received files.
3. Click **Start AirLink**. The dashboard opens in your browser.

The server runs **only** while the launcher says it's running. It never starts
automatically at Windows boot, and it never touches the public internet.

### Launcher controls

| Control        | What it does                                              |
| -------------- | --------------------------------------------------------- |
| Browse…        | Picks the folder where uploaded files land               |
| Port           | The TCP port to listen on (default 8765)                 |
| Start AirLink  | Starts the server and opens the dashboard                 |
| Stop           | Stops the server (uploads are cleaned up, nothing corrupt) |
| LAN address    | Click to copy the connection URL for the iPhone           |
| Open dashboard | Reopens the dashboard in the browser                      |

---

## 2. The desktop dashboard

The dashboard is available **only on the PC** (typing the PC's LAN address in
the iPhone's browser opens the iPhone interface instead).

### Overview
- **QR code** — scan it with the iPhone Camera to open AirLink.
- **Address** — the exact URL the iPhone needs (click to copy).
- **Pairing code** — an 8-character code. The iPhone enters this to pair.
  Click **New code** to regenerate.
- **iPhone** stat — how many iPhones are online right now.
- **Active transfers** — live progress bars, speed, and ETA for running
  transfers (updates in real time over WebSocket).
- **Storage free** — available space in the destination folder.

### Files
Lists every file in the destination folder. Use **Download** to send a file to
your own browser, or **Delete** to remove it from storage.

### Devices
Shows every device that has paired. **Unpair** revokes that device's access.

### History
A log of all uploads and downloads with size, direction, device, status, and
time.

### Settings
- Connection details (address, port, chunk size, limits).
- Storage location and free space.
- Windows Firewall instructions specific to your port.

### Stop server
The **Stop server** button (sidebar) shuts AirLink down cleanly.

---

## 3. iPhone — Send files to the PC

1. Scan the QR code (or enter the address) and enter the pairing code.
2. On the **Send** tab, choose one of:

   - **Photos** — opens your photo library (multi-select).
   - **Videos** — opens your video library (multi-select).
   - **Files** — opens the Files app for any document type.
   - **Folder** — pick a whole folder (structure is preserved) — *where
     supported by the browser*.

3. Tap **Send All**. Your PC keeps the **original files** — photos and videos
   are never recompressed or converted.

Watch progress in the **Transferring** list: per-file progress, current speed,
percentage, and estimated time remaining. Cancel any file (or all) with the ✕
button.

> **Quality note:** files are transferred byte-for-byte (chunked uploads with
> SHA-256 integrity verification at the end).

---

## 4. iPhone — Receive files from the PC

1. Open the **Receive** tab. It lists the files in the PC's destination
   folder.
2. Tap a file to download it to your iPhone (Safari saves it to **Files →
   Downloads / On My iPhone**).
3. Use the folder checkboxes to multi-select, then **Download** to collect
   everything into a ZIP.
4. Use the **ZIP** button next to a folder to download the whole folder as a
   ZIP.

Downloaded files keep their original names and bytes.

---

## 5. Activity

The **Activity** tab shows transfers sent by your iPhone: file, direction,
size, device, status, and time.

---

## 6. Pairing, security, and privacy

- The server binds to your local network only; the QR/URL works on the LAN.
- A random **pairing code** expires after a few minutes and is consumed on
  first use.
- Each paired device receives a time-limited session token.
- Any unknown device is rejected with `401`.
- File paths are validated: path traversal is blocked, filename collisions
  are resolved automatically (`name (1).jpg`), and transfers land only inside
  the folder you chose.

---

## 7. Stopping

- In the launcher, click **Stop** (or close the launcher window and confirm).
- The dashboard's **Stop server** button also stops it.
- Temporary transfer data is removed; completed files remain in the
  destination folder.
