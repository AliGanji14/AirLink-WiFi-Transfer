/* AirLink shared client utilities: API, WebSocket, formatting, theme, toasts. */

/* ---------------- Helpers ---------------- */
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function escapeHtml(str) {
  return String(str ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

function formatBytes(bytes, decimals = 1) {
  if (bytes === 0 || bytes == null) return "0 B";
  const k = 1024;
  const sizes = ["B", "KB", "MB", "GB", "TB"];
  const i = Math.min(Math.floor(Math.log(Math.abs(bytes)) / Math.log(k)), sizes.length - 1);
  const value = bytes / Math.pow(k, i);
  return `${value.toFixed(i === 0 ? 0 : decimals)} ${sizes[i]}`;
}

function formatSpeed(bps) {
  if (!bps || bps <= 0) return "—";
  return `${formatBytes(bps)}/s`;
}

function formatEta(seconds) {
  if (seconds == null || !isFinite(seconds) || seconds < 0) return "—";
  const s = Math.round(seconds);
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60), rs = s % 60;
  if (m < 60) return `${m}m ${rs}s`;
  const h = Math.floor(m / 60), rm = m % 60;
  return `${h}h ${rm}m`;
}

function formatTime(iso) {
  if (!iso) return "—";
  try {
    const d = new Date(iso);
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  } catch { return "—"; }
}

function formatDateTime(iso) {
  if (!iso) return "—";
  try {
    const d = new Date(iso);
    return d.toLocaleString([], {
      month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
    });
  } catch { return "—"; }
}

/* File-type icon mapping */
function fileIcon(name, size = 20) {
  const ext = (name.split(".").pop() || "").toLowerCase();
  let bg = "linear-gradient(145deg,#8e8e93,#636366)", glyph = "📄";
  if (["jpg", "jpeg", "png", "gif", "webp", "heic", "heif", "bmp", "tiff"].includes(ext)) {
    bg = "linear-gradient(145deg,#ff9f0a,#ff6b35)"; glyph = "🖼️";
  } else if (["mov", "mp4", "m4v", "avi", "mkv", "webm"].includes(ext)) {
    bg = "linear-gradient(145deg,#bf5af2,#7d5cff)"; glyph = "🎬";
  } else if (["mp3", "wav", "m4a", "aac", "flac", "ogg"].includes(ext)) {
    bg = "linear-gradient(145deg,#ff375f,#ff2d55)"; glyph = "🎵";
  } else if (["pdf"].includes(ext)) {
    bg = "linear-gradient(145deg,#ff453a,#c9302c)"; glyph = "📕";
  } else if (["doc", "docx", "pages", "txt", "rtf", "md"].includes(ext)) {
    bg = "linear-gradient(145deg,#0a84ff,#0066cc)"; glyph = "📝";
  } else if (["xls", "xlsx", "numbers", "csv"].includes(ext)) {
    bg = "linear-gradient(145deg,#30d158,#28a745)"; glyph = "📊";
  } else if (["zip", "rar", "7z", "tar", "gz"].includes(ext)) {
    bg = "linear-gradient(145deg,#ffcc00,#ff9f0a)"; glyph = "🗜️";
  } else if (["ppt", "pptx", "key"].includes(ext)) {
    bg = "linear-gradient(145deg,#ff9f0a,#ff6b35)"; glyph = "📽️";
  }
  return `<span class="file-icon" style="background:${bg};width:${size}px;height:${size}px">${glyph}</span>`;
}

/* ---------------- Toasts ---------------- */
function toast(message, kind = "info", duration = 3200) {
  let stack = $(".toast-stack");
  if (!stack) {
    stack = document.createElement("div");
    stack.className = "toast-stack";
    document.body.appendChild(stack);
  }
  const el = document.createElement("div");
  el.className = `toast ${kind !== "info" ? kind : ""}`.trim();
  el.textContent = message;
  stack.appendChild(el);
  setTimeout(() => {
    el.classList.add("leaving");
    setTimeout(() => el.remove(), 260);
  }, duration);
}

/* ---------------- Theme ---------------- */
const Theme = {
  KEY: "airlink-theme",
  get() {
    const stored = localStorage.getItem(this.KEY);
    if (stored === "light" || stored === "dark") return stored;
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  },
  apply(mode) {
    if (mode === "auto") {
      document.documentElement.removeAttribute("data-theme");
    } else {
      document.documentElement.setAttribute("data-theme", mode);
    }
  },
  set(mode) {
    localStorage.setItem(this.KEY, mode);
    this.apply(mode);
    $$("[data-theme-toggle-icon]").forEach((el) => {
      el.textContent = this.get() === "dark" ? "☀️" : "🌙";
    });
  },
  toggle() {
    this.set(this.get() === "dark" ? "light" : "dark");
  },
};
Theme.apply(Theme.get());

/* ---------------- API client ---------------- */
const API = {
  baseUrl: "",
  token: null,

  init() {
    // Local dashboard uses same-origin. iPhone page may set a token.
    try { this.token = localStorage.getItem("airlink-token"); } catch { /* no-op */ }
  },

  headers(extra = {}) {
    const h = { ...extra };
    if (this.token) h["Authorization"] = `Bearer ${this.token}`;
    return h;
  },

  async request(path, options = {}) {
    const opts = {
      method: options.method || "GET",
      headers: this.headers(options.headers || {}),
      ...options,
    };
    delete opts.headers; // avoid duplicate: merged above
    const res = await fetch(this.baseUrl + path, {
      method: options.method || "GET",
      headers: this.headers(options.headers || {}),
      body: options.body,
      signal: options.signal,
    });
    if (!res.ok) {
      let detail = `${res.status} ${res.statusText}`;
      try {
        const data = await res.json();
        if (data?.detail) detail = typeof data.detail === "string"
          ? data.detail : JSON.stringify(data.detail);
      } catch { /* keep default */ }
      const err = new Error(detail);
      err.status = res.status;
      throw err;
    }
    return res;
  },

  async json(path, options = {}) {
    const res = await this.request(path, {
      ...options,
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    });
    return res.json();
  },

  async post(path, body, options = {}) {
    return this.json(path, { ...options, method: "POST", body: JSON.stringify(body) });
  },
};
API.init();

/* ---------------- WebSocket ---------------- */
const WS = {
  socket: null,
  handlers: new Set(),
  reconnectDelay: 1200,
  closedByUser: false,
  statusEl: null,

  connect(onStatusChange) {
    this.closedByUser = false;
    const proto = location.protocol === "https:" ? "wss" : "ws";
    let url = `${proto}://${location.host}/ws`;
    if (API.token) url += `?token=${encodeURIComponent(API.token)}`;
    try { this.socket?.close(); } catch { /* no-op */ }

    const sock = new WebSocket(url);
    this.socket = sock;

    sock.onopen = () => {
      this.reconnectDelay = 1200;
      onStatusChange?.(true);
    };
    sock.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        this.handlers.forEach((fn) => fn(msg));
      } catch { /* ignore malformed */ }
    };
    sock.onclose = () => {
      onStatusChange?.(false);
      if (!this.closedByUser) {
        setTimeout(() => this.connect(onStatusChange), this.reconnectDelay);
        this.reconnectDelay = Math.min(this.reconnectDelay * 1.6, 8000);
      }
    };
    sock.onerror = () => sock.close();
  },

  disconnect() {
    this.closedByUser = true;
    try { this.socket?.close(); } catch { /* no-op */ }
  },

  on(fn) { this.handlers.add(fn); },
  off(fn) { this.handlers.delete(fn); },
};

/* ---------------- Connection status pill ---------------- */
function bindConnectionStatus(el) {
  const render = (connected) => {
    el.classList.toggle("pill-success", connected);
    el.classList.toggle("pill-danger", !connected);
    el.innerHTML = `<span class="dot ${connected ? "dot-success dot-pulse" : "dot-danger"}"></span>${connected ? "Live" : "Reconnecting…"}`;
  };
  WS.connect(render);
}
