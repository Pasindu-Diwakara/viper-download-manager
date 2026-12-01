// VDM Connector — Manifest V3 Background Service Worker / Script
"use strict";

const ext = globalThis.browser ?? globalThis.chrome;

const DEFAULT_SETTINGS = {
  port: 0,
  token: "",
  paired: false,
  enabled: true,
  minFileSizeKB: 100,
  interceptUnknownSize: true,
  fileTypes: [
    "zip", "rar", "7z", "tar", "gz", "bz2", "xz", "zst", "iso",
    "exe", "msi", "dmg", "pkg", "deb", "rpm", "apk",
    "pdf", "epub",
    "mp4", "mkv", "webm", "avi", "mov", "mp3", "flac", "wav", "m4a",
    "bin"
  ],
  excludedDomains: ["127.0.0.1", "localhost"]
};

const MEDIA_MIME_PREFIXES = ["video/", "audio/"];
const MEDIA_MIME_EXACT = new Set([
  "application/vnd.apple.mpegurl",
  "application/x-mpegurl",
  "application/dash+xml",
  "application/octet-stream"
]);
const MEDIA_EXTENSIONS = new Set([
  "mp4", "m4v", "mkv", "webm", "mov", "avi", "flv", "ts",
  "mp3", "m4a", "aac", "flac", "ogg", "opus", "wav",
  "m3u8", "mpd"
]);

const bypassDownloadIds = new Set();
const mediaByTab = new Map();

function storageGet(keys) {
  return new Promise((resolve) => {
    ext.storage.local.get(keys, (items) => resolve(items || {}));
  });
}

function storageSet(obj) {
  return new Promise((resolve) => {
    ext.storage.local.set(obj, () => resolve());
  });
}

async function getSettings() {
  const stored = await storageGet(Object.keys(DEFAULT_SETTINGS));
  return {
    ...DEFAULT_SETTINGS,
    ...stored,
    fileTypes: Array.isArray(stored.fileTypes) ? stored.fileTypes : DEFAULT_SETTINGS.fileTypes,
    excludedDomains: Array.isArray(stored.excludedDomains)
      ? stored.excludedDomains
      : DEFAULT_SETTINGS.excludedDomains
  };
}

function extractExtension(urlOrName) {
  try {
    const clean = String(urlOrName || "").split("?")[0].split("#")[0];
    const last = clean.split("/").pop() || "";
    const dot = last.lastIndexOf(".");
    if (dot <= 0 || dot === last.length - 1) return "";
    return last.slice(dot + 1).toLowerCase();
  } catch {
    return "";
  }
}

function extractFilenameFromUrl(urlStr) {
  try {
    const parsed = new URL(urlStr);
    const seg = decodeURIComponent(parsed.pathname.split("/").filter(Boolean).pop() || "");
    return seg || "media_stream";
  } catch {
    return "media_stream";
  }
}

function isDomainExcluded(urlStr, excludedList) {
  try {
    const host = new URL(urlStr).hostname.toLowerCase();
    return excludedList.some((raw) => {
      const dom = String(raw || "").trim().toLowerCase();
      return dom && (host === dom || host.endsWith("." + dom));
    });
  } catch {
    return false;
  }
}

async function getCookieHeader(url) {
  if (!ext.cookies || !ext.cookies.getAll) return "";
  try {
    const cookies = await new Promise((resolve) => {
      ext.cookies.getAll({ url }, (list) => resolve(list || []));
    });
    return cookies.map((c) => `${c.name}=${c.value}`).join("; ");
  } catch {
    return "";
  }
}

async function fetchBridge(port, token, path, options = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), options.timeoutMs || 1500);
  try {
    const headers = {
      "X-VDM-Token": token,
      ...(options.headers || {})
    };
    if (options.body && !headers["Content-Type"]) {
      headers["Content-Type"] = "application/json";
    }
    const resp = await fetch(`http://127.0.0.1:${port}${path}`, {
      method: options.method || "GET",
      headers,
      body: options.body,
      signal: controller.signal
    });
    const data = await resp.json().catch(() => ({}));
    return { ok: resp.ok, status: resp.status, data };
  } finally {
    clearTimeout(timer);
  }
}

async function sendDownloadToVDM(payload) {
  const settings = await getSettings();
  if (!settings.paired || !settings.port || !settings.token) {
    return { ok: false, reason: "not_paired" };
  }
  const cookies = payload.cookies !== undefined ? payload.cookies : await getCookieHeader(payload.url);
  const body = JSON.stringify({
    url: payload.url,
    filename: payload.filename || undefined,
    referer: payload.referer || undefined,
    cookies: cookies || undefined,
    headers: payload.headers || undefined,
    "user-agent": payload.userAgent || navigator.userAgent,
    start_now: payload.startNow !== undefined ? payload.startNow : true
  });
  try {
    const res = await fetchBridge(settings.port, settings.token, "/add", {
      method: "POST",
      body,
      timeoutMs: 2500
    });
    return res.ok
      ? { ok: true, data: res.data }
      : { ok: false, reason: res.data?.error || `HTTP ${res.status}` };
  } catch {
    return { ok: false, reason: "unreachable" };
  }
}

function notifyUser(title, message) {
  if (!ext.notifications || !ext.notifications.create) return;
  ext.notifications.create({
    type: "basic",
    iconUrl: "icons/icon128.png",
    title,
    message
  });
}

// ------------------------------------------------------------------
// 1. Download Interception (downloads.onCreated)
// ------------------------------------------------------------------

ext.downloads.onCreated.addListener((item) => {
  handleDownloadCreated(item).catch(() => {});
});

async function handleDownloadCreated(item) {
  if (!item || bypassDownloadIds.has(item.id)) return;
  const targetUrl = item.finalUrl || item.url || "";
  if (!targetUrl.startsWith("http://") && !targetUrl.startsWith("https://")) {
    return;
  }

  const settings = await getSettings();
  if (!settings.enabled || !settings.paired || !settings.port || !settings.token) {
    return;
  }

  if (isDomainExcluded(targetUrl, settings.excludedDomains)) return;
  if (item.referrer && isDomainExcluded(item.referrer, settings.excludedDomains)) return;

  const minBytes = Math.max(0, Number(settings.minFileSizeKB || 0)) * 1024;
  if (item.fileSize > 0 && item.fileSize < minBytes) {
    return;
  }
  if (item.fileSize <= 0 && !settings.interceptUnknownSize && minBytes > 0) {
    return;
  }

  const extName = extractExtension(item.filename || targetUrl);
  const allowedTypes = settings.fileTypes.map((e) => String(e).trim().toLowerCase()).filter(Boolean);
  if (allowedTypes.length > 0 && extName && !allowedTypes.includes(extName)) {
    return;
  }

  // Pause briefly while handing off to VDM; resume if desktop app is offline.
  try {
    await new Promise((resolve) => ext.downloads.pause(item.id, () => resolve()));
  } catch {
    // Some browsers disallow pausing immediately; continue with handoff attempt.
  }

  const filenameOnly = item.filename ? item.filename.replace(/\\/g, "/").split("/").pop() : undefined;
  const result = await sendDownloadToVDM({
    url: targetUrl,
    filename: filenameOnly,
    referer: item.referrer || undefined,
    userAgent: navigator.userAgent
  });

  if (result.ok) {
    ext.downloads.cancel(item.id, () => {
      if (ext.downloads.erase) {
        ext.downloads.erase({ id: item.id }, () => {});
      }
    });
    notifyUser("VDM", `Added ${result.data?.filename || filenameOnly || "download"}`);
  } else {
    // Desktop app isn't running or rejected request -> resume native browser download.
    bypassDownloadIds.add(item.id);
    ext.downloads.resume(item.id, () => {});
    setTimeout(() => bypassDownloadIds.delete(item.id), 30000);
  }
}

// ------------------------------------------------------------------
// 2. Context Menus
// ------------------------------------------------------------------

function setupContextMenus() {
  if (!ext.contextMenus) return;
  ext.contextMenus.removeAll(() => {
    ext.contextMenus.create({
      id: "vdm-download-link",
      title: "Download with VDM",
      contexts: ["link", "video", "audio", "image"]
    });
    ext.contextMenus.create({
      id: "vdm-download-all",
      title: "Download all links on page",
      contexts: ["page"]
    });
  });
}

ext.runtime.onInstalled.addListener(() => {
  setupContextMenus();
});
ext.runtime.onStartup?.addListener(() => {
  setupContextMenus();
});

ext.contextMenus?.onClicked.addListener(async (info, tab) => {
  if (info.menuItemId === "vdm-download-link") {
    const url = info.linkUrl || info.srcUrl;
    if (!url || !url.startsWith("http")) return;
    const res = await sendDownloadToVDM({
      url,
      referer: info.pageUrl || tab?.url,
      userAgent: navigator.userAgent
    });
    if (res.ok) {
      notifyUser("VDM", `Added ${res.data?.filename || "link"}`);
    } else {
      notifyUser("VDM Offline", "Could not reach VDM desktop app. Check pairing/status.");
    }
  } else if (info.menuItemId === "vdm-download-all" && tab?.id != null) {
    ext.tabs.sendMessage(tab.id, { type: "VDM_OPEN_BATCH_MODAL" }, () => {
      void ext.runtime.lastError;
    });
  }
});

// ------------------------------------------------------------------
// 3. Video / Audio Stream Detection via webRequest
// ------------------------------------------------------------------

function getHeader(headers, targetName) {
  const lower = targetName.toLowerCase();
  for (const h of headers || []) {
    if ((h.name || "").toLowerCase() === lower) {
      return h.value || "";
    }
  }
  return "";
}

ext.webRequest?.onHeadersReceived.addListener(
  (details) => {
    if (details.tabId == null || details.tabId < 0) return;
    if (!details.url.startsWith("http://") && !details.url.startsWith("https://")) return;

    const contentType = getHeader(details.responseHeaders, "content-type")
      .split(";")[0]
      .trim()
      .toLowerCase();
    const contentLength = Number(getHeader(details.responseHeaders, "content-length") || "0");
    const extName = extractExtension(details.url);

    const isMediaMime =
      MEDIA_MIME_PREFIXES.some((p) => contentType.startsWith(p)) ||
      (MEDIA_MIME_EXACT.has(contentType) && MEDIA_EXTENSIONS.has(extName));
    const isMediaExt = MEDIA_EXTENSIONS.has(extName);

    if (!isMediaMime && !isMediaExt) return;
    const isPlaylist = extName === "m3u8" || extName === "mpd" || contentType.includes("mpegurl") || contentType.includes("dash");
    if (!isPlaylist && contentLength > 0 && contentLength < 24 * 1024) {
      return;
    }

    const list = mediaByTab.get(details.tabId) || [];
    if (list.some((m) => m.url === details.url)) return;

    const entry = {
      url: details.url,
      mime: contentType || (extName ? `media/${extName}` : "media/stream"),
      size: contentLength > 0 ? contentLength : null,
      filename: extractFilenameFromUrl(details.url),
      referer: details.initiator || details.documentUrl || "",
      timestamp: Date.now()
    };
    list.unshift(entry);
    if (list.length > 25) list.length = 25;
    mediaByTab.set(details.tabId, list);

    ext.tabs.sendMessage(details.tabId, {
      type: "VDM_MEDIA_DETECTED",
      media: list
    }, () => {
      void ext.runtime.lastError;
    });
  },
  { urls: ["http://*/*", "https://*/*"] },
  ["responseHeaders"]
);

ext.tabs.onRemoved.addListener((tabId) => {
  mediaByTab.delete(tabId);
});

ext.tabs.onUpdated.addListener((tabId, changeInfo) => {
  if (changeInfo.status === "loading" && changeInfo.url) {
    mediaByTab.delete(tabId);
  }
});

// ------------------------------------------------------------------
// 4. Popup & Content Script Messaging
// ------------------------------------------------------------------

ext.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  handleRuntimeMessage(msg, sender)
    .then((res) => sendResponse(res))
    .catch((err) => sendResponse({ ok: false, error: String(err) }));
  return true;
});

async function handleRuntimeMessage(msg, sender) {
  const settings = await getSettings();

  if (msg.type === "VDM_GET_STATE") {
    const [activeTab] = await new Promise((resolve) => {
      ext.tabs.query({ active: true, currentWindow: true }, (tabs) => resolve(tabs || []));
    });
    const tabId = activeTab?.id;
    const media = tabId != null ? mediaByTab.get(tabId) || [] : [];

    let status = null;
    if (settings.paired && settings.port && settings.token) {
      try {
        const res = await fetchBridge(settings.port, settings.token, "/status", { timeoutMs: 1000 });
        if (res.ok) status = res.data;
      } catch {
        status = null;
      }
    }
    return { ok: true, settings, media, status };
  }

  if (msg.type === "VDM_PAIR") {
    let port = Number(msg.port || 0);
    let token = String(msg.token || "").trim();
    if (msg.pairingCode) {
      const raw = String(msg.pairingCode).trim();
      const idx = raw.indexOf(":");
      if (idx > 0) {
        port = Number(raw.slice(0, idx).trim());
        token = raw.slice(idx + 1).trim();
      }
    }
    if (!port || port < 1024 || port > 65535 || !token) {
      return { ok: false, error: "Invalid pairing code. Expected '<port>:<token>' from VDM Settings." };
    }

    try {
      const res = await fetchBridge(port, token, "/status", { timeoutMs: 2000 });
      if (!res.ok) {
        return { ok: false, error: res.data?.error || `Authentication failed (HTTP ${res.status})` };
      }
      await storageSet({ port, token, paired: true });
      return { ok: true, status: res.data, port, token };
    } catch {
      return { ok: false, error: `Cannot reach VDM on 127.0.0.1:${port}. Is the desktop app running?` };
    }
  }

  if (msg.type === "VDM_UNPAIR") {
    await storageSet({ paired: false, port: 0, token: "" });
    return { ok: true };
  }

  if (msg.type === "VDM_SAVE_SETTINGS") {
    const next = {
      enabled: msg.enabled !== undefined ? Boolean(msg.enabled) : settings.enabled,
      minFileSizeKB:
        msg.minFileSizeKB !== undefined ? Math.max(0, Number(msg.minFileSizeKB)) : settings.minFileSizeKB,
      interceptUnknownSize:
        msg.interceptUnknownSize !== undefined
          ? Boolean(msg.interceptUnknownSize)
          : settings.interceptUnknownSize,
      fileTypes: Array.isArray(msg.fileTypes) ? msg.fileTypes : settings.fileTypes,
      excludedDomains: Array.isArray(msg.excludedDomains)
        ? msg.excludedDomains
        : settings.excludedDomains
    };
    await storageSet(next);
    return { ok: true, settings: { ...settings, ...next } };
  }

  if (msg.type === "VDM_GET_TAB_MEDIA") {
    const tabId = sender?.tab?.id;
    return { ok: true, media: tabId != null ? mediaByTab.get(tabId) || [] : [] };
  }

  if (msg.type === "VDM_SEND_URL") {
    return await sendDownloadToVDM({
      url: msg.url,
      filename: msg.filename,
      referer: msg.referer || sender?.tab?.url,
      userAgent: navigator.userAgent
    });
  }

  if (msg.type === "VDM_SEND_BATCH") {
    if (!settings.paired || !settings.port || !settings.token) {
      return { ok: false, error: "Extension is not paired with VDM." };
    }
    const rawItems = Array.isArray(msg.items) ? msg.items : [];
    const items = [];
    for (const entry of rawItems) {
      if (!entry?.url) continue;
      const cookies = await getCookieHeader(entry.url);
      items.push({
        url: entry.url,
        filename: entry.filename || undefined,
        referer: entry.referer || sender?.tab?.url,
        cookies: cookies || undefined,
        "user-agent": navigator.userAgent
      });
    }
    if (!items.length) return { ok: false, error: "No valid URLs selected." };
    try {
      const res = await fetchBridge(settings.port, settings.token, "/add-batch", {
        method: "POST",
        body: JSON.stringify({ items, start_now: true }),
        timeoutMs: 4000
      });
      if (res.ok) {
        notifyUser("VDM", `Queued ${res.data?.count || items.length} downloads`);
        return { ok: true, count: res.data?.count || items.length };
      }
      return { ok: false, error: res.data?.error || `HTTP ${res.status}` };
    } catch {
      return { ok: false, error: "VDM desktop app is not running." };
    }
  }

  return { ok: false, error: "Unknown message type" };
}
