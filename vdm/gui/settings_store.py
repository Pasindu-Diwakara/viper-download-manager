"""Persistent application settings and Windows startup registration helper."""

from __future__ import annotations

import json
import sys
from dataclasses import asdict, dataclass

from vdm.db.repository import Database
from vdm.utils.paths import get_default_downloads_dir


@dataclass(slots=True)
class AppSettings:
    """User-configurable VDM application preferences."""

    default_download_dir: str = ""
    max_concurrent_downloads: int = 4
    default_segments: int = 8
    global_speed_limit_kbps: int = 0
    proxy_url: str = ""
    theme: str = "viper_green"
    follow_windows_theme: bool = False
    start_with_windows: bool = False
    clipboard_monitor: bool = False
    notifications_enabled: bool = True
    minimize_to_tray: bool = True
    start_minimized: bool = False
    scheduler_enabled: bool = False
    scheduler_start_time: str = "00:00"
    scheduler_stop_time: str = "06:00"
    virus_scan_enabled: bool = False
    virus_scan_command: str = ""
    github_repo: str = "vdm/vdm"
    default_video_quality: str = "Best available"
    default_audio_format: str = "mp3"
    default_video_dir: str = ""
    default_music_dir: str = ""
    check_ytdlp_on_startup: bool = False

    def normalized(self) -> AppSettings:
        """Return a copy with bounded numeric values and resolved default paths."""
        dest = self.default_download_dir.strip() or str(get_default_downloads_dir())
        raw_theme = self.theme.strip().lower()
        if raw_theme in ("", "dark"):
            theme = "viper_green"
        elif raw_theme == "light":
            theme = "sahara_horned_viper"
        else:
            theme = self.theme.strip()
        raw_repo = self.github_repo.strip()
        repo = "vdm/vdm" if raw_repo in ("", "viperdl/viperdl") else raw_repo
        return AppSettings(
            default_download_dir=dest,
            max_concurrent_downloads=max(1, min(16, int(self.max_concurrent_downloads))),
            default_segments=max(1, min(32, int(self.default_segments))),
            global_speed_limit_kbps=max(0, int(self.global_speed_limit_kbps)),
            proxy_url=self.proxy_url.strip(),
            theme=theme,
            follow_windows_theme=bool(self.follow_windows_theme),
            start_with_windows=bool(self.start_with_windows),
            clipboard_monitor=bool(self.clipboard_monitor),
            notifications_enabled=bool(self.notifications_enabled),
            minimize_to_tray=bool(self.minimize_to_tray),
            start_minimized=bool(self.start_minimized),
            scheduler_enabled=bool(self.scheduler_enabled),
            scheduler_start_time=self.scheduler_start_time or "00:00",
            scheduler_stop_time=self.scheduler_stop_time or "06:00",
            virus_scan_enabled=bool(self.virus_scan_enabled),
            virus_scan_command=self.virus_scan_command.strip(),
            github_repo=repo,
            default_video_quality=self.default_video_quality.strip() or "Best available",
            default_audio_format=(self.default_audio_format.strip().lower() or "mp3"),
            default_video_dir=self.default_video_dir.strip(),
            default_music_dir=self.default_music_dir.strip(),
            check_ytdlp_on_startup=bool(self.check_ytdlp_on_startup),
        )


SETTINGS_DB_KEY = "app_settings_v1"
_WIN_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_WIN_APP_NAME = "VDM"
_LEGACY_WIN_APP_NAME = "ViperDL"


async def load_app_settings(db: Database) -> AppSettings:
    """Load `AppSettings` from SQLite, returning normalized defaults if unset."""
    raw = await db.get_setting(SETTINGS_DB_KEY)
    if not raw:
        return AppSettings().normalized()
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            return AppSettings().normalized()
        defaults = AppSettings()
        for key in asdict(defaults):
            if key in data:
                setattr(defaults, key, data[key])
        return defaults.normalized()
    except (json.JSONDecodeError, TypeError, ValueError):
        return AppSettings().normalized()


async def save_app_settings(db: Database, settings: AppSettings) -> AppSettings:
    """Persist `AppSettings` to SQLite and apply OS startup registration."""
    clean = settings.normalized()
    await db.set_setting(SETTINGS_DB_KEY, json.dumps(asdict(clean)))
    return clean


def set_windows_autostart(enabled: bool) -> bool:
    """Register or unregister VDM in HKCU Run key on Windows.

    Returns True on success (or non-Windows no-op), False if registry access fails.
    """
    if sys.platform != "win32":
        return True
    try:
        import winreg

        if getattr(sys, "frozen", False):
            command = f'"{sys.executable}"'
        else:
            command = f'"{sys.executable}" -m vdm'

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            _WIN_RUN_KEY,
            0,
            winreg.KEY_SET_VALUE,
        ) as key:
            if enabled:
                winreg.SetValueEx(key, _WIN_APP_NAME, 0, winreg.REG_SZ, command)
            else:
                try:
                    winreg.DeleteValue(key, _WIN_APP_NAME)
                except FileNotFoundError:
                    pass
            try:
                winreg.DeleteValue(key, _LEGACY_WIN_APP_NAME)
            except FileNotFoundError:
                pass
        return True
    except OSError:
        return False
