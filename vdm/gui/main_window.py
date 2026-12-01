"""Main desktop window for VDM."""

from __future__ import annotations

import shutil
import subprocess
import sys
import uuid
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTime, QTimer, QUrl
from PySide6.QtGui import QAction, QCloseEvent, QDesktopServices, QGuiApplication, QKeySequence, QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QSystemTrayIcon,
    QTableWidget,
    QTableWidgetItem,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from vdm import __app_name__, __version__
from vdm.core.events import ProgressEvent, StatusChangeEvent
from vdm.db.models import DownloadRecord, DownloadStats, DownloadStatus
from vdm.gui.add_url_dialog import AddUrlDialog
from vdm.gui.batch_dialog import BatchDownloadDialog
from vdm.gui.bridge import EngineBridge
from vdm.gui.details_dialog import DownloadDetailsDialog
from vdm.gui.icons import get_app_icon, get_app_pixmap, get_file_type_icon, get_toolbar_icon
from vdm.gui.logins_dialog import SiteLoginsDialog
from vdm.gui.media_dialog import MediaDownloadDialog
from vdm.gui.scheduler_dialog import SchedulerDialog
from vdm.gui.settings_dialog import SettingsDialog
from vdm.gui.settings_store import AppSettings, set_windows_autostart
from vdm.gui.themes import DEFAULT_LIGHT_THEME_ID, DEFAULT_THEME_ID, Theme, ThemeManager
from vdm.gui.widgets.dashboard_strip import DashboardStrip
from vdm.gui.widgets.empty_state import EmptyStateWidget
from vdm.gui.widgets.paste_bar import PasteVideoLinkBar
from vdm.gui.widgets.segment_bar import MediaTitleDelegate, StatusChipDelegate, TableProgressDelegate
from vdm.gui.widgets.unlock_toast import UnlockToastWidget
from vdm.media.ytdlp_client import MediaProbeResult, detect_media_platform
from vdm.utils.categories import (
    CATEGORY_EXTENSIONS,
    SOCIAL_MEDIA_SITES,
    classify_source_site,
    normalize_source_site,
)
from vdm.utils.filename import format_bytes, format_duration, format_speed
from vdm.utils.logging import get_logger
from vdm.utils.paths import get_app_data_dir, get_default_log_dir
from vdm.utils.updater import UpdateInfo

logger = get_logger("vdm.gui.main_window")


def _record_source_site(rec: DownloadRecord) -> str:
    """Resolve the normalized Social Media / source-site bucket for a download record."""
    if rec.source_site:
        return normalize_source_site(rec.source_site, fallback_url=rec.url)
    return classify_source_site(rec.url)


def _format_record_quality(rec: DownloadRecord) -> str:
    """Return chosen quality string for the table (e.g. '1080p MP4', 'MP3 320k', or 'Direct')."""
    if rec.media_quality:
        return rec.media_quality
    ext = Path(rec.filename).suffix.lstrip(".").upper()
    if rec.category in ("Video", "Music") and ext:
        return ext
    return "Direct"


class _SortableItem(QTableWidgetItem):
    """Table item sorting by a numeric/timestamp sort key stored in UserRole."""

    def __lt__(self, other: QTableWidgetItem) -> bool:
        left = self.data(Qt.ItemDataRole.UserRole)
        right = other.data(Qt.ItemDataRole.UserRole)
        if left is not None and right is not None:
            return left < right  # type: ignore[operator]
        return super().__lt__(other)


class MainWindow(QMainWindow):
    """Primary desktop window for VDM."""

    COL_FILENAME = 0
    COL_QUALITY = 1
    COL_SIZE = 2
    COL_PROGRESS = 3
    COL_SPEED = 4
    COL_ETA = 5
    COL_STATUS = 6
    COL_DATE = 7

    def __init__(
        self,
        bridge: EngineBridge,
        initial_settings: AppSettings | None = None,
        theme_manager: ThemeManager | None = None,
    ) -> None:
        super().__init__()
        self._bridge = bridge
        self._settings = (initial_settings or AppSettings()).normalized()
        self._theme_manager = theme_manager or ThemeManager.instance()
        self._last_dark_theme_id: str = (
            self._settings.theme
            if not self._theme_manager.get_theme(self._settings.theme).is_light
            else DEFAULT_THEME_ID
        )
        self._toolbar_icon_specs: list[tuple[QAction, str, str]] = []
        self._records: dict[str, DownloadRecord] = {}
        self._progress: dict[str, ProgressEvent] = {}
        self._row_by_id: dict[str, int] = {}
        self._filter_kind: str = "status"
        self._filter_value: str = "all"
        self._search_query: str = ""
        self._last_clipboard_url: str = ""
        self._suppress_clipboard_once = False
        self._force_quit = False
        self._scheduler_active_window: bool | None = None
        self._printed_window_shown = False
        self._paste_probe_tag: str = ""
        self._paste_probe_url: str = ""

        self.setWindowTitle("VDM")
        self.setWindowIcon(get_app_icon())
        self.setMinimumSize(860, 540)
        self.resize(1220, 760)
        self._center_on_primary_screen()

        self._build_top_header()
        self._build_toolbar()
        self._build_central()
        self._build_tray()
        self._connect_signals()

        if self._bridge.unlocked_themes:
            self._theme_manager.set_unlocked_themes(self._bridge.unlocked_themes.keys())
        if self._bridge.current_stats is not None:
            self._theme_manager.set_stats(self._bridge.current_stats)

        self._apply_theme(self._settings.theme)
        self._refresh_extension_status()

        # Periodic status bar & scheduler timer (1s)
        self._housekeeping_timer = QTimer(self)
        self._housekeeping_timer.setInterval(1000)
        self._housekeeping_timer.timeout.connect(self._on_housekeeping_tick)
        self._housekeeping_timer.start()

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------

    def _build_top_header(self) -> None:
        self.top_header = QFrame()
        self.top_header.setObjectName("TopHeader")
        header_layout = QHBoxLayout(self.top_header)
        header_layout.setContentsMargins(12, 8, 12, 8)
        header_layout.setSpacing(10)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(8)
        self.logo_label = QLabel()
        self.logo_label.setPixmap(get_app_pixmap(32))
        self.logo_label.setFixedSize(32, 32)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(0)
        self.app_title_label = QLabel(__app_name__)
        self.app_title_label.setObjectName("AppTitle")
        self.app_subtitle_label = QLabel("Viper")
        self.app_subtitle_label.setObjectName("AppSubtitle")
        title_col.addWidget(self.app_title_label)
        title_col.addWidget(self.app_subtitle_label)

        brand_row.addWidget(self.logo_label)
        brand_row.addLayout(title_col)
        header_layout.addLayout(brand_row)

        self.search_edit = QLineEdit()
        self.search_edit.setObjectName("GlobalSearch")
        self.search_edit.setPlaceholderText("Search downloads by title, URL, or site...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMinimumHeight(34)
        self.search_edit.setMinimumWidth(140)
        self.search_edit.setMaximumWidth(560)
        self.search_edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        c = self._theme_manager.current_theme.colors
        self._search_icon_action = self.search_edit.addAction(
            get_toolbar_icon("search", color=c.text_muted, size=16),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.search_edit.textChanged.connect(self._on_search_changed)
        header_layout.addWidget(self.search_edit, 1)

        header_layout.addStretch(1)

        self.extension_pill = QPushButton("Extension not paired")
        self.extension_pill.setObjectName("ExtensionStatusPill")
        self.extension_pill.setProperty("connected", "false")
        self.extension_pill.setCursor(Qt.CursorShape.PointingHandCursor)
        self.extension_pill.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.extension_pill.clicked.connect(self._open_extension_pairing)
        header_layout.addWidget(self.extension_pill)

        self.theme_toggle_btn = QPushButton("Light Theme")
        self.theme_toggle_btn.setObjectName("ThemeToggleBtn")
        self.theme_toggle_btn.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.theme_toggle_btn.setToolTip("Switch between Dark and Light themes")
        self.theme_toggle_btn.clicked.connect(self._toggle_theme)
        header_layout.addWidget(self.theme_toggle_btn)

    def _build_toolbar(self) -> None:
        self.toolbar = QToolBar("Secondary Toolbar")
        self.toolbar.setObjectName("SecondaryToolbar")
        self.toolbar.setMovable(False)
        self.toolbar.setIconSize(QSize(15, 15))
        self.toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)

        self.add_action = self._add_toolbar_button(
            "Add Direct File URL", "add", "text_muted", self._open_add_dialog,
            shortcut=QKeySequence("Ctrl+N"),
        )
        self.batch_action = self._add_toolbar_button(
            "Batch", "batch", "text_muted", self._open_batch_dialog,
        )
        self.media_action = QAction(
            get_toolbar_icon("video", color=self._theme_manager.current_theme.colors.accent, size=15),
            "Video Downloader",
            self,
        )
        self.media_action.setShortcut(QKeySequence("Ctrl+M"))
        self.media_action.triggered.connect(self._open_media_dialog)
        self._toolbar_icon_specs.append((self.media_action, "video", "accent"))
        self.addAction(self.media_action)
        self.toolbar.addSeparator()
        self.resume_action = self._add_toolbar_button("Resume", "resume", "success", self._resume_selected)
        self.pause_action = self._add_toolbar_button("Pause", "pause", "warning", self._pause_selected)
        self.pause_all_action = self._add_toolbar_button("Pause All", "pause_all", "warning", self._bridge.pause_all)
        self.delete_action = self._add_toolbar_button(
            "Delete", "delete", "error", self._delete_selected,
            shortcut=QKeySequence(QKeySequence.StandardKey.Delete),
        )

        spacer = QWidget()
        spacer.setObjectName("ToolbarSpacer")
        spacer.setStyleSheet("background-color: transparent; border: none;")
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.toolbar.addWidget(spacer)

        self.scheduler_action = self._add_toolbar_button("Scheduler", "scheduler", "text_muted", self._open_scheduler)
        self.settings_action = self._add_toolbar_button("Settings", "settings", "text_muted", self._open_settings)
        self.about_action = self._add_toolbar_button("About", "info", "text_muted", self._open_about)

    def _add_toolbar_button(
        self,
        text: str,
        icon_name: str,
        icon_token: str,
        slot: object,
        shortcut: QKeySequence | None = None,
        object_name: str | None = None,
    ) -> QAction:
        color = str(getattr(self._theme_manager.current_theme.colors, icon_token))
        action = QAction(get_toolbar_icon(icon_name, color=color, size=15), text, self)
        if shortcut is not None:
            action.setShortcut(shortcut)
        action.triggered.connect(slot)  # type: ignore[arg-type]
        self.toolbar.addAction(action)
        self._toolbar_icon_specs.append((action, icon_name, icon_token))
        btn = self.toolbar.widgetForAction(action)
        if isinstance(btn, QToolButton):
            if object_name:
                btn.setObjectName(object_name)
            btn.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        return action

    def _build_central(self) -> None:
        central = QWidget()
        central_layout = QVBoxLayout(central)
        central_layout.setContentsMargins(0, 0, 0, 0)
        central_layout.setSpacing(0)

        central_layout.addWidget(self.top_header)

        self.paste_bar = PasteVideoLinkBar()
        self.paste_bar.link_submitted.connect(self._on_paste_link_submitted)
        central_layout.addWidget(self.paste_bar)

        central_layout.addWidget(self.toolbar)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)

        self.sidebar = QListWidget()
        self.sidebar.setObjectName("Sidebar")
        self.sidebar.setMinimumWidth(195)
        self.sidebar.setMaximumWidth(260)
        self.sidebar.setIconSize(QSize(16, 16))
        self.sidebar.currentItemChanged.connect(self._on_sidebar_changed)
        splitter.addWidget(self.sidebar)

        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            ["Title", "Quality", "Size", "Progress", "Speed", "ETA", "Phase", "Date Added"]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(46)
        self.table.setIconSize(QSize(18, 18))
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        self.table.doubleClicked.connect(self._open_selected_details)
        self.table.itemSelectionChanged.connect(self._update_toolbar_states)

        self.title_delegate = MediaTitleDelegate(self.table)
        self.progress_delegate = TableProgressDelegate(self.table)
        self.status_delegate = StatusChipDelegate(self.table)
        self.table.setItemDelegateForColumn(self.COL_FILENAME, self.title_delegate)
        self.table.setItemDelegateForColumn(self.COL_PROGRESS, self.progress_delegate)
        self.table.setItemDelegateForColumn(self.COL_STATUS, self.status_delegate)

        header = self.table.horizontalHeader()
        header.setMinimumSectionSize(80)
        header.sortIndicatorChanged.connect(self._reindex_rows)
        header.setSectionResizeMode(self.COL_FILENAME, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(self.COL_QUALITY, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_SIZE, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_PROGRESS, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(self.COL_PROGRESS, 170)
        header.setSectionResizeMode(self.COL_SPEED, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_ETA, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_STATUS, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_DATE, QHeaderView.ResizeMode.ResizeToContents)

        self.empty_state = EmptyStateWidget()
        self.empty_state.link_submitted.connect(self._on_paste_link_submitted)
        self.empty_state.add_url_clicked.connect(self._open_add_dialog)
        self.empty_state.show_all_clicked.connect(self._reset_filters)

        self.content_stack = QStackedWidget()
        self.content_stack.addWidget(self.table)
        self.content_stack.addWidget(self.empty_state)
        self.content_stack.setCurrentWidget(self.empty_state)

        splitter.addWidget(self.content_stack)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        central_layout.addWidget(splitter, 1)

        self.dashboard = DashboardStrip()
        central_layout.addWidget(self.dashboard)

        self.setCentralWidget(central)

        self.unlock_toast = UnlockToastWidget(central)
        self.unlock_toast.apply_requested.connect(self._on_unlock_toast_apply)

        self._populate_sidebar()

    def _build_tray(self) -> None:
        self.tray_icon = QSystemTrayIcon(get_app_icon(), self)
        self.tray_icon.setToolTip("VDM")
        tray_menu = QMenu(self)
        show_act = tray_menu.addAction("Show VDM")
        show_act.triggered.connect(self.show_and_activate)
        add_act = tray_menu.addAction("Add URL...")
        add_act.triggered.connect(self._open_add_dialog)
        pause_all_act = tray_menu.addAction("Pause All")
        pause_all_act.triggered.connect(self._bridge.pause_all)
        about_act = tray_menu.addAction("About VDM")
        about_act.triggered.connect(self._open_about)
        tray_menu.addSeparator()
        quit_act = tray_menu.addAction("Quit")
        quit_act.triggered.connect(self._quit_application)
        self.tray_icon.setContextMenu(tray_menu)
        self.tray_icon.activated.connect(self._on_tray_activated)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray_icon.show()

    def _connect_signals(self) -> None:
        self._bridge.engine_ready.connect(self._on_engine_ready)
        self._bridge.bridge_ready.connect(self._on_bridge_ready)
        self._bridge.extension_connected.connect(self._on_extension_connected)
        self._bridge.downloads_loaded.connect(self._on_downloads_loaded)
        self._bridge.download_added.connect(self._on_download_upserted)
        self._bridge.progress_received.connect(self._on_progress_received)
        self._bridge.status_changed.connect(self._on_status_changed)
        self._bridge.settings_saved.connect(self._on_settings_applied)
        self._bridge.hook_completed.connect(self._on_hook_completed)
        self._bridge.update_check_finished.connect(self._on_update_check_finished)
        self._bridge.update_check_failed.connect(self._on_update_check_failed)
        self._bridge.ytdlp_startup_check_result.connect(self._on_ytdlp_startup_check)
        self._bridge.media_probe_finished.connect(self._on_paste_probe_finished)
        self._bridge.media_probe_failed.connect(self._on_paste_probe_failed)
        self._bridge.stats_updated.connect(self._on_stats_updated)
        self._bridge.unlocked_themes_loaded.connect(self._on_unlocked_themes_loaded)
        self._bridge.themes_unlocked.connect(self._on_themes_unlocked)
        self._bridge.error_occurred.connect(self._on_error)

        self._theme_manager.theme_changed.connect(self._on_theme_changed)

        hints = QGuiApplication.styleHints()
        if hints is not None:
            hints.colorSchemeChanged.connect(self._on_os_color_scheme_changed)

        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.dataChanged.connect(self._on_clipboard_changed)

    # ------------------------------------------------------------------
    # Sidebar & Filtering
    # ------------------------------------------------------------------

    _SIDEBAR_STATUS_ITEMS: tuple[tuple[str, str, str, str], ...] = (
        ("All", "all", "all", "text_muted"),
        ("Downloading", "downloading", "downloading", "accent"),
        ("Completed", "completed", "completed", "success"),
        ("Queued", "queued", "queued", "text_muted"),
        ("Paused", "paused", "pause", "warning"),
        ("Failed", "failed", "failed", "error"),
    )

    _SIDEBAR_SOCIAL_ICONS: dict[str, tuple[str, str]] = {
        "YouTube": ("youtube", "error"),
        "Facebook": ("facebook", "accent"),
        "TikTok": ("tiktok", "accent_hover"),
        "Instagram": ("instagram", "warning"),
        "Twitter/X": ("twitter_x", "accent"),
        "Other Sites": ("globe", "text_muted"),
    }

    _SIDEBAR_CATEGORY_ICONS: dict[str, tuple[str, str]] = {
        "Programs": ("programs", "success"),
        "Compressed": ("compressed", "warning"),
        "Documents": ("documents", "accent"),
        "Music": ("music", "accent_hover"),
        "Video": ("video", "accent"),
        "Images": ("images", "warning"),
        "Other": ("other_file", "text_muted"),
    }

    def _sidebar_icon_for(self, kind: str, key: str, is_selected: bool) -> object:
        c = self._theme_manager.current_theme.colors
        accent = c.accent
        if kind == "status":
            for _lbl, k, icon_name, token_name in self._SIDEBAR_STATUS_ITEMS:
                if k == key:
                    color = accent if is_selected else str(getattr(c, token_name))
                    return get_toolbar_icon(icon_name, color=color, size=16)
        elif kind == "source_site":
            icon_name, token_name = self._SIDEBAR_SOCIAL_ICONS.get(key, ("globe", "text_muted"))
            color = accent if is_selected else str(getattr(c, token_name))
            return get_toolbar_icon(icon_name, color=color, size=16)
        elif kind == "category":
            icon_name, token_name = self._SIDEBAR_CATEGORY_ICONS.get(key, ("other_file", "text_muted"))
            color = accent if is_selected else str(getattr(c, token_name))
            return get_toolbar_icon(icon_name, color=color, size=16)
        return get_toolbar_icon("other_file", color=accent if is_selected else c.text_muted, size=16)

    def _refresh_sidebar_selection_icons(self) -> None:
        current_key = (self._filter_kind, self._filter_value)
        for idx in range(self.sidebar.count()):
            item = self.sidebar.item(idx)
            meta = item.data(Qt.ItemDataRole.UserRole)
            if not meta:
                continue
            kind, key = meta
            item.setIcon(self._sidebar_icon_for(kind, key, (kind, key) == current_key))  # type: ignore[arg-type]

    def _populate_sidebar(self) -> None:
        current_key = (self._filter_kind, self._filter_value)
        self.sidebar.blockSignals(True)
        self.sidebar.clear()

        records = list(self._records.values())
        counts = {
            "all": len(records),
            "downloading": sum(
                1 for r in records if r.status in (DownloadStatus.DOWNLOADING, DownloadStatus.PROBING)
            ),
            "completed": sum(1 for r in records if r.status == DownloadStatus.COMPLETED),
            "queued": sum(1 for r in records if r.status == DownloadStatus.QUEUED),
            "paused": sum(1 for r in records if r.status == DownloadStatus.PAUSED),
            "failed": sum(
                1 for r in records if r.status in (DownloadStatus.FAILED, DownloadStatus.CANCELLED)
            ),
        }

        social_header = QListWidgetItem("Social Media")
        social_header.setFlags(Qt.ItemFlag.NoItemFlags)
        self.sidebar.addItem(social_header)

        selected_row: int | None = None
        for site in SOCIAL_MEDIA_SITES:
            site_count = sum(1 for r in records if _record_source_site(r) == site)
            display_site = "Other" if site == "Other Sites" else site
            is_sel = current_key == ("source_site", site)
            item = QListWidgetItem(f"{display_site} ({site_count})")
            item.setData(Qt.ItemDataRole.UserRole, ("source_site", site))
            item.setIcon(self._sidebar_icon_for("source_site", site, is_sel))  # type: ignore[arg-type]
            self.sidebar.addItem(item)
            if is_sel:
                selected_row = self.sidebar.count() - 1

        lib_header = QListWidgetItem("Library")
        lib_header.setFlags(Qt.ItemFlag.NoItemFlags)
        self.sidebar.addItem(lib_header)

        all_row = self.sidebar.count()
        for label, key, _icon_name, _color in self._SIDEBAR_STATUS_ITEMS:
            is_sel = current_key == ("status", key)
            item = QListWidgetItem(f"{label} ({counts[key]})")
            item.setData(Qt.ItemDataRole.UserRole, ("status", key))
            item.setIcon(self._sidebar_icon_for("status", key, is_sel))  # type: ignore[arg-type]
            self.sidebar.addItem(item)
            if is_sel:
                selected_row = self.sidebar.count() - 1

        header_item = QListWidgetItem("Categories")
        header_item.setFlags(Qt.ItemFlag.NoItemFlags)
        self.sidebar.addItem(header_item)

        categories = [*CATEGORY_EXTENSIONS.keys(), "Other"]
        for cat in categories:
            cat_count = sum(1 for r in records if r.category == cat)
            is_sel = current_key == ("category", cat)
            item = QListWidgetItem(f"{cat} ({cat_count})")
            item.setData(Qt.ItemDataRole.UserRole, ("category", cat))
            item.setIcon(self._sidebar_icon_for("category", cat, is_sel))  # type: ignore[arg-type]
            self.sidebar.addItem(item)
            if is_sel:
                selected_row = self.sidebar.count() - 1

        self.sidebar.setCurrentRow(all_row if selected_row is None else selected_row)
        self.sidebar.blockSignals(False)

    def _on_sidebar_changed(self, current: QListWidgetItem | None, _prev: QListWidgetItem | None) -> None:
        if current is None:
            return
        meta = current.data(Qt.ItemDataRole.UserRole)
        if not meta:
            return
        self._filter_kind, self._filter_value = meta
        self._refresh_sidebar_selection_icons()
        self._rebuild_table()

    def _on_search_changed(self, text: str) -> None:
        self._search_query = text.strip().lower()
        self._rebuild_table()

    def _reset_filters(self) -> None:
        self._filter_kind, self._filter_value = "status", "all"
        self.search_edit.clear()
        self._populate_sidebar()
        self._rebuild_table()

    def _matches_filter(self, rec: DownloadRecord) -> bool:
        if self._search_query:
            q = self._search_query
            haystack = " ".join(
                (
                    rec.filename.lower(),
                    rec.url.lower(),
                    rec.category.lower(),
                    _record_source_site(rec).lower(),
                )
            )
            if q not in haystack:
                return False
        if self._filter_kind == "status":
            if self._filter_value == "all":
                return True
            if self._filter_value == "downloading":
                return rec.status in (DownloadStatus.DOWNLOADING, DownloadStatus.PROBING)
            if self._filter_value == "failed":
                return rec.status in (DownloadStatus.FAILED, DownloadStatus.CANCELLED)
            return rec.status.value == self._filter_value
        if self._filter_kind == "source_site":
            return _record_source_site(rec) == self._filter_value
        if self._filter_kind == "category":
            return rec.category == self._filter_value
        return True

    # ------------------------------------------------------------------
    # Table Population & Incremental Updates
    # ------------------------------------------------------------------

    def _rebuild_table(self) -> None:
        selected_ids = set(self._selected_download_ids())
        was_sorting = self.table.isSortingEnabled()
        self.table.setSortingEnabled(False)
        self.table.setRowCount(0)
        self._row_by_id.clear()

        visible = [r for r in self._records.values() if self._matches_filter(r)]
        visible.sort(key=lambda r: r.created_at, reverse=True)

        self.table.setRowCount(len(visible))
        for row, rec in enumerate(visible):
            self._row_by_id[rec.id] = row
            self._populate_row(row, rec, self._progress.get(rec.id))
            if rec.id in selected_ids:
                self.table.selectRow(row)

        self.table.setSortingEnabled(was_sorting)
        if visible:
            self.content_stack.setCurrentWidget(self.table)
        else:
            self.empty_state.set_filtered_mode(bool(self._records))
            self.content_stack.setCurrentWidget(self.empty_state)
        self._update_toolbar_states()

    def _populate_row(
        self,
        row: int,
        rec: DownloadRecord,
        prog: ProgressEvent | None,
    ) -> None:
        downloaded = prog.downloaded_bytes if prog else rec.downloaded_bytes
        total = prog.total_size if prog else rec.total_size
        status = prog.status if prog else rec.status
        speed = prog.speed_bps if (prog and status == DownloadStatus.DOWNLOADING) else 0.0
        eta = prog.eta_seconds if (prog and status == DownloadStatus.DOWNLOADING) else None

        site = _record_source_site(rec)
        name_item = QTableWidgetItem(rec.filename)
        name_item.setIcon(get_file_type_icon(rec.filename, rec.category))
        name_item.setData(Qt.ItemDataRole.UserRole, rec.id)
        name_item.setData(MediaTitleDelegate.ROLE_THUMB_PATH, rec.thumbnail_path)
        name_item.setData(MediaTitleDelegate.ROLE_SOURCE_SITE, site)
        name_item.setData(MediaTitleDelegate.ROLE_CATEGORY, rec.category)
        name_item.setToolTip(f"{rec.filename}\n{site} • {rec.url}")

        quality_item = QTableWidgetItem(_format_record_quality(rec))
        quality_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

        size_txt = (
            f"{format_bytes(downloaded)} / {format_bytes(total)}"
            if total is not None
            else format_bytes(downloaded)
        )
        size_item = _SortableItem(size_txt)
        size_item.setData(Qt.ItemDataRole.UserRole, total or downloaded)

        pct: float | None
        if status == DownloadStatus.COMPLETED:
            pct = 100.0
        elif total and total > 0:
            pct = min(100.0, (downloaded / total) * 100.0)
        else:
            pct = None
        prog_item = _SortableItem()
        prog_item.setData(Qt.ItemDataRole.UserRole, pct if pct is not None else -1.0)
        prog_item.setData(TableProgressDelegate.ROLE_PERCENT, pct)
        prog_item.setData(TableProgressDelegate.ROLE_STATUS, status.value)

        speed_item = _SortableItem(format_speed(speed) if speed > 0 else "--")
        speed_item.setData(Qt.ItemDataRole.UserRole, speed)

        eta_item = _SortableItem(format_duration(eta) if eta is not None else "--")
        eta_item.setData(Qt.ItemDataRole.UserRole, eta if eta is not None else float("inf"))

        if status == DownloadStatus.COMPLETED:
            status_label = "Done"
        elif prog and prog.phase and status == DownloadStatus.DOWNLOADING:
            status_label = prog.phase
        elif status == DownloadStatus.FAILED and rec.error_message:
            status_label = "Failed"
        else:
            status_label = status.value.capitalize()
        status_item = QTableWidgetItem(status_label)
        status_item.setData(StatusChipDelegate.ROLE_STATUS, status.value)
        if rec.error_message:
            status_item.setToolTip(rec.error_message)

        date_str = datetime.fromtimestamp(rec.created_at).strftime("%Y-%m-%d %H:%M")
        date_item = _SortableItem(date_str)
        date_item.setData(Qt.ItemDataRole.UserRole, rec.created_at)

        self.table.setItem(row, self.COL_FILENAME, name_item)
        self.table.setItem(row, self.COL_QUALITY, quality_item)
        self.table.setItem(row, self.COL_SIZE, size_item)
        self.table.setItem(row, self.COL_PROGRESS, prog_item)
        self.table.setItem(row, self.COL_SPEED, speed_item)
        self.table.setItem(row, self.COL_ETA, eta_item)
        self.table.setItem(row, self.COL_STATUS, status_item)
        self.table.setItem(row, self.COL_DATE, date_item)

    def _reindex_rows(self) -> None:
        self._row_by_id.clear()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, self.COL_FILENAME)
            if item is not None:
                dl_id = item.data(Qt.ItemDataRole.UserRole)
                if dl_id:
                    self._row_by_id[str(dl_id)] = row

    def _find_row_for_id(self, download_id: str) -> int | None:
        cached = self._row_by_id.get(download_id)
        if cached is not None and 0 <= cached < self.table.rowCount():
            item = self.table.item(cached, self.COL_FILENAME)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == download_id:
                return cached
        self._reindex_rows()
        return self._row_by_id.get(download_id)

    def _update_row_in_place(
        self,
        row: int,
        rec: DownloadRecord,
        prog: ProgressEvent | None,
    ) -> None:
        """Update dynamic table cells in-place without reallocating items or re-sorting."""
        downloaded = prog.downloaded_bytes if prog else rec.downloaded_bytes
        total = prog.total_size if prog else rec.total_size
        status = prog.status if prog else rec.status
        speed = prog.speed_bps if (prog and status == DownloadStatus.DOWNLOADING) else 0.0
        eta = prog.eta_seconds if (prog and status == DownloadStatus.DOWNLOADING) else None

        size_item = self.table.item(row, self.COL_SIZE)
        prog_item = self.table.item(row, self.COL_PROGRESS)
        speed_item = self.table.item(row, self.COL_SPEED)
        eta_item = self.table.item(row, self.COL_ETA)
        status_item = self.table.item(row, self.COL_STATUS)
        if not all((size_item, prog_item, speed_item, eta_item, status_item)):
            self._populate_row(row, rec, prog)
            return

        assert size_item and prog_item and speed_item and eta_item and status_item
        size_txt = (
            f"{format_bytes(downloaded)} / {format_bytes(total)}"
            if total is not None
            else format_bytes(downloaded)
        )
        size_item.setText(size_txt)
        size_item.setData(Qt.ItemDataRole.UserRole, total or downloaded)

        pct: float | None
        if status == DownloadStatus.COMPLETED:
            pct = 100.0
        elif total and total > 0:
            pct = min(100.0, (downloaded / total) * 100.0)
        else:
            pct = None
        prog_item.setData(Qt.ItemDataRole.UserRole, pct if pct is not None else -1.0)
        prog_item.setData(TableProgressDelegate.ROLE_PERCENT, pct)
        prog_item.setData(TableProgressDelegate.ROLE_STATUS, status.value)

        speed_item.setText(format_speed(speed) if speed > 0 else "--")
        speed_item.setData(Qt.ItemDataRole.UserRole, speed)

        eta_item.setText(format_duration(eta) if eta is not None else "--")
        eta_item.setData(Qt.ItemDataRole.UserRole, eta if eta is not None else float("inf"))

        if status == DownloadStatus.COMPLETED:
            status_text = "Done"
        elif status == DownloadStatus.FAILED and rec.error_message:
            status_text = "Failed"
        elif prog and prog.phase and status == DownloadStatus.DOWNLOADING:
            status_text = prog.phase
        else:
            status_text = status.value.capitalize()
        status_item.setText(status_text)
        status_item.setData(StatusChipDelegate.ROLE_STATUS, status.value)
        if rec.error_message:
            status_item.setToolTip(rec.error_message)

    def _selected_download_ids(self) -> list[str]:
        ids: list[str] = []
        seen_rows: set[int] = set()
        for idx in self.table.selectedIndexes():
            row = idx.row()
            if row in seen_rows:
                continue
            seen_rows.add(row)
            item = self.table.item(row, self.COL_FILENAME)
            if item is not None:
                dl_id = item.data(Qt.ItemDataRole.UserRole)
                if dl_id:
                    ids.append(str(dl_id))
        return ids

    # ------------------------------------------------------------------
    # Bridge Signal Handlers
    # ------------------------------------------------------------------

    def _refresh_extension_status(self) -> None:
        port = self._bridge.bridge_port
        last_ts = self._bridge.last_extension_connected_at
        c = self._theme_manager.current_theme.colors
        is_connected = last_ts is not None
        self.extension_pill.setProperty("connected", "true" if is_connected else "false")
        if is_connected:
            assert last_ts is not None
            ts_str = datetime.fromtimestamp(last_ts).strftime("%H:%M:%S")
            self.extension_pill.setText("Extension connected")
            self.extension_pill.setIcon(get_toolbar_icon("dot", color=c.success, size=10))
            port_msg = f"127.0.0.1:{port}" if port > 0 else "starting"
            self.extension_pill.setToolTip(
                f"Local bridge listening on {port_msg}\n"
                f"Extension connected (last activity: {ts_str}) — click to view pairing"
            )
        else:
            self.extension_pill.setText("Extension not paired")
            self.extension_pill.setIcon(get_toolbar_icon("dot", color=c.text_muted, size=10))
            if port > 0:
                self.extension_pill.setToolTip(
                    f"Local bridge listening on 127.0.0.1:{port}\n"
                    "No browser extension activity yet — click to pair"
                )
            else:
                self.extension_pill.setToolTip("Local bridge starting — click to view pairing")
        style = self.extension_pill.style()
        if style is not None:
            style.unpolish(self.extension_pill)
            style.polish(self.extension_pill)
        self.extension_pill.updateGeometry()
        if self.top_header.layout() is not None:
            self.top_header.layout().activate()

    def _on_engine_ready(self, settings: AppSettings) -> None:
        self._on_settings_applied(settings)
        self._refresh_extension_status()

    def _on_bridge_ready(self, _port: int, _token: str) -> None:
        self._refresh_extension_status()

    def _on_extension_connected(self, _timestamp: float) -> None:
        self._refresh_extension_status()

    def _on_downloads_loaded(self, records: list[DownloadRecord]) -> None:
        self._records = {r.id: r for r in records}
        for dl_id in list(self._progress.keys()):
            if dl_id not in self._records:
                self._progress.pop(dl_id, None)
        self._populate_sidebar()
        self._rebuild_table()
        self._refresh_dashboard(push_graph=False)

    def _on_download_upserted(self, rec: DownloadRecord) -> None:
        self._records[rec.id] = rec
        self._populate_sidebar()
        row = self._find_row_for_id(rec.id)
        if self._matches_filter(rec):
            if row is None:
                self._rebuild_table()
            else:
                name_item = self.table.item(row, self.COL_FILENAME)
                if name_item is not None:
                    site = _record_source_site(rec)
                    if name_item.text() != rec.filename:
                        name_item.setText(rec.filename)
                        name_item.setIcon(get_file_type_icon(rec.filename, rec.category))
                    name_item.setData(MediaTitleDelegate.ROLE_THUMB_PATH, rec.thumbnail_path)
                    name_item.setData(MediaTitleDelegate.ROLE_SOURCE_SITE, site)
                    name_item.setData(MediaTitleDelegate.ROLE_CATEGORY, rec.category)
                    name_item.setToolTip(f"{rec.filename}\n{site} • {rec.url}")
                quality_item = self.table.item(row, self.COL_QUALITY)
                if quality_item is not None:
                    quality_item.setText(_format_record_quality(rec))
                self._update_row_in_place(row, rec, self._progress.get(rec.id))
        elif row is not None:
            self._rebuild_table()
        self._update_toolbar_states()
        self._refresh_dashboard(push_graph=False)

    def _on_progress_received(self, event: ProgressEvent) -> None:
        self._progress[event.download_id] = event
        rec = self._records.get(event.download_id)
        if rec is None:
            return
        rec.downloaded_bytes = event.downloaded_bytes
        rec.total_size = event.total_size
        rec.status = event.status

        row = self._find_row_for_id(event.download_id)
        if row is not None:
            self._update_row_in_place(row, rec, event)

    def _on_status_changed(self, event: StatusChangeEvent) -> None:
        rec = self._records.get(event.download_id)
        if rec is not None:
            rec.status = event.new_status
            rec.error_message = event.error_message
            if event.new_status != DownloadStatus.DOWNLOADING:
                self._progress.pop(event.download_id, None)

        if self._settings.notifications_enabled and QSystemTrayIcon.isSystemTrayAvailable():
            name = rec.filename if rec else event.download_id[:10]
            if event.new_status == DownloadStatus.COMPLETED:
                self.tray_icon.showMessage(
                    "Download Complete",
                    f"{name} finished downloading.",
                    QSystemTrayIcon.MessageIcon.Information,
                    4000,
                )
            elif event.new_status == DownloadStatus.FAILED:
                self.tray_icon.showMessage(
                    "Download Failed",
                    f"{name}: {event.error_message or 'Error'}",
                    QSystemTrayIcon.MessageIcon.Warning,
                    5000,
                )

        self._populate_sidebar()
        self._update_toolbar_states()
        self._refresh_dashboard(push_graph=False)

    def _on_settings_applied(self, settings: AppSettings) -> None:
        self._settings = settings.normalized()
        if not self._theme_manager.get_theme(self._settings.theme).is_light:
            self._last_dark_theme_id = self._settings.theme
        self._apply_theme(self._settings.theme)
        self._update_disk_space_label()

    def _on_error(self, message: str) -> None:
        self.paste_bar.set_status(message, is_error=True)

    # ------------------------------------------------------------------
    # Actions & Dialogs
    # ------------------------------------------------------------------

    def _open_add_dialog(self, prefill_url: str = "") -> None:
        url = prefill_url
        if not url:
            clip = QApplication.clipboard()
            if clip is not None:
                text = clip.text().strip()
                if text.startswith(("http://", "https://")) and "\n" not in text:
                    url = text

        dlg = AddUrlDialog(
            bridge=self._bridge,
            default_dir=self._settings.default_download_dir,
            default_segments=self._settings.default_segments,
            initial_url=url,
            parent=self,
        )
        if dlg.exec() == AddUrlDialog.DialogCode.Accepted and dlg.result_request is not None:
            self._bridge.add_download(dlg.result_request, start_immediately=dlg.start_immediately)

    def _resume_selected(self) -> None:
        for dl_id in self._selected_download_ids():
            self._bridge.resume_download(dl_id)

    def _pause_selected(self) -> None:
        for dl_id in self._selected_download_ids():
            self._bridge.pause_download(dl_id)

    def _delete_selected(self, delete_file: bool = False) -> None:
        ids = self._selected_download_ids()
        if not ids:
            return
        msg = (
            f"Delete {len(ids)} selected download(s) AND remove downloaded file(s) from disk?"
            if delete_file
            else f"Remove {len(ids)} selected download(s) from the list?"
        )
        answer = QMessageBox.question(
            self,
            "Confirm Delete",
            msg,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            for dl_id in ids:
                self._bridge.delete_download(dl_id, delete_file=delete_file)

    def _open_selected_details(self) -> None:
        ids = self._selected_download_ids()
        if not ids:
            return
        rec = self._records.get(ids[0])
        if rec is None:
            return
        dlg = DownloadDetailsDialog(self._bridge, rec, parent=self)
        dlg.exec()

    def _open_extension_pairing(self) -> None:
        self._open_settings(initial_tab=2)

    def _open_settings(self, _checked: bool = False, *, initial_tab: int = 0) -> None:
        dlg = SettingsDialog(
            self._settings,
            bridge_port=self._bridge.bridge_port,
            bridge_token=self._bridge.bridge_token,
            on_regenerate_token=self._bridge.regenerate_bridge_token,
            on_open_site_logins=self._open_site_logins,
            on_check_updates=self._bridge.check_for_updates,
            on_update_ytdlp=self._bridge.update_ytdlp_async,
            theme_manager=self._theme_manager,
            initial_tab=initial_tab,
            last_extension_seen=self._bridge.last_extension_connected_at,
            parent=self,
        )
        self._bridge.bridge_ready.connect(dlg.update_bridge_info)
        self._bridge.extension_connected.connect(dlg.update_extension_status)
        self._bridge.ytdlp_update_finished.connect(dlg.on_ytdlp_update_result)
        try:
            if dlg.exec() == SettingsDialog.DialogCode.Accepted and dlg.saved_settings is not None:
                if dlg.saved_settings.start_with_windows != self._settings.start_with_windows:
                    set_windows_autostart(dlg.saved_settings.start_with_windows)
                self._bridge.save_settings(dlg.saved_settings)
        finally:
            for sig, slot in (
                (self._bridge.bridge_ready, dlg.update_bridge_info),
                (self._bridge.extension_connected, dlg.update_extension_status),
                (self._bridge.ytdlp_update_finished, dlg.on_ytdlp_update_result),
            ):
                try:
                    sig.disconnect(slot)
                except (RuntimeError, TypeError):
                    pass

    def _open_batch_dialog(self) -> None:
        dlg = BatchDownloadDialog(
            default_dir=self._settings.default_download_dir,
            default_segments=self._settings.default_segments,
            parent=self,
        )
        if dlg.exec() == BatchDownloadDialog.DialogCode.Accepted and dlg.result_requests:
            self._bridge.add_batch_downloads(
                dlg.result_requests,
                start_immediately=dlg.start_immediately,
            )

    def _on_paste_link_submitted(self, url: str) -> None:
        platform = detect_media_platform(url) or "Media Site"
        self._paste_probe_tag = uuid.uuid4().hex
        self._paste_probe_url = url
        self.paste_bar.set_loading(True, f"{platform} detected — fetching info...")
        self._bridge.probe_media_url(self._paste_probe_tag, url)

    def _on_paste_probe_finished(self, tag: str, result: MediaProbeResult) -> None:
        if tag != self._paste_probe_tag:
            return
        self._paste_probe_tag = ""
        self.paste_bar.set_loading(False)
        self.paste_bar.set_status(f"Ready: {result.title} ({result.platform})")
        self._open_media_dialog(prefill_url=result.url, probe_result=result)

    def _on_paste_probe_failed(self, tag: str, message: str) -> None:
        if tag != self._paste_probe_tag:
            return
        self._paste_probe_tag = ""
        self.paste_bar.set_status(f"Fetch failed: {message}", is_error=True)

    def _open_media_dialog(
        self,
        prefill_url: str = "",
        probe_result: MediaProbeResult | None = None,
    ) -> None:
        target_url = prefill_url
        if not target_url and probe_result is None:
            bar_text = self.paste_bar.url_edit.text().strip()
            if bar_text.startswith(("http://", "https://")):
                target_url = bar_text
        dlg = MediaDownloadDialog(
            bridge=self._bridge,
            default_dir=self._settings.default_download_dir,
            initial_url=target_url,
            default_video_quality=self._settings.default_video_quality,
            default_audio_format=self._settings.default_audio_format,
            default_video_dir=self._settings.default_video_dir,
            default_music_dir=self._settings.default_music_dir,
            initial_probe_result=probe_result,
            parent=self,
        )
        if dlg.exec() == MediaDownloadDialog.DialogCode.Accepted and dlg.selected_jobs:
            for options in dlg.selected_jobs:
                self._bridge.add_media_download(options)
            if probe_result is not None or target_url == self.paste_bar.url_edit.text().strip():
                self.paste_bar.clear_input()

    def _on_ytdlp_startup_check(self, current: str, latest: str, available: bool) -> None:
        if available:
            self.paste_bar.set_status(
                f"yt-dlp update available: v{latest} (installed: v{current or 'none'}) — update in Settings > Media"
            )

    def _open_site_logins(self) -> None:
        dlg = SiteLoginsDialog(self._bridge, parent=self)
        dlg.exec()

    def _build_about_dialog(self) -> QMessageBox:
        """Create the About VDM dialog displaying version and local data paths."""
        box = QMessageBox(self)
        box.setWindowTitle(f"About {__app_name__}")
        box.setIconPixmap(get_app_icon(64).pixmap(64, 64))
        box.setText(f"<b>{__app_name__} v{__version__}</b>")
        box.setInformativeText(
            f"{__app_name__} is a free, open-source, high-speed segmented download manager "
            "with browser extension and media support.\n\n"
            "License: MIT License\n"
            f"Data Folder: {get_app_data_dir(create=False)}\n"
            f"Log Folder: {get_default_log_dir(create=False)}"
        )
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        return box

    def _open_about(self) -> None:
        self._build_about_dialog().exec()

    def _on_hook_completed(self, _dl_id: str, filename: str, ok: bool, message: str) -> None:
        summary = f"Post-download scan ({filename}): {message}"
        if not ok:
            self.paste_bar.set_status(summary, is_error=True)
        if not ok and self._settings.notifications_enabled and QSystemTrayIcon.isSystemTrayAvailable():
            self.tray_icon.showMessage(
                "Security Scan Warning",
                summary,
                QSystemTrayIcon.MessageIcon.Warning,
                6000,
            )

    def _on_update_check_finished(self, info: UpdateInfo) -> None:
        if info.update_available:
            box = QMessageBox(self)
            box.setWindowTitle("Update Available")
            box.setIcon(QMessageBox.Icon.Information)
            box.setText(
                f"A new version of VDM is available: v{info.latest_version} "
                f"(current: v{info.current_version})."
            )
            if info.notes:
                box.setDetailedText(info.notes)
            open_btn = box.addButton("Open Release Page", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("Later", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() == open_btn:
                QDesktopServices.openUrl(QUrl(info.release_url))
        else:
            QMessageBox.information(
                self,
                "Up to Date",
                f"VDM v{info.current_version} is already the latest version.",
            )

    def _on_update_check_failed(self, error_message: str) -> None:
        QMessageBox.warning(self, "Update Check Failed", error_message)

    def _open_scheduler(self) -> None:
        dlg = SchedulerDialog(self._settings, parent=self)
        if dlg.exec() == SchedulerDialog.DialogCode.Accepted and dlg.updated_settings is not None:
            self._bridge.save_settings(dlg.updated_settings)
            if dlg.action_requested == "start_queue":
                self._bridge.start_queue()
            elif dlg.action_requested == "stop_queue":
                self._bridge.pause_all()

    def _show_context_menu(self, pos: object) -> None:
        ids = self._selected_download_ids()
        if not ids:
            return
        rec = self._records.get(ids[0])
        if rec is None:
            return

        menu = QMenu(self)
        open_file_act = menu.addAction("Open File")
        open_file_act.setEnabled(
            rec.status == DownloadStatus.COMPLETED and Path(rec.final_path).exists()
        )
        open_file_act.triggered.connect(lambda: self._open_file(rec))

        open_folder_act = menu.addAction("Open Folder")
        open_folder_act.triggered.connect(lambda: self._open_folder(rec))

        copy_link_act = menu.addAction("Copy Link")
        copy_link_act.triggered.connect(lambda: self._copy_link(rec.url))

        redownload_act = menu.addAction("Redownload")
        redownload_act.triggered.connect(lambda: self._open_add_dialog(prefill_url=rec.url))

        menu.addSeparator()
        if rec.status in (DownloadStatus.DOWNLOADING, DownloadStatus.PROBING, DownloadStatus.QUEUED):
            pause_act = menu.addAction("Pause")
            pause_act.triggered.connect(self._pause_selected)
        elif rec.status != DownloadStatus.COMPLETED:
            resume_act = menu.addAction("Resume")
            resume_act.triggered.connect(self._resume_selected)

        remove_act = menu.addAction("Remove from List")
        remove_act.triggered.connect(lambda: self._delete_selected(delete_file=False))
        delete_disk_act = menu.addAction("Delete File from Disk")
        delete_disk_act.triggered.connect(lambda: self._delete_selected(delete_file=True))

        menu.addSeparator()
        props_act = menu.addAction("Properties / Segments")
        props_act.triggered.connect(self._open_selected_details)

        menu.exec(self.table.viewport().mapToGlobal(pos))  # type: ignore[arg-type]

    def _open_file(self, rec: DownloadRecord) -> None:
        path = Path(rec.final_path)
        if path.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _open_folder(self, rec: DownloadRecord) -> None:
        final_path = Path(rec.final_path)
        if sys.platform == "win32" and final_path.exists():
            subprocess.Popen(["explorer", "/select,", str(final_path)])
            return
        folder = final_path.parent if final_path.parent.exists() else Path(rec.dest_dir)
        if folder.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def _copy_link(self, url: str) -> None:
        clip = QApplication.clipboard()
        if clip is not None:
            self._suppress_clipboard_once = True
            clip.setText(url)

    def _update_toolbar_states(self) -> None:
        ids = self._selected_download_ids()
        has_sel = bool(ids)
        can_resume = any(
            self._records[i].status in (DownloadStatus.PAUSED, DownloadStatus.FAILED, DownloadStatus.QUEUED, DownloadStatus.CANCELLED)
            for i in ids
            if i in self._records
        )
        can_pause = any(
            self._records[i].status in (DownloadStatus.DOWNLOADING, DownloadStatus.PROBING, DownloadStatus.QUEUED)
            for i in ids
            if i in self._records
        )
        self.resume_action.setEnabled(can_resume)
        self.pause_action.setEnabled(can_pause)
        self.delete_action.setEnabled(has_sel)

    # ------------------------------------------------------------------
    # Housekeeping, Status Bar, Clipboard & Tray
    # ------------------------------------------------------------------

    def _get_free_disk_bytes(self) -> int | None:
        target = Path(self._settings.default_download_dir)
        try:
            probe_dir = target if target.exists() else Path.home()
            return shutil.disk_usage(probe_dir).free
        except OSError:
            return None

    def _refresh_dashboard(self, push_graph: bool = True) -> None:
        active = [
            r for r in self._records.values()
            if r.status in (DownloadStatus.DOWNLOADING, DownloadStatus.PROBING)
        ]
        total_speed = sum(
            self._progress[r.id].speed_bps
            for r in active
            if r.id in self._progress
        )
        today = datetime.now().date()
        completed_today = sum(
            1
            for r in self._records.values()
            if r.status == DownloadStatus.COMPLETED
            and datetime.fromtimestamp(r.completed_at or r.updated_at or r.created_at).date() == today
        )
        free_bytes = self._get_free_disk_bytes()

        if push_graph:
            self.dashboard.update_metrics(total_speed, len(active), completed_today, free_bytes)
        else:
            self.dashboard.speed_card.value_label.setText(format_speed(total_speed))
            self.dashboard.active_card.value_label.setText(str(len(active)))
            self.dashboard.completed_today_card.value_label.setText(str(completed_today))
            self.dashboard.disk_card.value_label.setText(
                format_bytes(free_bytes) if free_bytes is not None else "--"
            )

    def _on_housekeeping_tick(self) -> None:
        self._refresh_dashboard(push_graph=True)
        self._evaluate_scheduler()

    def _update_disk_space_label(self) -> None:
        free_bytes = self._get_free_disk_bytes()
        txt = format_bytes(free_bytes) if free_bytes is not None else "--"
        self.dashboard.disk_card.value_label.setText(txt)

    def _evaluate_scheduler(self) -> None:
        if not self._settings.scheduler_enabled:
            self._scheduler_active_window = None
            return
        now = QTime.currentTime()
        start = QTime.fromString(self._settings.scheduler_start_time, "HH:mm")
        stop = QTime.fromString(self._settings.scheduler_stop_time, "HH:mm")
        if start <= stop:
            in_window = start <= now <= stop
        else:
            # Overnight schedule (e.g. 23:00 -> 06:00)
            in_window = now >= start or now <= stop

        if in_window != self._scheduler_active_window:
            self._scheduler_active_window = in_window
            if in_window:
                self._bridge.start_queue()
            else:
                self._bridge.pause_all()

    def _on_clipboard_changed(self) -> None:
        if self._suppress_clipboard_once:
            self._suppress_clipboard_once = False
            return
        if not self._settings.clipboard_monitor:
            return
        clip = QApplication.clipboard()
        if clip is None:
            return
        text = clip.text().strip()
        if not text.startswith(("http://", "https://")) or "\n" in text:
            return
        if text == self._last_clipboard_url:
            return
        self._last_clipboard_url = text
        self._offer_clipboard_download(text)

    def _offer_clipboard_download(self, url: str) -> None:
        """Ask the user cleanly whether to download a newly copied URL."""
        self._restore_from_tray()
        box = QMessageBox(self)
        box.setWindowTitle("Download Copied Link?")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText("VDM detected a link in your clipboard:")
        box.setInformativeText(url)
        dl_btn = box.addButton("Download...", QMessageBox.ButtonRole.AcceptRole)
        media_btn = box.addButton("Video Downloader...", QMessageBox.ButtonRole.ActionRole)
        box.addButton("Ignore", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked == dl_btn:
            self._open_add_dialog(prefill_url=url)
        elif clicked == media_btn:
            self._open_media_dialog(prefill_url=url)

    def _toggle_theme(self) -> None:
        current = self._theme_manager.current_theme
        if current.is_light:
            next_theme = self._last_dark_theme_id or DEFAULT_THEME_ID
        else:
            self._last_dark_theme_id = current.id
            next_theme = DEFAULT_LIGHT_THEME_ID
        self._settings.follow_windows_theme = False
        self._settings.theme = next_theme
        self._apply_theme(next_theme)
        self._bridge.save_settings(self._settings)

    def _apply_theme(self, theme: str) -> None:
        normalized = self._theme_manager.normalize_theme_id(theme)
        self._settings.theme = normalized
        effective = self._theme_manager.resolve_effective_theme_id(
            normalized,
            self._settings.follow_windows_theme,
        )
        self._theme_manager.apply_theme(effective)

    def _on_os_color_scheme_changed(self, _scheme: object) -> None:
        if self._settings.follow_windows_theme:
            self._apply_theme(self._settings.theme)

    def _refresh_table_icons(self, theme: Theme) -> None:
        for row in range(self.table.rowCount()):
            item = self.table.item(row, self.COL_FILENAME)
            if item is None:
                continue
            dl_id = item.data(Qt.ItemDataRole.UserRole)
            rec = self._records.get(str(dl_id)) if dl_id else None
            if rec is not None:
                item.setIcon(get_file_type_icon(rec.filename, rec.category, colors=theme.colors))

    def _on_theme_changed(self, theme: Theme) -> None:
        c = theme.colors
        for action, icon_name, token_name in self._toolbar_icon_specs:
            color = str(getattr(c, token_name))
            action.setIcon(get_toolbar_icon(icon_name, color=color))

        self.title_delegate.set_theme(theme)
        self.progress_delegate.set_theme(theme)
        self.status_delegate.set_theme(theme)
        self.paste_bar.set_theme(theme)
        self.empty_state.set_theme(theme)
        self.dashboard.set_theme(theme)
        self.unlock_toast.set_theme(theme)
        self._refresh_sidebar_selection_icons()
        self._refresh_table_icons(theme)
        self._refresh_extension_status()

        self._search_icon_action.setIcon(get_toolbar_icon("search", color=c.text_muted, size=16))
        if theme.is_light:
            self.theme_toggle_btn.setText("Dark Theme")
            self.theme_toggle_btn.setIcon(get_toolbar_icon("moon", color=c.text, size=16))
        else:
            self.theme_toggle_btn.setText("Light Theme")
            self.theme_toggle_btn.setIcon(get_toolbar_icon("sun", color=c.warning, size=16))

        self.table.viewport().update()

    def _on_stats_updated(self, stats: DownloadStats) -> None:
        self._theme_manager.set_stats(stats)

    def _on_unlocked_themes_loaded(self, unlocked_map: dict[str, bool]) -> None:
        self._theme_manager.set_unlocked_themes(unlocked_map.keys())
        self._apply_theme(self._settings.theme)

    def _on_themes_unlocked(self, theme_ids: list[str]) -> None:
        if not theme_ids:
            return
        self._theme_manager.set_unlocked_themes(
            {t.id for t in self._theme_manager.list_themes() if self._theme_manager.is_theme_unlocked(t.id)}
            | set(theme_ids)
        )
        for tid in theme_ids:
            theme = self._theme_manager.get_theme(tid)
            self._bridge.mark_theme_notified(tid)
            if QSystemTrayIcon.isSystemTrayAvailable():
                self.tray_icon.showMessage(
                    "Theme Unlocked",
                    f"New theme unlocked: {theme.name}",
                    QSystemTrayIcon.MessageIcon.Information,
                    5000,
                )
            self.unlock_toast.show_unlocked(theme)
            self._position_unlock_toast()

    def _on_unlock_toast_apply(self, theme_id: str) -> None:
        if not self._theme_manager.is_theme_unlocked(theme_id):
            return
        self._settings.follow_windows_theme = False
        self._settings.theme = theme_id
        self._apply_theme(theme_id)
        self._bridge.save_settings(self._settings)

    def _position_unlock_toast(self) -> None:
        cw = self.centralWidget()
        if cw is None:
            return
        self.unlock_toast.adjustSize()
        margin = 16
        bottom_offset = self.dashboard.height() + margin
        x = max(margin, cw.width() - self.unlock_toast.width() - margin)
        y = max(margin, cw.height() - self.unlock_toast.height() - bottom_offset)
        self.unlock_toast.move(x, y)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if hasattr(self, "unlock_toast") and self.unlock_toast.isVisible():
            self._position_unlock_toast()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.DoubleClick,
            QSystemTrayIcon.ActivationReason.Trigger,
        ):
            self.show_and_activate()

    def _center_on_primary_screen(self) -> None:
        """Place the window centered on the primary screen's available geometry."""
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        w = min(self.width(), max(640, avail.width() - 40))
        h = min(self.height(), max(480, avail.height() - 40))
        self.resize(w, h)
        x = avail.x() + (avail.width() - w) // 2
        y = avail.y() + (avail.height() - h) // 2
        self.move(x, y)

    def show_and_activate(self) -> None:
        """Show, restore if minimized/hidden, raise, and focus the main window."""
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            if not avail.intersects(self.frameGeometry()):
                self._center_on_primary_screen()

        self.setWindowState(
            (self.windowState() & ~Qt.WindowState.WindowMinimized) | Qt.WindowState.WindowActive
        )
        self.show()
        self.showNormal()
        self.raise_()
        self.activateWindow()
        if sys.platform == "win32":
            try:
                import ctypes

                hwnd = int(self.winId())
                ctypes.windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE (overrides SW_HIDE)
                ctypes.windll.user32.SetForegroundWindow(hwnd)
            except Exception:
                pass

    def _restore_from_tray(self) -> None:
        self.show_and_activate()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not self._printed_window_shown and self.isVisible():
            self._printed_window_shown = True
            logger.info("Main window shown")

    def _quit_application(self) -> None:
        self._force_quit = True
        self.close()

    def closeEvent(self, event: QCloseEvent) -> None:
        if (
            not self._force_quit
            and self._settings.minimize_to_tray
            and QSystemTrayIcon.isSystemTrayAvailable()
            and self.tray_icon.isVisible()
        ):
            self.hide()
            self.tray_icon.showMessage(
                "VDM",
                "VDM is still running in the system tray.",
                QSystemTrayIcon.MessageIcon.Information,
                2500,
            )
            event.ignore()
            return

        self._housekeeping_timer.stop()
        try:
            self._theme_manager.theme_changed.disconnect(self._on_theme_changed)
        except (RuntimeError, TypeError):
            pass
        self.tray_icon.hide()
        self._bridge.stop()
        super().closeEvent(event)
        app = QApplication.instance()
        if app is not None:
            app.quit()
