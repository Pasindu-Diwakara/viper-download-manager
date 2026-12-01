# VDM — Architecture & Implementation Plan

## 1. High-Level Architecture

VDM separates the user interface, network engine, persistence layer, and browser bridge into decoupled modules so the GUI never stalls and downloads survive restarts.

```text
+--------------------+        JSON / HTTP (127.0.0.1)       +---------------------+
| Browser Extension  |  <---------------------------------->  | vdm.server      |
| (MV3 JS, Token)    |        X-VDM-Token header            | (aiohttp.web)       |
+--------------------+                                        +----------+----------+
                                                                         |
                                                                         v
+--------------------+    Qt Signals / Thread-safe Queue     +---------------------+
| vdm.gui        |  <---------------------------------->  | vdm.core        |
| (PySide6 MainLoop) |    Commands (Add/Pause/Resume/Stop)    | (Dedicated asyncio  |
+--------------------+                                        |  Engine Thread)     |
                                                              +----+----------+-----+
                                                                   |          |
                                                                   v          v
                                                           +------------+  +------------+
                                                           | vdm.db |  | vdm.   |
                                                           | (SQLite)   |  | media      |
                                                           +------------+  | (yt-dlp)   |
                                                                           +------------+
```

### Key Design Decisions

1. **Thread Isolation (`GUI` vs `Engine`):**
   - PySide6 owns the main OS thread.
   - `DownloadEngine` owns a dedicated background thread running an `asyncio` event loop.
   - GUI -> Engine commands are dispatched via `asyncio.run_coroutine_threadsafe`.
   - Engine -> GUI progress/status snapshots are emitted at a throttled cadence (e.g., ~10 Hz) via thread-safe Qt signals or a callback bridge.

2. **Segmented Downloading & Safe Disk I/O:**
   - Pre-flight `HEAD` (with `GET Range: bytes=0-0` fallback) inspects `Content-Length`, `Accept-Ranges`, `ETag`, `Last-Modified`, `Content-Disposition`, and final redirected URL.
   - If `Accept-Ranges: bytes` and size > threshold (e.g., 512 KB), the file is split into $N$ configurable segments (default 8) downloaded concurrently into a `.part` staging file using explicit offsets.
   - If the server does not support `Range` requests, VDM transparently falls back to a single-stream download without failing.
   - Completed downloads are atomically renamed (`.part` -> final unique filename).

3. **Persistence & Crash-Safe Resume (`vdm.db`):**
   - SQLite in WAL mode stores `downloads`, `segments`, `settings`, and `schema_migrations`.
   - Each segment persists `start_byte`, `end_byte`, `downloaded_bytes`, and `status`.
   - On resume after pause or restart, VDM validates `ETag` / `Last-Modified` against the server; if unchanged, each incomplete segment resumes from `start_byte + downloaded_bytes`.

4. **Error Handling Strategy:**
   - **Network drops / timeouts:** Exponential backoff with jitter and per-segment retries.
   - **HTTP 429 / 503:** Respect `Retry-After` header where present; back off gracefully.
   - **HTTP 403 / 401:** Surface clear actionable error (e.g., expired signed URL; allow refreshing URL while keeping partial progress if validator matches).
   - **Disk full (`ENOSPC`):** Pre-flight free-space check plus catch `OSError` during write, pause task cleanly, and notify user.
   - **Duplicate filenames:** Auto-resolve collisions (`file (1).ext`, `file (2).ext`) or honor user preference.

5. **Local Extension Bridge (`vdm.server`):**
   - `aiohttp.web` server bound strictly to `127.0.0.1` on a configurable local port (default `17845`).
   - Generates a cryptographically random 256-bit auth token (`secrets.token_urlsafe(32)`) on first run and stores it in local app config/DB.
   - Requires `X-VDM-Token` on all mutating endpoints and validates strict localhost `Origin` / CORS rules.

---

## 2. Phased Implementation Roadmap & Task List

- [x] **Phase 0: Foundation & Project Scaffolding**
  - Directory layout, `requirements.txt`, `README.md`, `LICENSE` (MIT), architecture plan.
- [x] **Phase 1: Utilities, SQLite Database & Core Download Engine**
  - `utils/`: structured logging, cross-platform app data paths, filename sanitizer & collision resolver, file category classifier.
  - `db/`: SQLite schema + migration runner, async repository for downloads, segments, and settings.
  - `core/`: `DownloadEngine`, `SegmentManager`, resume validation, token-bucket `SpeedLimiter`, retry policy, single-stream fallback, checksum verification, CLI (`python -m vdm.cli`), and unit + local HTTP integration tests.
- [x] **Phase 2: PySide6 Desktop GUI**
  - Dark & light QSS themes (`#39FF14` neon-green accent) and original SVG icons (`vdm/gui/themes`, `vdm/gui/icons`).
  - Main window: sidebar (status filters + categories), toolbar, sortable download table with custom-painted progress delegate, bottom status bar, right-click context menu, clipboard monitor, and system tray with notifications.
  - Dialogs: Add URL (async probe, headers/auth/checksum, Start Now / Add to Queue), Download Details (live segment map + per-segment table), Settings, and Scheduler.
  - Non-blocking `EngineBridge` running `DownloadEngine` on a dedicated `asyncio` thread.
- [x] **Phase 3: Local Bridge Server & Browser Extension (MV3)**
  - `server/`: `127.0.0.1` HTTP API (`POST /add`, `POST /add-batch`, `GET /status`) on a random persisted port with 256-bit random token auth, strict origin/loopback checks, plus `native_host.py` optional Native Messaging upgrade path.
  - `extension/`: `manifest.json` (MV3, Chromium & Firefox compatible), `background.js` (download interception with offline browser fallback, context menus, `webRequest` media detection), `content.js` (Shadow DOM floating media button & batch link picker), and `popup.html/js/css` (pairing screen, toggle, detected media, filters).
- [x] **Phase 4: Media Extraction (`yt-dlp`), Scheduler & Advanced Features**
  - `media/`: `yt-dlp` async format/playlist probing & `ffmpeg` merging, plus AES-128 encrypted HLS (`.m3u8`) downloader.
  - `utils/credentials.py`: OS-keyring Site Login Manager with automatic Basic Auth lookup.
  - `utils/updater.py`: GitHub Releases API update checker.
  - `core/post_process.py`: configurable post-download virus-scan command hook.
  - `core/engine.py`: HTTP/HTTPS & SOCKS4/SOCKS5 proxy support (`aiohttp-socks`), concurrency scheduling.
  - `gui/`: Batch download dialog (`.txt` import), Video/HLS dialog, Site Logins dialog, and clipboard download offer prompt.
- [x] **Phase 5: Windows Packaging, Stress Polish & Release**
  - `packaging/vdm.spec` (PyInstaller) and `packaging/vdm.iss` (Inno Setup installer).
  - `assets/vdm.svg` + `assets/vdm.ico` multi-resolution app icon.
  - `.github/workflows/release-windows.yml` GitHub Actions Windows release workflow.
  - `CONTRIBUTING.md`, `CHANGELOG.md`, full `README.md`, rotating log diagnostics (`Copy Debug Info`), table/chunk optimizations, and stress/drop tests.
