# Changelog

All notable changes to **VDM** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - 2026-12-01

### Added
- **Segmented Async Engine (`vdm.core`):** Parallel HTTP Range downloading (1–32 segments), dynamic segment splitting, single-stream fallback, pre-allocated `.part` random-access writes, exponential backoff retries, global & per-download token-bucket speed limiters, and MD5/SHA-256 checksum verification.
- **SQLite Persistence (`vdm.db`):** WAL-mode SQLite persistence with schema migrations and 1-second segment progress checkpointing for pause/resume across restarts.
- **PySide6 Desktop GUI (`vdm.gui`):** Dark & light themes with `#39FF14` neon-green accents, category sidebar, sortable download table with custom progress bars, Add URL dialog with auto-probing, live per-segment details visualizer, Scheduler dialog, Settings dialog, and system tray notifications.
- **Local Extension Bridge & MV3 Extension (`vdm.server`, `extension/`):** `127.0.0.1`-only HTTP bridge with random port and 256-bit random token pairing, plus Chrome/Edge/Brave/Firefox MV3 extension with download interception, offline fallback, context menus, `webRequest` media detection, floating page button, and optional Native Messaging host.
- **Media, Security & Power Features:** `yt-dlp` video/playlist probing & `ffmpeg` merging, AES-128 HLS (`.m3u8`) downloader, batch URL / `.txt` import, OS-keyring Site Login Manager, HTTP/SOCKS5 proxy support, post-download virus-scan hook, clipboard download offer, rotating file logging with Copy Debug Info, and GitHub Releases update checker.
- **Packaging & CI:** Original SVG + multi-resolution ICO icons, PyInstaller spec, Inno Setup installer script, and GitHub Actions Windows release workflow.
