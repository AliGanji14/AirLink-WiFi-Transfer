/* AirLink iPhone interface logic: pairing, sending, receiving, activity. */
/* global API, WS, TransferClient, toast, formatBytes, formatSpeed, formatEta, formatDateTime, fileIcon, bindConnectionStatus */

"use strict";

const state = {
  paired: false,
  queue: [],            // selected File objects
  transfer: null,       // TransferClient instance
  fileStates: new Map(),// uploadId -> { status, ... }
  pcFiles: [],          // files from PC
  pcFolders: [],
  currentPath: "",
  selected: new Set(),  // selected paths for download
  downloads: new Map(), // name -> progress state
};

/* ------------------------------------------------------------------ */
/* Pairing                                                             */
/* ------------------------------------------------------------------ */
async function tryResumeSession() {
  if (!API.token) return false;
  try {
    const res = await API.json("/api/devices/me");
    if (res.device) {
      enterApp(res.device);
      return true;
    }
  } catch {
    localStorage.removeItem("airlink-token");
    API.token = null;
  }
  return false;
}

async function pair() {
  const code = $("#pair-code").value.trim().toUpperCase();
  const name = $("#device-name").value.trim() || "My iPhone";
  const errEl = $("#pair-error");
  errEl.classList.add("hidden");
  if (code.length < 4) {
    errEl.textContent = "Enter the 8-character code shown on your PC dashboard.";
    errEl.classList.remove("hidden");
    return;
  }
  const btn = $("#pair-btn");
  btn.disabled = true;
  btn.textContent = "Connecting…";
  try {
    const res = await API.post("/api/pairing/verify", { code, device_name: name });
    API.token = res.token;
    localStorage.setItem("airlink-token", res.token);
    const me = await API.json("/api/devices/me");
    enterApp(me.device || { name });
  } catch (e) {
    errEl.textContent = e.message || "Pairing failed";
    errEl.classList.remove("hidden");
    btn.disabled = false;
    btn.textContent = "Connect";
  }
}

function enterApp(device) {
  state.paired = true;
  $("#pair-screen").classList.add("hidden");
  $("#main-screen").classList.remove("hidden");
  $("#device-line").textContent = `${device.name} · paired`;
  bindConnectionStatus($("#conn-pill"));
  loadPcFiles();
  loadHistory();
  initTransferClient();
}

function unpair() {
  if (!confirm("Unpair this iPhone from AirLink?")) return;
  API.post("/api/logout", {}).catch(() => {});
  localStorage.removeItem("airlink-token");
  API.token = null;
  WS.disconnect();
  location.reload();
}

/* ------------------------------------------------------------------ */
/* Tabs                                                                */
/* ------------------------------------------------------------------ */
function switchTab(name) {
  $$(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === name));
  ["send", "receive", "activity"].forEach((tab) => {
    $(`#tab-${tab}`).classList.toggle("hidden", tab !== name);
  });
  if (name === "receive") loadPcFiles();
  if (name === "activity") loadHistory();
}

/* ------------------------------------------------------------------ */
/* File selection & queue                                              */
/* ------------------------------------------------------------------ */
function addFiles(files) {
  const list = Array.from(files);
  if (!list.length) return;
  for (const f of list) {
    if (!f.__uploadId) f.__uploadId = TransferClient.id();
    if (!state.queue.some((q) => q.__uploadId === f.__uploadId)) {
      state.queue.push(f);
    }
  }
  renderQueue();
}

function renderQueue() {
  const section = $("#queue-section");
  section.classList.toggle("hidden", state.queue.length === 0);
  $("#queue-count").textContent = state.queue.length
    ? `· ${state.queue.length} item${state.queue.length > 1 ? "s" : ""} · ${formatBytes(state.queue.reduce((a, f) => a + f.size, 0))}`
    : "";
  const ul = $("#queue-list");
  ul.innerHTML = "";
  for (const f of state.queue) {
    const li = document.createElement("li");
    li.className = "fitem";
    const rel = f.webkitRelativePath || "";
    li.innerHTML = `
      ${fileIcon(f.name, 38)}
      <div class="fi-main">
        <div class="fi-name">${escapeHtml(f.name)}</div>
        <div class="fi-sub">${formatBytes(f.size)}${rel ? ` · ${escapeHtml(rel.split("/").slice(0, -1).join("/"))}` : ""}</div>
      </div>
      <button class="fi-cancel" title="Remove" data-remove="${f.__uploadId}">✕</button>`;
    ul.appendChild(li);
  }
  $$("[data-remove]", ul).forEach((btn) => {
    btn.onclick = () => {
      state.queue = state.queue.filter((f) => f.__uploadId !== btn.dataset.remove);
      renderQueue();
    };
  });
}

/* ------------------------------------------------------------------ */
/* Uploading                                                           */
/* ------------------------------------------------------------------ */
function initTransferClient() {
  state.transfer = new TransferClient({
    onProgress: (p) => renderUploadProgress(p),
    onFileDone: (file) => {
      state.fileStates.set(file.__uploadId, { status: "completed" });
      renderUplift();
      toast(`Sent “${file.name}”`, "success", 2200);
      setTimeout(() => {
        state.fileStates.delete(file.__uploadId);
        renderUplift();
      }, 4000);
    },
    onFileError: (file, err) => {
      state.fileStates.set(file.__uploadId, { status: "failed", error: err.message });
      renderUplift();
      toast(`Failed: ${file.name} — ${err.message}`, "error", 4000);
    },
  });
}

function renderUploadProgress(p) {
  state.fileStates.set(p.uploadId, {
    status: p.status,
    sent: p.sent,
    total: p.totalSize,
    percent: p.percent,
    speed: p.speed,
    eta: p.eta,
    error: p.status === "cancelled" ? "Cancelled" : null,
  });
  renderUplift();
}

function renderUplift() {
  const section = $("#uplift-section");
  const entries = [...state.fileStates.entries()];
  section.classList.toggle("hidden", entries.length === 0);
  const ul = $("#uplift-list");
  ul.innerHTML = "";
  for (const [uploadId, st] of entries) {
    const original = state.queue.find((f) => f.__uploadId === uploadId);
    const name = original?.name || uploadId.slice(0, 8);
    const li = document.createElement("li");
    li.className = "fitem";
    if (st.status === "active") {
      li.innerHTML = `
        ${fileIcon(name, 38)}
        <div class="fi-main">
          <div class="fi-name">${escapeHtml(name)}</div>
          <div class="fi-progress"><div class="progress"><div class="progress-fill" style="width:${st.percent ?? 0}%"></div></div></div>
          <div class="fi-meta"><span class="mono">${formatBytes(st.sent)} / ${formatBytes(st.total)}</span><span class="mono">${formatSpeed(st.speed)} · ${formatEta(st.eta)}</span></div>
        </div>
        <button class="fi-cancel" title="Cancel" data-cancel="${uploadId}">✕</button>`;
    } else if (st.status === "completed") {
      li.innerHTML = `
        ${fileIcon(name, 38)}
        <div class="fi-main"><div class="fi-name">${escapeHtml(name)}</div><div class="fi-sub">Completed</div></div>
        <span class="fi-done-badge">✓</span>`;
    } else {
      li.innerHTML = `
        ${fileIcon(name, 38)}
        <div class="fi-main"><div class="fi-name">${escapeHtml(name)}</div><div class="fi-sub">${escapeHtml(st.error || "Failed")}</div></div>
        <span class="fi-err-badge">!</span>`;
    }
    ul.appendChild(li);
  }
  $$("[data-cancel]", ul).forEach((btn) => {
    btn.onclick = () => state.transfer?.cancel(btn.dataset.cancel);
  });
}

async function sendAll() {
  if (!state.queue.length) return;
  const files = [...state.queue];
  state.queue = [];
  renderQueue();
  for (const f of files) {
    state.fileStates.set(f.__uploadId, { status: "active", sent: 0, total: f.size, percent: 0 });
  }
  renderUplift();
  await state.transfer.uploadFiles(files);
}

/* ------------------------------------------------------------------ */
/* Receiving (browse PC files)                                         */
/* ------------------------------------------------------------------ */
async function loadPcFiles() {
  try {
    const data = await API.json("/api/files");
    state.pcFiles = data.files;
    state.pcFolders = data.folders;
    $("#storage-free").textContent = `${formatBytes(data.storage?.free_bytes)} free on PC`;
    renderPcList();
  } catch (e) {
    toast(`Could not load PC files: ${e.message}`, "error");
  }
}

function renderPcList() {
  const ul = $("#pc-list");
  const empty = $("#pc-empty");
  const crumbs = $("#pc-breadcrumbs");
  ul.innerHTML = "";
  crumbs.innerHTML = "";

  // Breadcrumbs for current folder path.
  const parts = state.currentPath ? state.currentPath.split("/") : [];
  const rootBtn = document.createElement("button");
  rootBtn.className = "crumb" + (parts.length ? "" : " current");
  rootBtn.textContent = "All files";
  rootBtn.onclick = () => { state.currentPath = ""; renderPcList(); };
  crumbs.appendChild(rootBtn);
  let acc = "";
  for (const part of parts) {
    acc = acc ? `${acc}/${part}` : part;
    const b = document.createElement("button");
    b.className = "crumb" + (acc === state.currentPath ? " current" : "");
    b.textContent = part;
    b.onclick = () => { state.currentPath = acc; renderPcList(); };
    crumbs.appendChild(b);
  }

  // Folders under the current path.
  const foldersHere = state.pcFolders.filter((f) => {
    const idx = f.path.lastIndexOf("/");
    return (idx === -1 ? "" : f.path.slice(0, idx)) === state.currentPath;
  });
  for (const folder of foldersHere) {
    const li = document.createElement("li");
    li.className = "fitem";
    const isSel = state.selected.has(folder.path);
    if (isSel) li.classList.add("checked");
    li.innerHTML = `
      <button class="check-icon" data-sel="${escapeHtml(folder.path)}">✓</button>
      <span class="file-icon" style="width:38px;height:38px;border-radius:11px;display:grid;place-items:center;background:linear-gradient(145deg,#30d158,#28a745);font-size:18px">📁</span>
      <div class="fi-main" data-open="${escapeHtml(folder.path)}" style="cursor:pointer">
        <div class="fi-name">${escapeHtml(folder.name)}</div>
        <div class="fi-sub">${folder.file_count} items · ${formatBytes(folder.total_size)}</div>
      </div>
      <button class="btn btn-sm btn-ghost" data-zip="${escapeHtml(folder.path)}">ZIP</button>`;
    ul.appendChild(li);
  }

  // Files directly in the current folder.
  const filesHere = state.pcFiles.filter((f) => {
    const idx = f.path.lastIndexOf("/");
    return (idx === -1 ? "" : f.path.slice(0, idx)) === state.currentPath;
  });
  for (const f of filesHere) {
    const li = document.createElement("li");
    li.className = "fitem";
    const isSel = state.selected.has(f.path);
    if (isSel) li.classList.add("checked");
    li.innerHTML = `
      <button class="check-icon" data-sel="${escapeHtml(f.path)}">✓</button>
      ${fileIcon(f.name, 38)}
      <div class="fi-main" data-open-dl="${escapeHtml(f.path)}" style="cursor:pointer">
        <div class="fi-name">${escapeHtml(f.name)}</div>
        <div class="fi-sub">${formatBytes(f.size)} · ${formatDateTime(f.modified)}</div>
      </div>
      <button class="btn btn-sm btn-primary" data-dl="${escapeHtml(f.path)}" data-name="${escapeHtml(f.name)}">Get</button>`;
    ul.appendChild(li);
  }

  empty.classList.toggle("hidden", foldersHere.length + filesHere.length > 0);

  // Wire events.
  $$("[data-sel]", ul).forEach((btn) => {
    btn.onclick = (e) => {
      e.stopPropagation();
      const p = btn.dataset.sel;
      if (state.selected.has(p)) state.selected.delete(p);
      else state.selected.add(p);
      renderPcList();
    };
  });
  $$("[data-open]", ul).forEach((el) => {
    el.onclick = () => { state.currentPath = el.dataset.open; renderPcList(); };
  });
  $$("[data-open-dl]", ul).forEach((el) => {
    el.onclick = () => startDownload(el.dataset.openDl, el.dataset.openDl.split("/").pop());
  });
  $$("[data-dl]", ul).forEach((btn) => {
    btn.onclick = () => startDownload(btn.dataset.dl, btn.dataset.name);
  });
  $$("[data-zip]", ul).forEach((btn) => {
    btn.onclick = () => startZip([btn.dataset.zip], `${btn.dataset.zip.split("/").pop()}.zip`);
  });

  renderSelBar();
}

function renderSelBar() {
  const bar = $("#sel-bar");
  bar.classList.toggle("hidden", state.selected.size === 0);
  $("#sel-count").textContent = `${state.selected.size} selected`;
}

function startDownload(path, name) {
  state.downloads.set(path, { filename: name, received: 0, total: 0, percent: 0, speed: 0, status: "active" });
  renderDownloads();
  downloadFile(path, name, (p) => {
    state.downloads.set(path, { ...p, status: "active" });
    renderDownloads();
  }).then(() => {
    state.downloads.set(path, { filename: name, percent: 100, status: "completed" });
    renderDownloads();
    toast(`Saved “${name}” to your Files`, "success", 2600);
    setTimeout(() => { state.downloads.delete(path); renderDownloads(); }, 4000);
  }).catch((e) => {
    state.downloads.set(path, { filename: name, status: "failed", error: e.message });
    renderDownloads();
    toast(`Download failed: ${e.message}`, "error");
  });
}

function startZip(paths, name) {
  const key = `zip:${name}`;
  state.downloads.set(key, { filename: name, received: 0, total: 0, percent: 0, speed: 0, status: "active" });
  renderDownloads();
  downloadZip(paths, name, (p) => {
    state.downloads.set(key, { ...p, status: "active" });
    renderDownloads();
  }).then(() => {
    state.downloads.set(key, { filename: name, percent: 100, status: "completed" });
    renderDownloads();
    toast(`ZIP saved to your Files`, "success", 2600);
    setTimeout(() => { state.downloads.delete(key); renderDownloads(); }, 4000);
  }).catch((e) => {
    state.downloads.set(key, { filename: name, status: "failed", error: e.message });
    renderDownloads();
    toast(`ZIP failed: ${e.message}`, "error");
  });
}

function renderDownloads() {
  const section = $("#dl-section");
  section.classList.toggle("hidden", state.downloads.size === 0);
  const ul = $("#dl-list");
  ul.innerHTML = "";
  for (const [key, st] of state.downloads.entries()) {
    const li = document.createElement("li");
    li.className = "fitem";
    if (st.status === "active") {
      li.innerHTML = `
        ${fileIcon(st.filename, 38)}
        <div class="fi-main">
          <div class="fi-name">${escapeHtml(st.filename)}</div>
          <div class="fi-progress"><div class="progress"><div class="progress-fill" style="width:${st.percent ?? 0}%"></div></div></div>
          <div class="fi-meta"><span class="mono">${formatBytes(st.received)}${st.total ? ` / ${formatBytes(st.total)}` : ""}</span><span class="mono">${formatSpeed(st.speed)}</span></div>
        </div>`;
    } else if (st.status === "completed") {
      li.innerHTML = `
        ${fileIcon(st.filename, 38)}
        <div class="fi-main"><div class="fi-name">${escapeHtml(st.filename)}</div><div class="fi-sub">Saved to Files</div></div>
        <span class="fi-done-badge">✓</span>`;
    } else {
      li.innerHTML = `
        ${fileIcon(st.filename, 38)}
        <div class="fi-main"><div class="fi-name">${escapeHtml(st.filename)}</div><div class="fi-sub">${escapeHtml(st.error || "Failed")}</div></div>
        <span class="fi-err-badge">!</span>`;
    }
    ul.appendChild(li);
  }
}

/* ------------------------------------------------------------------ */
/* Activity / history                                                  */
/* ------------------------------------------------------------------ */
async function loadHistory() {
  try {
    const data = await API.json("/api/transfers/history?limit=50");
    const ul = $("#history-list");
    const empty = $("#history-empty");
    ul.innerHTML = "";
    empty.classList.toggle("hidden", data.transfers.length > 0);
    for (const t of data.transfers) {
      const li = document.createElement("li");
      li.className = "fitem";
      const icon = t.direction === "upload" ? "⬆️" : "⬇️";
      const statusClass =
        t.status === "completed" ? "pill-success" :
        t.status === "failed" ? "pill-danger" :
        t.status === "cancelled" ? "pill-warning" : "pill-accent";
      li.innerHTML = `
        ${fileIcon(t.filename, 38)}
        <div class="fi-main">
          <div class="fi-name">${escapeHtml(t.filename)}</div>
          <div class="fi-sub">${icon} ${t.direction === "upload" ? "PC ← iPhone" : "PC → iPhone"} · ${formatDateTime(t.started_at)}${t.device_name ? ` · ${escapeHtml(t.device_name)}` : ""}</div>
        </div>
        <div style="display:flex;flex-direction:column;align-items:flex-end;gap:4px">
          <span class="tiny mono muted">${formatBytes(t.total_size)}</span>
          <span class="pill ${statusClass}" style="font-size:10.5px;padding:2px 8px">${t.status}</span>
        </div>`;
      ul.appendChild(li);
    }
  } catch (e) {
    toast(`Could not load history: ${e.message}`, "error");
  }
}

/* ------------------------------------------------------------------ */
/* Wiring                                                              */
/* ------------------------------------------------------------------ */
document.addEventListener("DOMContentLoaded", async () => {
  $("#theme-btn").textContent = Theme.get() === "dark" ? "☀️" : "🌙";
  $("#theme-btn").onclick = () => {
    Theme.toggle();
    $("#theme-btn").textContent = Theme.get() === "dark" ? "☀️" : "🌙";
  };

  $$(".tab").forEach((t) => { t.onclick = () => switchTab(t.dataset.tab); });
  $("#pair-btn").onclick = pair;
  $("#pair-code").addEventListener("keydown", (e) => { if (e.key === "Enter") pair(); });
  $("#logout-btn").onclick = unpair;

  // Pickers
  $("#pick-photos").onclick = () => $("#input-photos").click();
  $("#pick-videos").onclick = () => $("#input-videos").click();
  $("#pick-files").onclick = () => $("#input-files").click();
  $("#pick-folder").onclick = () => {
    if (!("webkitdirectory" in $("#input-folder"))) {
      toast("Folder picking is not supported on this browser — use Files instead.", "info", 3600);
      $("#input-files").click();
      return;
    }
    $("#input-folder").click();
  };
  $("#input-photos").onchange = (e) => { addFiles(e.target.files); e.target.value = ""; };
  $("#input-videos").onchange = (e) => { addFiles(e.target.files); e.target.value = ""; };
  $("#input-files").onchange = (e) => { addFiles(e.target.files); e.target.value = ""; };
  $("#input-folder").onchange = (e) => { addFiles(e.target.files); e.target.value = ""; };

  $("#send-all").onclick = sendAll;
  $("#clear-queue").onclick = () => { state.queue = []; renderQueue(); };
  $("#cancel-all").onclick = () => { state.transfer?.cancelAll(); toast("All uploads cancelled", "info"); };

  // Receive tab selection
  $("#sel-clear").onclick = () => { state.selected.clear(); renderPcList(); };
  $("#sel-download").onclick = () => {
    const paths = [...state.selected];
    if (paths.length === 1 && !paths[0].includes("/") === false && state.pcFolders.some((f) => f.path === paths[0])) {
      startZip(paths, `${paths[0].split("/").pop()}.zip`);
    } else if (paths.length === 1 && state.pcFiles.some((f) => f.path === paths[0])) {
      startDownload(paths[0], paths[0].split("/").pop());
    } else {
      startZip(paths, "AirLink-selection.zip");
    }
    state.selected.clear();
    renderPcList();
  };
  $("#refresh-history").onclick = loadHistory;

  // Try to resume an existing session, otherwise show pairing.
  const resumed = await tryResumeSession();
  if (!resumed) {
    $("#pair-screen").classList.remove("hidden");
    $("#pair-code").focus();
  }
});
