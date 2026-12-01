<p align="center">
  <img src="assets/vdm.svg" alt="VDM Logo" width="96" height="96" />
</p>

# VDM

**VDM** is a free, open-source, high-speed segmented download manager for Windows (and cross-platform Python) paired with a Manifest V3 browser extension for Chrome, Edge, Brave, and Firefox.

> 100% free and open-source under the [MIT License](LICENSE). No ads, no paid tiers, no license keys, no telemetry.

---

## Features

- **High-Speed Segmented Downloads:** Splits files into 1–32 parallel HTTP `Range` connections with dynamic tail splitting so idle connections help finish remaining chunks faster.
- **Resilient Pause & Resume:** Saves segment offsets, ETags, and `Last-Modified` validators to SQLite every second so downloads resume seamlessly across pauses, network drops, and app restarts.
- **Smart Fallbacks & Error Recovery:** Automatically falls back to single-connection streaming when servers lack `Range` support, follows redirects, detects filenames from `Content-Disposition`, retries transient failures with exponential backoff (respecting `Retry-After`), checks free disk space, and verifies optional MD5 / SHA-256 checksums.
- **Modern PySide6 Desktop GUI:** Responsive dark theme (with optional light theme), category & status sidebar, sortable transfer table, live per-segment progress visualizer, speed limiter, scheduled queue windows, clipboard monitor offer, and system tray notifications.
- **Video, Playlist & HLS (`.m3u8`) Support:** Integrates `yt-dlp` for quality/format selection and `ffmpeg` audio+video merging, plus a built-in concurrent HLS `.m3u8` downloader with AES-128 decryption.
- **Batch & Site Credentials:** Paste bulk URLs or import `.txt` lists, route traffic through HTTP/HTTPS/SOCKS5 proxies, store website logins securely in the OS keyring, run an optional post-download antivirus scan hook, and check GitHub Releases for updates.
- **Browser Extension (MV3):** Intercepts downloads (with cookies, `Referer`, and `User-Agent`), falls back to native browser downloads if the desktop app is closed, adds right-click context menus (*Download with VDM*, *Download all links on page*), and detects streaming media with a floating download button.

---

## Screenshots

> Add captured screenshots to `docs/screenshots/` when publishing a release.

| View | Preview |
| :--- | :--- |
| **Main Window (Dark Theme)** | `docs/screenshots/main-window.png` — Sidebar filters, sortable progress table, status bar |
| **Segment Visualizer** | `docs/screenshots/segment-details.png` — Live byte-range segment map & per-connection breakdown |
| **Browser Extension Popup** | `docs/screenshots/extension-popup.png` — Pairing code status, interception toggle, detected media |

---

## Installation

### Windows Installer / Portable Build
1. Download `VDM-Setup-<version>.exe` (or `VDM-portable-win64.zip`) from the **Releases** page.
2. Run the installer (no administrator privileges required unless installing system-wide).
3. *(Optional)* Install **FFmpeg** on your `PATH` (e.g. `winget install Gyan.FFmpeg`) for merging high-resolution video+audio streams and remuxing HLS `.mp4` output.

### Build & Run From Source

1. Ensure **Python 3.11+** is installed.
2. Clone the repository and create a virtual environment:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements-dev.txt
   ```
3. Launch the desktop GUI:
   ```powershell
   python -m vdm
   ```
4. Or use the CLI directly:
   ```powershell
   python -m vdm.cli "https://example.com/file.zip" --segments 8
   ```

---

## Browser Extension Setup (Chrome / Edge / Brave / Firefox)

1. Start the VDM desktop app (`python -m vdm` or `VDM.exe`).
2. Open **Settings → Extension & Updates → Browser Extension Pairing** and click **Copy Code** (`<port>:<token>`).
3. Load the Manifest V3 extension from the `extension/` folder:
   - **Chrome / Edge / Brave:** Open `chrome://extensions` (or `edge://extensions`), enable **Developer mode**, click **Load unpacked**, and select the `extension/` directory.
   - **Firefox:** Open `about:debugging#/runtime/this-firefox`, click **Load Temporary Add-on...**, and select `extension/manifest.json`.
4. Click the **VDM** toolbar icon, paste the pairing code, and click **Pair & Connect**.

### Optional Upgrade Path: Native Messaging

By default, the extension communicates over `http://127.0.0.1:<port>` authenticated by a per-install random token. For zero-config discovery, VDM includes an optional Native Messaging host at [native_host.py](vdm/server/native_host.py) (`python -m vdm.server.native_host`):

1. Create `com.vdm.host.json`:
   ```json
   {
     "name": "com.vdm.host",
     "description": "VDM Native Messaging Host",
     "path": "C:\\Path\\To\\vdm-native-host.bat",
     "type": "stdio",
     "allowed_origins": ["chrome-extension://<YOUR_EXTENSION_ID>/"]
   }
   ```
   *(For Firefox, replace `"allowed_origins"` with `"allowed_extensions": ["vdm@vdm.org"]`.)*
2. Have `vdm-native-host.bat` run `@echo off` + `python -m vdm.server.native_host`.
3. Register the manifest JSON path in Windows Registry under `HKCU\Software\Google\Chrome\NativeMessagingHosts\com.vdm.host` (or `Mozilla\NativeMessagingHosts\com.vdm.host`).

---

## Building the Windows `.exe` & Installer Locally

```powershell
# 1. Install dev/build tools
pip install -r requirements-dev.txt

# 2. Build portable folder (dist/VDM/VDM.exe)
pyinstaller --clean --noconfirm packaging/vdm.spec

# 3. Build Windows setup executable (requires Inno Setup 6)
& "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" packaging/vdm.iss
```

---

## Running Tests

```powershell
python -m unittest discover -s vdm/tests -v
```

---

## FAQ

- **What happens if I close VDM while browsing?**
  The browser extension detects that `127.0.0.1:<port>` is unreachable and automatically resumes your normal browser download instead of cancelling it.
- **Where are downloads, settings, and logs stored?**
  Per-user app data (`%LOCALAPPDATA%\VDM\vdm.db` and `logs\vdm.log` on Windows; `~/.local/share/vdm/` on Linux). Use **Settings → Extension & Updates → Copy Debug Info** for quick troubleshooting.
- **How are site login passwords stored?**
  Only domains and usernames are indexed in SQLite; passwords are stored in your operating system's credential manager via `keyring`.
- **Does a server without `Range` support still work?**
  Yes. VDM automatically falls back to a single-stream connection.

---

## Contributing & License

Contributions are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md).  
Released under the [MIT License](LICENSE).
