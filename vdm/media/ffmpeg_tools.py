"""FFmpeg and FFprobe discovery preferring the bundled `bin/` directory first."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


def get_bundled_bin_dirs() -> list[Path]:
    """Return candidate directories where bundled `bin/` executables may reside."""
    candidates: list[Path] = []

    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "bin")
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir / "bin")
        candidates.append(exe_dir / "_internal" / "bin")

    # Source tree layout: <repo>/vdm/media/ffmpeg_tools.py -> <repo>/bin
    repo_root = Path(__file__).resolve().parents[2]
    candidates.append(repo_root / "bin")

    # Deduplicate while preserving order
    unique: list[Path] = []
    seen: set[Path] = set()
    for p in candidates:
        if p not in seen:
            seen.add(p)
            unique.append(p)
    return unique


def _find_tool(tool_name: str) -> str | None:
    exe_name = f"{tool_name}.exe" if sys.platform == "win32" else tool_name

    # 1. Bundled bin/ folder first
    for bin_dir in get_bundled_bin_dirs():
        candidate = bin_dir / exe_name
        if candidate.is_file():
            return str(candidate)

    # 2. System PATH fallback
    on_path = shutil.which(tool_name)
    if on_path:
        return on_path

    # 3. Windows WinGet fallback
    if sys.platform == "win32":
        local_app = Path(os.environ.get("LOCALAPPDATA", ""))
        winget_root = local_app / "Microsoft" / "WinGet" / "Packages"
        if winget_root.exists():
            for found in winget_root.rglob(exe_name):
                if found.is_file():
                    return str(found)

    return None


def find_ffmpeg_executable() -> str | None:
    """Locate `ffmpeg` checking bundled `bin/` first, then system `PATH`."""
    return _find_tool("ffmpeg")


def find_ffprobe_executable() -> str | None:
    """Locate `ffprobe` checking bundled `bin/` first, then system `PATH`."""
    return _find_tool("ffprobe")


def get_ffmpeg_status() -> tuple[str | None, str | None, str]:
    """Return `(ffmpeg_path, ffprobe_path, human_status_summary)`."""
    ff = find_ffmpeg_executable()
    fp = find_ffprobe_executable()
    if ff and fp:
        src = "bundled bin/" if any(Path(ff).parent == d for d in get_bundled_bin_dirs()) else "system PATH"
        return ff, fp, f"Ready ({src})"
    missing = []
    if not ff:
        missing.append("ffmpeg")
    if not fp:
        missing.append("ffprobe")
    return ff, fp, f"Missing: {', '.join(missing)}"


def require_ffmpeg_tools() -> tuple[str, str]:
    """Return `(ffmpeg_path, ffprobe_path)` or raise a clear error if either is missing."""
    ff = find_ffmpeg_executable()
    fp = find_ffprobe_executable()
    missing: list[str] = []
    if not ff:
        missing.append("ffmpeg.exe" if sys.platform == "win32" else "ffmpeg")
    if not fp:
        missing.append("ffprobe.exe" if sys.platform == "win32" else "ffprobe")
    if missing:
        raise RuntimeError(
            f"Required media tool(s) not found ({', '.join(missing)}). "
            "Place ffmpeg.exe and ffprobe.exe in the application's bin/ folder or add them to system PATH."
        )
    assert ff and fp
    return ff, fp
