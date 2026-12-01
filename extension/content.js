// VDM Connector — Content Script (Floating Media Button & Batch Link Picker)
"use strict";

(() => {
  if (window.__vdmInjected) return;
  window.__vdmInjected = true;

  const ext = globalThis.browser ?? globalThis.chrome;
  let hostEl = null;
  let shadow = null;
  let detectedMedia = [];
  let dismissed = false;

  function ensureShadow() {
    if (shadow) return shadow;
    hostEl = document.createElement("div");
    hostEl.id = "vdm-overlay-root";
    hostEl.style.all = "initial";
    hostEl.style.position = "fixed";
    hostEl.style.zIndex = "2147483647";
    shadow = hostEl.attachShadow({ mode: "open" });

    const style = document.createElement("style");
    style.textContent = `
      .vdl-fab-wrap {
        position: fixed;
        right: 18px;
        bottom: 18px;
        font-family: system-ui, -apple-system, Segoe UI, sans-serif;
        color: #e6edf3;
        z-index: 2147483647;
      }
      .vdl-fab {
        display: flex;
        align-items: center;
        gap: 8px;
        background: #10161d;
        border: 1px solid #39FF14;
        color: #e6edf3;
        padding: 8px 12px;
        border-radius: 999px;
        box-shadow: 0 8px 24px rgba(0, 0, 0, 0.45);
        cursor: pointer;
        font-size: 13px;
        font-weight: 600;
      }
      .vdl-fab:hover {
        background: #16221b;
      }
      .vdl-dot {
        width: 9px;
        height: 9px;
        border-radius: 50%;
        background: #39FF14;
        box-shadow: 0 0 8px #39FF14;
      }
      .vdl-close {
        margin-left: 4px;
        color: #8b949e;
        font-size: 15px;
        line-height: 1;
        cursor: pointer;
      }
      .vdl-close:hover { color: #ffffff; }
      .vdl-popover {
        margin-bottom: 8px;
        width: 310px;
        max-height: 260px;
        overflow-y: auto;
        background: #11171f;
        border: 1px solid #2b3645;
        border-radius: 10px;
        padding: 10px;
        box-shadow: 0 10px 28px rgba(0, 0, 0, 0.55);
      }
      .vdl-pop-title {
        font-size: 12px;
        font-weight: 700;
        color: #39FF14;
        margin-bottom: 8px;
      }
      .vdl-media-row {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 8px;
        padding: 6px 0;
        border-bottom: 1px solid #1e2733;
        font-size: 12px;
      }
      .vdl-media-name {
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
        flex: 1;
      }
      .vdl-btn {
        background: #28b812;
        color: #061006;
        border: none;
        border-radius: 6px;
        padding: 4px 10px;
        font-size: 12px;
        font-weight: 700;
        cursor: pointer;
      }
      .vdl-btn:hover { background: #39FF14; }
      .vdl-modal-bg {
        position: fixed;
        inset: 0;
        background: rgba(8, 12, 17, 0.72);
        display: flex;
        align-items: center;
        justify-content: center;
        font-family: system-ui, -apple-system, Segoe UI, sans-serif;
      }
      .vdl-modal {
        width: min(640px, 92vw);
        max-height: 80vh;
        background: #11171f;
        color: #e6edf3;
        border: 1px solid #39FF14;
        border-radius: 12px;
        padding: 16px;
        display: flex;
        flex-direction: column;
        gap: 10px;
      }
      .vdl-modal-head {
        display: flex;
        justify-content: space-between;
        align-items: center;
        font-weight: 700;
        color: #39FF14;
      }
      .vdl-filter-input {
        width: 100%;
        box-sizing: border-box;
        padding: 7px 10px;
        background: #0b1016;
        border: 1px solid #2b3645;
        border-radius: 6px;
        color: #e6edf3;
      }
      .vdl-link-list {
        overflow-y: auto;
        max-height: 45vh;
        border: 1px solid #222b38;
        border-radius: 8px;
        padding: 6px;
      }
      .vdl-link-item {
        display: flex;
        align-items: center;
        gap: 8px;
        padding: 4px 6px;
        font-size: 12px;
      }
      .vdl-link-url {
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
      }
      .vdl-modal-foot {
        display: flex;
        justify-content: flex-end;
        gap: 8px;
      }
      .vdl-btn-sec {
        background: #1c2530;
        color: #e6edf3;
        border: 1px solid #2e3b4c;
        border-radius: 6px;
        padding: 6px 12px;
        cursor: pointer;
      }
    `;
    shadow.appendChild(style);
    document.documentElement.appendChild(hostEl);
    return shadow;
  }

  function collectDomMedia() {
    const urls = new Set(detectedMedia.map((m) => m.url));
    const found = [...detectedMedia];
    document.querySelectorAll("video, audio, source").forEach((el) => {
      const src = el.currentSrc || el.getAttribute("src") || "";
      if (src.startsWith("http") && !urls.has(src)) {
        urls.add(src);
        found.push({
          url: src,
          mime: el.tagName.toLowerCase(),
          filename: src.split("?")[0].split("/").pop() || "media"
        });
      }
    });
    return found;
  }

  function renderFloatingButton() {
    if (dismissed) return;
    const items = collectDomMedia();
    if (!items.length) return;

    const root = ensureShadow();
    let wrap = root.querySelector(".vdl-fab-wrap");
    if (!wrap) {
      wrap = document.createElement("div");
      wrap.className = "vdl-fab-wrap";
      root.appendChild(wrap);
    }

    wrap.innerHTML = "";
    const popover = document.createElement("div");
    popover.className = "vdl-popover";
    popover.style.display = "none";

    const title = document.createElement("div");
    title.className = "vdl-pop-title";
    title.textContent = `Detected Media (${items.length})`;
    popover.appendChild(title);

    items.slice(0, 10).forEach((m) => {
      const row = document.createElement("div");
      row.className = "vdl-media-row";
      const name = document.createElement("span");
      name.className = "vdl-media-name";
      name.textContent = m.filename || m.url;
      name.title = m.url;
      const dlBtn = document.createElement("button");
      dlBtn.className = "vdl-btn";
      dlBtn.textContent = "Get";
      dlBtn.onclick = () => {
        dlBtn.textContent = "...";
        ext.runtime.sendMessage(
          { type: "VDM_SEND_URL", url: m.url, filename: m.filename, referer: location.href },
          (res) => {
            dlBtn.textContent = res?.ok ? "Sent" : "Offline";
          }
        );
      };
      row.appendChild(name);
      row.appendChild(dlBtn);
      popover.appendChild(row);
    });

    const fab = document.createElement("div");
    fab.className = "vdl-fab";
    fab.innerHTML = `<span class="vdl-dot"></span><span>Download with VDM (${items.length})</span>`;
    const close = document.createElement("span");
    close.className = "vdl-close";
    close.textContent = "×";
    close.title = "Hide";
    close.onclick = (e) => {
      e.stopPropagation();
      dismissed = true;
      wrap.remove();
    };
    fab.appendChild(close);

    fab.onclick = () => {
      if (items.length === 1) {
        ext.runtime.sendMessage(
          { type: "VDM_SEND_URL", url: items[0].url, filename: items[0].filename, referer: location.href },
          (res) => {
            fab.querySelector("span:nth-child(2)").textContent = res?.ok
              ? "Sent to VDM!"
              : "App offline";
          }
        );
      } else {
        popover.style.display = popover.style.display === "none" ? "block" : "none";
      }
    };

    wrap.appendChild(popover);
    wrap.appendChild(fab);
  }

  function openBatchModal() {
    const seen = new Set();
    const links = [];
    document.querySelectorAll("a[href], video[src], audio[src], source[src]").forEach((el) => {
      const url = el.href || el.src || el.getAttribute("src") || "";
      if (!url.startsWith("http://") && !url.startsWith("https://")) return;
      if (seen.has(url)) return;
      seen.add(url);
      links.push({ url, text: (el.textContent || "").trim() || url.split("/").pop() || url });
    });

    const root = ensureShadow();
    const existing = root.querySelector(".vdl-modal-bg");
    if (existing) existing.remove();

    const bg = document.createElement("div");
    bg.className = "vdl-modal-bg";
    const modal = document.createElement("div");
    modal.className = "vdl-modal";

    const head = document.createElement("div");
    head.className = "vdl-modal-head";
    head.innerHTML = `<span>VDM — Download Links (${links.length})</span>`;
    const closeBtn = document.createElement("button");
    closeBtn.className = "vdl-btn-sec";
    closeBtn.textContent = "Close";
    closeBtn.onclick = () => bg.remove();
    head.appendChild(closeBtn);

    const filterInput = document.createElement("input");
    filterInput.className = "vdl-filter-input";
    filterInput.placeholder = "Filter by extension or keyword (e.g. .zip, .pdf, .mp4)...";

    const listEl = document.createElement("div");
    listEl.className = "vdl-link-list";

    function renderLinks(query) {
      const q = (query || "").toLowerCase().trim();
      listEl.innerHTML = "";
      links
        .filter((l) => !q || l.url.toLowerCase().includes(q) || l.text.toLowerCase().includes(q))
        .forEach((l) => {
          const row = document.createElement("label");
          row.className = "vdl-link-item";
          const cb = document.createElement("input");
          cb.type = "checkbox";
          cb.checked = true;
          cb.dataset.url = l.url;
          const span = document.createElement("span");
          span.className = "vdl-link-url";
          span.textContent = l.url;
          span.title = l.url;
          row.appendChild(cb);
          row.appendChild(span);
          listEl.appendChild(row);
        });
    }

    filterInput.oninput = () => renderLinks(filterInput.value);
    renderLinks("");

    const foot = document.createElement("div");
    foot.className = "vdl-modal-foot";
    const toggleAllBtn = document.createElement("button");
    toggleAllBtn.className = "vdl-btn-sec";
    toggleAllBtn.textContent = "Toggle All";
    toggleAllBtn.onclick = () => {
      const cbs = [...listEl.querySelectorAll('input[type="checkbox"]')];
      const allChecked = cbs.every((c) => c.checked);
      cbs.forEach((c) => { c.checked = !allChecked; });
    };

    const sendBtn = document.createElement("button");
    sendBtn.className = "vdl-btn";
    sendBtn.textContent = "Download Selected";
    sendBtn.onclick = () => {
      const selected = [...listEl.querySelectorAll('input[type="checkbox"]:checked')].map((c) => ({
        url: c.dataset.url,
        referer: location.href
      }));
      if (!selected.length) return;
      sendBtn.textContent = "Sending...";
      ext.runtime.sendMessage({ type: "VDM_SEND_BATCH", items: selected }, (res) => {
        if (res?.ok) {
          bg.remove();
        } else {
          sendBtn.textContent = res?.error || "Failed";
        }
      });
    };

    foot.appendChild(toggleAllBtn);
    foot.appendChild(sendBtn);

    modal.appendChild(head);
    modal.appendChild(filterInput);
    modal.appendChild(listEl);
    modal.appendChild(foot);
    bg.appendChild(modal);
    root.appendChild(bg);
  }

  ext.runtime.onMessage.addListener((msg) => {
    if (msg.type === "VDM_MEDIA_DETECTED") {
      detectedMedia = Array.isArray(msg.media) ? msg.media : [];
      renderFloatingButton();
    } else if (msg.type === "VDM_OPEN_BATCH_MODAL") {
      openBatchModal();
    }
  });

  // Initial check on load for already-captured streams or DOM media elements
  ext.runtime.sendMessage({ type: "VDM_GET_TAB_MEDIA" }, (res) => {
    void ext.runtime.lastError;
    if (res?.media?.length) {
      detectedMedia = res.media;
    }
    renderFloatingButton();
  });
})();
