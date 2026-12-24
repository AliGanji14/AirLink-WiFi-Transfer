/* AirLink desktop dashboard logic. */
/* global API, WS, Theme, toast, formatBytes, formatSpeed, formatEta, formatDateTime, fileIcon, bindConnectionStatus, escapeHtml */

"use strict";

const dash = {
  status: null,
  files: [],
  folders: [],
  view: "overview",
  activeById: new Map(), // transfer_id -> progress
};

/* ------------------------------------------------------------------ */
/* Navigation                                                          */
/* ------------------------------------------------------------------ */
function switchView(name) {
  dash.view = name;
  $$(".nav-item").forEach((n) => n.classList.toggle("active", n.dataset.view === name));
  $$(".view").forEach((v) => v.classList.toggle("hidden", v.id !== `view-${name}`));
  if (name === "files") loadFiles();
  if (name === "devices") renderDevices(dash.status);
  if (name === "history") loadHistory();
  if (name === "settings") loadSettings();
}

/* ------------------------------------------------------------------ */
/* Status / overview                                                   */
/* ------------------------------------------------------------------ */
async function refreshStatus() {
  try {
    const s = await API.json("/api/system/status");
    dash.status = s;
    renderStatus(s);
    renderDevices(s);
  } catch (e) {
    $("#server-pill").className = "pill pill-danger";
    $("#server-pill").innerHTML = `<span class="dot dot-danger"></span>Offline: ${escapeHtml(e.message)}`;
  }
}

function renderStatus(s) {
  // URL chip
  const chip = $("#url-chip");
  chip.textContent = s.url;
  chip.onclick = async () => {
    try { await navigator.clipboard.writeText(s.url); toast("Address copied", "success", 1800); }
    catch { toast(s.url, "info", 3000); }
  };

  // QR
  const qr = $("#qr-img");
  if (!qr.src || qr.dataset.forUrl !== s.url) {
    qr.onload = () => $("#qr-loading").classList.add("hidden");
    qr.onerror = () => { $("#qr-loading").innerHTML = "<span class='tiny muted'>QR unavailable</span>"; };
    qr.dataset.forUrl = s.url;
    qr.src = `/api/system/qr?ts=${Date.now()}`;
  }

  // Pairing code
  if (s.pairing_code) {
    $("#pairing-code").textContent = s.pairing_code;
  }

  // Storage
  $("#storage-path").textContent = s.storage_path;
  $("#storage-path").title = s.storage_path;

  // Devices
  $("#online-count").textContent = s.online_count;
  $("#paired-count").textContent = s.paired_count;
  const pill = $("#devices-pill");
  if (s.online_count > 0) {
    pill.className = "pill pill-success";
    pill.innerHTML = `<span class="dot dot-success dot-pulse"></span>${s.online_count} online`;
  } else {
    pill.className = "pill";
    pill.innerHTML = `<span class="dot"></span>none online`;
  }
  const devBadge = $("#nav-device-count");
  devBadge.classList.toggle("hidden", s.paired_count === 0);
  devBadge.textContent = s.paired_count;

  // Active transfers
  $("#active-count").textContent = s.active_transfers.length;
  $("#active-pill").textContent = s.active_transfers.length ? "live" : "idle";
  const totalSpeed = s.active_transfers.reduce((a, t) => a + (t.speed_bps || 0), 0);
  $("#speed-now").textContent = formatSpeed(totalSpeed);

  renderActiveList(s.active_transfers);

  // Disk
  const free = s.free_bytes, total = s.total_bytes;
  $("#free-space").textContent = formatBytes(free);
  if (total > 0) {
    const usedPct = Math.max(0, Math.min(100, ((total - free) / total) * 100));
    $("#disk-bar").style.width = `${usedPct}%`;
    $("#disk-sub").textContent = `${formatBytes(total - free)} used of ${formatBytes(total)}`;
  }
}

function renderActiveList(items) {
  const ul = $("#active-list");
  const empty = $("#active-empty");
  // Merge with websocket-pushed rows.
  for (const t of items) dash.activeById.set(t.transfer_id, t);
  const all = [...dash.activeById.values()]
    .filter((t) => t.status === "active")
    .sort((a, b) => b.bytes_transferred - a.bytes_transferred);

  // Prune stale entries every render.
  for (const [id, t] of dash.activeById) {
    if (t.status !== "active") dash.activeById.delete(id);
  }

  empty.classList.toggle("hidden", all.length > 0);
  ul.innerHTML = "";
  for (const t of all) {
    const li = document.createElement("li");
    li.className = "arow";
    const dir = t.direction === "upload" ? "iPhone → PC" : "PC → iPhone";
    li.innerHTML = `
      ${fileIcon(t.filename, 36)}
      <div class="arow-main">
        <div class="arow-name">${escapeHtml(t.filename)} <span class="fi-dir">· ${dir}</span></div>
        <div class="progress" style="margin-top:7px"><div class="progress-fill" style="width:${t.percent ?? 0}%"></div></div>
        <div class="arow-meta">
          <span class="mono">${formatBytes(t.bytes_transferred)} / ${formatBytes(t.total_size)} · ${t.percent ?? 0}%</span>
          <span class="mono">${formatSpeed(t.speed_bps)} · ETA ${formatEta(t.eta_seconds)}</span>
        </div>
      </div>
      <span class="pill pill-accent tiny-pill">${t.status}</span>`;
    ul.appendChild(li);
  }
}

/* ------------------------------------------------------------------ */
/* Pairing code                                                        */
/* ------------------------------------------------------------------ */
async function newPairingCode() {
  try {
    const res = await API.post("/api/pairing/code", { device_name: "iPhone", device_type: "iphone" });
    $("#pairing-code").textContent = res.code;
    toast("New pairing code generated", "success", 2000);
  } catch (e) {
    toast(`Could not generate code: ${e.message}`, "error");
  }
}

/* ------------------------------------------------------------------ */
/* Files                                                               */
/* ------------------------------------------------------------------ */
async function loadFiles() {
  try {
    const data = await API.json("/api/files");
    dash.files = data.files;
    dash.folders = data.folders;
    $("#files-storage-info").textContent = `${data.count} file(s) · ${formatBytes(data.storage?.free_bytes)} free`;
    const badge = $("#nav-file-count");
    badge.classList.toggle("hidden", data.count === 0);
    badge.textContent = data.count;
    renderFilesTable();
  } catch (e) {
    toast(`Could not load files: ${e.message}`, "error");
  }
}

function renderFilesTable() {
  const tbody = $("#files-tbody");
  const empty = $("#files-empty");
  tbody.innerHTML = "";
  empty.classList.toggle("hidden", dash.files.length > 0);
  for (const f of dash.files) {
    const tr = document.createElement("tr");
    const dir = f.path.includes("/") ? f.path.slice(0, f.path.lastIndexOf("/")) : "";
    tr.innerHTML = `
      <td></td>
      <td><div class="fcell-name">
        ${fileIcon(f.name, 32)}
        <div style="min-width:0">
          <span class="fname">${escapeHtml(f.name)}</span>
          ${dir ? `<span class="fpath">${escapeHtml(dir)}/</span>` : ""}
        </div>
      </div></td>
      <td class="mono">${formatBytes(f.size)}</td>
      <td class="muted">${formatDateTime(f.modified)}</td>
      <td style="text-align:right;white-space:nowrap">
        <button class="btn btn-sm btn-primary" data-dl="${escapeHtml(f.path)}" data-name="${escapeHtml(f.name)}">Download</button>
        <button class="btn btn-sm btn-danger" data-del="${escapeHtml(f.path)}" data-name="${escapeHtml(f.name)}">Delete</button>
      </td>`;
    tbody.appendChild(tr);
  }

  $$("[data-dl]", tbody).forEach((btn) => {
    btn.onclick = () => {
      const a = document.createElement("a");
      a.href = `/api/files/download/${btn.dataset.dl.split("/").map(encodeURIComponent).join("/")}`;
      a.download = btn.dataset.name;
      document.body.appendChild(a);
      a.click();
      a.remove();
    };
  });
  $$("[data-del]", tbody).forEach((btn) => {
    btn.onclick = async () => {
      if (!confirm(`Delete “${btn.dataset.name}” from the storage folder? This cannot be undone.`)) return;
      try {
        await API.request(`/api/files/delete/${btn.dataset.del.split("/").map(encodeURIComponent).join("/")}`, { method: "DELETE" });
        toast("File deleted", "success", 1800);
        loadFiles();
      } catch (e) {
        toast(`Delete failed: ${e.message}`, "error");
      }
    };
  });
}

/* ------------------------------------------------------------------ */
/* Devices                                                             */
/* ------------------------------------------------------------------ */
function renderDevices(s) {
  const ul = $("#devices-list");
  const empty = $("#devices-empty");
  const devices = s?.devices ?? [];
  empty.classList.toggle("hidden", devices.length > 0);
  ul.innerHTML = "";
  for (const d of devices) {
    const li = document.createElement("li");
    li.className = "card drow";
    const statusPill = d.online
      ? `<span class="pill pill-success"><span class="dot dot-success dot-pulse"></span>Online</span>`
      : d.is_paired
        ? `<span class="pill"><span class="dot"></span>Offline</span>`
        : `<span class="pill pill-warning"><span class="dot dot-warning"></span>Awaiting code</span>`;
    li.innerHTML = `
      <span class="drow-icon">${d.device_type === "iphone" ? "📱" : "💻"}</span>
      <div class="drow-main">
        <div class="drow-name">${escapeHtml(d.name)}</div>
        <div class="drow-sub">${escapeHtml(d.device_type)} · IP ${escapeHtml(d.ip_address || "—")} · last seen ${formatDateTime(d.last_seen)}</div>
      </div>
      ${statusPill}
      ${d.is_paired ? `<button class="btn btn-sm btn-danger" data-unpair="${d.id}" data-name="${escapeHtml(d.name)}">Unpair</button>` : ""}`;
    ul.appendChild(li);
  }
  $$("[data-unpair]", ul).forEach((btn) => {
    btn.onclick = async () => {
      if (!confirm(`Unpair “${btn.dataset.name}”? It will need a new pairing code to reconnect.`)) return;
      try {
        await API.request(`/api/devices/${btn.dataset.unpair}`, { method: "DELETE" });
        toast("Device unpaired", "success", 2000);
        refreshStatus();
      } catch (e) {
        toast(`Unpair failed: ${e.message}`, "error");
      }
    };
  });
}

/* ------------------------------------------------------------------ */
/* History                                                             */
/* ------------------------------------------------------------------ */
async function loadHistory() {
  try {
    const data = await API.json("/api/transfers/history?limit=200");
    const tbody = $("#history-tbody");
    const empty = $("#history-empty");
    tbody.innerHTML = "";
    empty.classList.toggle("hidden", data.transfers.length > 0);
    for (const t of data.transfers) {
      const tr = document.createElement("tr");
      const statusClass =
        t.status === "completed" ? "pill-success" :
        t.status === "failed" ? "pill-danger" :
        t.status === "cancelled" ? "pill-warning" : "pill-accent";
      const dirLabel = t.direction === "upload" ? "📱 → 💻  Upload" : "💻 → 📱  Download";
      tr.innerHTML = `
        <td><div class="fcell-name">
          ${fileIcon(t.filename, 30)}
          <span class="fname">${escapeHtml(t.filename)}</span>
        </div></td>
        <td class="muted" style="font-size:12.5px">${dirLabel}</td>
        <td class="mono">${formatBytes(t.total_size)}</td>
        <td class="muted">${escapeHtml(t.device_name || "—")}</td>
        <td><span class="pill ${statusClass} tiny-pill">${t.status}</span>${t.error_message ? `<div class="tiny muted" style="margin-top:3px">${escapeHtml(t.error_message)}</div>` : ""}</td>
        <td class="muted">${formatDateTime(t.started_at)}</td>`;
      tbody.appendChild(tr);
    }
  } catch (e) {
    toast(`Could not load history: ${e.message}`, "error");
  }
}

/* ------------------------------------------------------------------ */
/* Settings                                                            */
/* ------------------------------------------------------------------ */
async function loadSettings() {
  const s = dash.status;
  if (s) {
    $("#set-url").textContent = s.url;
    $("#set-port").textContent = s.port;
    $("#set-storage").textContent = s.storage_path;
    $("#set-free").textContent = formatBytes(s.free_bytes);
    $("#set-total").textContent = formatBytes(s.total_bytes);
    $("#set-version").textContent = s.version;
  }
  try {
    const cfg = await API.json("/api/system/config");
    $("#set-chunk").textContent = formatBytes(cfg.chunk_size, 0);
    $("#set-maxfile").textContent = formatBytes(cfg.max_file_size, 0);
    $("#set-expiry").textContent = `${Math.round(cfg.session_expiry_seconds / 60)} min`;
  } catch { /* non-fatal */ }
  try {
    const fw = await API.json("/api/system/firewall");
    $("#firewall-pre").textContent = fw.instructions;
  } catch { /* non-fatal */ }
}

/* ------------------------------------------------------------------ */
/* Shutdown                                                            */
/* ------------------------------------------------------------------ */
async function shutdownServer() {
  if (!confirm("Stop the AirLink server? Connected iPhones will be disconnected.")) return;
  try {
    await API.post("/api/system/shutdown", {});
    toast("Server stopping…", "info");
    document.body.style.opacity = "0.5";
    let tries = 0;
    const check = setInterval(async () => {
      tries += 1;
      try {
        await API.request("/api/system/status");
        if (tries > 20) clearInterval(check);
      } catch {
        clearInterval(check);
        document.body.innerHTML = `<div style="display:grid;place-items:center;height:100vh;font-family:var(--font);color:var(--text-2)"><div style="text-align:center"><div style="font-size:52px">📡</div><h2 style="color:var(--text)">AirLink stopped</h2><p>You can close this tab. Restart from the launcher.</p></div></div>`;
      }
    }, 500);
  } catch (e) {
    toast(`Shutdown failed: ${e.message}`, "error");
  }
}

/* ------------------------------------------------------------------ */
/* Init                                                                */
/* ------------------------------------------------------------------ */
document.addEventListener("DOMContentLoaded", () => {
  $("#theme-btn").textContent = Theme.get() === "dark" ? "☀️" : "🌙";
  $("#theme-btn").onclick = () => {
    Theme.toggle();
    $("#theme-btn").textContent = Theme.get() === "dark" ? "☀️" : "🌙";
  };

  $$(".nav-item").forEach((n) => { n.onclick = () => switchView(n.dataset.view); });
  $("#new-code-btn").onclick = newPairingCode;
  $("#files-refresh").onclick = loadFiles;
  $("#history-refresh").onclick = loadHistory;
  $("#shutdown-btn").onclick = shutdownServer;

  bindConnectionStatus($("#ws-pill"));

  // Live transfer rows pushed over WebSocket.
  WS.on((msg) => {
    if (msg.type === "transfer_progress") {
      dash.activeById.set(msg.transfer_id, msg);
      if (dash.view === "overview") renderActiveList([]);
    }
  });

  refreshStatus();
  newPairingCode();
  setInterval(refreshStatus, 4000);
});
