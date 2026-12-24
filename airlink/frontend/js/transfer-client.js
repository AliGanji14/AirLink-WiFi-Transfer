/* AirLink transfer client: chunked uploads with resume, retry, concurrency. */

class TransferClient {
  constructor(options = {}) {
    this.chunkSize = options.chunkSize || 4 * 1024 * 1024;
    this.concurrency = options.concurrency || 3;
    this.maxRetries = options.maxRetries || 4;
    this.onProgress = options.onProgress || (() => {});
    this.onFileDone = options.onFileDone || (() => {});
    this.onFileError = options.onFileError || (() => {});
    this.active = new Map();   // uploadId -> { abort, file, ... }
    this.cancelled = new Set();
  }

  static id() {
    const arr = new Uint8Array(16);
    crypto.getRandomValues(arr);
    return Array.from(arr, (b) => b.toString(16).padStart(2, "0")).join("");
  }

  async sha256Hex(file) {
    // SHA-256 via WebCrypto on supported browsers; null if unavailable/too big.
    if (!crypto?.subtle || file.size > 512 * 1024 * 1024) return null;
    try {
      const buf = await file.arrayBuffer();
      const hash = await crypto.subtle.digest("SHA-256", buf);
      return Array.from(new Uint8Array(hash), (b) => b.toString(16).padStart(2, "0")).join("");
    } catch { return null; }
  }

  relativePath(file) {
    // webkitRelativePath preserves folder structure when supported.
    return file.webkitRelativePath || "";
  }

  async uploadFiles(files) {
    const queue = [...files];
    const workers = Array.from({ length: Math.min(this.concurrency, queue.length) }, () =>
      this._worker(queue));
    await Promise.all(workers);
  }

  async _worker(queue) {
    while (queue.length) {
      const file = queue.shift();
      if (this.cancelled.has(file.__uploadId)) continue;
      try {
        await this.uploadFile(file);
        this.onFileDone(file);
      } catch (err) {
        if (err.name === "AbortError" || this.cancelled.has(file.__uploadId)) {
          this.onFileError(file, new Error("Cancelled"));
        } else {
          this.onFileError(file, err);
        }
      }
    }
  }

  async uploadFile(file) {
    if (!file.__uploadId) file.__uploadId = TransferClient.id();
    const uploadId = file.__uploadId;
    if (this.cancelled.has(uploadId)) {
      throw Object.assign(new Error("Cancelled"), { name: "AbortError" });
    }

    const relativePath = this.relativePath(file);
    const state = {
      file, uploadId,
      abort: new AbortController(),
      sent: 0,
      sentAtStart: 0,
      startedAt: Date.now(),
    };
    this.active.set(uploadId, state);

    // Init (or resume) the session on the server.
    const init = await API.post("/api/transfers/upload/init", {
      upload_id: uploadId,
      filename: file.name,
      total_size: file.size,
      chunk_size: this.chunkSize,
      relative_path: relativePath || null,
    });
    state.sentAtStart = init.received_chunks.length * init.chunk_size;
    state.sent = state.sentAtStart;
    state.chunkSize = init.chunk_size;

    const totalChunks = Math.ceil(file.size / init.chunk_size);
    const pending = [];
    for (let i = 0; i < totalChunks; i++) {
      if (!init.received_chunks.includes(i)) pending.push(i);
    }

    this._emitProgress(state, file.size, "active");

    // Upload pending chunks with limited parallelism.
    const CHUNK_PARALLEL = 3;
    let idx = 0;
    const uploadNext = async () => {
      while (idx < pending.length) {
        if (this.cancelled.has(uploadId)) throw Object.assign(new Error("Cancelled"), { name: "AbortError" });
        const chunkIndex = pending[idx++];
        await this._uploadChunk(state, init.session_id, chunkIndex, file);
      }
    };
    await Promise.all(
      Array.from({ length: Math.min(CHUNK_PARALLEL, pending.length || 1) }, uploadNext)
    );

    // Complete with integrity hash when available.
    const sha = await this.sha256Hex(file);
    const result = await API.post(`/api/transfers/upload/${init.session_id}/complete`, { sha256: sha });
    this._emitProgress(state, file.size, "completed");
    this.active.delete(uploadId);
    return result;
  }

  async _uploadChunk(state, sessionId, chunkIndex, file) {
    const start = chunkIndex * state.chunkSize;
    const end = Math.min(start + state.chunkSize, file.size);
    const blob = file.slice(start, end);

    let attempt = 0;
    while (true) {
      try {
        const res = await fetch(`${API.baseUrl}/api/transfers/upload/${sessionId}/chunk/${chunkIndex}`, {
          method: "PUT",
          headers: API.headers({ "Content-Type": "application/octet-stream" }),
          body: blob,
          signal: state.abort.signal,
        });
        if (!res.ok) {
          const text = await res.text().catch(() => "");
          throw new Error(`Chunk ${chunkIndex} failed: ${res.status} ${text}`);
        }
        state.sent += end - start;
        this._emitProgress(state, file.size, "active");
        return;
      } catch (err) {
        if (err.name === "AbortError" || this.cancelled.has(state.uploadId)) throw err;
        attempt += 1;
        if (attempt > this.maxRetries) throw err;
        await new Promise((r) => setTimeout(r, 500 * attempt * attempt));
      }
    }
  }

  cancel(uploadId) {
    this.cancelled.add(uploadId);
    const state = this.active.get(uploadId);
    if (state) {
      try { state.abort.abort(); } catch { /* no-op */ }
      fetch(`${API.baseUrl}/api/transfers/upload/${uploadId}`, {
        method: "DELETE",
        headers: API.headers(),
      }).catch(() => {});
      this.active.delete(uploadId);
      this._emitProgress(state, state.file.size, "cancelled");
    }
  }

  cancelAll() {
    for (const uploadId of [...this.active.keys()]) this.cancel(uploadId);
    this.cancelled.clear();
  }

  _emitProgress(state, totalSize, status) {
    const elapsed = Math.max((Date.now() - state.startedAt) / 1000, 0.001);
    const sent = state.sent;
    const speed = sent / elapsed;
    const remaining = totalSize - sent;
    this.onProgress({
      uploadId: state.uploadId,
      filename: state.file.name,
      totalSize,
      sent,
      percent: totalSize ? (sent / totalSize) * 100 : 0,
      speed,
      eta: speed > 0 ? remaining / speed : null,
      status,
    });
  }
}

/* ---------- Download helpers (Windows -> iPhone) ---------- */
async function downloadFile(path, filename, onProgress) {
  // Uses the token via cookie (Safari navigation) or fetch+blob fallback.
  const url = `${API.baseUrl}/api/files/download/${path.split("/").map(encodeURIComponent).join("/")}${API.token ? `?token=${encodeURIComponent(API.token)}` : ""}`;
  if (onProgress) {
    const res = await fetch(url, { headers: API.headers() });
    if (!res.ok) throw new Error(`Download failed: ${res.status}`);
    const total = Number(res.headers.get("content-length") || 0);
    const reader = res.body?.getReader();
    if (!reader) {
      location.href = url;
      return;
    }
    const chunks = [];
    let received = 0;
    const started = Date.now();
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      chunks.push(value);
      received += value.length;
      const elapsed = Math.max((Date.now() - started) / 1000, 0.001);
      onProgress({
        filename, total, received,
        percent: total ? (received / total) * 100 : 0,
        speed: received / elapsed,
      });
    }
    const blob = new Blob(chunks);
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 30000);
  } else {
    const a = document.createElement("a");
    a.href = url;
    a.download = filename || "";
    document.body.appendChild(a);
    a.click();
    a.remove();
  }
}

async function downloadZip(paths, name, onProgress) {
  const params = new URLSearchParams();
  paths.forEach((p) => params.append("path", p));
  if (name) params.set("name", name);
  if (API.token) params.set("token", API.token);
  const url = `${API.baseUrl}/api/files/zip?${params.toString()}`;
  if (onProgress) {
    const res = await fetch(url, { headers: API.headers() });
    if (!res.ok) throw new Error(`ZIP failed: ${res.status}`);
    const total = Number(res.headers.get("content-length") || 0);
    const reader = res.body.getReader();
    const chunks = [];
    let received = 0;
    const started = Date.now();
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      chunks.push(value);
      received += value.length;
      const elapsed = Math.max((Date.now() - started) / 1000, 0.001);
      onProgress({ filename: name || "AirLink.zip", total, received, percent: total ? (received / total) * 100 : 0, speed: received / elapsed });
    }
    const blob = new Blob(chunks);
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = name || "AirLink.zip";
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 30000);
  } else {
    location.href = url;
  }
}
