"""Settings dialog for VDM preferences, security hooks, extension pairing, and updates."""

from __future__ import annotations

import sys
from datetime import datetime
from typing import Callable

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGraphicsOpacityEffect,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from vdm import __version__
from vdm.gui.icons import get_toolbar_icon
from vdm.gui.settings_store import AppSettings
from vdm.gui.themes.manager import (
    Theme,
    ThemeManager,
    UnlockProgress,
    blend_hex,
    set_widget_tone,
)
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


class _ThemeMiniPreview(QWidget):
    """Paints a miniature preview of a theme's window colors and swatch tokens."""

    def __init__(self, theme: Theme, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self.setFixedHeight(68)

    def paintEvent(self, _event: object) -> None:
        c = self._theme.colors
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        outer = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        painter.setPen(QPen(QColor(c.border), 1.0))
        painter.setBrush(QColor(c.bg))
        painter.drawRoundedRect(outer, 8, 8)

        # Mini top bar
        top = QRectF(outer.left() + 1, outer.top() + 1, outer.width() - 2, 14)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(c.surface))
        painter.drawRoundedRect(top, 7, 7)

        # Mini sidebar
        side = QRectF(outer.left() + 5, top.bottom() + 4, 42, outer.bottom() - top.bottom() - 9)
        painter.setBrush(QColor(c.surface))
        painter.drawRoundedRect(side, 5, 5)
        painter.setBrush(QColor(c.selection))
        painter.drawRoundedRect(QRectF(side.left() + 4, side.top() + 5, side.width() - 8, 8), 3, 3)
        painter.setBrush(QColor(c.accent))
        painter.drawRoundedRect(QRectF(side.left() + 4, side.top() + 5, 3, 8), 1.5, 1.5)

        # Mini content row & progress bar
        content_x = side.right() + 7
        content_w = outer.right() - content_x - 6
        painter.setBrush(QColor(c.surface_alt))
        painter.drawRoundedRect(QRectF(content_x, side.top(), content_w, 22), 5, 5)

        bar_y = side.top() + 11
        bar_w = max(24.0, content_w - 14)
        painter.setBrush(QColor(c.progress_track))
        painter.drawRoundedRect(QRectF(content_x + 7, bar_y, bar_w, 5), 2.5, 2.5)
        painter.setBrush(QColor(c.progress_fill))
        painter.drawRoundedRect(QRectF(content_x + 7, bar_y, bar_w * 0.65, 5), 2.5, 2.5)

        # Color token swatch dots
        swatches = (c.bg, c.surface, c.accent, c.success, c.warning, c.error)
        dot_y = outer.bottom() - 15
        for idx, hex_col in enumerate(swatches):
            dot_x = content_x + idx * 16
            painter.setPen(QPen(QColor(c.border), 0.8))
            painter.setBrush(QColor(hex_col))
            painter.drawEllipse(QRectF(dot_x, dot_y, 11, 11))

        painter.end()


class ThemeCard(QFrame):
    """Clickable theme gallery card displaying mini preview, rarity, lock progress, and species note."""

    clicked = Signal(str)
    locked_clicked = Signal(str)

    def __init__(
        self,
        theme: Theme,
        progress: UnlockProgress,
        selected: bool = False,
        active_theme: Theme | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.theme = theme
        self.progress = progress
        self.is_locked = not progress.unlocked
        self.setObjectName("ThemeCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(7)

        self.preview = _ThemeMiniPreview(theme)
        if self.is_locked:
            eff = QGraphicsOpacityEffect(self.preview)
            eff.setOpacity(0.58)
            self.preview.setGraphicsEffect(eff)
        layout.addWidget(self.preview)

        title_row = QHBoxLayout()
        title_row.setSpacing(6)

        self.lock_icon_label = QLabel()
        self.lock_icon_label.setFixedSize(16, 16)
        self.lock_icon_label.setVisible(self.is_locked)
        title_row.addWidget(self.lock_icon_label)

        self.name_label = QLabel(theme.name)
        self.name_label.setStyleSheet("font-size: 13px; font-weight: 700;")
        if self.is_locked:
            set_widget_tone(self.name_label, "muted")

        self.rarity_badge = QLabel(theme.rarity.capitalize())
        self.rarity_badge.setObjectName("RarityBadge")
        self.rarity_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.mode_label = QLabel(theme.mode.capitalize())
        set_widget_tone(self.mode_label, "accent" if (selected and not self.is_locked) else "muted")
        self.mode_label.setStyleSheet("font-size: 11px; font-weight: 600;")

        title_row.addWidget(self.name_label, 1)
        title_row.addWidget(self.rarity_badge)
        title_row.addWidget(self.mode_label)
        layout.addLayout(title_row)

        self.note_label = QLabel(theme.species_note)
        self.note_label.setWordWrap(True)
        set_widget_tone(self.note_label, "muted")
        self.note_label.setStyleSheet("font-size: 11px;")
        layout.addWidget(self.note_label)

        if self.is_locked:
            self.req_label = QLabel(f"Unlock: {progress.requirement_text}")
            self.req_label.setWordWrap(True)
            set_widget_tone(self.req_label, "muted")
            self.req_label.setStyleSheet("font-size: 11px; font-weight: 600;")
            layout.addWidget(self.req_label)

            prog_row = QHBoxLayout()
            prog_row.setSpacing(8)
            self.unlock_bar = QProgressBar()
            self.unlock_bar.setTextVisible(False)
            self.unlock_bar.setFixedHeight(7)
            self.unlock_bar.setRange(0, 1000)
            self.unlock_bar.setValue(round(progress.percent * 10))
            self.prog_text_label = QLabel(progress.progress_text)
            set_widget_tone(self.prog_text_label, "muted")
            self.prog_text_label.setStyleSheet("font-size: 11px;")
            prog_row.addWidget(self.unlock_bar, 1)
            prog_row.addWidget(self.prog_text_label)
            layout.addLayout(prog_row)

        layout.addStretch(1)

        self.setProperty("locked", "true" if self.is_locked else "false")
        self.refresh_theme_tokens(active_theme or ThemeManager.instance().current_theme)
        self.set_selected(selected and not self.is_locked)

    def refresh_theme_tokens(self, active_theme: Theme) -> None:
        """Update rarity badge and lock icon colors from the active theme."""
        c = active_theme.colors
        rarity = self.theme.rarity.lower()
        if rarity == "legendary":
            token = c.warning
        elif rarity == "rare":
            token = c.accent
        elif rarity == "common":
            token = c.success
        else:
            token = c.text_muted

        bg_hex = blend_hex(c.surface, token, 0.16)
        border_hex = blend_hex(c.surface, token, 0.45)
        self.rarity_badge.setStyleSheet(
            f"background-color: {bg_hex}; color: {token}; border: 1px solid {border_hex}; "
            "border-radius: 6px; padding: 1px 6px; font-size: 10px; font-weight: 700;"
        )
        if self.is_locked:
            self.lock_icon_label.setPixmap(
                get_toolbar_icon("lock", color=c.text_muted, size=14).pixmap(14, 14)
            )

    def set_selected(self, selected: bool) -> None:
        """Update selected highlight border and mode label tone."""
        eff_selected = bool(selected and not self.is_locked)
        self.setProperty("selected", "true" if eff_selected else "false")
        set_widget_tone(self.mode_label, "accent" if eff_selected else "muted")
        style = self.style()
        if style is not None:
            style.unpolish(self)
            style.polish(self)
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            if self.is_locked:
                self.locked_clicked.emit(self.theme.id)
            else:
                self.clicked.emit(self.theme.id)
        super().mousePressEvent(event)


class SettingsDialog(QDialog):
    """Tabbed preferences dialog covering engine, appearance, security hooks, extension, and updates."""

    def __init__(
        self,
        current: AppSettings,
        bridge_port: int = 0,
        bridge_token: str = "",
        on_regenerate_token: Callable[[], None] | None = None,
        on_open_site_logins: Callable[[], None] | None = None,
        on_check_updates: Callable[[str], None] | None = None,
        on_update_ytdlp: Callable[[], None] | None = None,
        theme_manager: ThemeManager | None = None,
        initial_tab: int = 0,
        last_extension_seen: float | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("VDM Settings")
        self.setMinimumWidth(620)
        self._current = current.normalized()
        self._bridge_port = bridge_port
        self._bridge_token = bridge_token
        self._on_regenerate_token = on_regenerate_token
        self._on_open_site_logins = on_open_site_logins
        self._on_check_updates = on_check_updates
        self._on_update_ytdlp = on_update_ytdlp
        self._theme_manager = theme_manager or ThemeManager.instance()
        self._initial_tab = initial_tab
        self._last_extension_seen = last_extension_seen
        self._selected_theme_id = self._theme_manager.normalize_theme_id(self._current.theme)
        self._initial_effective_theme_id = self._theme_manager.current_theme.id
        self.theme_cards: dict[str, ThemeCard] = {}
        self.saved_settings: AppSettings | None = None
        self._build_ui(self._current)

    def _build_ui(self, s: AppSettings) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(12)

        tabs = QTabWidget()
        self.tabs = tabs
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

        ui_box = QGroupBox("Integration & Behavior")
        ui_form = QFormLayout(ui_box)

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

        # --- Tab 2: Appearance (Theme Gallery) ---
        app_tab = QWidget()
        app_layout = QVBoxLayout(app_tab)
        app_layout.setSpacing(10)

        os_box = QGroupBox("System Theme Synchronization")
        os_layout = QVBoxLayout(os_box)
        self.follow_windows_check = QCheckBox("Follow Windows light/dark mode")
        self.follow_windows_check.setChecked(s.follow_windows_theme)
        self.follow_windows_check.toggled.connect(self._on_follow_windows_toggled)
        os_hint = QLabel(
            "When enabled, VDM automatically picks a matching light or dark theme based on your Windows mode."
        )
        os_hint.setWordWrap(True)
        set_widget_tone(os_hint, "muted")
        os_hint.setStyleSheet("font-size: 11px;")
        os_layout.addWidget(self.follow_windows_check)
        os_layout.addWidget(os_hint)
        app_layout.addWidget(os_box)

        gallery_box = QGroupBox("Theme Gallery")
        gallery_outer = QVBoxLayout(gallery_box)

        gallery_actions = QHBoxLayout()
        self.import_theme_btn = QPushButton("Import Theme...")
        self.import_theme_btn.clicked.connect(self._import_theme)
        self.export_theme_btn = QPushButton("Export Current Theme...")
        self.export_theme_btn.clicked.connect(self._export_current_theme)
        self.gallery_status_label = QLabel("")
        set_widget_tone(self.gallery_status_label, "muted")
        self.gallery_status_label.setStyleSheet("font-size: 11px;")
        gallery_actions.addWidget(self.import_theme_btn)
        gallery_actions.addWidget(self.export_theme_btn)
        gallery_actions.addWidget(self.gallery_status_label, 1)
        gallery_outer.addLayout(gallery_actions)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.gallery_container = QWidget()
        self.gallery_grid = QGridLayout(self.gallery_container)
        self.gallery_grid.setContentsMargins(2, 2, 2, 2)
        self.gallery_grid.setSpacing(10)
        self._rebuild_theme_gallery()

        scroll.setWidget(self.gallery_container)
        gallery_outer.addWidget(scroll, 1)
        app_layout.addWidget(gallery_box, 1)
        tabs.addTab(app_tab, "Appearance")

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
        port_text = (
            f"Listening on 127.0.0.1:{self._bridge_port}"
            if self._bridge_port > 0
            else "Bridge: starting..."
        )
        self.port_label = QLabel(port_text)
        self.regen_btn = QPushButton("Regenerate Token")
        self.regen_btn.setEnabled(self._on_regenerate_token is not None)
        self.regen_btn.clicked.connect(self._handle_regenerate)
        port_token_row.addWidget(self.port_label, 1)
        port_token_row.addWidget(self.regen_btn)
        ext_form.addRow("Local Bridge:", port_token_row)

        self.ext_conn_label = QLabel("")
        self._refresh_ext_conn_label()
        ext_form.addRow("Extension Status:", self.ext_conn_label)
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
        set_widget_tone(self.log_path_label, "muted")
        self.log_path_label.setStyleSheet("font-size: 11px;")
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
        set_widget_tone(self.ytdlp_status_label, "muted")
        self.ytdlp_status_label.setStyleSheet("font-size: 12px;")
        ytdlp_form.addRow("", self.ytdlp_status_label)

        _ff, _fp, ff_status = get_ffmpeg_status()
        self.ffmpeg_status_label = QLabel(ff_status)
        set_widget_tone(self.ffmpeg_status_label, "success" if (_ff and _fp) else "error")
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

        if 0 <= self._initial_tab < tabs.count():
            tabs.setCurrentIndex(self._initial_tab)

    def _refresh_ext_conn_label(self) -> None:
        if self._last_extension_seen:
            ts_str = datetime.fromtimestamp(self._last_extension_seen).strftime("%H:%M:%S")
            self.ext_conn_label.setText(f"Extension connected (last activity: {ts_str})")
            set_widget_tone(self.ext_conn_label, "success")
        else:
            self.ext_conn_label.setText("Extension not paired / no recent connection")
            set_widget_tone(self.ext_conn_label, "muted")

    def update_extension_status(self, timestamp: float) -> None:
        """Update displayed extension connection timestamp live while settings dialog is open."""
        self._last_extension_seen = timestamp
        self._refresh_ext_conn_label()

    def _format_pairing_code(self) -> str:
        if self._bridge_port > 0 and self._bridge_token:
            return f"{self._bridge_port}:{self._bridge_token}"
        return "Not started"

    def update_bridge_info(self, port: int, token: str) -> None:
        """Update displayed port/token if regenerated while the dialog is open."""
        self._bridge_port = port
        self._bridge_token = token
        self.pairing_code_edit.setText(self._format_pairing_code())
        self.port_label.setText(
            f"Listening on 127.0.0.1:{port}" if port > 0 else "Bridge: starting..."
        )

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
        set_widget_tone(self.ytdlp_status_label, "success" if ok else "error")
        self.ytdlp_status_label.setStyleSheet("font-size: 12px;")

    def _rebuild_theme_gallery(self) -> None:
        while self.gallery_grid.count():
            item = self.gallery_grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self.theme_cards.clear()

        active_theme = self._theme_manager.current_theme
        themes = self._theme_manager.list_themes()
        for idx, theme in enumerate(themes):
            progress = self._theme_manager.get_unlock_progress(theme)
            card = ThemeCard(
                theme,
                progress=progress,
                selected=(theme.id == self._selected_theme_id),
                active_theme=active_theme,
            )
            card.clicked.connect(self._on_theme_card_clicked)
            card.locked_clicked.connect(self._on_locked_card_clicked)
            self.theme_cards[theme.id] = card
            self.gallery_grid.addWidget(card, idx // 2, idx % 2)
        self.gallery_grid.setRowStretch((len(themes) + 1) // 2, 1)

    def _refresh_card_tokens(self, active_theme: Theme) -> None:
        for card in self.theme_cards.values():
            card.refresh_theme_tokens(active_theme)

    def _on_theme_card_clicked(self, theme_id: str) -> None:
        if not self._theme_manager.is_theme_unlocked(theme_id):
            self._on_locked_card_clicked(theme_id)
            return
        self._selected_theme_id = theme_id
        for tid, card in self.theme_cards.items():
            card.set_selected(tid == theme_id)
        if self.follow_windows_check.isChecked():
            self.follow_windows_check.blockSignals(True)
            self.follow_windows_check.setChecked(False)
            self.follow_windows_check.blockSignals(False)
        applied = self._theme_manager.apply_theme(theme_id)
        self._refresh_card_tokens(applied)
        self.gallery_status_label.setText(f"Applied: {applied.name}")
        set_widget_tone(self.gallery_status_label, "success")

    def _on_locked_card_clicked(self, theme_id: str) -> None:
        theme = self._theme_manager.get_theme(theme_id)
        prog = self._theme_manager.get_unlock_progress(theme)
        self.gallery_status_label.setText(
            f"Locked: {theme.name} — {prog.requirement_text} ({prog.progress_text})"
        )
        set_widget_tone(self.gallery_status_label, "warning")

        preview_dlg = QDialog(self)
        preview_dlg.setWindowTitle(f"Theme Preview — {theme.name} (Locked)")
        preview_dlg.setMinimumWidth(380)
        lay = QVBoxLayout(preview_dlg)
        lay.setSpacing(10)
        lay.addWidget(_ThemeMiniPreview(theme))
        title_lbl = QLabel(f"{theme.name} ({theme.rarity.capitalize()} • {theme.mode.capitalize()})")
        title_lbl.setStyleSheet("font-size: 14px; font-weight: 700;")
        lay.addWidget(title_lbl)
        note_lbl = QLabel(theme.species_note)
        note_lbl.setWordWrap(True)
        set_widget_tone(note_lbl, "muted")
        lay.addWidget(note_lbl)
        req_lbl = QLabel(f"Unlock requirement: {prog.requirement_text} ({prog.progress_text})")
        req_lbl.setWordWrap(True)
        set_widget_tone(req_lbl, "warning")
        lay.addWidget(req_lbl)
        close_btn = QPushButton("Close Preview")
        close_btn.clicked.connect(preview_dlg.accept)
        lay.addWidget(close_btn, alignment=Qt.AlignmentFlag.AlignRight)
        preview_dlg.exec()

    def _import_theme(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Import Theme JSON",
            "",
            "Theme JSON (*.json);;All Files (*)",
        )
        if not file_path:
            return
        try:
            imported = self._theme_manager.import_theme(file_path)
        except Exception as exc:
            QMessageBox.warning(self, "Invalid Theme File", f"Could not import theme:\n{exc}")
            return
        self._rebuild_theme_gallery()
        self._on_theme_card_clicked(imported.id)

    def _export_current_theme(self) -> None:
        current = self._theme_manager.current_theme
        dest_path, _ = QFileDialog.getSaveFileName(
            self,
            "Export Current Theme",
            f"{current.id}.json",
            "Theme JSON (*.json);;All Files (*)",
        )
        if not dest_path:
            return
        try:
            out = self._theme_manager.export_theme(current.id, dest_path)
            self.gallery_status_label.setText(f"Exported {current.name} to {out.name}")
            set_widget_tone(self.gallery_status_label, "success")
        except Exception as exc:
            QMessageBox.warning(self, "Export Failed", f"Could not export theme:\n{exc}")

    def _on_follow_windows_toggled(self, checked: bool) -> None:
        effective = self._theme_manager.resolve_effective_theme_id(self._selected_theme_id, checked)
        applied = self._theme_manager.apply_theme(effective)
        self._refresh_card_tokens(applied)

    def reject(self) -> None:
        """Restore the previous live theme if the user cancels settings."""
        if self._theme_manager.current_theme.id != self._initial_effective_theme_id:
            self._theme_manager.apply_theme(self._initial_effective_theme_id)
        super().reject()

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
            theme=self._selected_theme_id,
            follow_windows_theme=self.follow_windows_check.isChecked(),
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
