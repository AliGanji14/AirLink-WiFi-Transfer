"""AirLink Tkinter launcher.

A minimal control panel that:
- lets the user pick the storage destination,
- starts/stops the FastAPI server on the LAN,
- shows status, LAN IP, QR link, and opens the dashboard in a browser.

It is intentionally lightweight: the real UI lives in the browser.
"""

from __future__ import annotations

import socket
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, ttk

from .. import __version__
from ..config import AppConfig
from ..backend.network import get_lan_ipv4, is_port_available

BRAND_BG = "#0b0b0f"
BRAND_FG = "#f5f5f7"
BRAND_ACCENT = "#0a84ff"
BRAND_MUTED = "#a1a1a8"
BRAND_OK = "#30d158"
BRAND_ERR = "#ff453a"
BRAND_CARD = "#18181d"


class LauncherApp:
    """Tkinter control panel for the AirLink server."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(f"AirLink Launcher v{__version__}")
        self.root.geometry("460x560")
        self.root.minsize(430, 540)
        self.root.configure(bg=BRAND_BG)
        try:
            self.root.iconbitmap(default="")
        except tk.TclError:
            pass

        self.config: AppConfig | None = None
        self.server_thread: threading.Thread | None = None
        self.uvicorn_server = None
        self.running = False
        self.storage_var = tk.StringVar(value="")
        self.port_var = tk.StringVar(value="8765")
        self.status_var = tk.StringVar(value="Stopped")
        self.ip_var = tk.StringVar(value="—")

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._detect_ip()

    # ------------------------------------------------------------------ #
    # UI construction
    # ------------------------------------------------------------------ #
    def _build_ui(self) -> None:
        pad = {"padx": 22, "pady": (0, 8)}

        title = tk.Label(
            self.root, text="AirLink", font=("SF Pro Display", 26, "bold"),
            fg=BRAND_FG, bg=BRAND_BG,
        )
        title.pack(anchor="w", padx=22, pady=(22, 0))
        subtitle = tk.Label(
            self.root, text="Bidirectional Wi-Fi transfer · PC ⇆ iPhone",
            font=("Segoe UI", 11), fg=BRAND_MUTED, bg=BRAND_BG,
        )
        subtitle.pack(anchor="w", **pad)

        # --- Storage section ---
        card = tk.Frame(self.root, bg=BRAND_CARD, padx=16, pady=14)
        card.pack(fill="x", padx=22, pady=(14, 8))
        tk.Label(card, text="Storage folder", font=("Segoe UI", 10, "bold"),
                 fg=BRAND_MUTED, bg=BRAND_CARD).pack(anchor="w")
        row = tk.Frame(card, bg=BRAND_CARD)
        row.pack(fill="x", pady=(6, 0))
        entry = tk.Entry(row, textvariable=self.storage_var, font=("Segoe UI", 10),
                         bg="#232329", fg=BRAND_FG, relief="flat", insertbackground=BRAND_FG)
        entry.pack(side="left", fill="x", expand=True, ipady=5)
        browse = tk.Button(
            row, text="Browse…", font=("Segoe UI", 10, "bold"),
            bg=BRAND_ACCENT, fg="white", relief="flat", padx=12, cursor="hand2",
            command=self._pick_folder,
        )
        browse.pack(side="left", padx=(8, 0))

        # --- Port ---
        port_row = tk.Frame(self.root, bg=BRAND_BG)
        port_row.pack(fill="x", padx=22, pady=(4, 0))
        tk.Label(port_row, text="Port", font=("Segoe UI", 10), fg=BRAND_MUTED,
                 bg=BRAND_BG).pack(side="left")
        port_entry = tk.Entry(port_row, textvariable=self.port_var, width=7,
                              font=("Segoe UI", 10), bg="#232329", fg=BRAND_FG,
                              relief="flat", insertbackground=BRAND_FG)
        port_entry.pack(side="left", padx=8, ipady=3)

        # --- Start / Stop buttons ---
        btn_row = tk.Frame(self.root, bg=BRAND_BG)
        btn_row.pack(fill="x", padx=22, pady=(14, 4))
        self.start_btn = tk.Button(
            btn_row, text="Start AirLink", font=("Segoe UI", 12, "bold"),
            bg=BRAND_ACCENT, fg="white", relief="flat", padx=18, pady=9,
            cursor="hand2", command=self._start,
        )
        self.start_btn.pack(side="left", fill="x", expand=True)
        self.stop_btn = tk.Button(
            btn_row, text="Stop", font=("Segoe UI", 12, "bold"),
            bg="#3a3a40", fg=BRAND_FG, relief="flat", padx=18, pady=9,
            cursor="hand2", state="disabled", command=self._stop,
        )
        self.stop_btn.pack(side="left", padx=(8, 0))

        # --- Status card ---
        status_card = tk.Frame(self.root, bg=BRAND_CARD, padx=16, pady=14)
        status_card.pack(fill="x", padx=22, pady=(10, 8))
        top = tk.Frame(status_card, bg=BRAND_CARD)
        top.pack(fill="x")
        tk.Label(top, text="Status", font=("Segoe UI", 10, "bold"),
                 fg=BRAND_MUTED, bg=BRAND_CARD).pack(side="left")
        self.status_label = tk.Label(
            top, textvariable=self.status_var, font=("Segoe UI", 10, "bold"),
            fg=BRAND_ERR, bg=BRAND_CARD,
        )
        self.status_label.pack(side="right")

        ip_row = tk.Frame(status_card, bg=BRAND_CARD)
        ip_row.pack(fill="x", pady=(8, 0))
        tk.Label(ip_row, text="LAN address", font=("Segoe UI", 10),
                 fg=BRAND_MUTED, bg=BRAND_CARD).pack(side="left")
        self.ip_label = tk.Label(ip_row, textvariable=self.ip_var, font=("Consolas", 11, "bold"),
                                 fg=BRAND_FG, bg=BRAND_CARD, cursor="hand2")
        self.ip_label.pack(side="right")
        self.ip_label.bind("<Button-1>", self._copy_ip)

        self.open_btn = tk.Button(
            status_card, text="Open dashboard in browser", font=("Segoe UI", 10, "bold"),
            bg="#2c2c34", fg=BRAND_FG, relief="flat", pady=7, cursor="hand2",
            state="disabled", command=self._open_dashboard,
        )
        self.open_btn.pack(fill="x", pady=(10, 0))

        # --- Firewall hint ---
        hint = tk.Label(
            self.root,
            text="First time? Allow AirLink (Python) through Windows Firewall for "
                 "connections from your iPhone.\nBoth devices must be on the same Wi-Fi network.",
            font=("Segoe UI", 9), fg=BRAND_MUTED, bg=BRAND_BG, justify="left",
            wraplength=400,
        )
        hint.pack(anchor="w", padx=26, pady=(8, 0))

        footer = tk.Label(
            self.root, text=f"v{__version__} · Runs only when you start it — never at boot",
            font=("Segoe UI", 8), fg="#6f6f77", bg=BRAND_BG,
        )
        footer.pack(side="bottom", pady=10)

    # ------------------------------------------------------------------ #
    # Actions
    # ------------------------------------------------------------------ #
    def _pick_folder(self) -> None:
        chosen = filedialog.askdirectory(title="Choose where AirLink stores transferred files")
        if chosen:
            self.storage_var.set(chosen.replace("/", "\\"))

    def _detect_ip(self) -> None:
        def work():
            ip = get_lan_ipv4()
            self.ip_var.set(ip)
        self.root.after(200, work)

    def _copy_ip(self, _event=None) -> None:
        ip = self.ip_var.get()
        if ip and ip != "—":
            self.root.clipboard_clear()
            self.root.clipboard_append(f"http://{ip}:{self.port_var.get().strip() or 8765}/")
            messagebox.showinfo("Copied", f"Copied http://{ip}:{self.port_var.get().strip() or 8765}/ to the clipboard.")

    def _open_dashboard(self) -> None:
        port = self.port_var.get().strip() or "8765"
        webbrowser.open(f"http://127.0.0.1:{port}/")

    def _start(self) -> None:
        if self.running:
            return
        storage = self.storage_var.get().strip()
        if not storage:
            messagebox.showwarning("Storage folder", "Choose a storage folder first.")
            return
        try:
            port = int(self.port_var.get().strip() or "8765")
        except ValueError:
            messagebox.showerror("Invalid port", "Port must be a number between 1 and 65535.")
            return
        if not (1 <= port <= 65535):
            messagebox.showerror("Invalid port", "Port must be between 1 and 65535.")
            return
        if not is_port_available("127.0.0.1", port):
            messagebox.showerror(
                "Port busy",
                f"Port {port} is already in use.\nClose the other app or pick a different port.",
            )
            return

        self.config = AppConfig(port=port, storage_path=storage)
        self.status_var.set("Starting…")
        self.status_label.config(fg="#ff9f0a")
        self.start_btn.config(state="disabled")
        self.stop_btn.config(state="normal")

        self.server_thread = threading.Thread(target=self._run_server, daemon=True)
        self.server_thread.start()

        # Wait for the server to come up, then open the dashboard.
        def wait_and_open():
            for _ in range(60):
                if not self.running:
                    return
                if is_port_available("127.0.0.1", port) is False:  # responding
                    self.root.after(0, lambda: (
                        self.status_var.set("Running"),
                        self.status_label.config(fg=BRAND_OK),
                        self.open_btn.config(state="normal"),
                        self._open_dashboard(),
                    ))
                    return
                time.sleep(0.25)
        threading.Thread(target=wait_and_open, daemon=True).start()

    def _run_server(self) -> None:
        import uvicorn
        cfg = self.config
        app = _build_app(cfg)
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                host=cfg.host,
                port=cfg.port,
                log_level="warning",
                access_log=False,
            )
        )
        self.uvicorn_server = server
        self.running = True
        try:
            server.run()
        except Exception:
            pass
        finally:
            self.running = False
            self.root.after(0, lambda: (
                self.status_var.set("Stopped"),
                self.status_label.config(fg=BRAND_ERR),
                self.start_btn.config(state="normal"),
                self.stop_btn.config(state="disabled"),
                self.open_btn.config(state="disabled"),
            ))

    def _stop(self) -> None:
        if self.uvicorn_server is not None:
            self.uvicorn_server.should_exit = True
        self.status_var.set("Stopping…")
        self.status_label.config(fg="#ff9f0a")
        self.stop_btn.config(state="disabled")

    def _on_close(self) -> None:
        if self.running:
            if not messagebox.askyesno("AirLink is running", "Stop the server and exit AirLink?"):
                return
            if self.uvicorn_server is not None:
                self.uvicorn_server.should_exit = True
            self.root.after(300, self.root.destroy)
        else:
            self.root.destroy()


def _build_app(cfg: AppConfig):
    """Import and build the FastAPI app (deferred to keep launcher startup snappy)."""
    from ..backend.app import create_app
    return create_app(cfg)


def main() -> None:
    root = tk.Tk()
    app = LauncherApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
