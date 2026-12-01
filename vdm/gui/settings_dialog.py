"""Settings dialog for VDM preferences, security hooks, extension pairing, and updates."""

from __future__ import annotations

import sys
from typing import Callable

from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from vdm import __version__
from vdm.gui.settings_store import AppSettings
from vdm.media.ffmpeg_tools import get_ffmpeg_status
from vdm.media.ytdlp_client import SUPPORTED_AUDIO_FORMATS
from vdm.media.ytdlp_updater import get_ytdlp_version
from vdm.utils.logging import collect_debug_info, get_log_file_path

DEFAULT_VIDEO_QUALITIES = [
    "Best available",
    "2160p (4K)",
    "1440p (2K)",
    "1080p",
    "720p",
    "480p",
    "360p",
]


class SettingsDialog(QDialog):
    """Tabbed preferences dialog covering engine, media, security hooks, extension, and updates."""

    def __init__(
        self,
        current: AppSettings,
        bridge_port: int = 0,
        bridge_token: str = "",
        on_regenerate_token: Callable[[], None] | None = None,
        on_open_site_logins: Callable[[], None] | None = None,
        on_check_updates: Callable[[str], None] | None = None,
        on_update_ytdlp: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("VDM Settings")
        self.setMinimumWidth(580)
        self._current = current
        self._bridge_port = bridge_port
        self._bridge_token = bridge_token
        self._on_regenerate_token = on_regenerate_token
        self._on_open_site_logins = on_open_site_logins
        self._on_check_updates = on_check_updates
        self._on_update_ytdlp = on_update_ytdlp
        self.saved_settings: AppSettings | None = None
        self._build_ui(current)

    def _build_ui(self, s: AppSettings) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(12)

        tabs = QTabWidget()
        root.addWidget(tabs)

        # --- Tab 1: General & Network ---
        gen_tab = QWidget()
        gen_layout = QVBoxLayout(gen_tab)

        dl_box = QGroupBox("Downloads & Performance")
        dl_form = QFormLayout(dl_box)

        dir_row = QHBoxLayout()
        self.dir_edit = QLineEdit(s.default_download_dir)
        browse_btn = QPushButton("Browse...")
        browse_btn.clicked.connect(self._browse_dir)
        dir_row.addWidget(self.dir_edit, 1)
        dir_row.addWidget(browse_btn)
        dl_form.addRow("Default Folder:", dir_row)

        self.max_concurrent_spin = QSpinBox()
        self.max_concurrent_spin.setRange(1, 16)
        self.max_concurrent_spin.setValue(s.max_concurrent_downloads)
        dl_form.addRow("Max Concurrent Downloads:", self.max_concurrent_spin)

        self.segments_spin = QSpinBox()
        self.segments_spin.setRange(1, 32)
        self.segments_spin.setValue(s.default_segments)
        dl_form.addRow("Default Segments:", self.segments_spin)

        self.speed_spin = QSpinBox()
        self.speed_spin.setRange(0, 10_000_000)
        self.speed_spin.setSuffix(" KB/s (0 = unlimited)")
        self.speed_spin.setValue(s.global_speed_limit_kbps)
        dl_form.addRow("Global Speed Limit:", self.speed_spin)

        self.proxy_edit = QLineEdit(s.proxy_url)
        self.proxy_edit.setPlaceholderText("Optional: http://127.0.0.1:8080 or socks5://127.0.0.1:1080")
        dl_form.addRow("Proxy (HTTP/SOCKS5):", self.proxy_edit)
        gen_layout.addWidget(dl_box)

        ui_box = QGroupBox("Appearance & Integration")
        ui_form = QFormLayout(ui_box)

        self.theme_combo = QComboBox()
        self.theme_combo.addItems(["Dark", "Light"])
        self.theme_combo.setCurrentText("Light" if s.theme == "light" else "Dark")
        ui_form.addRow("Theme:", self.theme_combo)

        self.startup_check = QCheckBox("Start VDM with Windows")
        self.startup_check.setChecked(s.start_with_windows)
        ui_form.addRow("", self.startup_check)

        self.clipboard_check = QCheckBox("Monitor clipboard and offer to download copied links")
        self.clipboard_check.setChecked(s.clipboard_monitor)
        ui_form.addRow("", self.clipboard_check)

        self.notifications_check = QCheckBox("Show desktop notification when download finishes")
        self.notifications_check.setChecked(s.notifications_enabled)
        ui_form.addRow("", self.notifications_check)

        self.tray_check = QCheckBox("Minimize to system tray when closed")
        self.tray_check.setChecked(s.minimize_to_tray)
        ui_form.addRow("", self.tray_check)

        self.start_min_check = QCheckBox("Start minimized to system tray")
        self.start_min_check.setChecked(s.start_minimized)
        ui_form.addRow("", self.start_min_check)

        gen_layout.addWidget(ui_box)
        tabs.addTab(gen_tab, "General & Proxy")

        # --- Tab 2: Security, Credentials & Hooks ---
        sec_tab = QWidget()
        sec_layout = QVBoxLayout(sec_tab)

        login_box = QGroupBox("Site Login Manager (OS Keyring)")
        login_layout = QHBoxLayout(login_box)
        login_info = QLabel("Manage saved website credentials stored in your OS keyring.")
        login_info.setWordWrap(True)
        login_btn = QPushButton("Manage Site Logins...")
        login_btn.setEnabled(self._on_open_site_logins is not None)
        login_btn.clicked.connect(self._handle_site_logins)
        login_layout.addWidget(login_info, 1)
        login_layout.addWidget(login_btn)
        sec_layout.addWidget(login_box)

        scan_box = QGroupBox("Auto Virus-Scan / Post-Download Hook")
        scan_form = QFormLayout(scan_box)
        self.scan_check = QCheckBox("Run command automatically after each download completes")
        self.scan_check.setChecked(s.virus_scan_enabled)
        scan_form.addRow("", self.scan_check)

        self.scan_cmd_edit = QLineEdit(s.virus_scan_command)
        self.scan_cmd_edit.setPlaceholderText('e.g. "C:\\Program Files\\Windows Defender\\MpCmdRun.exe" -Scan -ScanType 3 -File "{file}"')
        scan_form.addRow("Command ({file}):", self.scan_cmd_edit)

        if sys.platform == "win32":
            defender_btn = QPushButton("Fill Windows Defender Preset")
            defender_btn.clicked.connect(self._fill_defender_preset)
            scan_form.addRow("", defender_btn)

        sec_layout.addWidget(scan_box)
        sec_layout.addStretch(1)
        tabs.addTab(sec_tab, "Security & Logins")

        # --- Tab 3: Extension & Updates ---
        ext_tab = QWidget()
        ext_layout = QVBoxLayout(ext_tab)

        ext_box = QGroupBox("Browser Extension Pairing (127.0.0.1)")
        ext_form = QFormLayout(ext_box)

        self.pairing_code_edit = QLineEdit(self._format_pairing_code())
        self.pairing_code_edit.setReadOnly(True)
        copy_btn = QPushButton("Copy Code")
        copy_btn.clicked.connect(self._copy_pairing_code)
        pair_row = QHBoxLayout()
        pair_row.addWidget(self.pairing_code_edit, 1)
        pair_row.addWidget(copy_btn)
        ext_form.addRow("Pairing Code:", pair_row)

        port_token_row = QHBoxLayout()
        self.port_label = QLabel(f"Port: {self._bridge_port or 'Pending'}")
        self.regen_btn = QPushButton("Regenerate Token")
        self.regen_btn.setEnabled(self._on_regenerate_token is not None)
        self.regen_btn.clicked.connect(self._handle_regenerate)
        port_token_row.addWidget(self.port_label, 1)
        port_token_row.addWidget(self.regen_btn)
        ext_form.addRow("Local Bridge:", port_token_row)
        ext_layout.addWidget(ext_box)

        upd_box = QGroupBox("Updates (GitHub Releases)")
        upd_form = QFormLayout(upd_box)
        self.repo_edit = QLineEdit(s.github_repo)
        self.repo_edit.setPlaceholderText("owner/repo")
        upd_form.addRow("GitHub Repository:", self.repo_edit)

        upd_row = QHBoxLayout()
        upd_row.addWidget(QLabel(f"Current Version: v{__version__}"))
        upd_row.addStretch(1)
        self.check_upd_btn = QPushButton("Check for Updates")
        self.check_upd_btn.setEnabled(self._on_check_updates is not None)
        self.check_upd_btn.clicked.connect(self._handle_check_updates)
        upd_row.addWidget(self.check_upd_btn)
        upd_form.addRow("", upd_row)
        ext_layout.addWidget(upd_box)

        diag_box = QGroupBox("Diagnostics & Rotating Logs")
        diag_layout = QHBoxLayout(diag_box)
        self.log_path_label = QLabel(f"Log: {get_log_file_path()}")
        self.log_path_label.setWordWrap(True)
        self.log_path_label.setStyleSheet("color: #9aa8b8; font-size: 11px;")
        self.copy_debug_btn = QPushButton("Copy Debug Info")
        self.copy_debug_btn.clicked.connect(self._copy_debug_info)
        diag_layout.addWidget(self.log_path_label, 1)
        diag_layout.addWidget(self.copy_debug_btn)
        ext_layout.addWidget(diag_box)

        ext_layout.addStretch(1)
        tabs.addTab(ext_tab, "Extension & Updates")

        # --- Tab 4: Media (yt-dlp & FFmpeg) ---
        media_tab = QWidget()
        media_layout = QVBoxLayout(media_tab)

        ytdlp_box = QGroupBox("yt-dlp & FFmpeg Engine")
        ytdlp_form = QFormLayout(ytdlp_box)

        ver = get_ytdlp_version()
        ver_row = QHBoxLayout()
        self.ytdlp_ver_label = QLabel(f"v{ver}" if ver else "Not installed")
        self.update_ytdlp_btn = QPushButton("Update yt-dlp")
        self.update_ytdlp_btn.setEnabled(self._on_update_ytdlp is not None)
        self.update_ytdlp_btn.clicked.connect(self._handle_update_ytdlp)
        ver_row.addWidget(self.ytdlp_ver_label, 1)
        ver_row.addWidget(self.update_ytdlp_btn)
        ytdlp_form.addRow("yt-dlp Version:", ver_row)

        self.ytdlp_status_label = QLabel("")
        self.ytdlp_status_label.setStyleSheet("color: #9aa8b8; font-size: 12px;")
        ytdlp_form.addRow("", self.ytdlp_status_label)

        _ff, _fp, ff_status = get_ffmpeg_status()
        self.ffmpeg_status_label = QLabel(ff_status)
        self.ffmpeg_status_label.setStyleSheet(
            "color: #4ade80;" if _ff and _fp else "color: #f87171;"
        )
        ytdlp_form.addRow("FFmpeg / FFprobe:", self.ffmpeg_status_label)

        self.ytdlp_startup_check = QCheckBox("Check for yt-dlp updates on startup")
        self.ytdlp_startup_check.setChecked(s.check_ytdlp_on_startup)
        ytdlp_form.addRow("", self.ytdlp_startup_check)
        media_layout.addWidget(ytdlp_box)

        mdef_box = QGroupBox("Default Media Preferences")
        mdef_form = QFormLayout(mdef_box)

        self.def_video_quality_combo = QComboBox()
        self.def_video_quality_combo.addItems(DEFAULT_VIDEO_QUALITIES)
        self.def_video_quality_combo.setCurrentText(s.default_video_quality)
        mdef_form.addRow("Default Video Quality:", self.def_video_quality_combo)

        self.def_audio_fmt_combo = QComboBox()
        for fmt in SUPPORTED_AUDIO_FORMATS:
            self.def_audio_fmt_combo.addItem(fmt.upper(), fmt)
        idx_a = self.def_audio_fmt_combo.findData(s.default_audio_format.lower())
        if idx_a >= 0:
            self.def_audio_fmt_combo.setCurrentIndex(idx_a)
        mdef_form.addRow("Default Audio Format:", self.def_audio_fmt_combo)

        vdir_row = QHBoxLayout()
        self.video_dir_edit = QLineEdit(s.default_video_dir)
        self.video_dir_edit.setPlaceholderText("Leave empty to use Default Folder")
        vdir_btn = QPushButton("Browse...")
        vdir_btn.clicked.connect(lambda: self._browse_target(self.video_dir_edit, "Default Video Folder"))
        vdir_row.addWidget(self.video_dir_edit, 1)
        vdir_row.addWidget(vdir_btn)
        mdef_form.addRow("Video Downloads Folder:", vdir_row)

        mdir_row = QHBoxLayout()
        self.music_dir_edit = QLineEdit(s.default_music_dir)
        self.music_dir_edit.setPlaceholderText("Leave empty to use Default Folder")
        mdir_btn = QPushButton("Browse...")
        mdir_btn.clicked.connect(lambda: self._browse_target(self.music_dir_edit, "Default Music Folder"))
        mdir_row.addWidget(self.music_dir_edit, 1)
        mdir_row.addWidget(mdir_btn)
        mdef_form.addRow("Music Downloads Folder:", mdir_row)

        media_layout.addWidget(mdef_box)
        media_layout.addStretch(1)
        tabs.addTab(media_tab, "Media")

        # --- Buttons ---
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("Save Settings")
        save_btn.setObjectName("PrimaryButton")
        save_btn.setDefault(True)
        save_btn.clicked.connect(self._on_save)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(save_btn)
        root.addLayout(btn_row)

    def _format_pairing_code(self) -> str:
        if self._bridge_port > 0 and self._bridge_token:
            return f"{self._bridge_port}:{self._bridge_token}"
        return "Not started"

    def update_bridge_info(self, port: int, token: str) -> None:
        """Update displayed port/token if regenerated while the dialog is open."""
        self._bridge_port = port
        self._bridge_token = token
        self.pairing_code_edit.setText(self._format_pairing_code())
        self.port_label.setText(f"Port: {port}")

    def _copy_pairing_code(self) -> None:
        clip = QApplication.clipboard()
        if clip is not None:
            clip.setText(self.pairing_code_edit.text())

    def _copy_debug_info(self) -> None:
        info = collect_debug_info(
            extra={
                "Theme": self._current.theme,
                "Max concurrent": self._current.max_concurrent_downloads,
                "Default segments": self._current.default_segments,
                "Bridge port": self._bridge_port,
            }
        )
        clip = QApplication.clipboard()
        if clip is not None:
            clip.setText(info)
        self.copy_debug_btn.setText("Copied!")

    def _handle_regenerate(self) -> None:
        if self._on_regenerate_token is not None:
            self._on_regenerate_token()

    def _handle_site_logins(self) -> None:
        if self._on_open_site_logins is not None:
            self._on_open_site_logins()

    def _handle_check_updates(self) -> None:
        if self._on_check_updates is not None:
            self._on_check_updates(self.repo_edit.text().strip())

    def _handle_update_ytdlp(self) -> None:
        if self._on_update_ytdlp is not None:
            self.update_ytdlp_btn.setEnabled(False)
            self.ytdlp_status_label.setText("Checking / updating yt-dlp...")
            self._on_update_ytdlp()

    def on_ytdlp_update_result(self, ok: bool, message: str, new_version: str) -> None:
        """Update UI feedback once background yt-dlp upgrade finishes."""
        self.update_ytdlp_btn.setEnabled(True)
        if new_version:
            self.ytdlp_ver_label.setText(f"v{new_version}")
        self.ytdlp_status_label.setText(message)
        self.ytdlp_status_label.setStyleSheet(
            "color: #4ade80; font-size: 12px;" if ok else "color: #f87171; font-size: 12px;"
        )

    def _browse_target(self, edit: QLineEdit, title: str) -> None:
        chosen = QFileDialog.getExistingDirectory(self, title, edit.text() or self.dir_edit.text())
        if chosen:
            edit.setText(chosen)

    def _fill_defender_preset(self) -> None:
        self.scan_cmd_edit.setText(
            '"C:\\Program Files\\Windows Defender\\MpCmdRun.exe" -Scan -ScanType 3 -File "{file}"'
        )
        self.scan_check.setChecked(True)

    def _browse_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Default Download Folder", self.dir_edit.text())
        if chosen:
            self.dir_edit.setText(chosen)

    def _on_save(self) -> None:
        self.saved_settings = AppSettings(
            default_download_dir=self.dir_edit.text().strip(),
            max_concurrent_downloads=self.max_concurrent_spin.value(),
            default_segments=self.segments_spin.value(),
            global_speed_limit_kbps=self.speed_spin.value(),
            proxy_url=self.proxy_edit.text().strip(),
            theme=self.theme_combo.currentText().lower(),
            start_with_windows=self.startup_check.isChecked(),
            clipboard_monitor=self.clipboard_check.isChecked(),
            notifications_enabled=self.notifications_check.isChecked(),
            minimize_to_tray=self.tray_check.isChecked(),
            start_minimized=self.start_min_check.isChecked(),
            scheduler_enabled=self._current.scheduler_enabled,
            scheduler_start_time=self._current.scheduler_start_time,
            scheduler_stop_time=self._current.scheduler_stop_time,
            virus_scan_enabled=self.scan_check.isChecked(),
            virus_scan_command=self.scan_cmd_edit.text().strip(),
            github_repo=self.repo_edit.text().strip() or "vdm/vdm",
            default_video_quality=self.def_video_quality_combo.currentText(),
            default_audio_format=str(self.def_audio_fmt_combo.currentData() or "mp3"),
            default_video_dir=self.video_dir_edit.text().strip(),
            default_music_dir=self.music_dir_edit.text().strip(),
            check_ytdlp_on_startup=self.ytdlp_startup_check.isChecked(),
        ).normalized()
        self.accept()
