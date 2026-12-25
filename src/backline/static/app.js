/* Backline frontend — vanilla JS, no build step. */

const ORIGINAL = "__original";

const STEM_COLORS = {
  vocals: "#f472b6",
  drums: "#fbbf24",
  bass: "#60a5fa",
  other: "#a78bfa",
  guitar: "#34d399",
  piano: "#f87171",
};

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

const el = {
  deviceBadge: $("#device-badge"),
  installApp: $("#install-app"),
  modelSelect: $("#model-select"),
  modelDesc: $("#model-desc"),
  dropzone: $("#dropzone"),
  fileInput: $("#file-input"),
  linkForm: $("#link-form"),
  linkInput: $("#link-input"),
  btnLink: $("#btn-link"),
  uploadStatus: $("#upload-status"),
  uploadBar: $("#upload-bar"),
  uploadLabel: $("#upload-label"),
  jobList: $("#job-list"),
  jobCount: $("#job-count"),
  libraryEmpty: $("#library-empty"),
  welcome: $("#welcome"),
  jobView: $("#job-view"),
  jobTitle: $("#job-title"),
  jobMeta: $("#job-meta"),
  jobProgress: $("#job-progress"),
  jobBar: $("#job-bar"),
  jobStage: $("#job-stage"),
  jobError: $("#job-error"),
  mixer: $("#mixer"),
  mixerLoading: $("#mixer-loading"),
  stems: $("#stems"),
  play: $("#play"),
  timeCurrent: $("#time-current"),
  timeTotal: $("#time-total"),
  seek: $("#seek"),
  masterVolume: $("#master-volume"),
  mixSummary: $("#mix-summary"),
  btnOriginal: $("#btn-original"),
  btnRetry: $("#btn-retry"),
  btnDelete: $("#btn-delete"),
  exportFormat: $("#export-format"),
  exportNormalize: $("#export-normalize"),
  exportStems: $("#export-stems"),
  btnExport: $("#btn-export"),
  exportStatus: $("#export-status"),
  songbookTiming: $("#songbook-timing"),
  exports: $("#exports"),
  batchDropzone: $("#batch-dropzone"),
  batchFileInput: $("#batch-file-input"),
  batchFiles: $("#batch-files"),
  batchPreset: $("#batch-preset"),
  batchCustom: $("#batch-custom"),
  batchFormat: $("#batch-format"),
  batchNormalize: $("#batch-normalize"),
  batchStems: $("#batch-stems"),
  batchOutput: $("#batch-output"),
  btnBatch: $("#btn-batch"),
  batchStatus: $("#batch-status"),
  batchList: $("#batch-list"),
  toast: $("#toast"),
};

const state = {
  models: [],
  jobs: [],
  job: null,
  currentId: null,
  peaks: {},
  player: null,
  loadedJobId: null,
  muted: new Set(),
  solo: null,
  volumes: {},
  master: 0.9,
  original: false,
  pollToken: 0,
  loadToken: 0,
  exporting: false,
  renderedStemsFor: null,
  renderedExportsFor: null,
  batchFiles: [],
  batchId: null,
  batchPoll: 0,
  batchVolumes: {},
  batchMuted: new Set(),
  batchRunning: false,
  batch: null,
};

/* ------------------------------------------------------------------ */
/* API                                                                 */
/* ------------------------------------------------------------------ */

async function api(path, options = {}) {
  const res = await fetch(path, options);
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (body && body.detail) detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* keep status text */
    }
    throw new Error(detail);
  }
  if (res.status === 204) return null;
  return res.json();
}

/* Upload a multipart form while reporting progress. fetch() gives no upload
 * progress, so a big batch looks frozen until the whole request finishes. */
function postForm(path, form, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", path);
    xhr.upload.addEventListener("progress", (event) => {
      if (onProgress && event.lengthComputable) onProgress(event.loaded, event.total);
    });
    xhr.addEventListener("load", () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText));
        } catch {
          reject(new Error("Unexpected server response"));
        }
        return;
      }
      let detail = `Upload failed (${xhr.status})`;
      try {
        detail = JSON.parse(xhr.responseText).detail || detail;
      } catch {
        /* keep status text */
      }
      reject(new Error(detail));
    });
    xhr.addEventListener("error", () => {
      reject(new Error("Upload failed — is the server still running?"));
    });
    xhr.send(form);
  });
}

/* ------------------------------------------------------------------ */
/* Audio engine                                                        */
/* ------------------------------------------------------------------ */

class StemPlayer {
  constructor() {
    this.ctx = null;
    this.masterGain = null;
    this.buffers = new Map();
    this.gainFor = new Map();
    this.sources = [];
    this.playing = false;
    this.startedAt = 0;
    this.offset = 0;
    this.duration = 0;
    this.mix = { muted: new Set(), solo: null, volumes: {}, original: false, master: 0.9 };
  }

  ensure() {
    if (this.ctx) return;
    const Ctx = window.AudioContext || window.webkitAudioContext;
    this.ctx = new Ctx();
    this.masterGain = this.ctx.createGain();
    this.masterGain.gain.value = this.mix.master;
    this.masterGain.connect(this.ctx.destination);
  }

  async fetchBuffer(url) {
    const res = await fetch(url);
    if (!res.ok) throw new Error(`Could not load ${url.split("/").pop()} (${res.status})`);
    const bytes = await res.arrayBuffer();
    return await this.ctx.decodeAudioData(bytes);
  }

  async load(stemEntries, originalUrl) {
    this.ensure();
    const results = await Promise.allSettled(
      stemEntries.map(async ([name, url]) => {
        this.buffers.set(name, await this.fetchBuffer(url));
      }),
    );
    const failure = results.find((r) => r.status === "rejected");
    if (failure) {
      this.buffers.clear();
      throw failure.reason;
    }
    if (originalUrl) {
      try {
        this.buffers.set(ORIGINAL, await this.fetchBuffer(originalUrl));
      } catch (err) {
        console.warn("Original could not be decoded, A/B disabled", err);
      }
    }
    this.duration = Math.max(0, ...Array.from(this.buffers.values(), (b) => b.duration));
  }

  hasOriginal() {
    return this.buffers.has(ORIGINAL);
  }

  setMix(mix) {
    this.mix = mix;
    if (!this.ctx) return;
    this.masterGain.gain.setTargetAtTime(mix.master, this.ctx.currentTime, 0.02);
    this.applyGains();
  }

  applyGains() {
    if (!this.ctx) return;
    const { muted, solo, volumes, original } = this.mix;
    const now = this.ctx.currentTime;
    for (const [name, gain] of this.gainFor) {
      let target;
      if (name === ORIGINAL) {
        target = original ? 1 : 0;
      } else if (original) {
        target = 0;
      } else if (muted.has(name) || (solo && solo !== name)) {
        target = 0;
      } else {
        target = volumes[name] ?? 1;
      }
      gain.gain.setTargetAtTime(target, now, 0.015);
    }
  }

  play(offset = this.offset) {
    this.ensure();
    if (this.ctx.state === "suspended") this.ctx.resume();
    if (!this.buffers.size) return;
    this.stopSources();
    const start = Math.max(0, Math.min(offset, Math.max(0, this.duration - 0.02)));
    const t0 = this.ctx.currentTime + 0.03;
    for (const [name, buffer] of this.buffers) {
      const src = this.ctx.createBufferSource();
      src.buffer = buffer;
      const gain = this.ctx.createGain();
      gain.gain.value = 0;
      src.connect(gain);
      gain.connect(this.masterGain);
      src.start(t0, Math.min(start, buffer.duration));
      this.sources.push(src);
      this.gainFor.set(name, gain);
    }
    this.startedAt = t0 - start;
    this.playing = true;
    this.applyGains();
  }

  stopSources() {
    for (const src of this.sources) {
      try {
        src.stop();
      } catch {
        /* already stopped */
      }
      src.disconnect();
    }
    this.sources = [];
    this.gainFor.clear();
  }

  pause() {
    this.offset = this.currentTime();
    this.stopSources();
    this.playing = false;
  }

  currentTime() {
    if (!this.playing || !this.ctx) return this.offset;
    return Math.min(this.duration, Math.max(0, this.ctx.currentTime - this.startedAt));
  }

  seek(time) {
    const target = Math.max(0, Math.min(time, this.duration));
    if (this.playing) {
      this.stopSources();
      this.play(target);
    } else {
      this.offset = target;
    }
  }

  dispose() {
    this.stopSources();
    if (this.ctx) {
      this.ctx.close().catch(() => {});
      this.ctx = null;
    }
    this.buffers.clear();
    this.playing = false;
    this.offset = 0;
    this.duration = 0;
  }
}

/* ------------------------------------------------------------------ */
/* Formatting helpers                                                  */
/* ------------------------------------------------------------------ */

function formatTime(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) seconds = 0;
  const total = Math.floor(seconds);
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}

function formatBytes(bytes) {
  if (!bytes) return "";
  const mb = bytes / (1024 * 1024);
  return mb >= 1 ? `${mb.toFixed(1)} MB` : `${Math.round(bytes / 1024)} KB`;
}

function formatDate(iso) {
  try {
    return new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  } catch {
    return "";
  }
}

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch]);
}

function statusText(job) {
  if (job.status === "queued") return "Queued";
  if (job.status === "separating") return `${Math.round(job.progress * 100)}%`;
  if (job.status === "ready") return "Ready";
  return "Failed";
}

let toastTimer = null;
function toast(message, bad = false) {
  el.toast.textContent = message;
  el.toast.classList.toggle("bad", bad);
  el.toast.classList.remove("hidden");
  requestAnimationFrame(() => el.toast.classList.add("show"));
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    el.toast.classList.remove("show");
    setTimeout(() => el.toast.classList.add("hidden"), 220);
  }, 3800);
}

/* ------------------------------------------------------------------ */
/* Models                                                              */
/* ------------------------------------------------------------------ */

function populateModels(models, defaultModel) {
  state.models = models;
  el.modelSelect.innerHTML = "";
  for (const model of models) {
    const option = document.createElement("option");
    option.value = model.key;
    option.textContent = model.label;
    el.modelSelect.append(option);
  }
  el.modelSelect.value = defaultModel;
  updateModelDescription();
}

function updateModelDescription() {
  const model = state.models.find((m) => m.key === el.modelSelect.value);
  el.modelDesc.textContent = model ? model.description : "";
}

/* ------------------------------------------------------------------ */
/* Library                                                             */
/* ------------------------------------------------------------------ */

async function refreshLibrary() {
  state.jobs = await api("/api/jobs");
  renderLibrary();
}

function renderLibrary() {
  el.jobList.innerHTML = "";
  el.jobCount.textContent = state.jobs.length || "";
  el.libraryEmpty.classList.toggle("hidden", state.jobs.length > 0);

  for (const job of state.jobs) {
    const item = document.createElement("button");
    item.type = "button";
    item.className = `job-item ${job.status}`;
    if (job.id === state.currentId) item.classList.add("active");
    item.dataset.id = job.id;
    const sub =
      job.status === "separating"
        ? `Separating · ${Math.round(job.progress * 100)}%`
        : job.status === "queued"
          ? "Queued"
          : job.status === "error"
            ? "Failed"
            : `${job.stems.length} stems${job.duration ? ` · ${formatTime(job.duration)}` : ""}`;
    item.innerHTML = `
      <span class="thumb">${job.status === "error" ? "!" : job.status === "ready" ? "♪" : "…"}</span>
      <span class="job-text">
        <span class="job-name">${escapeHtml(job.title)}</span>
        <span class="job-sub">${sub}${job.duration ? "" : ""}</span>
      </span>`;
    item.addEventListener("click", () => selectJob(job.id));
    el.jobList.append(item);
  }
}

function patchLibraryJob(job) {
  const index = state.jobs.findIndex((j) => j.id === job.id);
  if (index === -1) {
    state.jobs.unshift(job);
  } else {
    state.jobs[index] = job;
  }
  renderLibrary();
}

/* ------------------------------------------------------------------ */
/* Job view                                                            */
/* ------------------------------------------------------------------ */

async function selectJob(jobId) {
  if (state.currentId !== jobId) {
    disposePlayer();
  }
  state.currentId = jobId;
  state.pollToken++;
  try {
    const job = await api(`/api/jobs/${jobId}`);
    state.job = job;
    renderJob(job);
    renderLibrary();
    if (job.status === "ready") {
      if (state.loadedJobId !== job.id) loadAudio(job);
    } else if (job.status !== "error") {
      startPolling(job.id);
    }
  } catch (err) {
    toast(err.message, true);
  }
}

function renderJob(job) {
  el.welcome.classList.add("hidden");
  el.jobView.classList.remove("hidden");

  el.jobTitle.textContent = job.title;
  const parts = [modelLabel(job.model)];
  if (job.duration) parts.push(formatTime(job.duration));
  parts.push(formatDate(job.created_at));
  el.jobMeta.textContent = parts.join(" · ");

  if (el.songbookTiming) {
    const span = job.vocal_span;
    if (span && span.start != null) {
      el.songbookTiming.textContent =
        `Songbook timing: ${formatTime(job.duration || 0)} · ` +
        `vocals ${formatTime(span.start)}–${formatTime(span.end != null ? span.end : job.duration || 0)}`;
    } else if (job.status === "ready") {
      el.songbookTiming.textContent =
        "Songbook timing: no vocal entry detected; metadata uses the full track duration.";
    } else {
      el.songbookTiming.textContent = "";
    }
  }

  const running = job.status === "queued" || job.status === "separating";
  el.jobProgress.classList.toggle("hidden", !running);
  if (running) {
    el.jobProgress.querySelector(".progress").classList.toggle("indeterminate", job.status === "queued");
    el.jobBar.style.width = `${Math.round(job.progress * 100)}%`;
    el.jobStage.textContent = job.stage || statusText(job);
  }

  el.jobError.classList.toggle("hidden", job.status !== "error");
  if (job.status === "error") el.jobError.textContent = job.error || "Separation failed.";

  el.mixer.classList.toggle("hidden", job.status !== "ready");
  el.btnRetry.disabled = running;
  el.btnDelete.disabled = running;
  el.btnExport.disabled = job.status !== "ready" || state.exporting;

  if (job.status === "ready") {
    const signature = `${job.id}:${job.stems.map((s) => s.name).join(",")}`;
    if (signature !== state.renderedStemsFor) {
      state.renderedStemsFor = signature;
      buildStems(job);
    }
  }

  const exportSignature = `${job.id}:${job.exports.map((e) => e.id).join(",")}`;
  if (exportSignature !== state.renderedExportsFor) {
    state.renderedExportsFor = exportSignature;
    renderExports(job);
  }
}

function modelLabel(key) {
  const model = state.models.find((m) => m.key === key);
  return model ? model.label : key;
}

function buildStems(job) {
  state.muted = new Set();
  state.solo = null;
  state.volumes = {};
  state.original = false;
  el.btnOriginal.setAttribute("aria-pressed", "false");
  el.stems.innerHTML = "";

  const guitarChip = $('[data-preset="no-guitar"]');
  if (guitarChip) {
    guitarChip.classList.toggle("hidden", !job.stems.some((s) => s.name === "guitar"));
  }

  for (const stem of job.stems) {
    state.volumes[stem.name] = 1;
    const color = STEM_COLORS[stem.name] || "#8b8fff";
    const row = document.createElement("div");
    row.className = "stem";
    row.dataset.stem = stem.name;
    row.style.setProperty("--stem-color", color);
    row.innerHTML = `
      <div class="stem-name"><span class="dot"></span>${escapeHtml(stem.label)}</div>
      <div class="wave-wrap"><canvas class="wave" aria-hidden="true"></canvas></div>
      <div class="stem-controls">
        <button type="button" class="mute" aria-pressed="false" title="Mute ${escapeHtml(stem.label)}">M</button>
        <button type="button" class="solo" aria-pressed="false" title="Solo ${escapeHtml(stem.label)}">S</button>
        <input class="vol" type="range" min="0" max="150" value="100" aria-label="${escapeHtml(stem.label)} volume" />
      </div>`;
    row.querySelector(".mute").addEventListener("click", () => toggleMute(stem.name));
    row.querySelector(".solo").addEventListener("click", () => toggleSolo(stem.name));
    row.querySelector(".vol").addEventListener("input", (event) => {
      state.volumes[stem.name] = Number(event.target.value) / 100;
      applyMix();
    });
    el.stems.append(row);
  }

  updateStemUI();
  requestAnimationFrame(drawAllWaves);
  updateMixSummary();
}

function stemRow(name) {
  return el.stems.querySelector(`.stem[data-stem="${name}"]`);
}

function toggleMute(name) {
  if (state.muted.has(name)) state.muted.delete(name);
  else state.muted.add(name);
  updateStemUI();
  applyMix();
}

function toggleSolo(name) {
  state.solo = state.solo === name ? null : name;
  updateStemUI();
  applyMix();
}

function updateStemUI() {
  for (const row of $$(".stem", el.stems)) {
    const name = row.dataset.stem;
    const muted = state.muted.has(name);
    const soloed = state.solo === name;
    const silenced = muted || (state.solo !== null && !soloed);
    row.classList.toggle("muted", silenced);
    row.classList.toggle("soloed", soloed);
    row.querySelector(".mute").classList.toggle("on", muted);
    row.querySelector(".mute").setAttribute("aria-pressed", String(muted));
    row.querySelector(".solo").classList.toggle("on", soloed);
    row.querySelector(".solo").setAttribute("aria-pressed", String(soloed));
    row.querySelector(".vol").value = String(Math.round((state.volumes[name] ?? 1) * 100));
  }
  updateMixSummary();
}

function updateMixSummary() {
  if (!state.job) return;
  const names = state.job.stems.map((s) => s.name);
  const audible = names.filter((n) => !state.muted.has(n) && (state.solo === null || state.solo === n));
  if (state.original) {
    el.mixSummary.textContent = "Playing the original mix";
    return;
  }
  if (!audible.length) {
    el.mixSummary.textContent = "Everything is muted";
    return;
  }
  if (audible.length === names.length) {
    el.mixSummary.textContent = "All stems audible";
    return;
  }
  const labels = audible.map((n) => state.job.stems.find((s) => s.name === n)?.label || n);
  el.mixSummary.textContent = `Audible: ${labels.join(" + ")}`;
}

function applyMix() {
  if (state.player) {
    state.player.setMix({
      muted: state.muted,
      solo: state.solo,
      volumes: state.volumes,
      original: state.original,
      master: state.master,
    });
  }
}

/* ------------------------------------------------------------------ */
/* Audio loading                                                       */
/* ------------------------------------------------------------------ */

function disposePlayer() {
  state.pollToken++;
  state.loadToken++;
  if (state.player) {
    state.player.dispose();
    state.player = null;
  }
  state.loadedJobId = null;
  state.peaks = {};
  el.play.disabled = true;
  el.play.classList.remove("playing");
  el.timeCurrent.textContent = "0:00";
  el.timeTotal.textContent = "0:00";
  el.seek.value = "0";
  el.seek.style.setProperty("--progress", "0%");
  el.btnOriginal.disabled = true;
  el.btnOriginal.setAttribute("aria-pressed", "false");
  state.original = false;
}

async function loadAudio(job) {
  const token = ++state.loadToken;
  el.mixerLoading.classList.remove("hidden");
  el.stems.classList.add("loading");
  el.play.disabled = true;

  const player = new StemPlayer();
  state.player = player;

  try {
    const [peaks] = await Promise.all([
      api(`/api/jobs/${job.id}/peaks`).catch(() => ({})),
      player.load(
        job.stems.map((stem) => [stem.name, `/api/jobs/${job.id}/audio/${stem.name}`]),
        `/api/jobs/${job.id}/source`,
      ),
    ]);
    if (token !== state.loadToken) {
      player.dispose();
      return;
    }
    state.peaks = peaks || {};
    state.loadedJobId = job.id;
    player.setMix({
      muted: state.muted,
      solo: state.solo,
      volumes: state.volumes,
      original: state.original,
      master: state.master,
    });
    el.btnOriginal.disabled = !player.hasOriginal();
    el.timeTotal.textContent = formatTime(player.duration || job.duration || 0);
    el.play.disabled = false;
    drawAllWaves();
  } catch (err) {
    if (token === state.loadToken) toast(`Could not load audio: ${err.message}`, true);
  } finally {
    if (token === state.loadToken) {
      el.mixerLoading.classList.add("hidden");
      el.stems.classList.remove("loading");
    }
  }
}

/* ------------------------------------------------------------------ */
/* Waveforms                                                           */
/* ------------------------------------------------------------------ */

function drawAllWaves() {
  for (const row of $$(".stem", el.stems)) {
    const name = row.dataset.stem;
    drawWave(row.querySelector(".wave"), state.peaks[name] || []);
  }
}

function drawWave(canvas, peaks) {
  if (!canvas) return;
  const rect = canvas.getBoundingClientRect();
  const width = rect.width;
  const height = rect.height;
  if (!width || !height) return;
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * dpr);
  canvas.height = Math.round(height * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);

  const color = getComputedStyle(canvas.parentElement.parentElement).getPropertyValue("--stem-color") || "#8b8fff";
  const mid = height / 2;

  ctx.fillStyle = color;
  ctx.globalAlpha = 0.18;
  ctx.fillRect(0, mid - 0.5, width, 1);
  ctx.globalAlpha = 1;

  if (!peaks.length) return;
  const barWidth = Math.max(1, width / peaks.length);
  const gap = barWidth > 2.5 ? 0.8 : 0;
  ctx.fillStyle = color;
  for (let i = 0; i < peaks.length; i++) {
    const amp = Math.max(0.015, peaks[i]) * (mid - 1);
    ctx.fillRect(i * barWidth, mid - amp, Math.max(1, barWidth - gap), amp * 2);
  }
}

/* ------------------------------------------------------------------ */
/* Transport                                                           */
/* ------------------------------------------------------------------ */

function togglePlay() {
  const player = state.player;
  if (!player || !player.duration) return;
  if (player.playing) {
    player.pause();
    el.play.classList.remove("playing");
  } else {
    if (player.currentTime() >= player.duration - 0.05) player.offset = 0;
    player.play();
    el.play.classList.add("playing");
  }
  updateTransport();
}

function updateTransport() {
  const player = state.player;
  if (!player) return;
  const time = player.currentTime();
  const duration = player.duration || state.job?.duration || 0;
  el.timeCurrent.textContent = formatTime(time);
  el.timeTotal.textContent = formatTime(duration);
  const fraction = duration > 0 ? Math.min(1, time / duration) : 0;
  if (document.activeElement !== el.seek) el.seek.value = String(Math.round(fraction * 1000));
  el.seek.style.setProperty("--progress", `${(fraction * 100).toFixed(2)}%`);
}

function tick() {
  const player = state.player;
  if (player && player.playing) {
    updateTransport();
    if (player.currentTime() >= player.duration - 0.02) {
      player.pause();
      player.offset = 0;
      player.seek(0);
      el.play.classList.remove("playing");
      updateTransport();
    }
  }
  requestAnimationFrame(tick);
}

/* ------------------------------------------------------------------ */
/* Exports                                                             */
/* ------------------------------------------------------------------ */

function renderExports(job) {
  el.exports.innerHTML = "";
  for (const exp of job.exports) {
    const item = document.createElement("div");
    item.className = "export-item";
    const meta = exp.metadata_file
      ? `<a href="/api/jobs/${job.id}/exports/${encodeURIComponent(exp.id)}/metadata" download="${escapeHtml(exp.metadata_filename || "songbook.json")}">Metadata</a>`
      : "";
    const stems = exp.stems_file
      ? ` <a href="/api/jobs/${job.id}/exports/${encodeURIComponent(exp.id)}/stems" download="${escapeHtml(exp.stems_filename || "stems.json")}">Stems manifest</a>`
      : "";
    item.innerHTML = `
      <span class="fmt">${exp.format}</span>
      <span class="name">${escapeHtml(exp.filename)}</span>
      <span class="size">${formatBytes(exp.size_bytes)}</span>
      <a href="/api/jobs/${job.id}/exports/${encodeURIComponent(exp.id)}" download="${escapeHtml(exp.filename)}">Download</a>
      ${meta}${stems}`;
    el.exports.append(item);
  }
}

function effectiveMutes() {
  const names = state.job ? state.job.stems.map((s) => s.name) : [];
  const muted = new Set(state.muted);
  if (state.solo) {
    for (const name of names) if (name !== state.solo) muted.add(name);
  }
  return Array.from(muted);
}

async function renderExport() {
  const job = state.job;
  if (!job || job.status !== "ready" || state.exporting) return;
  state.exporting = true;
  el.btnExport.disabled = true;
  el.exportStatus.textContent = "Rendering mix…";
  try {
    const exp = await api(`/api/jobs/${job.id}/exports`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        gains: state.volumes,
        muted: effectiveMutes(),
        format: el.exportFormat.value,
        normalize: el.exportNormalize.checked,
        stems: el.exportStems.checked,
      }),
    });
    job.exports.unshift(exp);
    state.renderedExportsFor = `${job.id}:${job.exports.map((e) => e.id).join(",")}`;
    renderExports(job);
    el.exportStatus.textContent = `Rendered ${exp.filename} · ${formatBytes(exp.size_bytes)} + metadata`;
    toast("Backing track and Songbook metadata ready");
    const link = document.createElement("a");
    link.href = `/api/jobs/${job.id}/exports/${encodeURIComponent(exp.id)}`;
    link.download = exp.filename;
    link.click();
    if (exp.stems_file) {
      const stemLink = document.createElement("a");
      stemLink.href = `/api/jobs/${job.id}/exports/${encodeURIComponent(exp.id)}/stems`;
      stemLink.download = exp.stems_filename || "backline.stems.json";
      stemLink.click();
    }
  } catch (err) {
    el.exportStatus.textContent = "";
    toast(err.message, true);
  } finally {
    state.exporting = false;
    el.btnExport.disabled = false;
  }
}

/* ------------------------------------------------------------------ */
/* Batch queue                                                         */
/* ------------------------------------------------------------------ */

function titleCase(name) {
  return name.charAt(0).toUpperCase() + name.slice(1);
}

function baseName(path) {
  return String(path || "").split("/").pop();
}

function addBatchFiles(files) {
  for (const file of files || []) {
    if (!file) continue;
    if (state.batchFiles.some((f) => f.name === file.name && f.size === file.size)) continue;
    state.batchFiles.push(file);
  }
  renderBatchFiles();
}

function renderBatchFiles() {
  el.batchFiles.innerHTML = "";
  state.batchFiles.forEach((file, index) => {
    const row = document.createElement("div");
    row.className = "batch-file";
    row.innerHTML = `<span class="name">${escapeHtml(file.name)}</span><button type="button" class="ghost tiny" aria-label="Remove ${escapeHtml(file.name)}">×</button>`;
    row.querySelector("button").addEventListener("click", () => {
      state.batchFiles.splice(index, 1);
      renderBatchFiles();
    });
    el.batchFiles.append(row);
  });
  el.btnBatch.disabled = state.batchRunning || state.batchFiles.length === 0;
  if (state.batchFiles.length) {
    el.batchStatus.textContent = `${state.batchFiles.length} song${state.batchFiles.length === 1 ? "" : "s"} ready`;
  }
}

function buildBatchCustom() {
  const model = state.models.find((m) => m.key === el.modelSelect.value);
  const stems = model ? model.stems : [];
  state.batchVolumes = {};
  state.batchMuted = new Set();
  el.batchCustom.innerHTML = "";
  for (const name of stems) {
    state.batchVolumes[name] = 1;
    const row = document.createElement("div");
    row.className = "batch-custom-row";
    row.dataset.stem = name;
    row.innerHTML = `
      <label class="batch-custom-name"><input type="checkbox" class="batch-mute" /> ${escapeHtml(titleCase(name))}</label>
      <input class="batch-vol" type="range" min="0" max="150" value="100" aria-label="${escapeHtml(name)} volume" />`;
    row.querySelector(".batch-mute").addEventListener("change", (event) => {
      if (event.target.checked) state.batchMuted.add(name);
      else state.batchMuted.delete(name);
    });
    row.querySelector(".batch-vol").addEventListener("input", (event) => {
      state.batchVolumes[name] = Number(event.target.value) / 100;
    });
    el.batchCustom.append(row);
  }
}

function updateBatchPresetUI() {
  const custom = el.batchPreset.value === "custom";
  el.batchCustom.classList.toggle("hidden", !custom);
  if (custom && !el.batchCustom.children.length) buildBatchCustom();
}

async function startBatch() {
  if (state.batchRunning || !state.batchFiles.length) return;
  state.batchRunning = true;
  el.btnBatch.disabled = true;
  const files = state.batchFiles;
  const count = files.length;
  const noun = count === 1 ? "song" : "songs";
  const label = `Uploading ${count} ${noun}`;
  el.batchStatus.textContent = `${label}…`;

  const custom = el.batchPreset.value === "custom";
  const form = new FormData();
  for (const file of files) form.append("files", file);
  form.append("model", el.modelSelect.value);
  form.append("preset", el.batchPreset.value);
  form.append("gains", JSON.stringify(custom ? state.batchVolumes : {}));
  form.append("muted", JSON.stringify(custom ? Array.from(state.batchMuted) : []));
  form.append("format", el.batchFormat.value);
  form.append("normalize", el.batchNormalize.checked ? "true" : "false");
  form.append("stems", el.batchStems.checked ? "true" : "false");
  form.append("output_dir", el.batchOutput.value.trim());

  try {
    const batch = await postForm("/api/batches/upload", form, (loaded, total) => {
      const pct = total ? Math.min(100, Math.round((loaded / total) * 100)) : 0;
      el.batchStatus.textContent = `${label} · ${pct}%`;
    });
    state.batchId = batch.id;
    state.batchFiles = [];
    renderBatchFiles();
    renderBatch(batch);
    await refreshLibrary();
    pollBatch(batch.id);
    toast("Batch queued");
  } catch (err) {
    el.batchStatus.textContent = "";
    toast(err.message, true);
  } finally {
    state.batchRunning = false;
    el.btnBatch.disabled = state.batchFiles.length === 0;
  }
}

function pollBatch(batchId) {
  const token = ++state.batchPoll;
  const tick = async () => {
    if (token !== state.batchPoll) return;
    try {
      const batch = await api(`/api/batches/${batchId}`);
      if (token !== state.batchPoll) return;
      renderBatch(batch);
      await refreshLibrary();
      if (batch.status === "done" || batch.status === "error") return;
    } catch {
      /* transient error, keep polling */
    }
    setTimeout(tick, 1500);
  };
  setTimeout(tick, 800);
}

function renderBatch(batch) {
  state.batch = batch;
  const done = batch.items.filter((item) => item.status === "done").length;
  if (batch.status === "running" || batch.status === "queued") {
    el.batchStatus.textContent = `Processing ${done}/${batch.items.length}…`;
  } else if (batch.status === "done") {
    el.batchStatus.textContent = `Batch finished · ${done} of ${batch.items.length} saved`;
  } else {
    el.batchStatus.textContent = batch.error || "Batch failed";
  }

  el.batchList.innerHTML = "";
  batch.items.forEach((item, index) => {
    const row = document.createElement("div");
    row.className = `batch-item ${item.status}`;
    let status = item.stage || item.status;
    if (item.status === "separating") status = `Separating ${Math.round((item.progress || 0) * 100)}%`;
    else if (item.status === "exporting") status = "Rendering mix…";
    else if (item.status === "done") status = "Saved";
    else if (item.status === "error") status = item.error || "Failed";

    const links =
      item.status === "done"
        ? `<a href="/api/batches/${batch.id}/items/${index}/audio" download="${escapeHtml(baseName(item.audio_filename) || "audio")}">Audio</a>
           <a href="/api/batches/${batch.id}/items/${index}/metadata" download="${escapeHtml(baseName(item.metadata_filename) || "songbook.json")}">Metadata</a>
           ${item.stems_filename ? `<a href="/api/batches/${batch.id}/items/${index}/stems" download="${escapeHtml(baseName(item.stems_filename) || "stems.json")}">Stems manifest</a>` : ""}`
        : "";
    row.innerHTML = `<span class="name">${escapeHtml(item.title)}</span><span class="status">${escapeHtml(status)}</span>${links}`;
    el.batchList.append(row);
  });

  if (batch.status === "done" && done > 0) {
    const zip = document.createElement("a");
    zip.className = "batch-zip";
    zip.href = `/api/batches/${batch.id}/zip`;
    zip.download = "backline-batch.zip";
    zip.textContent = "Download all (.zip)";
    el.batchList.append(zip);
  }
}

/* ------------------------------------------------------------------ */
/* Upload                                                              */
/* ------------------------------------------------------------------ */

async function addFromLink(event) {
  event.preventDefault();
  const url = el.linkInput.value.trim();
  if (!url) {
    el.linkInput.focus();
    return;
  }
  el.btnLink.disabled = true;
  el.linkInput.disabled = true;
  el.uploadStatus.classList.remove("hidden");
  el.uploadStatus.querySelector(".progress").classList.add("indeterminate");
  el.uploadLabel.textContent = "Downloading audio from link…";
  try {
    const job = await api("/api/jobs/url", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, model: el.modelSelect.value }),
    });
    el.linkInput.value = "";
    el.uploadLabel.textContent = "Queued";
    await refreshLibrary();
    selectJob(job.id);
  } catch (err) {
    toast(err.message, true);
  } finally {
    el.uploadStatus.querySelector(".progress").classList.remove("indeterminate");
    el.uploadBar.style.width = "0%";
    el.uploadStatus.classList.add("hidden");
    el.btnLink.disabled = false;
    el.linkInput.disabled = false;
  }
}

function uploadFile(file) {
  if (!file) return;
  const form = new FormData();
  form.append("file", file);
  form.append("model", el.modelSelect.value);

  el.uploadStatus.classList.remove("hidden");
  el.uploadStatus.querySelector(".progress").classList.remove("indeterminate");
  el.uploadBar.style.width = "0%";
  el.uploadLabel.textContent = `Uploading ${file.name}…`;

  const xhr = new XMLHttpRequest();
  xhr.open("POST", "/api/jobs");
  xhr.upload.addEventListener("progress", (event) => {
    if (!event.lengthComputable) return;
    const pct = Math.round((event.loaded / event.total) * 100);
    el.uploadBar.style.width = `${pct}%`;
    el.uploadLabel.textContent = `Uploading ${file.name} · ${pct}%`;
  });
  xhr.addEventListener("load", async () => {
    if (xhr.status >= 200 && xhr.status < 300) {
      el.uploadBar.style.width = "100%";
      el.uploadLabel.textContent = "Queued";
      let job;
      try {
        job = JSON.parse(xhr.responseText);
      } catch {
        toast("Unexpected server response", true);
        return;
      }
      setTimeout(() => el.uploadStatus.classList.add("hidden"), 600);
      await refreshLibrary();
      selectJob(job.id);
    } else {
      let message = `Upload failed (${xhr.status})`;
      try {
        message = JSON.parse(xhr.responseText).detail || message;
      } catch {
        /* ignore */
      }
      el.uploadStatus.classList.add("hidden");
      toast(message, true);
    }
  });
  xhr.addEventListener("error", () => {
    el.uploadStatus.classList.add("hidden");
    toast("Upload failed — is the server still running?", true);
  });
  xhr.send(form);
}

/* ------------------------------------------------------------------ */
/* Polling                                                             */
/* ------------------------------------------------------------------ */

function startPolling(jobId) {
  const token = ++state.pollToken;
  const tickPoll = async () => {
    if (token !== state.pollToken) return;
    try {
      const job = await api(`/api/jobs/${jobId}`);
      if (token !== state.pollToken) return;
      if (state.currentId === jobId) {
        state.job = job;
        renderJob(job);
      }
      patchLibraryJob(job);
      if (job.status === "ready") {
        if (state.currentId === jobId && state.loadedJobId !== job.id) loadAudio(job);
        return;
      }
      if (job.status === "error") return;
    } catch {
      /* transient error, keep polling */
    }
    setTimeout(tickPoll, 1500);
  };
  setTimeout(tickPoll, 900);
}

/* ------------------------------------------------------------------ */
/* Actions                                                             */
/* ------------------------------------------------------------------ */

async function retryJob() {
  if (!state.job) return;
  try {
    const job = await api(`/api/jobs/${state.job.id}/retry`, { method: "POST" });
    disposePlayer();
    state.job = job;
    state.renderedStemsFor = null;
    renderJob(job);
    patchLibraryJob(job);
    startPolling(job.id);
    toast("Re-running separation");
  } catch (err) {
    toast(err.message, true);
  }
}

async function deleteJob() {
  if (!state.job) return;
  if (!window.confirm(`Delete "${state.job.title}" and all its stems?`)) return;
  try {
    await api(`/api/jobs/${state.job.id}`, { method: "DELETE" });
    disposePlayer();
    state.job = null;
    state.currentId = null;
    state.renderedStemsFor = null;
    state.renderedExportsFor = null;
    await refreshLibrary();
    if (state.jobs.length) selectJob(state.jobs[0].id);
    else {
      el.jobView.classList.add("hidden");
      el.welcome.classList.remove("hidden");
    }
  } catch (err) {
    toast(err.message, true);
  }
}

function applyPreset(preset) {
  if (!state.job) return;
  const names = state.job.stems.map((s) => s.name);
  if (preset === "instrumental") {
    state.muted = new Set(names.filter((n) => n === "vocals"));
  } else if (preset === "instrumental-guitar") {
    state.muted = new Set(names.filter((n) => n === "vocals" || n === "guitar"));
  } else if (preset === "no-guitar") {
    state.muted = new Set(names.filter((n) => n === "guitar"));
  } else if (preset === "rhythm") {
    const keep = new Set(["drums", "bass"]);
    state.muted = new Set(names.filter((n) => !keep.has(n)));
  } else {
    state.muted = new Set();
    state.volumes = {};
    for (const name of names) state.volumes[name] = 1;
  }
  state.solo = null;
  updateStemUI();
  applyMix();
}

/* ------------------------------------------------------------------ */
/* Events                                                              */
/* ------------------------------------------------------------------ */

function bindEvents() {
  el.dropzone.addEventListener("click", () => el.fileInput.click());
  el.dropzone.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      el.fileInput.click();
    }
  });
  el.fileInput.addEventListener("change", () => {
    if (el.fileInput.files[0]) uploadFile(el.fileInput.files[0]);
    el.fileInput.value = "";
  });
  el.linkForm.addEventListener("submit", addFromLink);

  for (const type of ["dragenter", "dragover"]) {
    el.dropzone.addEventListener(type, (event) => {
      event.preventDefault();
      el.dropzone.classList.add("dragover");
    });
  }
  for (const type of ["dragleave", "drop"]) {
    el.dropzone.addEventListener(type, (event) => {
      event.preventDefault();
      el.dropzone.classList.remove("dragover");
    });
  }
  el.dropzone.addEventListener("drop", (event) => {
    const file = event.dataTransfer?.files?.[0];
    if (file) uploadFile(file);
  });

  el.batchDropzone.addEventListener("click", () => el.batchFileInput.click());
  el.batchDropzone.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      el.batchFileInput.click();
    }
  });
  el.batchFileInput.addEventListener("change", () => {
    addBatchFiles(el.batchFileInput.files);
    el.batchFileInput.value = "";
  });
  for (const type of ["dragenter", "dragover"]) {
    el.batchDropzone.addEventListener(type, (event) => {
      event.preventDefault();
      el.batchDropzone.classList.add("dragover");
    });
  }
  for (const type of ["dragleave", "drop"]) {
    el.batchDropzone.addEventListener(type, (event) => {
      event.preventDefault();
      el.batchDropzone.classList.remove("dragover");
    });
  }
  el.batchDropzone.addEventListener("drop", (event) => {
    addBatchFiles(event.dataTransfer?.files);
  });
  el.batchPreset.addEventListener("change", updateBatchPresetUI);
  el.btnBatch.addEventListener("click", startBatch);

  el.modelSelect.addEventListener("change", () => {
    updateModelDescription();
    if (el.batchPreset.value === "custom") buildBatchCustom();
  });
  el.play.addEventListener("click", togglePlay);
  el.masterVolume.addEventListener("input", () => {
    state.master = Number(el.masterVolume.value) / 100;
    applyMix();
  });

  el.seek.addEventListener("input", () => {
    const player = state.player;
    if (!player || !player.duration) return;
    const fraction = Number(el.seek.value) / 1000;
    player.seek(fraction * player.duration);
    el.seek.style.setProperty("--progress", `${(fraction * 100).toFixed(2)}%`);
    el.timeCurrent.textContent = formatTime(player.currentTime());
  });

  el.btnOriginal.addEventListener("click", () => {
    if (!state.player || !state.player.hasOriginal()) return;
    state.original = !state.original;
    el.btnOriginal.setAttribute("aria-pressed", String(state.original));
    applyMix();
    updateMixSummary();
  });

  el.btnRetry.addEventListener("click", retryJob);
  el.btnDelete.addEventListener("click", deleteJob);
  el.btnExport.addEventListener("click", renderExport);

  for (const button of $$("[data-preset]")) {
    button.addEventListener("click", () => applyPreset(button.dataset.preset));
  }

  document.addEventListener("keydown", (event) => {
    if (event.code !== "Space") return;
    const tag = (event.target.tagName || "").toLowerCase();
    if (["input", "select", "textarea", "button", "a"].includes(tag)) return;
    if (!state.player || !state.loadedJobId) return;
    event.preventDefault();
    togglePlay();
  });

  window.addEventListener("resize", () => {
    clearTimeout(window.__waveTimer);
    window.__waveTimer = setTimeout(drawAllWaves, 120);
  });
}

/* ------------------------------------------------------------------ */
/* PWA                                                                 */
/* ------------------------------------------------------------------ */

let installPrompt = null;

function setupPwa() {
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("/sw.js").catch((err) => {
        console.warn("Service worker registration failed", err);
      });
    });
  }

  const standalone =
    window.matchMedia("(display-mode: standalone)").matches || window.navigator.standalone === true;

  if (el.installApp) {
    if (standalone) el.installApp.classList.add("hidden");

    window.addEventListener("beforeinstallprompt", (event) => {
      event.preventDefault();
      installPrompt = event;
      el.installApp.classList.remove("hidden");
    });

    el.installApp.addEventListener("click", async () => {
      if (!installPrompt) return;
      installPrompt.prompt();
      try {
        await installPrompt.userChoice;
      } finally {
        installPrompt = null;
        el.installApp.classList.add("hidden");
      }
    });
  }

  window.addEventListener("appinstalled", () => {
    installPrompt = null;
    if (el.installApp) el.installApp.classList.add("hidden");
    toast("Backline installed");
  });

  // Browsers only allow installation from a secure origin. Point this out
  // once per session instead of leaving the Install button mysteriously absent.
  if (!window.isSecureContext) {
    const hintKey = "backline-insecure-hint";
    try {
      if (!sessionStorage.getItem(hintKey)) {
        sessionStorage.setItem(hintKey, "1");
        setTimeout(() => toast("To install Backline, open this page over HTTPS"), 1200);
      }
    } catch {
      /* storage can be unavailable; the hint is optional */
    }
  }
}

/* ------------------------------------------------------------------ */
/* Boot                                                                */
/* ------------------------------------------------------------------ */

async function boot() {
  bindEvents();
  setupPwa();
  el.masterVolume.value = String(Math.round(state.master * 100));

  try {
    const [health, models] = await Promise.all([api("/api/health"), api("/api/models")]);
    el.deviceBadge.textContent = health.device;
    el.deviceBadge.title = `Separation runs on ${health.device}`;
    populateModels(models, health.default_model);
  } catch (err) {
    toast(`Cannot reach the Backline server: ${err.message}`, true);
  }

  try {
    const defaults = await api("/api/batches/defaults");
    if (defaults.output_dir && !el.batchOutput.value) el.batchOutput.value = defaults.output_dir;
    if (Array.isArray(defaults.presets) && defaults.presets.length) {
      el.batchPreset.innerHTML = "";
      for (const preset of defaults.presets) {
        const option = document.createElement("option");
        option.value = preset.key;
        option.textContent = preset.label;
        el.batchPreset.append(option);
      }
      const custom = document.createElement("option");
      custom.value = "custom";
      custom.textContent = "Custom levels…";
      el.batchPreset.append(custom);
    }
  } catch {
    /* defaults are optional; the static options still work */
  }

  try {
    await refreshLibrary();
    if (state.jobs.length) selectJob(state.jobs[0].id);
  } catch (err) {
    toast(err.message, true);
  }

  // Reconnect to a batch that is still running after a reload or restart.
  // The server keeps processing it; without this the panel looked empty and
  // it was easy to start the same batch a second time.
  try {
    const batches = await api("/api/batches");
    const active =
      batches.find((batch) => batch.status === "running") ||
      batches.filter((batch) => batch.status === "queued").at(-1);
    if (active) {
      state.batchId = active.id;
      renderBatch(active);
      pollBatch(active.id);
    }
  } catch {
    /* reconnecting is best effort */
  }

  requestAnimationFrame(tick);
}

boot();
