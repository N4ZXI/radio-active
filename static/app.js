/* Radio-Active — browser application logic */
"use strict";

// ---------------------------------------------------------------------------
// Constants and helpers
// ---------------------------------------------------------------------------

const CTCSS_TONES = [
  67.0, 69.3, 71.9, 74.4, 77.0, 79.7, 82.5, 85.4, 88.5, 91.5, 94.8, 97.4, 100.0, 103.5,
  107.2, 110.9, 114.8, 118.8, 123.0, 127.3, 131.8, 136.5, 141.3, 146.2, 151.4, 156.7,
  159.8, 162.2, 165.5, 167.9, 171.3, 173.8, 177.3, 179.9, 183.5, 186.2, 189.9, 192.8,
  196.6, 199.5, 203.5, 206.5, 210.7, 218.1, 225.7, 229.1, 233.6, 241.8, 250.3, 254.1,
];
const DCS_CODES = [
  23, 25, 26, 31, 32, 36, 43, 47, 51, 53, 54, 65, 71, 72, 73, 74, 114, 115, 116, 122, 125, 131,
  132, 134, 143, 145, 152, 155, 156, 162, 165, 172, 174, 205, 212, 223, 225, 226, 243, 244, 245,
  246, 251, 252, 255, 261, 263, 265, 266, 271, 274, 306, 311, 315, 325, 331, 332, 343, 346, 351,
  356, 364, 365, 371, 411, 412, 413, 423, 431, 432, 445, 446, 452, 454, 455, 462, 464, 465, 466,
  503, 506, 516, 523, 526, 532, 546, 565, 606, 612, 624, 627, 631, 632, 654, 662, 664, 703, 712,
  723, 731, 732, 734, 743, 754,
];
const CTCSS_VALUES = CTCSS_TONES.map((t) => t.toFixed(1));
const DCS_N_VALUES = DCS_CODES.map((c) => "D" + String(c).padStart(3, "0") + "N");
const DCS_R_VALUES = DCS_CODES.map((c) => "D" + String(c).padStart(3, "0") + "R");
const PTTID_OPTIONS = ["Off", "BOT", "EOT", "BOTH"];
const MODE_OPTIONS = ["FM", "NFM", "AM"];
const FM_OVERVIEW_TICKS = [18, 50, 108, 136, 174, 222, 300, 400, 470, 520, 600];

const APP = {
  data: null,
  libraries: null,
  selected: new Set(),
  lastChecked: null,
  sort: { key: null, dir: 1 },
  filter: "",
  activeTab: "channels",
  settingsGroup: null,
  dirty: false,
  busy: false,
  fmLabels: [],
  fmMeta: null,
  lastError: null,
  status: null,
  detection: null,
  detecting: false,
  splashMode: true,
  models: [],
  modelSelection: { brand: "", modelId: "" },
  modelSelectionDirty: false,
};

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const clone = (obj) => JSON.parse(JSON.stringify(obj));
const pad2 = (n) => String(n).padStart(2, "0");
const roundFreq = (n) => Math.round(Number(n) * 100000) / 100000;
const fmtFreq = (mhz) => (mhz === null || mhz === undefined ? "" : Number(mhz).toFixed(5));
const fmtNum = (n) => String(Number(Number(n).toFixed(3)));

const dom = {};

// ---------------------------------------------------------------------------
// Formatting, tones, coverage helpers
// ---------------------------------------------------------------------------

function emptyChannel(slot) {
  return {
    slot, empty: true, rx_mhz: null, tx_mhz: null, name: "", rx_tone: "", tx_tone: "",
    mode: "FM", power: "Low", skip: false, pttid: "Off", bcl: false, freqhop: false,
  };
}

function normalizeTone(input) {
  if (input === null || input === undefined) return "";
  const s = String(input).trim().toUpperCase();
  if (s === "" || s === "NONE" || s === "OFF" || s === "-") return "";
  if (!s.startsWith("D") && !s.startsWith("DCS") && !s.startsWith("DTCS")) {
    const hz = Number(s);
    if (s !== "" && Number.isFinite(hz)) {
      if (hz < 50 || hz > 300) return null;
      return (Math.round(hz * 10) / 10).toFixed(1);
    }
  }
  const m = s.match(/^(?:DCS|D|DTCS)?\s*([0-7]{1,3})\s*([NR])?$/);
  if (!m) return null;
  const code = parseInt(m[1], 10);
  if (code > 754) return null;
  return "D" + String(code).padStart(3, "0") + (m[2] || "N");
}

function isAir(mhz) {
  const v = Number(mhz);
  return Number.isFinite(v) && v >= 108 && v <= 136;
}

function inRanges(value, ranges) {
  const v = Number(value);
  return Number.isFinite(v) && ranges.some((r) => v >= Number(r.start) - 1e-9 && v <= Number(r.end) + 1e-9);
}

function rxRanges() {
  return APP.data ? APP.data.radio.coverage.rx : [];
}

function txRanges() {
  return APP.data ? APP.data.radio.coverage.tx : [];
}

function channelIssues(ch) {
  if (!ch || ch.empty) return null;
  const rx = Number(ch.rx_mhz);
  if (ch.rx_mhz === null || ch.rx_mhz === "" || !Number.isFinite(rx) || rx <= 0) return "RX frequency is required";
  if (!inRanges(rx, rxRanges())) return `RX ${fmtNum(rx)} MHz is outside this radio's receive coverage`;
  const air = isAir(rx);
  if (ch.tx_mhz !== null && ch.tx_mhz !== undefined && ch.tx_mhz !== "") {
    const tx = Number(ch.tx_mhz);
    if (!Number.isFinite(tx) || tx <= 0) return "TX frequency must be a number or blank";
    if (air) return "Airband is receive-only; TX must be blank";
    if (!inRanges(tx, txRanges())) return `TX ${fmtNum(tx)} MHz is outside this radio's transmit coverage (leave TX blank for RX only)`;
  }
  const mode = String(ch.mode || "FM").toUpperCase();
  if (!MODE_OPTIONS.includes(mode)) return "Mode must be FM, NFM or AM";
  if (air && mode !== "AM") return "Airband channels must use AM";
  if (!air && mode === "AM") return "AM mode is only valid in the airband (108–136 MHz)";
  if (String(ch.name || "").length > 8) return "Name is longer than 8 characters";
  if (normalizeTone(ch.tx_tone) === null) return "TX tone is not valid";
  if (normalizeTone(ch.rx_tone) === null) return "RX tone is not valid";
  return null;
}

function adaptChannelToRadio(ch) {
  const out = { ...emptyChannel(0), ...clone(ch), slot: 0, empty: false };
  const rx = Number(out.rx_mhz);
  if (!Number.isFinite(rx) || !inRanges(rx, rxRanges())) return null;
  const air = isAir(rx);
  if (air) {
    out.mode = "AM";
    out.tx_mhz = null;
  } else {
    if (out.mode === "AM") out.mode = "FM";
    if (out.tx_mhz !== null && out.tx_mhz !== undefined && out.tx_mhz !== "") {
      const tx = Number(out.tx_mhz);
      out.tx_mhz = Number.isFinite(tx) && inRanges(tx, txRanges()) ? tx : null;
    } else {
      out.tx_mhz = null;
    }
  }
  if (!APP.data.radio.power_levels.includes(out.power)) out.power = "Low";
  out.name = String(out.name || "").slice(0, 8);
  return out;
}

// ---------------------------------------------------------------------------
// API, busy overlay, banners, toasts, modal dialogs
// ---------------------------------------------------------------------------

async function api(url, options = {}) {
  const response = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  let data = null;
  try { data = await response.json(); } catch (_e) { data = null; }
  if (!response.ok) {
    const err = new Error((data && data.error) || `Request failed (${response.status})`);
    err.code = data && data.code;
    err.status = response.status;
    throw err;
  }
  return data;
}

function setBusy(on, title, text) {
  APP.busy = on;
  dom.busyOverlay.hidden = !on;
  if (dom.busyCancelBtn) {
    dom.busyCancelBtn.hidden = !on;
    dom.busyCancelBtn.disabled = false;
    dom.busyCancelBtn.textContent = "Cancel";
  }
  if (title) dom.busyTitle.textContent = title;
  if (text) dom.busyText.textContent = text;
  updateHeader();
  if (dom.splashDetectBtn) updateSplash();
  if (dom.bulkBar) syncSelectionUI();
}

function toast(message, type = "info") {
  const el = document.createElement("div");
  el.className = "toast " + type;
  el.textContent = message;
  dom.toastStack.appendChild(el);
  setTimeout(() => {
    el.classList.add("leaving");
    setTimeout(() => el.remove(), 220);
  }, 4200);
}

function showBanner(type, title, detailText, extraHtml = "") {
  const icons = { success: "✓", error: "!", warn: "!", info: "i" };
  dom.banner.hidden = false;
  dom.banner.className = "banner " + type;
  dom.banner.innerHTML =
    `<div class="banner-icon">${icons[type] || "i"}</div>` +
    `<div class="banner-body"><div class="banner-title">${esc(title)}</div>` +
    (detailText ? `<div class="banner-detail">${esc(detailText)}</div>` : "") +
    extraHtml +
    `</div><button type="button" class="banner-close" aria-label="Dismiss message">×</button>`;
}

function hideBanner() {
  dom.banner.hidden = true;
  dom.banner.innerHTML = "";
}

let modalResolver = null;

function closeModal(result = false) {
  const resolver = modalResolver;
  modalResolver = null;
  dom.modalBackdrop.hidden = true;
  dom.modalBody.innerHTML = "";
  dom.modalActions.innerHTML = "";
  if (resolver) resolver(result);
}

function openModal({ title, bodyHtml = "", actions = [] }) {
  dom.modalTitle.textContent = title;
  dom.modalBody.innerHTML = bodyHtml;
  dom.modalActions.innerHTML = "";
  actions.forEach((action) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn " + (action.class || "btn-soft");
    button.textContent = action.label;
    button.addEventListener("click", () => {
      if (action.onClick) action.onClick();
      else closeModal(false);
    });
    dom.modalActions.appendChild(button);
  });
  dom.modalBackdrop.hidden = false;
  setTimeout(() => {
    const focusTarget = dom.modalBody.querySelector("input, select, textarea") || dom.modalActions.querySelector("button");
    if (focusTarget) focusTarget.focus();
    if (focusTarget && focusTarget.select) focusTarget.select();
  }, 30);
}

function confirmModal({ title, message, confirmLabel = "Continue", danger = false }) {
  return new Promise((resolve) => {
    modalResolver = resolve;
    openModal({
      title,
      bodyHtml: `<p>${esc(message)}</p>`,
      actions: [
        { label: "Cancel", class: "btn-soft", onClick: () => closeModal(false) },
        { label: confirmLabel, class: danger ? "btn-danger" : "btn-primary", onClick: () => closeModal(true) },
      ],
    });
  });
}

function showDiffModal(res) {
  const v = res.verification || {};
  const rows = (v.mismatches || []).map((d) =>
    `<tr><td>${esc(d.address)}</td><td>${esc(d.expected)}</td><td class="bad">${esc(d.actual)}</td></tr>`
  ).join("");
  modalResolver = null;
  openModal({
    title: "Verification found differences",
    bodyHtml:
      `<p>${esc(res.message)}</p>` +
      `<p>The radio was read back and compared with the edited image. ${v.mismatch_count || 0} byte(s) differ out of ${v.bytes_compared || 8192}. The pre-write backup is at <code>${esc(res.backup || v.backup || "")}</code>.</p>` +
      (rows ? `<table class="diff-table"><thead><tr><th>Address</th><th>Expected</th><th>Read back</th></tr></thead><tbody>${rows}</tbody></table>` : "") +
      (v.mismatch_count > (v.mismatches || []).length ? `<p>Only the first ${v.mismatches.length} differences are shown.</p>` : ""),
    actions: [{ label: "Close", class: "btn-primary", onClick: () => closeModal(false) }],
  });
}

// ---------------------------------------------------------------------------
// Header, state adoption, tab switching
// ---------------------------------------------------------------------------

function setDirty(value) {
  APP.dirty = Boolean(value);
  dom.dirtyBadge.hidden = !APP.dirty;
}

function updateHeader() {
  if (!dom.readBtn) return;
  dom.readBtn.disabled = APP.busy;
  dom.writeBtn.disabled = !APP.data || APP.busy;
  dom.dirtyBadge.hidden = !APP.dirty;
  if (dom.homeBtn) dom.homeBtn.disabled = APP.busy;
  if (dom.saveConfigBtn) dom.saveConfigBtn.disabled = !APP.data || APP.busy;
  if (dom.saveLayoutBtn) dom.saveLayoutBtn.disabled = !APP.data || APP.busy;
  const d = APP.detection;
  if (dom.headerRadio) {
    let label = "";
    let stateClass = "";
    const detected = d && d.checked && d.detected && d.radio;
    if (detected) {
      const r = d.radio;
      const demo = d.demo || String(r.port || "").includes("demo");
      label = `${r.model} ${r.variant}`.trim() + (demo ? " · Demo" : "");
      stateClass = demo ? "demo" : "ok";
    } else if (APP.data && APP.data.radio && APP.data.radio.port && !String(APP.data.radio.port).includes("loaded from file")) {
      const r = APP.data.radio;
      label = `${r.model} ${r.variant}`.trim();
      stateClass = String(r.port || "").includes("demo") ? "demo" : "ok";
    } else if (APP.detecting) {
      label = "Detecting radio…";
    } else if (d && d.checked) {
      label = d.code === "permission" ? "Serial permission needed"
        : (d.code === "unsupported_radio" || d.code === "model_mismatch") ? "Radio not recognized"
        : d.code === "driver_missing" ? "Driver needed"
        : d.code === "unknown_model" ? "Model not found"
        : "No radio detected";
      stateClass = "bad";
    }
    dom.headerRadio.hidden = !label;
    dom.headerRadio.classList.toggle("ok", stateClass === "ok");
    dom.headerRadio.classList.toggle("demo", stateClass === "demo");
    dom.headerRadio.classList.toggle("bad", stateClass === "bad");
    dom.headerRadioText.textContent = label;
    dom.headerRadio.title = label ? `Detected radio: ${label}` : "Detected radio";
  }
  if (APP.data) {
    const r = APP.data.radio;
    const isDemo = String(r.port || "").includes("demo");
    dom.connPill.className = "conn-pill " + (isDemo ? "demo" : "online");
    dom.connText.textContent = `${r.model} ${r.variant} · ${r.port}${isDemo ? " · DEMO" : ""}`;
    dom.statusMessage.textContent = APP.data.message || `Connected: ${r.channels} channel slots, ${r.fm_presets} FM presets, firmware ${r.firmware}.`;
  } else if (APP.lastError) {
    dom.connPill.className = "conn-pill error";
    dom.connText.textContent = "Not connected";
    dom.statusMessage.textContent = APP.lastError;
  } else if (APP.detecting) {
    dom.connPill.className = "conn-pill offline";
    dom.connText.textContent = "Detecting radio…";
    dom.statusMessage.textContent = "Checking USB serial ports. No memory is read automatically.";
  } else if (d && d.checked && d.detected && d.radio) {
    const r = d.radio;
    const isDemo = d.demo || String(r.port || "").includes("demo");
    dom.connPill.className = "conn-pill " + (isDemo ? "demo" : "online");
    dom.connText.textContent = `${r.model} ${r.variant} · ${r.port}${isDemo ? " · DEMO" : ""}`;
    dom.statusMessage.textContent = "Radio detected. Nothing has been read yet. Choose Read Radio or load a file.";
  } else if (d && d.checked) {
    dom.connPill.className = "conn-pill " + (d.code === "permission" ? "error" : "offline");
    dom.connText.textContent = d.code === "permission" ? "Serial permission needed"
      : (d.code === "unsupported_radio" || d.code === "model_mismatch") ? "Radio not recognized"
      : d.code === "driver_missing" ? "Driver needed"
      : d.code === "unknown_model" ? "Model not found"
      : "No radio detected";
    dom.statusMessage.textContent = d.message || "No compatible radio answered.";
  } else {
    dom.connPill.className = "conn-pill offline";
    dom.connText.textContent = "Not connected";
    dom.statusMessage.textContent = "Starting the programmer…";
  }
}

function selectedModelEntry() {
  const selection = APP.modelSelection || {};
  if (!selection.modelId) return null;
  return (APP.models || []).find((m) => m.id === selection.modelId) || null;
}

function modelFromDetection(d) {
  if (!d || !d.detected || !d.radio) return null;
  const models = APP.models || [];
  if (d.radio.model_id) {
    const byId = models.find((m) => m.id === d.radio.model_id);
    if (byId) return byId;
  }
  if (d.radio.ident_hex) {
    return models.find((m) => String(m.ident_hex || "").toLowerCase() === String(d.radio.ident_hex).toLowerCase()) || null;
  }
  return null;
}

function updateModelHint() {
  if (!dom.splashModelHint) return;
  const m = selectedModelEntry();
  dom.splashModelHint.classList.remove("warn");
  if (!m) {
    dom.splashModelHint.textContent = "Auto-detect tries every installed protocol driver. Pick a brand and model to select a specific radio.";
    if (APP.modelSelectionDirty) {
      dom.splashModelHint.classList.add("warn");
      dom.splashModelHint.textContent += " Selection changed — click Detect Radio to apply it.";
    }
    return;
  }
  const label = `${m.name} ${m.variant}`.trim();
  if (m.supported) {
    dom.splashModelHint.textContent = `${label} is ready. Click Detect Radio to check the connected radio against this model.`;
  } else {
    const source = Array.isArray(m.driver_sources) && m.driver_sources.length ? m.driver_sources[0] : null;
    let detail = "";
    if (m.driver_status === "open_source_available" && source) {
      detail = ` Public stock driver exists in ${source.project}${source.file ? ` (${source.file})` : ""}, but it is not integrated into Radio-Active yet.`;
    } else if (m.driver_status === "no_public_driver_found") {
      detail = " No public open-source stock driver was found; vendor CPS or a protocol capture is needed.";
    }
    dom.splashModelHint.textContent = `${label} is a reference listing only and needs a protocol driver.${detail} It cannot be probed, read or written yet.`;
  }
  if (APP.modelSelectionDirty) {
    dom.splashModelHint.classList.add("warn");
    dom.splashModelHint.textContent += " Selection changed — click Detect Radio to apply it.";
  } else if (!m.supported) {
    dom.splashModelHint.classList.add("warn");
  }
}

function populateModelSelectors() {
  if (!dom.splashBrandSelect || !dom.splashModelSelect) return;
  const models = APP.models || [];
  const brands = Array.from(new Set(models.map((m) => m.brand || "Other"))).sort((a, b) => a.localeCompare(b));
  let selection = APP.modelSelection || { brand: "", modelId: "" };
  if (selection.brand && !brands.includes(selection.brand)) selection = { brand: "", modelId: "" };
  dom.splashBrandSelect.innerHTML = [
    '<option value="">Auto-detect (installed drivers)</option>',
    ...brands.map((b) => `<option value="${esc(b)}">${esc(b)}</option>`),
  ].join("");
  dom.splashBrandSelect.value = selection.brand || "";
  if (!selection.brand) {
    dom.splashModelSelect.innerHTML = '<option value="">Auto — use installed drivers</option>';
    dom.splashModelSelect.value = "";
  } else {
    const list = models.filter((m) => (m.brand || "Other") === selection.brand);
    let modelId = selection.modelId;
    if (!list.some((m) => m.id === modelId)) modelId = list[0] ? list[0].id : "";
    dom.splashModelSelect.innerHTML = list.map((m) => {
      const name = m.name || m.id;
      const variant = m.variant && m.variant !== name ? ` — ${m.variant}` : "";
      const suffix = m.supported ? "" : " (driver needed)";
      return `<option value="${esc(m.id)}">${esc(name + variant + suffix)}</option>`;
    }).join("");
    dom.splashModelSelect.value = modelId;
    APP.modelSelection = { brand: selection.brand, modelId };
  }
  dom.splashBrandSelect.disabled = Boolean(APP.busy || APP.detecting);
  dom.splashModelSelect.disabled = Boolean(APP.busy || APP.detecting || !selection.brand);
  updateModelHint();
}

function updateSplash() {
  if (!dom.splashDetectTitle) return;
  const d = APP.detection;
  const box = dom.splashDetect;
  box.classList.remove("ok", "bad");
  const busy = APP.busy || APP.detecting;
  if (dom.splashLoadConfigBtn) dom.splashLoadConfigBtn.disabled = busy;
  if (dom.splashLoadLayoutBtn) dom.splashLoadLayoutBtn.disabled = busy;
  if (dom.splashLoadModelBtn) dom.splashLoadModelBtn.disabled = busy;
  if (dom.splashTemplateBtn) dom.splashTemplateBtn.disabled = busy;
  if (dom.splashBrandSelect) dom.splashBrandSelect.disabled = busy;
  if (dom.splashModelSelect) dom.splashModelSelect.disabled = busy || !dom.splashBrandSelect || !dom.splashBrandSelect.value;
  dom.splashDetectBtn.disabled = busy;
  if (dom.splashReadBtn) dom.splashReadBtn.disabled = true;
  if (dom.splashPorts) { dom.splashPorts.hidden = true; dom.splashPorts.innerHTML = ""; }
  if (dom.splashModelsText) {
    let text = "Detection is offline and checks local model files first.";
    if (d && Array.isArray(d.models)) {
      const ready = d.models.filter((m) => (m.status || "ready") === "ready").length;
      const reference = d.models.length - ready;
      let msg = `${ready} ready model${ready === 1 ? "" : "s"}`;
      if (reference) msg += `, ${reference} reference model${reference === 1 ? "" : "s"} (driver needed)`;
      msg += ` in ${d.models_dir || "models/"}. Only ready models can be probed. Detection is offline.`;
      if (d.model_problems && d.model_problems.length) {
        msg += ` ${d.model_problems.length} model file error${d.model_problems.length === 1 ? "" : "s"}: ${d.model_problems[0]}`;
      }
      text = msg;
    }
    dom.splashModelsText.textContent = text;
  }
  if (APP.detecting) {
    dom.splashDetectIcon.textContent = "…";
    dom.splashDetectTitle.textContent = "Looking for a radio…";
    dom.splashDetectText.textContent = "Checking USB serial ports and local models. No memory is read automatically.";
    dom.splashDetectBtn.textContent = "Detecting…";
    return;
  }
  dom.splashDetectBtn.textContent = d && d.checked ? "Detect Again" : "Detect Radio";
  if (!d || !d.checked) {
    dom.splashDetectIcon.textContent = "…";
    dom.splashDetectTitle.textContent = "Looking for a radio…";
    dom.splashDetectText.textContent = "Checking USB serial ports and local models. No memory is read automatically.";
    return;
  }
  if (d.detected && d.radio) {
    const r = d.radio;
    const demo = d.demo || String(r.port || "").includes("demo");
    box.classList.add("ok");
    dom.splashDetectIcon.textContent = "✓";
    dom.splashDetectTitle.textContent = `${r.model} ${r.variant} detected`;
    dom.splashDetectText.textContent = `${demo ? "Demo radio" : "Connected on"} ${r.port} · ${r.channels} channel slots · ${r.fm_presets} FM presets. No memory has been read yet.`;
    if (dom.splashReadBtn) dom.splashReadBtn.disabled = busy || APP.modelSelectionDirty;
  } else {
    box.classList.add("bad");
    dom.splashDetectIcon.textContent = "!";
    let title = "No radio detected";
    if (d.code === "permission") title = "Serial permission needed";
    else if (d.code === "unsupported_radio") {
      title = (d.unknown && d.unknown.length)
        ? "Radio found — no local model matches"
        : "USB device found — no installed driver answered";
    } else if (d.code === "driver_missing") {
      title = d.selected_model ? `Driver needed — ${d.selected_model.name}` : "Driver needed for selected model";
    } else if (d.code === "model_mismatch") title = "Selected model does not match the radio";
    else if (d.code === "unknown_model") title = "Selected model was not found";
    else if (d.code === "no_port") title = "No USB serial radio found";
    dom.splashDetectTitle.textContent = title;
    dom.splashDetectText.textContent = d.message || "Check the cable and radio power, then detect again.";
    const ports = d.ports || [];
    if (ports.length && dom.splashPorts) {
      const attemptByPort = {};
      (d.attempts || []).forEach((a) => { if (a && a.port) attemptByPort[a.port] = a; });
      dom.splashPorts.hidden = false;
      dom.splashPorts.innerHTML = ports.map((p) => {
        const usb = p.vid ? `USB ${esc(p.vid)}:${esc(p.pid || "????")}` : "USB serial";
        const extra = [];
        [p.description, p.product, p.manufacturer].forEach((v) => { if (v && !extra.includes(v)) extra.push(v); });
        const a = attemptByPort[p.device];
        const result = a && a.result ? a.result : "";
        return `<div class="splash-port-row"><strong>${esc(p.device)}</strong><span>${usb}${extra.length ? " · " + esc(extra.join(" · ")) : ""}${result ? " · " + esc(result) : ""}</span></div>`;
      }).join("");
    }
  }
  updateModelHint();
}

function setSplashMode(on) {
  APP.splashMode = Boolean(on);
  document.body.classList.toggle("splash-mode", APP.splashMode);
  if (dom.splashScreen) dom.splashScreen.hidden = !APP.splashMode;
  if (dom.mainTabs) dom.mainTabs.hidden = APP.splashMode;
  if (dom.topActions) dom.topActions.hidden = APP.splashMode;
  updateHeader();
  updateSplash();
}

function enterWorkspace() {
  APP.splashMode = false;
  document.body.classList.remove("splash-mode");
  if (dom.splashScreen) dom.splashScreen.hidden = true;
  if (dom.mainTabs) dom.mainTabs.hidden = false;
  if (dom.topActions) dom.topActions.hidden = false;
  switchTab(APP.activeTab || "channels");
  updateHeader();
}

async function detectRadio({ silent = false } = {}) {
  if (APP.busy || APP.detecting) return;
  APP.detecting = true;
  APP.lastError = null;
  if (silent) {
    updateHeader();
    updateSplash();
  } else {
    setBusy(true, "Detecting radio…", "Checking USB serial ports. No memory is read.");
  }
  try {
    const selected = selectedModelEntry();
    const res = await api("/api/detect", {
      method: "POST",
      body: JSON.stringify(selected ? { model_id: selected.id } : {}),
    });
    APP.detection = res;
    if (Array.isArray(res.models)) APP.models = res.models;
    if (res.detected) {
      APP.lastError = null;
      const detected = modelFromDetection(res);
      const cur = APP.modelSelection || { brand: "", modelId: "" };
      if (detected && !cur.brand) APP.modelSelection = { brand: detected.brand || "Other", modelId: detected.id };
    }
    APP.modelSelectionDirty = false;
    populateModelSelectors();
    if (!silent) {
      if (res.detected) toast("Radio detected. Nothing was read.", "success");
      else if (res.code === "cancelled") toast("Detection cancelled.", "warn");
      else if (res.code === "driver_missing") toast("Selected model needs a protocol driver.", "warn");
      else if (res.code === "model_mismatch") toast("Selected model does not match the radio.", "warn");
      else if (res.code === "unknown_model") toast("Selected model was not found.", "warn");
      else toast("No compatible radio detected.", "warn");
    }
  } catch (err) {
    APP.detection = { checked: true, detected: false, code: err.code, message: err.message };
    if (!silent) {
      if (err.code === "cancelled") {
        showBanner("warn", "Detection cancelled", err.message || "The radio was told to leave programming mode.");
      } else {
        showBanner("error", "Detection failed", err.message);
        toast("Detection failed.", "error");
      }
    }
  } finally {
    APP.detecting = false;
    if (!silent) setBusy(false);
    updateHeader();
    updateSplash();
  }
}

async function goHome() {
  if (APP.busy || APP.detecting) return;
  if (APP.dirty) {
    const ok = await confirmModal({
      title: "Go to Home?",
      message: "The current draft stays in memory until you read a radio or load a file. Unsaved edits are lost when you do that.",
      confirmLabel: "Go Home",
    });
    if (!ok) return;
  }
  APP.activeTab = "channels";
  setSplashMode(true);
  hideBanner();
  await detectRadio({ silent: true });
}

function settingDefs() {
  return APP.data && APP.data.setting_defs ? APP.data.setting_defs : [];
}

function settingGroupNames() {
  const names = [];
  settingDefs().forEach((d) => { if (!names.includes(d.group)) names.push(d.group); });
  return names;
}

function adoptState(newState, preserveLabels = false) {
  APP.data = newState;
  if (!APP.data.fm) APP.data.fm = { presets: [], slot_count: 0, vfo: 0 };
  if (!Array.isArray(APP.data.fm.presets)) APP.data.fm.presets = [];
  if (!Array.isArray(APP.data.fm._labels)) APP.data.fm._labels = [];

  if (!preserveLabels) {
    APP.fmLabels = [];
    APP.fmMeta = null;
  } else {
    reconcileFmLabels();
  }
  APP.fmLabels.length = Math.max(APP.fmLabels.length, APP.data.fm.slot_count || 0);
  APP.data.fm._labels = APP.fmLabels;
  APP.data.fm._meta = APP.fmMeta;

  APP.selected = new Set(Array.from(APP.selected).filter((slot) => slot >= 1 && slot <= APP.data.channels.length));
  APP.lastChecked = null;
  const groups = settingGroupNames();
  if (!APP.settingsGroup || !groups.includes(APP.settingsGroup)) APP.settingsGroup = groups[0] || "Basic Settings";
  renderAll();
}

function reconcileFmLabels() {
  const fm = APP.data.fm;
  const count = fm.slot_count || 0;
  const next = [];
  for (let i = 0; i < count; i += 1) {
    const preset = fm.presets[i];
    const old = APP.fmLabels[i];
    if (preset !== null && preset !== undefined && old && Math.abs(Number(old.freq_mhz) - Number(preset)) < 0.001) next[i] = old;
    else next[i] = null;
  }
  APP.fmLabels = next;
}

function ensureSingleSlotFallback() {
  const fm = APP.data && APP.data.fm;
  if (!fm || fm.slot_count !== 1) return;
  if (fm.presets[0] === null || fm.presets[0] === undefined) {
    fm.presets[0] = 104.7;
    APP.fmLabels = [{ freq_mhz: 104.7, call: "Q105", name: "Q105", city: "", state: "", distance_mi: null, note: "Single-slot fallback" }];
    APP.fmMeta = {
      single_slot: true, source: "single-slot fallback",
      message: "This radio has one FM preset slot. It is set to 104.7 MHz Q105 in this draft. Click Write & Verify to save it.",
    };
    fm._labels = APP.fmLabels;
    fm._meta = APP.fmMeta;
    setDirty(true);
    if (APP.activeTab === "fm") renderFm();
  }
}

function renderAll() {
  renderChannels();
  renderSettings();
  renderFm();
  renderCoverage();
  updateHeader();
}

function renderActiveTab() {
  if (APP.activeTab === "channels") renderChannels();
  else if (APP.activeTab === "settings") renderSettings();
  else if (APP.activeTab === "fm") renderFm();
  else renderCoverage();
}

function switchTab(name) {
  APP.activeTab = name;
  $$(".tab").forEach((btn) => {
    const active = btn.dataset.tab === name;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", active ? "true" : "false");
  });
  $$(".tab-panel").forEach((panel) => panel.classList.toggle("active", panel.id === "tab-" + name));
  dom.insertMenu.hidden = true;
  dom.insertBtn.setAttribute("aria-expanded", "false");
  renderActiveTab();
  window.scrollTo(0, 0);
}

// ---------------------------------------------------------------------------
// Channel spreadsheet
// ---------------------------------------------------------------------------

function visibleChannels() {
  if (!APP.data) return [];
  const q = APP.filter.trim().toLowerCase();
  let list = APP.data.channels.filter((ch) => {
    if (!q) return true;
    const hay = [
      ch.slot, ch.name, ch.rx_mhz === null ? "" : fmtNum(ch.rx_mhz), ch.tx_mhz === null ? "" : fmtNum(ch.tx_mhz),
      ch.tx_tone, ch.rx_tone, ch.mode, ch.power, ch.skip ? "skip" : "scan",
    ].join(" ").toLowerCase();
    return hay.includes(q);
  });
  if (APP.sort.key) {
    const key = APP.sort.key;
    const dir = APP.sort.dir;
    list = list.slice().sort((a, b) => {
      if (key === "slot") return (a.slot - b.slot) * dir;
      if (a.empty !== b.empty) return a.empty ? 1 : -1;
      let av;
      let bv;
      if (key === "skip" || key === "bcl" || key === "freqhop") {
        av = a[key] ? 1 : 0; bv = b[key] ? 1 : 0;
      } else {
        av = a[key]; bv = b[key];
      }
      if (av === null || av === undefined) av = key === "tx_mhz" ? -1 : "";
      if (bv === null || bv === undefined) bv = key === "tx_mhz" ? -1 : "";
      if (typeof av === "string" || typeof bv === "string") {
        const cmp = String(av).localeCompare(String(bv), undefined, { numeric: true, sensitivity: "base" });
        return cmp !== 0 ? cmp * dir : a.slot - b.slot;
      }
      const cmp = Number(av) - Number(bv);
      return cmp !== 0 ? cmp * dir : a.slot - b.slot;
    });
  }
  return list;
}

function channelRowHtml(ch) {
  const slot = ch.slot;
  const issue = channelIssues(ch);
  const selected = APP.selected.has(slot);
  const cls = [ch.empty ? "row-empty" : "", selected ? "row-selected" : "", issue ? "row-invalid" : ""].filter(Boolean).join(" ");
  const rxVal = ch.rx_mhz === null || ch.rx_mhz === undefined ? "" : fmtFreq(ch.rx_mhz);
  const txVal = ch.tx_mhz === null || ch.tx_mhz === undefined ? "" : fmtFreq(ch.tx_mhz);
  const mode = ch.mode || "FM";
  const power = ch.power || "Low";
  const pttid = ch.pttid || "Off";
  return (
    `<tr data-slot="${slot}" class="${cls}">` +
      `<td class="col-check"><input type="checkbox" class="row-check" data-slot="${slot}" ${selected ? "checked" : ""} aria-label="Select channel ${slot}"></td>` +
      `<td><div class="slot-cell"><span class="slot-num">${slot}</span><span class="slot-warn" title="${esc(issue || "")}"></span></div></td>` +
      `<td><input class="cell-input freq" data-slot="${slot}" data-field="rx_mhz" value="${esc(rxVal)}" placeholder="—" inputmode="decimal" autocomplete="off" spellcheck="false" aria-label="Channel ${slot} RX MHz"></td>` +
      `<td><input class="cell-input freq" data-slot="${slot}" data-field="tx_mhz" value="${esc(txVal)}" placeholder="—" inputmode="decimal" autocomplete="off" spellcheck="false" aria-label="Channel ${slot} TX MHz"></td>` +
      `<td><input class="cell-input name" data-slot="${slot}" data-field="name" value="${esc(ch.name || "")}" placeholder="—" maxlength="8" autocomplete="off" spellcheck="false" aria-label="Channel ${slot} name"></td>` +
      `<td><input class="cell-input tone" data-slot="${slot}" data-field="tx_tone" value="${esc(ch.tx_tone || "")}" placeholder="—" list="toneList" autocomplete="off" spellcheck="false" aria-label="Channel ${slot} TX tone"></td>` +
      `<td><input class="cell-input tone" data-slot="${slot}" data-field="rx_tone" value="${esc(ch.rx_tone || "")}" placeholder="—" list="toneList" autocomplete="off" spellcheck="false" aria-label="Channel ${slot} RX tone"></td>` +
      `<td><select class="cell-select" data-slot="${slot}" data-field="mode" aria-label="Channel ${slot} mode">` +
        MODE_OPTIONS.map((m) => `<option value="${m}" ${mode === m ? "selected" : ""}>${m}</option>`).join("") +
      `</select></td>` +
      `<td><select class="cell-select" data-slot="${slot}" data-field="power" aria-label="Channel ${slot} power">` +
        (APP.data.radio.power_levels || ["Low", "High"]).map((p) => `<option value="${p}" ${power === p ? "selected" : ""}>${p}</option>`).join("") +
      `</select></td>` +
      `<td class="col-center"><input type="checkbox" data-slot="${slot}" data-field="skip" ${ch.skip ? "checked" : ""} aria-label="Channel ${slot} skip"></td>` +
      `<td><select class="cell-select" data-slot="${slot}" data-field="pttid" aria-label="Channel ${slot} PTT ID">` +
        PTTID_OPTIONS.map((p) => `<option value="${p}" ${pttid === p ? "selected" : ""}>${p}</option>`).join("") +
      `</select></td>` +
      `<td class="col-center"><input type="checkbox" data-slot="${slot}" data-field="bcl" ${ch.bcl ? "checked" : ""} aria-label="Channel ${slot} busy lock"></td>` +
      `<td class="col-center"><input type="checkbox" data-slot="${slot}" data-field="freqhop" ${ch.freqhop ? "checked" : ""} aria-label="Channel ${slot} frequency hop"></td>` +
    `</tr>`
  );
}

function renderChannels() {
  if (!APP.data) {
    dom.channelEmptyState.hidden = false;
    dom.channelsWorkspace.hidden = true;
    return;
  }
  dom.channelEmptyState.hidden = true;
  dom.channelsWorkspace.hidden = false;
  dom.emptyRetryBtn.hidden = true;

  const list = visibleChannels();
  dom.channelBody.innerHTML = list.map(channelRowHtml).join("");
  dom.noRowsMessage.hidden = list.length > 0;
  $$(".sort-btn", dom.channelTable).forEach((btn) => {
    const th = btn.closest("th");
    th.classList.toggle("sorted", APP.sort.key === btn.dataset.sort);
    const arrow = btn.querySelector(".sort-arrow");
    if (arrow) arrow.textContent = APP.sort.key === btn.dataset.sort ? (APP.sort.dir > 0 ? "▲" : "▼") : "";
  });
  syncSelectionUI();
  updateChannelFooter();
  updateStats();
}

function updateStats() {
  if (!APP.data) return;
  const active = APP.data.channels.filter((ch) => !ch.empty).length;
  dom.statActive.textContent = String(active);
  dom.statEmpty.textContent = String(APP.data.channels.length - active);
  dom.statSelected.textContent = String(APP.selected.size);
  dom.statSlots.textContent = String(APP.data.channels.length);
}

function updateChannelFooter() {
  if (!APP.data) return;
  const total = APP.data.channels.length;
  const active = APP.data.channels.filter((ch) => !ch.empty).length;
  const visible = visibleChannels().length;
  const shown = APP.filter.trim() ? `Showing ${visible} of ${total} slots` : `${total} slots`;
  dom.tableFooterText.textContent = `${shown} · ${active} active · ${total - active} empty`;
}

function syncSelectionUI() {
  if (!APP.data) return;
  const rows = $$("tbody tr", dom.channelTable);
  let visibleSelected = 0;
  rows.forEach((row) => {
    const slot = Number(row.dataset.slot);
    const selected = APP.selected.has(slot);
    row.classList.toggle("row-selected", selected);
    const cb = row.querySelector(".row-check");
    if (cb) cb.checked = selected;
    if (selected) visibleSelected += 1;
  });
  dom.selectAllVisible.checked = rows.length > 0 && visibleSelected === rows.length;
  dom.selectAllVisible.indeterminate = visibleSelected > 0 && visibleSelected < rows.length;
  const n = APP.selected.size;
  dom.bulkBar.hidden = n === 0;
  dom.bulkCount.textContent = `${n} selected`;
  dom.deleteSelBtn.disabled = n === 0 || APP.busy;
  if (dom.rowDeleteBtn) {
    const slots = selectedSlots();
    const selSet = new Set(slots);
    const total = APP.data.channels.length;
    const canUp = slots.some((slot) => slot > 1 && !selSet.has(slot - 1));
    const canDown = slots.some((slot) => slot < total && !selSet.has(slot + 1));
    const rowDisabled = n === 0 || APP.busy;
    dom.rowInsertBtn.disabled = rowDisabled;
    dom.rowCopyBtn.disabled = rowDisabled;
    dom.rowDeleteBtn.disabled = rowDisabled;
    dom.rowMoveUpBtn.disabled = rowDisabled || !canUp;
    dom.rowMoveDownBtn.disabled = rowDisabled || !canDown;
  }
  dom.statSelected.textContent = String(n);
}

function setCellInvalid(row, field, invalid) {
  const el = row.querySelector(`[data-field="${field}"]`);
  if (el) el.classList.toggle("invalid", Boolean(invalid));
}

function updateChannelRow(slot) {
  if (!APP.data) return;
  const ch = APP.data.channels[slot - 1];
  const row = dom.channelBody.querySelector(`tr[data-slot="${slot}"]`);
  if (!ch || !row) return;
  const issue = channelIssues(ch);
  row.classList.toggle("row-empty", Boolean(ch.empty));
  row.classList.toggle("row-selected", APP.selected.has(slot));
  row.classList.toggle("row-invalid", Boolean(issue));
  const warn = row.querySelector(".slot-warn");
  if (warn) warn.title = issue || "";
  const setVal = (field, value) => {
    const el = row.querySelector(`[data-field="${field}"]`);
    if (el) el.value = value;
  };
  setVal("rx_mhz", ch.empty || ch.rx_mhz === null || ch.rx_mhz === undefined ? "" : fmtFreq(ch.rx_mhz));
  setVal("tx_mhz", ch.empty || ch.tx_mhz === null || ch.tx_mhz === undefined ? "" : fmtFreq(ch.tx_mhz));
  setVal("name", ch.empty && !ch.name ? "" : (ch.name || ""));
  setVal("tx_tone", ch.tx_tone || "");
  setVal("rx_tone", ch.rx_tone || "");
  setVal("mode", ch.mode || "FM");
  setVal("power", ch.power || "Low");
  setVal("pttid", ch.pttid || "Off");
  const setChecked = (field, value) => {
    const el = row.querySelector(`[data-field="${field}"]`);
    if (el) el.checked = Boolean(value);
  };
  setChecked("skip", ch.skip);
  setChecked("bcl", ch.bcl);
  setChecked("freqhop", ch.freqhop);

  const rxOk = ch.empty || inRanges(ch.rx_mhz, rxRanges());
  const txOk = ch.empty || ch.tx_mhz === null || ch.tx_mhz === undefined || ch.tx_mhz === "" || (!isAir(ch.rx_mhz) && inRanges(ch.tx_mhz, txRanges()));
  const air = !ch.empty && isAir(ch.rx_mhz);
  setCellInvalid(row, "rx_mhz", !rxOk);
  setCellInvalid(row, "tx_mhz", !txOk);
  setCellInvalid(row, "name", !ch.empty && String(ch.name || "").length > 8);
  setCellInvalid(row, "tx_tone", normalizeTone(ch.tx_tone) === null);
  setCellInvalid(row, "rx_tone", normalizeTone(ch.rx_tone) === null);
  setCellInvalid(row, "mode", !ch.empty && ((air && ch.mode !== "AM") || (!air && ch.mode === "AM")));
}

function handleChannelChange(el) {
  if (!APP.data) return;
  const slot = Number(el.dataset.slot);
  const field = el.dataset.field;
  const ch = APP.data.channels[slot - 1];
  if (!ch || !field) return;
  if (el.dataset.cancel === "1") {
    delete el.dataset.cancel;
    updateChannelRow(slot);
    return;
  }

  if (field === "rx_mhz") {
    const raw = el.value.trim();
    if (raw === "") {
      Object.assign(ch, emptyChannel(slot));
    } else {
      const value = Number(raw);
      if (!Number.isFinite(value) || value <= 0 || value > 999.99999) {
        toast("RX frequency must be a positive number in MHz.", "error");
        updateChannelRow(slot);
        return;
      }
      const wasEmpty = ch.empty;
      if (wasEmpty) ch.empty = false;
      ch.rx_mhz = roundFreq(value);
      if (isAir(ch.rx_mhz)) {
        ch.mode = "AM";
        ch.tx_mhz = null;
      } else if (ch.mode === "AM") {
        ch.mode = "NFM";
      }
    }
  } else if (field === "tx_mhz") {
    const raw = el.value.trim();
    if (raw === "") {
      ch.tx_mhz = null;
    } else {
      if (ch.empty) {
        toast("Enter an RX frequency first, then set TX.", "warn");
        updateChannelRow(slot);
        return;
      }
      const value = Number(raw);
      if (!Number.isFinite(value) || value <= 0) {
        toast("TX frequency must be a positive number in MHz, or blank for receive-only.", "error");
        updateChannelRow(slot);
        return;
      }
      if (!ch.empty && isAir(ch.rx_mhz)) {
        toast("Airband channels are receive-only. TX was cleared.", "warn");
        ch.tx_mhz = null;
      } else {
        ch.tx_mhz = roundFreq(value);
      }
    }
  } else if (field === "name") {
    ch.name = el.value.slice(0, 8);
  } else if (field === "tx_tone" || field === "rx_tone") {
    const normalized = normalizeTone(el.value);
    if (normalized === null) {
      toast("Tone not valid. Use CTCSS like 100.0, or DCS like D023N / D023R.", "error");
      updateChannelRow(slot);
      return;
    }
    ch[field] = normalized;
  } else if (field === "mode") {
    const value = el.value;
    if (value === "AM" && !isAir(ch.rx_mhz)) {
      toast("AM mode is only valid for airband frequencies (108–136 MHz).", "warn");
      updateChannelRow(slot);
      return;
    }
    if (value !== "AM" && !ch.empty && isAir(ch.rx_mhz)) {
      toast("Airband channels must use AM.", "warn");
      updateChannelRow(slot);
      return;
    }
    ch.mode = value;
  } else if (field === "power" || field === "pttid") {
    ch[field] = el.value;
  } else if (field === "skip" || field === "bcl" || field === "freqhop") {
    ch[field] = el.checked;
  }

  markDirty();
  updateChannelRow(slot);
  updateStats();
  updateChannelFooter();
}

function markDirty() {
  if (!APP.dirty) setDirty(true);
}

function selectedSlots() {
  return Array.from(APP.selected).sort((a, b) => a - b);
}

function applyTones(both = false) {
  if (!APP.data || APP.selected.size === 0) return;
  let txValue = dom.bulkToneTx.value;
  let rxValue = dom.bulkToneRx.value;
  if (both) {
    if (txValue === "__keep__") {
      toast("Choose a TX tone first, then click Apply TX Tone to Both.", "warn");
      return;
    }
    rxValue = txValue;
    dom.bulkToneRx.value = txValue;
  }
  if (txValue === "__keep__" && rxValue === "__keep__") {
    toast("Choose a TX tone, an RX tone, or both.", "warn");
    return;
  }
  let count = 0;
  for (const slot of selectedSlots()) {
    const ch = APP.data.channels[slot - 1];
    if (!ch) continue;
    if (txValue !== "__keep__") ch.tx_tone = txValue;
    if (rxValue !== "__keep__") ch.rx_tone = rxValue;
    updateChannelRow(slot);
    count += 1;
  }
  markDirty();
  updateChannelFooter();
  toast(`Tone updated on ${count} selected channel${count === 1 ? "" : "s"}.`, "success");
}

function applyBulkFields() {
  if (!APP.data || APP.selected.size === 0) return;
  const updates = [
    { field: "power", select: dom.bulkPower, type: "string" },
    { field: "mode", select: dom.bulkMode, type: "string" },
    { field: "skip", select: dom.bulkSkip, type: "bool" },
    { field: "pttid", select: dom.bulkPttid, type: "string" },
    { field: "bcl", select: dom.bulkBusy, type: "bool" },
    { field: "freqhop", select: dom.bulkFreqhop, type: "bool" },
  ];
  const chosen = updates.filter((u) => u.select.value !== "__keep__");
  if (chosen.length === 0) {
    toast("Choose at least one field to apply.", "warn");
    return;
  }
  let changed = 0;
  let skippedAir = 0;
  for (const slot of selectedSlots()) {
    const ch = APP.data.channels[slot - 1];
    if (!ch) continue;
    let rowChanged = false;
    for (const update of chosen) {
      const rawValue = update.select.value;
      let value = update.type === "bool" ? rawValue === "1" : rawValue;
      if (update.field === "mode") {
        if (value === "AM" && !isAir(ch.rx_mhz)) { skippedAir += 1; continue; }
        if (value !== "AM" && !ch.empty && isAir(ch.rx_mhz)) { skippedAir += 1; continue; }
      }
      ch[update.field] = value;
      rowChanged = true;
    }
    if (rowChanged) {
      changed += 1;
      updateChannelRow(slot);
    }
  }
  if (changed === 0) {
    toast(skippedAir ? "Mode was skipped: AM only applies to airband rows, and FM/NFM do not apply to airband rows." : "No channels were changed.", "warn");
    return;
  }
  markDirty();
  updateChannelFooter();
  toast(`Updated ${changed} selected channel${changed === 1 ? "" : "s"}.` + (skippedAir ? ` Mode skipped on ${skippedAir} row(s) where it did not apply.` : ""), "success");
}

async function clearSelectedChannels() {
  if (!APP.data || APP.selected.size === 0) return;
  const count = APP.selected.size;
  const ok = await confirmModal({
    title: "Clear selected channels?",
    message: `Clear ${count} selected channel slot${count === 1 ? "" : "s"} in this draft? The radio is not changed until you click Write & Verify.`,
    confirmLabel: "Clear Selected",
    danger: true,
  });
  if (!ok) return;
  for (const slot of selectedSlots()) {
    Object.assign(APP.data.channels[slot - 1], emptyChannel(slot));
  }
  markDirty();
  renderChannels();
  toast(`Cleared ${count} channel slot${count === 1 ? "" : "s"} in the draft.`, "info");
}

function reindexChannels(channels) {
  channels.forEach((ch, index) => { ch.slot = index + 1; });
  return channels;
}

function insertionOverflowMessage(count) {
  const slots = selectedSlots();
  const last = slots[slots.length - 1];
  const total = APP.data.channels.length;
  if (last + count <= total) return "";
  return `Not enough room: ${count} new row${count === 1 ? "" : "s"} cannot fit after slot ${last} in a ${total}-slot list. Move the selection up or clear rows near the bottom first.`;
}

function droppedChannelLabel(ch) {
  const name = String(ch.name || "").trim();
  if (name) return `slot ${ch.slot} ${name}`;
  if (ch.rx_mhz !== null && ch.rx_mhz !== undefined) return `slot ${ch.slot} ${fmtNum(ch.rx_mhz)} MHz`;
  return `slot ${ch.slot}`;
}

async function confirmDropPastEnd(dropped, actionLabel) {
  const names = dropped.slice(0, 5).map(droppedChannelLabel).join(", ");
  const more = dropped.length > 5 ? `, and ${dropped.length - 5} more` : "";
  return confirmModal({
    title: `${dropped.length} active channel${dropped.length === 1 ? "" : "s"} pushed past slot ${APP.data.channels.length}`,
    message: `${actionLabel} pushes ${dropped.length === 1 ? "this channel" : "these channels"} off the end of the list: ${names}${more}. They will be removed from the draft. The radio is not changed until you click Write & Verify.`,
    confirmLabel: `${actionLabel} & Remove`,
    danger: true,
  });
}

async function insertBlankAfterSelected() {
  if (!APP.data || APP.selected.size === 0 || APP.busy) return;
  const slots = selectedSlots();
  const count = slots.length;
  const overflow = insertionOverflowMessage(count);
  if (overflow) { toast(overflow, "warn"); return; }
  const channels = APP.data.channels.map((ch) => clone(ch));
  const dropped = channels.slice(channels.length - count).filter((ch) => !ch.empty);
  if (dropped.length && !(await confirmDropPastEnd(dropped, "Insert Blank"))) return;
  const arr = channels.slice();
  for (let i = slots.length - 1; i >= 0; i -= 1) arr.splice(slots[i], 0, emptyChannel(0));
  APP.data.channels = reindexChannels(arr.slice(0, channels.length));
  APP.selected = new Set(slots.map((slot, index) => slot + index + 1));
  APP.lastChecked = null;
  markDirty();
  renderChannels();
  const note = dropped.length ? ` ${dropped.length} active channel${dropped.length === 1 ? "" : "s"} moved past slot ${channels.length} and ${dropped.length === 1 ? "was" : "were"} removed.` : "";
  toast(`Inserted ${count} blank slot${count === 1 ? "" : "s"} after the selected row${count === 1 ? "" : "s"}.${note}`, dropped.length ? "warn" : "success");
}

async function copySelectedRows() {
  if (!APP.data || APP.selected.size === 0 || APP.busy) return;
  const slots = selectedSlots();
  const count = slots.length;
  const overflow = insertionOverflowMessage(count);
  if (overflow) { toast(overflow, "warn"); return; }
  const channels = APP.data.channels.map((ch) => clone(ch));
  const dropped = channels.slice(channels.length - count).filter((ch) => !ch.empty);
  if (dropped.length && !(await confirmDropPastEnd(dropped, "Copy"))) return;
  const copies = new Map(slots.map((slot) => [slot, clone(channels[slot - 1])]));
  const arr = channels.slice();
  for (let i = slots.length - 1; i >= 0; i -= 1) arr.splice(slots[i], 0, copies.get(slots[i]));
  APP.data.channels = reindexChannels(arr.slice(0, channels.length));
  APP.selected = new Set(slots.map((slot, index) => slot + index + 1));
  APP.lastChecked = null;
  markDirty();
  renderChannels();
  const note = dropped.length ? ` ${dropped.length} active channel${dropped.length === 1 ? "" : "s"} moved past slot ${channels.length} and ${dropped.length === 1 ? "was" : "were"} removed.` : "";
  toast(`Copied ${count} row${count === 1 ? "" : "s"} into new slot${count === 1 ? "" : "s"} directly below.${note}`, dropped.length ? "warn" : "success");
}

async function deleteSelectedRows() {
  if (!APP.data || APP.selected.size === 0 || APP.busy) return;
  const slots = selectedSlots();
  const count = slots.length;
  const ok = await confirmModal({
    title: `Delete ${count} selected row${count === 1 ? "" : "s"}?`,
    message: `This clears the selected row${count === 1 ? "" : "s"} and moves every row below up to close the gap. ${count} empty slot${count === 1 ? "" : "s"} will be added at the bottom. The radio is not changed until you click Write & Verify.`,
    confirmLabel: "Delete Rows",
    danger: true,
  });
  if (!ok) return;
  const remove = new Set(slots);
  const channels = APP.data.channels.map((ch) => clone(ch)).filter((_, index) => !remove.has(index + 1));
  for (let i = 0; i < count; i += 1) channels.push(emptyChannel(0));
  APP.data.channels = reindexChannels(channels);
  APP.selected = new Set();
  APP.lastChecked = null;
  markDirty();
  renderChannels();
  toast(`Deleted ${count} row${count === 1 ? "" : "s"}; rows below moved up.`, "success");
}

function moveSelectedRows(direction) {
  if (!APP.data || APP.selected.size === 0 || APP.busy) return;
  const directionLabel = direction < 0 ? "up" : "down";
  const channels = APP.data.channels.map((ch) => clone(ch));
  const sel = new Set(selectedSlots());
  const order = Array.from(sel).sort((a, b) => (direction < 0 ? a - b : b - a));
  let moved = 0;
  for (const slot of order) {
    if (!sel.has(slot)) continue;
    const target = slot + direction;
    if (target < 1 || target > channels.length || sel.has(target)) continue;
    [channels[slot - 1], channels[target - 1]] = [channels[target - 1], channels[slot - 1]];
    sel.delete(slot);
    sel.add(target);
    moved += 1;
  }
  if (moved === 0) {
    toast(`The selected row${APP.selected.size === 1 ? "" : "s"} cannot move ${directionLabel}: the ${direction < 0 ? "top" : "bottom"} of the list or another selected row is in the way.`, "warn");
    return;
  }
  APP.data.channels = reindexChannels(channels);
  APP.selected = sel;
  APP.lastChecked = null;
  markDirty();
  renderChannels();
  toast(`Moved ${moved} selected row${moved === 1 ? "" : "s"} ${directionLabel} one slot.`, "success");
}

function chooseSort(key) {
  if (APP.sort.key === key) {
    if (APP.sort.dir === 1) APP.sort.dir = -1;
    else if (APP.sort.dir === -1) { APP.sort.key = null; APP.sort.dir = 1; }
    else { APP.sort.key = key; APP.sort.dir = 1; }
  } else {
    APP.sort.key = key;
    APP.sort.dir = 1;
  }
  renderChannels();
}

function csvCell(value) {
  const s = value === null || value === undefined ? "" : String(value);
  return /[",\r\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
}

function bytesToBase64(bytes) {
  let binary = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

// Save a text file.  In the Android app, the native bridge writes it to Downloads.
// Returns false when the Android bridge reports that the file was not saved.
function saveTextFile(filename, mimeType, text) {
  if (window.AndroidApp && typeof window.AndroidApp.saveFile === "function") {
    try {
      return window.AndroidApp.saveFile(
        filename,
        mimeType,
        bytesToBase64(new TextEncoder().encode(text))
      ) === true;
    } catch (err) {
      console.error("Could not save file", err);
      return false;
    }
  }
  const blob = new Blob([text], { type: mimeType + (mimeType.startsWith("text/") ? ";charset=utf-8" : "") });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  return true;
}

function exportCsv() {
  if (!APP.data) return;
  const headers = ["Slot", "RX MHz", "TX MHz", "Name", "TX Tone", "RX Tone", "Mode", "Power", "Skip", "PTT ID", "Busy Lock", "Freq Hop"];
  const rows = [headers];
  APP.data.channels.forEach((ch) => {
    rows.push([
      ch.slot,
      ch.empty || ch.rx_mhz === null ? "" : fmtFreq(ch.rx_mhz),
      ch.empty || ch.tx_mhz === null || ch.tx_mhz === undefined ? "" : fmtFreq(ch.tx_mhz),
      ch.empty ? "" : ch.name,
      ch.empty ? "" : ch.tx_tone,
      ch.empty ? "" : ch.rx_tone,
      ch.empty ? "" : ch.mode,
      ch.empty ? "" : ch.power,
      ch.empty ? "" : (ch.skip ? "Skip" : "Scan"),
      ch.empty ? "" : ch.pttid,
      ch.empty ? "" : (ch.bcl ? "On" : "Off"),
      ch.empty ? "" : (ch.freqhop ? "On" : "Off"),
    ]);
  });
  const csv = rows.map((row) => row.map(csvCell).join(",")).join("\r\n") + "\r\n";
  if (!saveTextFile(`h3-channels-${new Date().toISOString().slice(0, 10)}.csv`, "text/csv", csv)) {
    showBanner("error", "Could not export CSV", "The channel list file could not be saved. Check the file permission or free space and try again.");
    toast("Could not export the channel list.", "error");
    return;
  }
  toast("Channel list exported as a CSV spreadsheet.", "success");
}

// ---------------------------------------------------------------------------
// Settings editor
// ---------------------------------------------------------------------------

function settingsGroupSubtitle(group) {
  return {
    "Basic Settings": "General behavior stored in the radio's settings block. Unknown bits are preserved when writing.",
    "A/B Channel": "VFO A and VFO B frequencies, offsets, power and behavior. TX frequency is calculated from RX, offset and direction.",
    "FM Broadcast": "Broadcast FM receiver behavior. The preset frequencies themselves are edited on the FM Radio tab.",
    "DTMF & Security": "DTMF codes, side tones, and the radio's stun/kill security codes. Leave these values alone unless you use them.",
    "Power-On Message": "Text shown when the radio powers on. Up to 16 plain ASCII characters per line.",
  }[group] || "Values decoded from the radio's memory.";
}

function settingFieldHtml(def) {
  const key = def.key;
  const label = esc(def.label);
  const help = def.help ? `<span class="field-help">${esc(def.help)}</span>` : "";
  const id = "set-" + key;
  if (def.kind === "bool") {
    return (
      `<div class="setting-field bool-field">` +
        `<div class="switch-row"><div class="switch-text"><label class="switch-label" for="${id}">${label}</label>${help}</div>` +
        `<label class="switch"><input id="${id}" type="checkbox" data-setting="${key}" ${def.value ? "checked" : ""} aria-label="${label}"><span class="track"></span></label></div>` +
      `</div>`
    );
  }
  let control = "";
  if (def.kind === "select") {
    const options = (def.options || []).map((opt) => {
      const selected = String(def.value ?? "") === String(opt) ? "selected" : "";
      const text = opt === "" ? "None" : opt;
      return `<option value="${esc(opt)}" ${selected}>${esc(text)}</option>`;
    }).join("");
    control = `<select id="${id}" class="field-control" data-setting="${key}">${options}</select>`;
  } else if (def.kind === "mhz") {
    const step = key === "fmvfo" ? "0.1" : "0.00001";
    const value = def.value === null || def.value === undefined ? "" : String(def.value);
    control = `<input id="${id}" class="field-control mono" type="number" step="${step}" data-setting="${key}" value="${esc(value)}" autocomplete="off">`;
  } else {
    const value = def.value === null || def.value === undefined ? "" : String(def.value);
    control = `<input id="${id}" class="field-control mono" type="text" maxlength="${def.maxlength || 16}" data-setting="${key}" value="${esc(value)}" autocomplete="off" spellcheck="false">`;
  }
  return `<div class="setting-field ${def.kind === "mhz" ? "mhz-field" : ""}"><label for="${id}">${label}</label>${control}${help}</div>`;
}

function renderSettings() {
  if (!APP.data) {
    dom.settingsEmptyState.hidden = false;
    dom.settingsWorkspace.hidden = true;
    return;
  }
  dom.settingsEmptyState.hidden = true;
  dom.settingsWorkspace.hidden = false;
  const defs = settingDefs();
  const names = settingGroupNames();
  dom.settingsCount.textContent = String(defs.length);
  dom.settingsGroupCount.textContent = String(names.length);
  dom.settingsNav.innerHTML = names.map((name) => {
    const count = defs.filter((d) => d.group === name).length;
    return `<button type="button" data-group="${esc(name)}" class="${name === APP.settingsGroup ? "active" : ""}"><span>${esc(name)}</span><span class="count">${count}</span></button>`;
  }).join("") + `<div class="nav-note">All values are read from the radio. A pre-write backup is saved automatically every time you write.</div>`;

  const group = APP.settingsGroup;
  const fields = defs.filter((d) => d.group === group);
  let cards = [];
  if (group === "A/B Channel") {
    cards = [
      { title: "VFO A", sub: "VFO A tuning, offset, power and options.", fields: fields.filter((f) => f.key.startsWith("vfo_a_") || f.key === "aworkmode") },
      { title: "VFO B", sub: "VFO B tuning, offset, power and options.", fields: fields.filter((f) => f.key.startsWith("vfo_b_") || f.key === "bworkmode") },
    ];
  } else {
    cards = [{ title: group, sub: settingsGroupSubtitle(group), fields }];
  }
  const intro = group === "DTMF & Security"
    ? `<div class="settings-group-intro">⚠️ <div><strong>Security settings:</strong> Stun and Kill can disable a radio when the matching code is sent. Keep the defaults unless you deliberately use these features.</div></div>`
    : "";
  dom.settingsContent.innerHTML = intro + cards.map((card) =>
    `<div class="settings-card"><div class="settings-card-head"><div><h3>${esc(card.title)}</h3><p class="card-sub">${esc(card.sub)}</p></div></div>` +
    `<div class="settings-grid">${card.fields.map(settingFieldHtml).join("")}</div></div>`
  ).join("");
}

function handleSettingChange(el) {
  if (!APP.data) return;
  const key = el.dataset.setting;
  const def = settingDefs().find((d) => d.key === key);
  if (!def) return;
  let value;
  if (def.kind === "bool") {
    value = el.checked;
  } else if (def.kind === "mhz") {
    const raw = el.value.trim();
    const num = Number(raw);
    if (raw === "" || !Number.isFinite(num)) {
      el.classList.add("invalid");
      return;
    }
    if (key === "fmvfo" && (num < 76 || num > 108)) {
      el.classList.add("invalid");
      toast("FM VFO frequency must be between 76.0 and 108.0 MHz.", "error");
      return;
    }
    el.classList.remove("invalid");
    value = num;
  } else {
    value = el.value;
  }
  APP.data.settings[key] = value;
  markDirty();
  if (key === "tx220") updateCoverageForTx220();
}

function updateCoverageForTx220() {
  if (!APP.data) return;
  const radio = APP.data.radio;
  const cov = radio.coverage;
  if (radio.key === "h3-ham") {
    const enabled = Boolean(APP.data.settings.tx220);
    const base = [
      { start: 144, end: 149, label: "2 m TX" },
      { start: 420, end: 451, label: "70 cm TX" },
    ];
    if (enabled) base.push({ start: 222, end: 225, label: "1.25 m TX (TX 220 enabled)" });
    cov.tx = base;
    if (APP.activeTab === "coverage") renderCoverage();
  }
}

// ---------------------------------------------------------------------------
// FM Radio tab
// ---------------------------------------------------------------------------

function fmRowHtml(index) {
  const fm = APP.data.fm;
  const preset = fm.presets[index];
  const label = preset !== null && preset !== undefined ? APP.fmLabels[index] : null;
  const station = label ? (label.call || label.name || "—") : "—";
  const city = label ? [label.city, label.state].filter(Boolean).join(", ") : "";
  const distance = label && label.distance_mi !== null && label.distance_mi !== undefined ? Number(label.distance_mi).toFixed(1) + " mi" : "—";
  return (
    `<tr data-index="${index}" class="${preset === null || preset === undefined ? "row-empty" : ""}">` +
      `<td><span class="fm-slot-pill">${index + 1}</span></td>` +
      `<td><div class="fm-freq-wrap"><input class="cell-input freq fm-freq-input" data-index="${index}" value="${preset === null || preset === undefined ? "" : Number(preset).toFixed(1)}" placeholder="—" inputmode="decimal" autocomplete="off" spellcheck="false" aria-label="FM preset ${index + 1} frequency in MHz"><span class="unit">MHz</span></div></td>` +
      `<td><span class="fm-station ${label ? "" : "none"}">${esc(station)}</span></td>` +
      `<td><span class="fm-location">${esc(city || "—")}</span></td>` +
      `<td><span class="fm-distance">${esc(distance)}</span></td>` +
      `<td class="col-center"><button type="button" class="fm-clear-row" data-index="${index}" title="Clear preset ${index + 1}" aria-label="Clear preset ${index + 1}">×</button></td>` +
    `</tr>`
  );
}

function updateFmRow(index) {
  const fm = APP.data.fm;
  const row = dom.fmBody.querySelector(`tr[data-index="${index}"]`);
  if (!row) return;
  const preset = fm.presets[index];
  const label = preset !== null && preset !== undefined ? APP.fmLabels[index] : null;
  row.classList.toggle("row-empty", preset === null || preset === undefined);
  const input = row.querySelector(".fm-freq-input");
  if (input) input.value = preset === null || preset === undefined ? "" : Number(preset).toFixed(1);
  const stationEl = row.querySelector(".fm-station");
  if (stationEl) {
    stationEl.textContent = label ? (label.call || label.name || "—") : "—";
    stationEl.classList.toggle("none", !label);
  }
  const city = label ? [label.city, label.state].filter(Boolean).join(", ") : "";
  const locationEl = row.querySelector(".fm-location");
  if (locationEl) locationEl.textContent = city || "—";
  const distance = label && label.distance_mi !== null && label.distance_mi !== undefined ? Number(label.distance_mi).toFixed(1) + " mi" : "—";
  const distanceEl = row.querySelector(".fm-distance");
  if (distanceEl) distanceEl.textContent = distance;
}

function updateFmStats() {
  if (!APP.data || !APP.data.fm) return;
  const fm = APP.data.fm;
  const filled = fm.presets.slice(0, fm.slot_count).filter((p) => p !== null && p !== undefined).length;
  dom.fmStatSlots.textContent = String(fm.slot_count);
  dom.fmStatFilled.textContent = String(filled);
  dom.fmFooterText.textContent = `${filled} of ${fm.slot_count} presets filled · changes stay in this draft until Write & Verify`;
}

function renderFm() {
  if (!APP.data) {
    dom.fmEmptyState.hidden = false;
    dom.fmWorkspace.hidden = true;
    return;
  }
  dom.fmEmptyState.hidden = true;
  dom.fmWorkspace.hidden = false;
  const fm = APP.data.fm;
  const count = fm.slot_count || 0;
  const single = count === 1;

  dom.fmBody.innerHTML = Array.from({ length: count }, (_, i) => fmRowHtml(i)).join("");
  dom.fmNoteTitle.textContent = single ? "1 preset slot (single-slot radio)" : `${count} preset slots`;
  dom.fmNoteText.textContent = single
    ? "The radio reports one FM preset slot. This app presets it to 104.7 MHz Q105 instead of using the ZIP lookup."
    : "The radio stores only a frequency in each FM preset slot. Station call signs and cities are shown here for reference from the FCC lookup; they are not written to the radio.";
  dom.fmFillDescription.textContent = single
    ? "This radio has one FM preset slot. The single-slot fallback sets it to 104.7 MHz Q105, so no ZIP code lookup is needed."
    : "Uses the FCC FM Query to find licensed stations near your ZIP code, nearest first, then fills the preset slots with unique frequencies.";
  dom.fmLocalBtnLabel.textContent = single ? "Set Single Slot to 104.7 Q105" : "Find & Fill Local Stations";
  dom.fmQ105Btn.textContent = single ? "Reset to 104.7 Q105" : "Use 104.7 Q105";
  dom.zipInputFm.disabled = single;
  dom.zipInputFm.placeholder = single ? "Not needed" : "e.g. 10001";
  if (!single) dom.zipInputFm.value = getZip() || "";

  const info = APP.fmMeta;
  dom.fmLookupInfo.className = "fm-info" + (info && info.error ? " error" : info && info.message ? " success" : "");
  if (info && info.error) dom.fmLookupInfo.textContent = info.error;
  else if (info && info.message) dom.fmLookupInfo.textContent = info.message;
  else dom.fmLookupInfo.textContent = single
    ? "The single slot will be preset to 104.7 MHz Q105. Nothing is written until you click Write & Verify."
    : "Enter a ZIP code and click the button. Nothing is written until you click Write & Verify.";

  const s = APP.data.settings || {};
  const rows = [
    ["FM Work Mode", s.fmworkmode ?? "—"],
    ["FM Channel", s.fmroad ?? "—"],
    ["FM Broadcast Receive", s.fmrec ? "On" : "Off"],
    ["FM VFO Frequency", s.fmvfo !== undefined ? `${Number(s.fmvfo).toFixed(1)} MHz` : "—"],
  ];
  dom.fmSettingsLinks.innerHTML =
    rows.map(([k, v]) => `<div class="fm-setting-row"><span>${esc(k)}</span><strong>${esc(v)}</strong></div>`).join("") +
    `<div class="fm-setting-row"><span>Receiver settings</span><button type="button" data-open-settings="FM Broadcast">Open in Settings</button></div>`;
  updateFmStats();
}

function handleFmFreqChange(input) {
  if (!APP.data) return;
  const index = Number(input.dataset.index);
  const fm = APP.data.fm;
  const raw = input.value.trim();
  if (raw === "") {
    fm.presets[index] = null;
    APP.fmLabels[index] = null;
  } else {
    const value = Number(raw);
    if (!Number.isFinite(value) || value < 76 || value > 108) {
      toast("FM frequency must be between 76.0 and 108.0 MHz.", "error");
      updateFmRow(index);
      return;
    }
    const rounded = Math.round(value * 10) / 10;
    fm.presets[index] = rounded;
    const old = APP.fmLabels[index];
    if (!old || Math.abs(Number(old.freq_mhz) - rounded) > 0.001) APP.fmLabels[index] = null;
  }
  markDirty();
  updateFmRow(index);
  updateFmStats();
}

function applyQ105(target = null) {
  if (!APP.data) return;
  const fm = APP.data.fm;
  if (!fm.slot_count) return;
  let index = target;
  if (index === null) {
    if (fm.slot_count === 1) index = 0;
    else {
      index = fm.presets.findIndex((p) => p === null || p === undefined);
      if (index < 0) index = 0;
    }
  }
  fm.presets[index] = 104.7;
  while (APP.fmLabels.length < fm.slot_count) APP.fmLabels.push(null);
  APP.fmLabels[index] = { freq_mhz: 104.7, call: "Q105", name: "Q105", city: "", state: "", distance_mi: null, note: "Preset 104.7 MHz Q105" };
  if (fm.slot_count === 1) {
    APP.fmMeta = {
      single_slot: true, source: "single-slot fallback",
      message: "This radio has one FM preset slot, set to 104.7 MHz Q105 in this draft. Click Write & Verify to save it.",
    };
  } else {
    APP.fmMeta = { message: `Preset ${index + 1} was set to 104.7 MHz Q105 in this draft. Click Write & Verify to save it.`, source: "manual fallback" };
  }
  fm._labels = APP.fmLabels;
  fm._meta = APP.fmMeta;
  markDirty();
  renderFm();
  toast(`FM preset ${index + 1} set to 104.7 MHz Q105.`, "success");
}

async function clearAllFm() {
  if (!APP.data || !APP.data.fm.slot_count) return;
  const ok = await confirmModal({
    title: "Clear all FM presets?",
    message: "This clears every broadcast FM preset in this draft. The radio is not changed until you click Write & Verify.",
    confirmLabel: "Clear All Presets",
    danger: true,
  });
  if (!ok) return;
  const fm = APP.data.fm;
  fm.presets = new Array(fm.slot_count).fill(null);
  APP.fmLabels = new Array(fm.slot_count).fill(null);
  APP.fmMeta = { message: "All FM presets were cleared in this draft. Click Write & Verify to save the change." };
  fm._labels = APP.fmLabels;
  fm._meta = APP.fmMeta;
  markDirty();
  renderFm();
  toast("All FM presets cleared in the draft.", "info");
}

async function fmFillLocal() {
  if (!APP.data || APP.busy) return;
  const fm = APP.data.fm;
  if (!fm.slot_count) return;
  if (fm.slot_count === 1) {
    applyQ105(0);
    return;
  }
  const zip = await ensureZip("Enter your ZIP code to find local FM stations for the preset slots.");
  if (!zip) return;
  setBusy(true, "Finding local FM stations…", `Looking up ${zip} and querying the FCC FM Query for nearby licensed stations.`);
  let result = null;
  let lookupError = null;
  try {
    result = await api("/api/fm/local", { method: "POST", body: JSON.stringify({ zip, slot_count: fm.slot_count }) });
  } catch (err) {
    lookupError = err;
  }
  setBusy(false);
  if (lookupError) {
    APP.fmMeta = { error: lookupError.message };
    fm._meta = APP.fmMeta;
    renderFm();
    showBanner("error", "FM station lookup failed", lookupError.message);
    return;
  }
  if (result.single_slot) {
    applyQ105(0);
    return;
  }
  fm.presets = result.presets.slice(0, fm.slot_count);
  while (fm.presets.length < fm.slot_count) fm.presets.push(null);
  APP.fmLabels = (result.labels || []).slice(0, fm.slot_count);
  while (APP.fmLabels.length < fm.slot_count) APP.fmLabels.push(null);
  APP.fmMeta = { message: result.message, source: result.source, location: result.location, single_slot: false };
  fm._labels = APP.fmLabels;
  fm._meta = APP.fmMeta;
  markDirty();
  renderFm();
  showBanner("success", "Local FM stations loaded into the draft", result.message);
  toast(`Filled FM presets from ${result.source}.`, "success");
  window.scrollTo(0, 0);
}

// ---------------------------------------------------------------------------
// Coverage tab
// ---------------------------------------------------------------------------

function renderCoverage() {
  if (!APP.data) {
    dom.coverageEmptyState.hidden = false;
    dom.coverageWorkspace.hidden = true;
    dom.coverageStats.innerHTML = "";
    return;
  }
  dom.coverageEmptyState.hidden = true;
  dom.coverageWorkspace.hidden = false;
  const radio = APP.data.radio;
  const cov = radio.coverage;
  const span = 600 - 18;
  const pct = (v) => ((Number(v) - 18) / span) * 100;

  dom.coverageSubtitle.textContent = `${radio.model} (${radio.variant}) — receive and transmit ranges reported for the detected variant.`;

  const totalRxStart = cov.rx.length ? cov.rx[0].start : 18;
  const totalRxEnd = cov.rx.length ? cov.rx[cov.rx.length - 1].end : 600;
  const powerText = Object.entries(cov.power_watts || {}).map(([k, v]) => `${k} ${v} W`).join(" · ");
  dom.coverageStats.innerHTML =
    `<div class="stat-chip"><strong>${fmtNum(totalRxStart)}–${fmtNum(totalRxEnd)} MHz</strong><span>RX span</span></div>` +
    `<div class="stat-chip"><strong>${cov.tx.length}</strong><span>TX ranges</span></div>` +
    `<div class="stat-chip"><strong>${cov.channels}</strong><span>channel slots</span></div>` +
    `<div class="stat-chip"><strong>${cov.fm_presets}</strong><span>FM presets</span></div>` +
    (powerText ? `<div class="stat-chip"><strong>${esc(powerText)}</strong><span>TX power</span></div>` : "");

  const rxSegs = cov.rx.map((r, i) => {
    const left = Math.max(0, pct(r.start));
    const width = Math.max(0.35, pct(r.end) - pct(r.start));
    const label = `${fmtNum(r.start)}–${fmtNum(r.end)}`;
    return `<div class="band-seg rx ${i % 2 ? "alt" : ""} ${width < 8.5 ? "narrow" : ""}" style="left:${left}%;width:${width}%" title="${esc(r.label)} · ${label} MHz">${width < 8.5 ? "" : esc(label)}</div>`;
  }).join("");
  const txSegs = cov.tx.map((r) => {
    const left = Math.max(0, pct(r.start));
    const width = Math.max(0.35, pct(r.end) - pct(r.start));
    const label = `${fmtNum(r.start)}–${fmtNum(r.end)}`;
    return `<div class="band-seg tx ${width < 8.5 ? "narrow" : ""}" style="left:${left}%;width:${width}%" title="${esc(r.label)} · ${label} MHz">${width < 8.5 ? "" : esc(label)}</div>`;
  }).join("");
  const ticks = FM_OVERVIEW_TICKS.map((t) => `<div class="band-tick" style="left:${Math.max(0, Math.min(100, pct(t)))}%">${t}</div>`).join("");

  const rxRows = cov.rx.map((r) =>
    `<div class="range-item"><div class="range-main"><span class="range-swatch"></span><span class="range-label">${esc(r.label)}</span></div><span class="range-freq">${fmtNum(r.start)}–${fmtNum(r.end)} MHz</span></div>`
  ).join("");
  const txRows = cov.tx.map((r) =>
    `<div class="range-item"><div class="range-main"><span class="range-swatch tx"></span><span class="range-label">${esc(r.label)}</span></div><span class="range-freq tx">${fmtNum(r.start)}–${fmtNum(r.end)} MHz</span></div>`
  ).join("");

  const fmc = cov.fm_broadcast;
  const notes = (cov.notes || []).concat(["Only transmit on frequencies you are licensed or otherwise permitted to use."]);
  const powerChips = Object.entries(cov.power_watts || {}).map(([k, v]) => `<span class="power-chip">${esc(k)} <span>${esc(v)} W nominal</span></span>`).join("");

  dom.coverageWorkspace.innerHTML =
    `<div class="panel coverage-overview">` +
      `<h3>RX and TX at a glance</h3><p class="card-sub">Linear scale from 18 MHz to 600 MHz. Hover a bar to see its range name.</p>` +
      `<div class="band-row"><div class="band-row-label">Receive<small>What the radio can hear</small></div><div class="band-track">${rxSegs}</div></div>` +
      `<div class="band-row"><div class="band-row-label">Transmit<small>Where it can send</small></div><div class="band-track">${txSegs}</div></div>` +
      `<div class="band-axis">${ticks}</div>` +
    `</div>` +
    `<div class="coverage-grid">` +
      `<div class="panel coverage-card"><div class="coverage-card-head"><h3>Receive Coverage</h3><span class="coverage-badge rx">RX</span></div><p class="card-sub">Ranges the radio can tune and listen to.</p><div class="range-list">${rxRows}</div></div>` +
      `<div class="panel coverage-card"><div class="coverage-card-head"><h3>Transmit Coverage</h3><span class="coverage-badge tx">TX</span></div><p class="card-sub">Ranges the detected variant is allowed to transmit on.</p><div class="range-list">${txRows}</div></div>` +
    `</div>` +
    `<div class="coverage-lower">` +
      `<div class="panel fm-band-card"><div class="card-kicker">BROADCAST FM RECEIVER</div><h3>FM Broadcast · RX only</h3>` +
        `<div class="fm-band-visual"><div class="fm-band-bar">${esc(fmc.start.toFixed(1))}–${esc(fmc.end.toFixed(1))} MHz · ${esc(fmc.mode)}</div></div>` +
        `<div class="fm-band-ends"><span>${esc(fmc.start.toFixed(1))} MHz</span><span>${esc(fmc.end.toFixed(1))} MHz</span></div>` +
        `<p class="card-sub" style="margin-top:10px">${esc(fmc.note)} This radio has ${fmc.presets} broadcast FM preset slot${fmc.presets === 1 ? "" : "s"}, edited on the FM Radio tab.</p>` +
      `</div>` +
      `<div class="panel coverage-notes-card"><div class="card-kicker">GOOD TO KNOW</div><h3>Variant notes</h3><ul class="notice-list">${notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>` +
        (powerChips ? `<div class="power-chips">${powerChips}</div>` : "") +
      `</div>` +
    `</div>`;
}

// ---------------------------------------------------------------------------
// ZIP handling, insert libraries, local air
// ---------------------------------------------------------------------------

function getZip() {
  try { return localStorage.getItem("h3.zip") || ""; } catch (_e) { return ""; }
}

function setZip(value) {
  try { localStorage.setItem("h3.zip", value); } catch (_e) { /* storage disabled */ }
  if (dom.zipInputCh) dom.zipInputCh.value = value;
  if (dom.zipInputFm) dom.zipInputFm.value = value;
}

function promptZip(reason) {
  return new Promise((resolve) => {
    modalResolver = resolve;
    const saved = getZip();
    openModal({
      title: "Enter your ZIP code",
      bodyHtml:
        `<p>${esc(reason)}</p>` +
        `<label for="zipModalInput">ZIP code</label>` +
        `<input id="zipModalInput" class="modal-input" type="text" inputmode="numeric" maxlength="5" placeholder="e.g. 10001" value="${esc(saved)}" autocomplete="postal-code">` +
        `<p id="zipModalError" class="field-help" hidden style="color:#b42318;margin-top:6px">Enter exactly 5 digits.</p>`,
      actions: [
        { label: "Cancel", class: "btn-soft", onClick: () => closeModal(null) },
        { label: "Use This ZIP", class: "btn-primary", onClick: () => submitZip() },
      ],
    });
    const input = $("#zipModalInput");
    const error = $("#zipModalError");
    function submitZip() {
      const value = input.value.replace(/\D/g, "");
      if (!/^\d{5}$/.test(value)) {
        error.hidden = false;
        input.focus();
        return;
      }
      setZip(value);
      closeModal(value);
    }
    input.addEventListener("input", () => { input.value = input.value.replace(/\D/g, "").slice(0, 5); error.hidden = true; });
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); submitZip(); } });
  });
}

async function ensureZip(reason) {
  const current = getZip();
  if (/^\d{5}$/.test(current)) return current;
  return promptZip(reason);
}

async function insertChannels(channels, label) {
  if (!APP.data) return;
  const adapted = channels.map(adaptChannelToRadio).filter(Boolean);
  if (adapted.length === 0) {
    toast("None of these frequencies fit this radio's receive coverage.", "error");
    return;
  }
  const empties = APP.data.channels.filter((ch) => ch.empty).map((ch) => ch.slot);
  let targets;
  let overwrite = false;
  if (empties.length >= adapted.length) {
    targets = empties.slice(0, adapted.length);
  } else {
    const ok = await confirmModal({
      title: `Only ${empties.length} empty slot${empties.length === 1 ? "" : "s"} available`,
      message: `${label} has ${adapted.length} channels, but only ${empties.length} slots are empty. Continue and overwrite slots 1 to ${adapted.length}?`,
      confirmLabel: "Overwrite from Slot 1",
      danger: true,
    });
    if (!ok) return;
    targets = Array.from({ length: adapted.length }, (_, i) => i + 1);
    overwrite = true;
  }
  let adaptedRxOnly = 0;
  adapted.forEach((ch, i) => {
    const slot = targets[i];
    if (ch.tx_mhz === null) adaptedRxOnly += 1;
    APP.data.channels[slot - 1] = { ...ch, slot };
  });
  APP.selected = new Set(targets);
  APP.lastChecked = null;
  APP.sort = { key: null, dir: 1 };
  APP.filter = "";
  if (dom.searchInput) dom.searchInput.value = "";
  markDirty();
  switchTab("channels");
  const first = targets[0];
  const last = targets[targets.length - 1];
  toast(`Inserted ${adapted.length} ${label} channel${adapted.length === 1 ? "" : "s"} into ${overwrite ? `slots 1–${last} (overwrite)` : "empty slots"}.`, "success");
  if (adaptedRxOnly > 0 && !["Local Air", "NOAA Weather"].includes(label)) {
    toast(`${adaptedRxOnly} channel(s) are set receive-only because they are outside this radio's TX coverage.`, "info");
  }
  setTimeout(() => {
    const row = dom.channelBody.querySelector(`tr[data-slot="${first}"]`);
    if (row) row.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, 60);
}

async function handleInsert(type) {
  dom.insertMenu.hidden = true;
  dom.insertBtn.setAttribute("aria-expanded", "false");
  if (!APP.data) return;
  const labels = { gmrs: "GMRS", gmrs_plus: "GMRS+", murs: "MURS", ham_simplex: "Ham Simplex", weather: "NOAA Weather" };
  if (Object.prototype.hasOwnProperty.call(labels, type)) {
    const lib = APP.libraries && APP.libraries[type];
    if (!lib) { toast("The frequency library is not available. Reload the app and try again.", "error"); return; }
    await insertChannels(lib, labels[type]);
    return;
  }
  if (type === "local_air") {
    const zip = await ensureZip("Enter your ZIP code to find nearby airports and their radio frequencies.");
    if (!zip) return;
    setBusy(true, "Finding local airports…", `Looking up airports and radio frequencies near ZIP ${zip}.`);
    let result = null;
    let lookupError = null;
    try {
      result = await api("/api/air/local", { method: "POST", body: JSON.stringify({ zip }) });
    } catch (err) {
      lookupError = err;
    }
    setBusy(false);
    if (lookupError) {
      showBanner("error", "Local Air lookup failed", lookupError.message);
      return;
    }
    const airportLine = (result.airports || []).map((a) => `${a.ident} (${a.distance_mi} mi)`).join(", ");
    await insertChannels(result.channels, "Local Air");
    showBanner("info", "Local airports found", `${result.message} Airports: ${airportLine}.`);
    return;
  }
  if (type === "local_fm") {
    switchTab("fm");
    if (APP.data.fm && APP.data.fm.slot_count === 1) {
      applyQ105(0);
      return;
    }
    await fmFillLocal();
  }
}

// ---------------------------------------------------------------------------
// Save/load files and draft adoption
// ---------------------------------------------------------------------------

function applyLoadedState(state, { dirty = false } = {}) {
  APP.lastError = null;
  APP.selected = new Set();
  APP.lastChecked = null;
  APP.fmLabels = [];
  APP.fmMeta = null;
  APP.sort = { key: null, dir: 1 };
  APP.filter = "";
  if (dom.searchInput) dom.searchInput.value = "";
  APP.activeTab = "channels";
  adoptState(state, false);
  setDirty(dirty);
  ensureSingleSlotFallback();
  updateHeader();
}

function downloadJson(filename, docObject) {
  return saveTextFile(filename, "application/json", JSON.stringify(docObject, null, 2));
}

function readJsonFile(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      try { resolve(JSON.parse(String(reader.result))); }
      catch (_err) { reject(new Error("The file is not valid JSON.")); }
    };
    reader.onerror = () => reject(new Error("Could not read the selected file."));
    reader.readAsText(file);
  });
}

async function confirmReplaceDraft(title, confirmLabel) {
  if (!APP.dirty) return true;
  return confirmModal({
    title,
    message: "This replaces the current draft in the app. Unsaved edits will be lost. Saved backup files on disk are not changed.",
    confirmLabel,
    danger: true,
  });
}

function showLayoutReportModal(res) {
  const report = res.report || {};
  const skipped = report.skipped || [];
  const beyond = report.beyond_limit || [];
  const changed = report.changed || [];
  let html = `<p>${esc(res.message)}</p>`;
  if (skipped.length) {
    html += `<p><strong>Not placed (${skipped.length}):</strong></p><ul class="layout-report-list">` +
      skipped.slice(0, 30).map((s) => `<li>Slot ${esc(s.source_slot)} “${esc(s.name || "no name")}” (${esc(s.rx_mhz)} MHz): ${esc(s.reason)}.</li>`).join("") +
      `</ul>` + (skipped.length > 30 ? `<p>Only the first 30 skipped channels are shown.</p>` : "");
  }
  if (beyond.length) {
    html += `<p><strong>Beyond the slot limit (${beyond.length}):</strong> ` +
      beyond.slice(0, 12).map((b) => esc(b.name || `${b.rx_mhz} MHz`)).join(", ") +
      (beyond.length > 12 ? `, and ${beyond.length - 12} more` : "") + `.</p>`;
  }
  if (changed.length) {
    html += `<p><strong>Adapted channels (${changed.length}):</strong></p><ul class="layout-report-list">` +
      changed.slice(0, 30).map((c) => `<li>Slot ${esc(c.slot)} “${esc(c.name || "no name")}”: ${esc((c.changes || []).join("; "))}.</li>`).join("") +
      `</ul>` + (changed.length > 30 ? `<p>Only the first 30 adapted channels are shown.</p>` : "");
  }
  openModal({
    title: `Layout fitted to ${res.label || "the detected radio"}`,
    bodyHtml: html,
    actions: [{ label: "Continue", class: "btn-primary", onClick: () => closeModal(false) }],
  });
}

async function saveConfigFile() {
  if (!APP.data || APP.busy) return;
  setBusy(true, "Saving radio configuration…", "Encoding channels, settings, VFOs and FM presets into one complete file.");
  try {
    const res = await api("/api/config/save", { method: "POST", body: JSON.stringify({ state: APP.data }) });
    if (!downloadJson(res.filename, res.document)) {
      showBanner("error", "Could not save configuration", "The file could not be written to Downloads/Radio-Active.");
      toast("Could not save configuration.", "error");
      return;
    }
    showBanner("success", "Radio configuration saved", `${res.filename} contains all channels, settings, VFOs, FM presets and the full EEPROM image.`);
    toast("Radio configuration saved.", "success");
  } catch (err) {
    showBanner("error", "Could not save configuration", err.message);
    toast("Could not save configuration.", "error");
  } finally {
    setBusy(false);
    updateHeader();
  }
}

async function saveLayoutFile() {
  if (!APP.data || APP.busy) return;
  setBusy(true, "Saving channel layout…", "Collecting active channels only into a portable layout file.");
  try {
    const res = await api("/api/layout/save", { method: "POST", body: JSON.stringify({ state: APP.data }) });
    if (!downloadJson(res.filename, res.document)) {
      showBanner("error", "Could not save channel layout", "The file could not be written to Downloads/Radio-Active.");
      toast("Could not save channel layout.", "error");
      return;
    }
    const count = res.document.channel_count || 0;
    showBanner("success", "Channel layout saved", `${res.filename} contains ${count} active channel(s) and no radio settings. Import it on another radio to convert and fit it.`);
    toast("Channel layout saved.", "success");
  } catch (err) {
    showBanner("error", "Could not save channel layout", err.message);
    toast("Could not save channel layout.", "error");
  } finally {
    setBusy(false);
    updateHeader();
  }
}

async function loadConfigFile(file) {
  if (APP.busy) return;
  if (!(await confirmReplaceDraft("Load radio configuration?", "Replace Draft & Load"))) return;
  setBusy(true, "Loading radio configuration…", `Reading ${file.name} and checking its EEPROM image.`);
  try {
    const doc = await readJsonFile(file);
    const res = await api("/api/config/load", { method: "POST", body: JSON.stringify({ document: doc, filename: file.name }) });
    applyLoadedState(res.state, { dirty: true });
    enterWorkspace();
    const warnings = res.warnings || [];
    const title = res.compatible === false ? "Configuration loaded — radio mismatch" : `Radio configuration loaded — ${res.label}`;
    const extra = warnings.length
      ? `<div class="banner-diff">${warnings.map((w) => `<span>${esc(w)}</span>`).join("")}</div>`
      : "";
    showBanner(res.compatible === false ? "warn" : "success", title, res.message, extra);
    toast("Radio configuration loaded.", res.compatible === false ? "warn" : "success");
  } catch (err) {
    showBanner("error", "Could not load configuration", err.message);
    toast("Could not load configuration.", "error");
  } finally {
    setBusy(false);
    updateHeader();
  }
}

async function loadLayoutFile(file) {
  if (APP.busy) return;
  if (!(await confirmReplaceDraft("Load channel layout?", "Replace Draft & Load"))) return;
  setBusy(true, "Converting channel layout…", `Reading ${file.name}, reading the target radio, and fitting the channels to it.`);
  try {
    const doc = await readJsonFile(file);
    const res = await api("/api/layout/load", { method: "POST", body: JSON.stringify({ document: doc, filename: file.name }) });
    applyLoadedState(res.state, { dirty: true });
    enterWorkspace();
    const report = res.report || {};
    const hasNotes = (report.skipped || []).length || (report.beyond_limit || []).length || (report.changed || []).length;
    showBanner(hasNotes ? "warn" : "success", `Channel layout converted for ${res.label}`, res.message);
    toast(`Loaded ${report.imported || 0} channels for ${res.label}.`, hasNotes ? "warn" : "success");
    if (hasNotes) showLayoutReportModal(res);
  } catch (err) {
    showBanner("error", "Could not load channel layout", err.message);
    toast("Could not load channel layout.", "error");
  } finally {
    setBusy(false);
    updateHeader();
  }
}

async function saveModelTemplate() {
  if (APP.busy || APP.detecting) return;
  try {
    const res = await api("/api/models/template", { method: "POST", body: "{}" });
    if (!downloadJson(res.filename, res.document)) {
      showBanner("error", "Could not save model template", "The file could not be written to Downloads/Radio-Active.");
      toast("Could not save model template.", "error");
      return;
    }
    showBanner("success", "Model template saved", `${res.filename} has the local model template and observed USB details. Edit it, then load it with Load Model File or copy it into the models folder.`);
    toast("Model template saved.", "success");
  } catch (err) {
    showBanner("error", "Could not save model template", err.message);
    toast("Could not save model template.", "error");
  }
}

async function importModelFile(file) {
  if (APP.busy || APP.detecting) return;
  setBusy(true, "Loading local model file…", `Reading ${file.name} and checking it offline.`);
  try {
    const doc = await readJsonFile(file);
    const res = await api("/api/models/import", { method: "POST", body: JSON.stringify({ document: doc, filename: file.name }) });
    showBanner("success", "Local model file loaded", res.message);
    toast("Local model file loaded. Detecting again…", "success");
    setBusy(false);
    await detectRadio({ silent: true });
  } catch (err) {
    showBanner("error", "Could not load model file", err.message);
    toast("Could not load model file.", "error");
  } finally {
    setBusy(false);
    updateHeader();
    updateSplash();
  }
}

// ---------------------------------------------------------------------------
// Read, write and verification
// ---------------------------------------------------------------------------

function showReadFailure(err) {
  APP.data = null;
  APP.selected = new Set();
  APP.lastChecked = null;
  APP.fmLabels = [];
  APP.fmMeta = null;
  APP.lastError = err.message;
  const permission = err.code === "permission";
  const noRadio = err.code === "no_radio";
  const noPort = err.code === "no_port";
  const cancelled = err.code === "cancelled";
  const title = cancelled ? "Read cancelled" : permission ? "Serial port permission needed" : noRadio ? "Radio did not answer" : noPort ? "No programming cable found" : "Could not read the radio";
  dom.emptyStateTitle.textContent = title;
  dom.emptyStateText.textContent = err.message;
  dom.emptyRetryBtn.hidden = false;
  dom.channelEmptyState.hidden = false;
  dom.channelsWorkspace.hidden = true;
  dom.settingsEmptyState.hidden = false;
  dom.settingsWorkspace.hidden = true;
  dom.fmEmptyState.hidden = false;
  dom.fmWorkspace.hidden = true;
  dom.coverageEmptyState.hidden = false;
  dom.coverageWorkspace.hidden = true;
  dom.coverageStats.innerHTML = "";
  const hint = cancelled ? " The radio was told to leave programming mode." : permission ? " After you fix access, click Try Again." : " Check the cable and radio power, then click Try Again.";
  showBanner(cancelled ? "warn" : "error", title, err.message + hint);
  updateHeader();
}

async function readRadio({ auto = false } = {}) {
  if (APP.busy || APP.detecting) return;
  if (!auto && APP.dirty) {
    const ok = await confirmModal({
      title: "Read from the radio?",
      message: "This discards the unsaved edits in this app and loads the radio's current memory again.",
      confirmLabel: "Discard Edits & Read",
      danger: true,
    });
    if (!ok) return;
  }
  setBusy(true, "Reading the radio…", "Identifying the connected radio and reading its memory.");
  try {
    const data = await api("/api/read", { method: "POST", body: "{}" });
    applyLoadedState(data, { dirty: false });
    enterWorkspace();
    showBanner("success", "Radio read complete", data.message || "Radio memory loaded.");
    toast("Radio memory loaded.", "success");
  } catch (err) {
    showReadFailure(err);
  } finally {
    setBusy(false);
    updateHeader();
  }
}

function firstChannelIssue() {
  if (!APP.data) return null;
  for (const ch of APP.data.channels) {
    const issue = channelIssues(ch);
    if (issue) return { slot: ch.slot, issue };
  }
  return null;
}

function focusChannelIssue(slot) {
  if (APP.activeTab !== "channels") switchTab("channels");
  APP.selected.add(slot);
  syncSelectionUI();
  const row = dom.channelBody.querySelector(`tr[data-slot="${slot}"]`);
  if (row) {
    row.scrollIntoView({ block: "center", inline: "nearest" });
    const firstInvalid = row.querySelector(".invalid") || row.querySelector('[data-field="rx_mhz"]');
    if (firstInvalid) firstInvalid.focus();
  }
}

async function writeRadio() {
  if (!APP.data || APP.busy) return;
  const problem = firstChannelIssue();
  if (problem) {
    const message = `Channel ${problem.slot}: ${problem.issue}`;
    toast(message, "error");
    showBanner("error", "Fix this before writing", message);
    focusChannelIssue(problem.slot);
    return;
  }
  const ok = await confirmModal({
    title: "Write to the radio and verify?",
    message: "This writes the edited channels, settings and FM presets to the radio. A backup of the radio's current memory is saved first. After writing, the app reads the radio back and compares the whole memory image.",
    confirmLabel: "Write & Verify",
  });
  if (!ok) return;
  setBusy(true, "Writing and verifying…", "Writing the memory, then reading the radio back and comparing the whole image. Keep the radio connected.");
  try {
    const res = await api("/api/write", { method: "POST", body: JSON.stringify({ state: APP.data }) });
    adoptState(res.state, true);
    setDirty(false);
    if (res.verified) {
      showBanner("success", "Write verified — radio matches the edited configuration", `${res.message} Pre-write backup: ${res.backup}`);
      toast(`Write verified. All ${(res.verification && res.verification.bytes_compared) || "memory"} bytes match.`, "success");
    } else {
      const diffs = (res.verification && res.verification.mismatches) || [];
      const extra = diffs.length
        ? `<div class="banner-diff">${diffs.slice(0, 8).map((d) => `<span>${esc(d.address)}: expected ${esc(d.expected)}, got ${esc(d.actual)}</span>`).join("")}</div>`
        : "";
      showBanner("error", "Verification found differences", res.message, extra);
      toast("Verification found differences. Review the read-back data.", "error");
      showDiffModal(res);
    }
  } catch (err) {
    const title = err.code === "cancelled" ? "Write cancelled"
      : err.code === "validation" ? "Configuration was not written"
      : err.code === "radio_mismatch" ? "Radio does not match this file"
      : err.code === "verify_unreachable" ? "Written, but verification could not read the radio"
      : "Write failed";
    const hint = err.code === "cancelled"
      ? " Check the radio contents with Read before you use it."
      : err.code === "verify_unreachable"
      ? " Turn the radio off and on, then click Read from Radio to check what is stored."
      : err.code === "write_failed" ? " You can read the radio again to see its current contents and retry."
      : err.code === "radio_mismatch" ? " Load a configuration for this radio, or use a channel layout to convert channels." : "";
    showBanner(err.code === "cancelled" ? "warn" : "error", title, err.message + hint);
    toast(title + ".", err.code === "cancelled" ? "warn" : "error");
    if (err.code === "verify_unreachable") {
      // The radio may contain the new data; force a fresh read before any further write.
      APP.lastError = err.message;
    }
  } finally {
    setBusy(false);
    updateHeader();
  }
}

// ---------------------------------------------------------------------------
// Static options and event wiring
// ---------------------------------------------------------------------------

function buildToneOptions() {
  const datalist = dom.toneList;
  datalist.innerHTML = [...CTCSS_VALUES, ...DCS_N_VALUES, ...DCS_R_VALUES].map((v) => `<option value="${v}"></option>`).join("");
  const buildSelect = (select, keepLabel) => {
    const groups =
      `<option value="__keep__">${esc(keepLabel)}</option>` +
      `<option value="">None (carrier squelch / no tone)</option>` +
      `<optgroup label="CTCSS (PL) tones">${CTCSS_VALUES.map((v) => `<option value="${v}">${v} Hz</option>`).join("")}</optgroup>` +
      `<optgroup label="DCS normal (N)">${DCS_N_VALUES.map((v) => `<option value="${v}">${v}</option>`).join("")}</optgroup>` +
      `<optgroup label="DCS reversed (R)">${DCS_R_VALUES.map((v) => `<option value="${v}">${v}</option>`).join("")}</optgroup>`;
    select.innerHTML = groups;
    select.value = "__keep__";
  };
  buildSelect(dom.bulkToneTx, "Keep existing TX tone");
  buildSelect(dom.bulkToneRx, "Keep existing RX tone");
}

function cacheDom() {
  [
    "banner", "readBtn", "writeBtn", "dirtyBadge", "connPill", "connText", "statusMessage",
    "mainTabs", "topActions", "homeBtn", "saveConfigBtn", "saveLayoutBtn", "headerRadio", "headerRadioText",
    "startupSplash", "startupSplashContinue",
    "splashScreen", "appVersion", "splashDetect", "splashDetectIcon", "splashDetectTitle", "splashDetectText", "splashDetectBtn",
    "splashReadBtn", "splashLoadConfigBtn", "splashLoadLayoutBtn", "configFileInput", "layoutFileInput",
    "splashPorts", "splashBrandSelect", "splashModelSelect", "splashModelHint", "splashModelsText", "splashLoadModelBtn", "splashTemplateBtn", "modelFileInput",
    "channelEmptyState", "emptyStateTitle", "emptyStateText", "emptyRetryBtn", "channelsWorkspace",
    "insertBtn", "insertMenu", "deleteSelBtn", "exportCsvBtn", "searchInput", "zipInputCh",
    "bulkBar", "bulkCount", "rowInsertBtn", "rowCopyBtn", "rowDeleteBtn", "rowMoveUpBtn", "rowMoveDownBtn",
    "bulkToneTx", "bulkToneRx", "applyTonesBtn", "applyTonesBothBtn",
    "bulkPower", "bulkMode", "bulkSkip", "bulkPttid", "bulkBusy", "bulkFreqhop", "applyBulkBtn",
    "selectAllVisible", "channelTable", "channelBody", "noRowsMessage", "tableFooterText",
    "statActive", "statEmpty", "statSelected", "statSlots",
    "settingsEmptyState", "settingsWorkspace", "settingsNav", "settingsContent", "settingsCount", "settingsGroupCount",
    "fmEmptyState", "fmWorkspace", "fmStatSlots", "fmStatFilled", "fmFillDescription", "zipInputFm",
    "fmLocalBtn", "fmLocalBtnLabel", "fmQ105Btn", "fmClearBtn", "fmLookupInfo", "fmNoteTitle", "fmNoteText",
    "fmSettingsLinks", "fmBody", "fmFooterText",
    "coverageEmptyState", "coverageWorkspace", "coverageSubtitle", "coverageStats",
    "busyOverlay", "busyTitle", "busyText", "busyCancelBtn", "modalBackdrop", "modalTitle", "modalBody", "modalActions",
    "modalClose", "toastStack", "toneList",
  ].forEach((id) => { dom[id] = document.getElementById(id); });
}

function bindEvents() {
  // Startup splash: closes on click, button, or key
  if (dom.startupSplash) {
    function onStartupSplashKey(e) {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (["Shift", "Control", "Alt", "Meta", "Tab"].includes(e.key)) return;
      e.preventDefault();
      closeStartupSplash();
    }
    function closeStartupSplash() {
      if (dom.startupSplash.hidden) return;
      dom.startupSplash.hidden = true;
      document.body.classList.remove("startup-splash-open");
      document.removeEventListener("keydown", onStartupSplashKey);
    }
    dom.startupSplash.addEventListener("click", closeStartupSplash);
    document.addEventListener("keydown", onStartupSplashKey);
  }

  // Tabs
  $$(".tab").forEach((btn) => btn.addEventListener("click", () => switchTab(btn.dataset.tab)));

  if (dom.busyCancelBtn) {
    dom.busyCancelBtn.addEventListener("click", async () => {
      if (!APP.busy && !APP.detecting) return;
      dom.busyCancelBtn.disabled = true;
      dom.busyCancelBtn.textContent = "Cancelling…";
      try { await api("/api/cancel", { method: "POST", body: "{}" }); } catch (_e) { /* ignore */ }
    });
  }

  // Header actions
  dom.readBtn.addEventListener("click", () => readRadio({ auto: false }));
  dom.writeBtn.addEventListener("click", writeRadio);
  dom.emptyRetryBtn.addEventListener("click", () => readRadio({ auto: true }));
  dom.homeBtn.addEventListener("click", goHome);
  dom.saveConfigBtn.addEventListener("click", saveConfigFile);
  dom.saveLayoutBtn.addEventListener("click", saveLayoutFile);

  // Splash screen: detect, read or load a saved file
  dom.splashDetectBtn.addEventListener("click", () => detectRadio({ silent: false }));
  dom.splashReadBtn.addEventListener("click", () => readRadio({ auto: false }));
  dom.splashBrandSelect.addEventListener("change", () => {
    const brand = dom.splashBrandSelect.value;
    let modelId = "";
    if (brand) {
      const first = (APP.models || []).find((m) => (m.brand || "Other") === brand);
      if (first) modelId = first.id;
    }
    APP.modelSelection = { brand, modelId };
    APP.modelSelectionDirty = true;
    populateModelSelectors();
    updateSplash();
  });
  dom.splashModelSelect.addEventListener("change", () => {
    APP.modelSelection = { brand: dom.splashBrandSelect.value, modelId: dom.splashModelSelect.value };
    APP.modelSelectionDirty = true;
    updateSplash();
  });
  dom.splashLoadConfigBtn.addEventListener("click", () => { if (!APP.busy) dom.configFileInput.click(); });
  dom.splashLoadLayoutBtn.addEventListener("click", () => { if (!APP.busy) dom.layoutFileInput.click(); });
  dom.configFileInput.addEventListener("change", (e) => {
    const file = e.target.files && e.target.files[0];
    e.target.value = "";
    if (file) loadConfigFile(file);
  });
  dom.layoutFileInput.addEventListener("change", (e) => {
    const file = e.target.files && e.target.files[0];
    e.target.value = "";
    if (file) loadLayoutFile(file);
  });
  dom.splashLoadModelBtn.addEventListener("click", () => { if (!APP.busy && !APP.detecting) dom.modelFileInput.click(); });
  dom.splashTemplateBtn.addEventListener("click", saveModelTemplate);
  dom.modelFileInput.addEventListener("change", (e) => {
    const file = e.target.files && e.target.files[0];
    e.target.value = "";
    if (file) importModelFile(file);
  });

  // Banner close
  dom.banner.addEventListener("click", (e) => { if (e.target.closest(".banner-close")) hideBanner(); });

  // Insert menu
  dom.insertBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    const open = dom.insertMenu.hidden;
    dom.insertMenu.hidden = !open;
    dom.insertBtn.setAttribute("aria-expanded", open ? "true" : "false");
  });
  dom.insertMenu.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-insert]");
    if (btn) handleInsert(btn.dataset.insert);
  });
  document.addEventListener("click", (e) => {
    if (!e.target.closest(".menu-wrap")) {
      dom.insertMenu.hidden = true;
      dom.insertBtn.setAttribute("aria-expanded", "false");
    }
  });

  // Channel toolbar
  dom.searchInput.addEventListener("input", () => { APP.filter = dom.searchInput.value; renderChannels(); });
  dom.exportCsvBtn.addEventListener("click", exportCsv);
  dom.deleteSelBtn.addEventListener("click", clearSelectedChannels);
  dom.rowInsertBtn.addEventListener("click", insertBlankAfterSelected);
  dom.rowCopyBtn.addEventListener("click", copySelectedRows);
  dom.rowDeleteBtn.addEventListener("click", deleteSelectedRows);
  dom.rowMoveUpBtn.addEventListener("click", () => moveSelectedRows(-1));
  dom.rowMoveDownBtn.addEventListener("click", () => moveSelectedRows(1));

  // Selection
  dom.selectAllVisible.addEventListener("change", () => {
    const slots = visibleChannels().map((ch) => ch.slot);
    if (dom.selectAllVisible.checked) slots.forEach((slot) => APP.selected.add(slot));
    else slots.forEach((slot) => APP.selected.delete(slot));
    APP.lastChecked = null;
    syncSelectionUI();
    updateHeader();
  });
  $$(".select-links button").forEach((btn) => btn.addEventListener("click", () => {
    const mode = btn.dataset.select;
    const list = visibleChannels();
    if (mode === "none") APP.selected.clear();
    else if (mode === "all") list.forEach((ch) => APP.selected.add(ch.slot));
    else if (mode === "active") list.filter((ch) => !ch.empty).forEach((ch) => APP.selected.add(ch.slot));
    else if (mode === "empty") list.filter((ch) => ch.empty).forEach((ch) => APP.selected.add(ch.slot));
    APP.lastChecked = null;
    syncSelectionUI();
    updateHeader();
  }));

  // Channel grid events
  dom.channelTable.querySelector("thead").addEventListener("click", (e) => {
    const btn = e.target.closest(".sort-btn");
    if (btn) chooseSort(btn.dataset.sort);
  });
  dom.channelBody.addEventListener("click", (e) => {
    const cb = e.target.closest(".row-check");
    if (!cb) return;
    const slot = Number(cb.dataset.slot);
    const visibleSlots = visibleChannels().map((ch) => ch.slot);
    if (e.shiftKey && APP.lastChecked !== null && visibleSlots.includes(APP.lastChecked) && visibleSlots.includes(slot)) {
      const a = visibleSlots.indexOf(APP.lastChecked);
      const b = visibleSlots.indexOf(slot);
      const [lo, hi] = a <= b ? [a, b] : [b, a];
      for (let i = lo; i <= hi; i += 1) APP.selected.add(visibleSlots[i]);
    } else if (cb.checked) {
      APP.selected.add(slot);
    } else {
      APP.selected.delete(slot);
    }
    APP.lastChecked = slot;
    syncSelectionUI();
    updateHeader();
  });
  dom.channelBody.addEventListener("change", (e) => {
    const el = e.target.closest("[data-field]");
    if (el) handleChannelChange(el);
  });
  dom.channelBody.addEventListener("keydown", (e) => {
    const el = e.target.closest(".cell-input, .cell-select");
    if (!el) return;
    if (e.key === "Escape" && el.classList.contains("cell-input")) {
      const slot = Number(el.dataset.slot);
      el.dataset.cancel = "1";
      updateChannelRow(slot);
      el.blur();
      return;
    }
    if (e.key === "Enter" && el.classList.contains("cell-input")) {
      e.preventDefault();
      const slot = Number(el.dataset.slot);
      const field = el.dataset.field;
      const visibleSlots = visibleChannels().map((ch) => ch.slot);
      const index = visibleSlots.indexOf(slot);
      el.blur();
      if (index >= 0 && index + 1 < visibleSlots.length) {
        const nextSlot = visibleSlots[index + 1];
        setTimeout(() => {
          const next = dom.channelBody.querySelector(`tr[data-slot="${nextSlot}"] [data-field="${field}"]`);
          if (next) { next.focus(); if (next.select) next.select(); }
        }, 0);
      }
    }
  });

  // Bulk edit
  dom.applyTonesBtn.addEventListener("click", () => applyTones(false));
  dom.applyTonesBothBtn.addEventListener("click", () => applyTones(true));
  dom.applyBulkBtn.addEventListener("click", applyBulkFields);

  // ZIP fields
  [dom.zipInputCh, dom.zipInputFm].forEach((input) => {
    input.addEventListener("input", () => { input.value = input.value.replace(/\D/g, "").slice(0, 5); });
    input.addEventListener("change", () => {
      const v = input.value.trim();
      if (/^\d{5}$/.test(v)) setZip(v);
    });
  });

  // Settings
  dom.settingsNav.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-group]");
    if (!btn) return;
    APP.settingsGroup = btn.dataset.group;
    renderSettings();
  });
  dom.settingsContent.addEventListener("change", (e) => {
    const el = e.target.closest("[data-setting]");
    if (el) handleSettingChange(el);
  });

  // FM
  dom.fmBody.addEventListener("change", (e) => {
    if (e.target.classList.contains("fm-freq-input")) handleFmFreqChange(e.target);
  });
  dom.fmBody.addEventListener("click", (e) => {
    const btn = e.target.closest(".fm-clear-row");
    if (!btn) return;
    const index = Number(btn.dataset.index);
    APP.data.fm.presets[index] = null;
    APP.fmLabels[index] = null;
    markDirty();
    updateFmRow(index);
    updateFmStats();
  });
  dom.fmBody.addEventListener("keydown", (e) => {
    const input = e.target.closest(".fm-freq-input");
    if (!input || e.key !== "Enter") return;
    e.preventDefault();
    const index = Number(input.dataset.index);
    const next = dom.fmBody.querySelector(`.fm-freq-input[data-index="${index + 1}"]`);
    input.blur();
    if (next) setTimeout(() => { next.focus(); if (next.select) next.select(); }, 0);
  });
  dom.fmLocalBtn.addEventListener("click", fmFillLocal);
  dom.fmQ105Btn.addEventListener("click", () => {
    if (!APP.data || !APP.data.fm.slot_count) return;
    if (APP.data.fm.slot_count === 1) applyQ105(0);
    else applyQ105(null);
  });
  dom.fmClearBtn.addEventListener("click", clearAllFm);
  dom.fmSettingsLinks.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-open-settings]");
    if (!btn) return;
    APP.settingsGroup = btn.dataset.openSettings;
    switchTab("settings");
    renderSettings();
  });

  // Modal
  dom.modalClose.addEventListener("click", () => closeModal(false));
  dom.modalBackdrop.addEventListener("click", (e) => { if (e.target === dom.modalBackdrop) closeModal(false); });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !dom.modalBackdrop.hidden) { e.preventDefault(); closeModal(false); }
  });

  // Unsaved changes guard
  window.addEventListener("beforeunload", (e) => {
    if (APP.dirty) {
      e.preventDefault();
      e.returnValue = "";
    }
  });
}

async function bootstrap() {
  cacheDom();
  buildToneOptions();
  bindEvents();
  if (dom.startupSplashContinue && dom.startupSplash && !dom.startupSplash.hidden) {
    dom.startupSplashContinue.focus({ preventScroll: true });
  }
  const savedZip = getZip();
  dom.zipInputCh.value = savedZip;
  dom.zipInputFm.value = savedZip;
  setSplashMode(true);

  const results = await Promise.allSettled([
    api("/api/libraries"),
    api("/api/status"),
    api("/api/models"),
  ]);
  if (results[0].status === "fulfilled") APP.libraries = results[0].value;
  if (results[1].status === "fulfilled") APP.status = results[1].value;
  if (APP.status && APP.status.app_version && dom.appVersion) {
    dom.appVersion.textContent = "v" + APP.status.app_version;
    dom.appVersion.hidden = false;
  }
  if (results[2].status === "fulfilled") APP.models = results[2].value.models || [];
  populateModelSelectors();
  updateHeader();
  updateSplash();
  // Detect only.  The radio memory is read only when the user asks for it.
  await detectRadio({ silent: true });
}

document.addEventListener("DOMContentLoaded", bootstrap);
