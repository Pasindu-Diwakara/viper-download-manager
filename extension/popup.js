// VDM Connector — Popup UI Controller
"use strict";

const ext = globalThis.browser ?? globalThis.chrome;

const els = {
  connBadge: document.getElementById("conn-badge"),
  openPairBtn: document.getElementById("open-pair-btn"),
  pairingView: document.getElementById("pairing-view"),
  pairingCodeInput: document.getElementById("pairing-code-input"),
  pairSubmitBtn: document.getElementById("pair-submit-btn"),
  pairError: document.getElementById("pair-error"),
  mainView: document.getElementById("main-view"),
  interceptToggle: document.getElementById("intercept-toggle"),
  tabMediaBtn: document.getElementById("tab-media-btn"),
  tabSettingsBtn: document.getElementById("tab-settings-btn"),
  mediaTab: document.getElementById("media-tab"),
  settingsTab: document.getElementById("settings-tab"),
  mediaCount: document.getElementById("media-count"),
  mediaList: document.getElementById("media-list"),
  minSizeInput: document.getElementById("min-size-input"),
  unknownSizeCheck: document.getElementById("unknown-size-check"),
  filetypesInput: document.getElementById("filetypes-input"),
  excludedInput: document.getElementById("excluded-input"),
  repairBtn: document.getElementById("repair-btn"),
  saveSettingsBtn: document.getElementById("save-settings-btn"),
  settingsMsg: document.getElementById("settings-msg")
};

function sendMsg(payload) {
  return new Promise((resolve) => {
    ext.runtime.sendMessage(payload, (resp) => resolve(resp || { ok: false }));
  });
}

function formatBytes(bytes) {
  if (!bytes || bytes <= 0) return "Stream";
  const units = ["B", "KB", "MB", "GB"];
  let val = bytes;
  let i = 0;
  while (val >= 1024 && i < units.length - 1) {
    val /= 1024;
    i += 1;
  }
  return `${val.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
}

function showPairingView() {
  els.pairingView.classList.remove("hidden");
  els.mainView.classList.add("hidden");
  els.pairError.textContent = "";
}

function showMainView() {
  els.pairingView.classList.add("hidden");
  els.mainView.classList.remove("hidden");
}

function renderMedia(mediaList) {
  els.mediaCount.textContent = String(mediaList.length);
  if (!mediaList.length) {
    els.mediaList.innerHTML = `<p class="empty-msg">No video or audio streams detected on this tab yet.</p>`;
    return;
  }
  els.mediaList.innerHTML = "";
  mediaList.forEach((item) => {
    const row = document.createElement("div");
    row.className = "media-item";

    const meta = document.createElement("div");
    meta.className = "media-meta";
    const name = document.createElement("div");
    name.className = "media-name";
    name.textContent = item.filename || item.url;
    name.title = item.url;
    const sub = document.createElement("div");
    sub.className = "media-sub";
    sub.textContent = `${item.mime || "media"} • ${formatBytes(item.size)}`;
    meta.appendChild(name);
    meta.appendChild(sub);

    const btn = document.createElement("button");
    btn.className = "btn-primary";
    btn.textContent = "Download";
    btn.onclick = async () => {
      btn.textContent = "...";
      const res = await sendMsg({
        type: "VDM_SEND_URL",
        url: item.url,
        filename: item.filename,
        referer: item.referer
      });
      btn.textContent = res.ok ? "Sent" : "Offline";
    };

    row.appendChild(meta);
    row.appendChild(btn);
    els.mediaList.appendChild(row);
  });
}

async function refresh() {
  const state = await sendMsg({ type: "VDM_GET_STATE" });
  if (!state.ok) return;

  const { settings, media, status } = state;
  if (!settings.paired) {
    els.connBadge.textContent = "Unpaired";
    els.connBadge.className = "badge badge-offline";
    showPairingView();
    return;
  }

  if (status && status.ok) {
    els.connBadge.textContent = `Connected • ${status.active_count} active`;
    els.connBadge.className = "badge badge-online";
  } else {
    els.connBadge.textContent = `App Offline (Port ${settings.port})`;
    els.connBadge.className = "badge badge-offline";
  }

  els.interceptToggle.checked = Boolean(settings.enabled);
  els.minSizeInput.value = String(settings.minFileSizeKB ?? 100);
  els.unknownSizeCheck.checked = Boolean(settings.interceptUnknownSize);
  els.filetypesInput.value = (settings.fileTypes || []).join(", ");
  els.excludedInput.value = (settings.excludedDomains || []).join("\n");

  renderMedia(media || []);
  showMainView();
}

els.openPairBtn.onclick = () => {
  if (els.pairingView.classList.contains("hidden")) {
    showPairingView();
  } else {
    refresh();
  }
};

els.pairSubmitBtn.onclick = async () => {
  const code = els.pairingCodeInput.value.trim();
  els.pairError.textContent = "";
  els.pairSubmitBtn.disabled = true;
  const res = await sendMsg({ type: "VDM_PAIR", pairingCode: code });
  els.pairSubmitBtn.disabled = false;
  if (!res.ok) {
    els.pairError.textContent = res.error || "Pairing failed.";
    return;
  }
  await refresh();
};

els.interceptToggle.onchange = async () => {
  await sendMsg({ type: "VDM_SAVE_SETTINGS", enabled: els.interceptToggle.checked });
};

els.tabMediaBtn.onclick = () => {
  els.tabMediaBtn.classList.add("active");
  els.tabSettingsBtn.classList.remove("active");
  els.mediaTab.classList.remove("hidden");
  els.settingsTab.classList.add("hidden");
};

els.tabSettingsBtn.onclick = () => {
  els.tabSettingsBtn.classList.add("active");
  els.tabMediaBtn.classList.remove("active");
  els.settingsTab.classList.remove("hidden");
  els.mediaTab.classList.add("hidden");
};

els.saveSettingsBtn.onclick = async () => {
  const fileTypes = els.filetypesInput.value
    .split(",")
    .map((s) => s.trim().toLowerCase().replace(/^\./, ""))
    .filter(Boolean);
  const excludedDomains = els.excludedInput.value
    .split(/\r?\n/)
    .map((s) => s.trim().toLowerCase())
    .filter(Boolean);

  const res = await sendMsg({
    type: "VDM_SAVE_SETTINGS",
    minFileSizeKB: Math.max(0, Number(els.minSizeInput.value || 0)),
    interceptUnknownSize: els.unknownSizeCheck.checked,
    fileTypes,
    excludedDomains
  });
  els.settingsMsg.textContent = res.ok ? "Settings saved." : "Failed to save.";
  setTimeout(() => { els.settingsMsg.textContent = ""; }, 2000);
};

els.repairBtn.onclick = () => showPairingView();

refresh();
