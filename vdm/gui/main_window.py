"""Main desktop window for VDM."""

from __future__ import annotations

import shutil
import subprocess
import sys
import uuid
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTime, QTimer, QUrl
from PySide6.QtGui import QAction, QCloseEvent, QDesktopServices, QGuiApplication, QKeySequence, QShowEvent
from PySide6.QtWidgets import (
    QApplication,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QSizePolicy,
    QSplitter,
    QStatusBar,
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
from vdm.db.models import DownloadRecord, DownloadStatus
from vdm.gui.add_url_dialog import AddUrlDialog
from vdm.gui.batch_dialog import BatchDownloadDialog
from vdm.gui.bridge import EngineBridge
from vdm.gui.details_dialog import DownloadDetailsDialog
from vdm.gui.icons import get_app_icon, get_toolbar_icon
from vdm.gui.logins_dialog import SiteLoginsDialog
from vdm.gui.media_dialog import MediaDownloadDialog
from vdm.gui.scheduler_dialog import SchedulerDialog
from vdm.gui.settings_dialog import SettingsDialog
from vdm.gui.settings_store import AppSettings, set_windows_autostart
from vdm.gui.themes import get_stylesheet
from vdm.gui.widgets.paste_bar import PasteVideoLinkBar
from vdm.gui.widgets.segment_bar import TableProgressDelegate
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
    COL_SIZE = 1
    COL_PROGRESS = 2
    COL_SPEED = 3
    COL_ETA = 4
    COL_STATUS = 5
    COL_DATE = 6

    def __init__(self, bridge: EngineBridge, initial_settings: AppSettings | None = None) -> None:
        super().__init__()
        self._bridge = bridge
        self._settings = (initial_settings or AppSettings()).normalized()
        self._records: dict[str, DownloadRecord] = {}
        self._progress: dict[str, ProgressEvent] = {}
        self._row_by_id: dict[str, int] = {}
        self._filter_kind: str = "status"
        self._filter_value: str = "all"
        self._last_clipboard_url: str = ""
        self._suppress_clipboard_once = False
        self._force_quit = False
        self._scheduler_active_window: bool | None = None
        self._printed_window_shown = False
        self._paste_probe_tag: str = ""
        self._paste_probe_url: str = ""

        self.setWindowTitle("VDM")
        self.setWindowIcon(get_app_icon())
        self.resize(1100, 700)
        self._center_on_primary_screen()

        self._build_toolbar()
        self._build_central()
        self._build_statusbar()
        self._build_tray()
        self._connect_signals()

        self._apply_theme(self._settings.theme)

        # Periodic status bar & scheduler timer (1s)
        self._housekeeping_timer = QTimer(self)
        self._housekeeping_timer.setInterval(1000)
        self._housekeeping_timer.timeout.connect(self._on_housekeeping_tick)
        self._housekeeping_timer.start()

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------

    def _build_toolbar(self) -> None:
        self.toolbar = QToolBar("Main Toolbar")
        self.toolbar.setMovable(False)
        self.toolbar.setIconSize(QSize(18, 18))
        self.toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.addToolBar(self.toolbar)

        self.add_action = self._add_toolbar_button(
            "Add URL", "add", "#39FF14", self._open_add_dialog,
            shortcut=QKeySequence("Ctrl+N"), object_name="PrimaryAction",
        )
        self.batch_action = self._add_toolbar_button(
            "Batch", "batch", "#86efac", self._open_batch_dialog,
        )
        self.media_action = self._add_toolbar_button(
            "Video Downloader", "video", "#38bdf8", self._open_media_dialog,
        )
        self.toolbar.addSeparator()
        self.resume_action = self._add_toolbar_button("Resume", "resume", "#4ade80", self._resume_selected)
        self.pause_action = self._add_toolbar_button("Pause", "pause", "#fbbf24", self._pause_selected)
        self.pause_all_action = self._add_toolbar_button("Pause All", "pause_all", "#f59e0b", self._bridge.pause_all)
        self.delete_action = self._add_toolbar_button(
            "Delete", "delete", "#f87171", self._delete_selected,
            shortcut=QKeySequence(QKeySequence.StandardKey.Delete),
        )

        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.toolbar.addWidget(spacer)

        self.scheduler_action = self._add_toolbar_button("Scheduler", "scheduler", "#9aa8b8", self._open_scheduler)
        self.settings_action = self._add_toolbar_button("Settings", "settings", "#9aa8b8", self._open_settings)
        self.about_action = self._add_toolbar_button("About", "info", "#9aa8b8", self._open_about)

    def _add_toolbar_button(
        self,
        text: str,
        icon_name: str,
        icon_color: str,
        slot: object,
        shortcut: QKeySequence | None = None,
        object_name: str | None = None,
    ) -> QAction:
        action = QAction(get_toolbar_icon(icon_name, color=icon_color), text, self)
        if shortcut is not None:
            action.setShortcut(shortcut)
        action.triggered.connect(slot)  # type: ignore[arg-type]
        self.toolbar.addAction(action)
        btn = self.toolbar.widgetForAction(action)
        if isinstance(btn, QToolButton) and object_name:
            btn.setObjectName(object_name)
        return action

    def _build_central(self) -> None:
        central = QWidget()
        central_layout = QVBoxLayout(central)
        central_layout.setContentsMargins(0, 0, 0, 0)
        central_layout.setSpacing(0)

        self.paste_bar = PasteVideoLinkBar()
        self.paste_bar.link_submitted.connect(self._on_paste_link_submitted)
        central_layout.addWidget(self.paste_bar)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.sidebar = QListWidget()
        self.sidebar.setObjectName("Sidebar")
        self.sidebar.setMinimumWidth(190)
        self.sidebar.setMaximumWidth(250)
        self.sidebar.currentItemChanged.connect(self._on_sidebar_changed)
        splitter.addWidget(self.sidebar)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["Filename", "Size", "Progress", "Speed", "ETA", "Status", "Date Added"]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        self.table.doubleClicked.connect(self._open_selected_details)
        self.table.itemSelectionChanged.connect(self._update_toolbar_states)

        self.table.setItemDelegateForColumn(self.COL_PROGRESS, TableProgressDelegate(self.table))

        header = self.table.horizontalHeader()
        header.sortIndicatorChanged.connect(self._reindex_rows)
        header.setSectionResizeMode(self.COL_FILENAME, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(self.COL_SIZE, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_PROGRESS, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(self.COL_PROGRESS, 175)
        header.setSectionResizeMode(self.COL_SPEED, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_ETA, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_STATUS, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_DATE, QHeaderView.ResizeMode.ResizeToContents)

        splitter.addWidget(self.table)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        central_layout.addWidget(splitter, 1)
        self.setCentralWidget(central)

        self._populate_sidebar()

    def _build_statusbar(self) -> None:
        status = QStatusBar()
        self.setStatusBar(status)
        self.total_speed_label = QLabel("Speed: 0 B/s")
        self.active_count_label = QLabel("Active: 0")
        self.bridge_status_label = QLabel("Bridge: starting...")
        self.disk_space_label = QLabel("Free disk: --")

        status.addWidget(self.total_speed_label)
        status.addWidget(QLabel("  |  "))
        status.addWidget(self.active_count_label)
        status.addWidget(QLabel("  |  "))
        status.addWidget(self.bridge_status_label)
        status.addPermanentWidget(self.disk_space_label)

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
        self._bridge.error_occurred.connect(self._on_error)

        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.dataChanged.connect(self._on_clipboard_changed)

    # ------------------------------------------------------------------
    # Sidebar & Filtering
    # ------------------------------------------------------------------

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

        status_items = [
            ("All", "all"),
            ("Downloading", "downloading"),
            ("Completed", "completed"),
            ("Queued", "queued"),
            ("Paused", "paused"),
            ("Failed", "failed"),
        ]
        selected_row = 0
        for label, key in status_items:
            item = QListWidgetItem(f"{label} ({counts[key]})")
            item.setData(Qt.ItemDataRole.UserRole, ("status", key))
            self.sidebar.addItem(item)
            if current_key == ("status", key):
                selected_row = self.sidebar.count() - 1

        social_header = QListWidgetItem("Social Media")
        social_header.setFlags(Qt.ItemFlag.NoItemFlags)
        self.sidebar.addItem(social_header)

        for site in SOCIAL_MEDIA_SITES:
            site_count = sum(1 for r in records if _record_source_site(r) == site)
            item = QListWidgetItem(f"  {site} ({site_count})")
            item.setData(Qt.ItemDataRole.UserRole, ("source_site", site))
            self.sidebar.addItem(item)
            if current_key == ("source_site", site):
                selected_row = self.sidebar.count() - 1

        header_item = QListWidgetItem("CATEGORIES")
        header_item.setFlags(Qt.ItemFlag.NoItemFlags)
        self.sidebar.addItem(header_item)

        categories = [*CATEGORY_EXTENSIONS.keys(), "Other"]
        for cat in categories:
            cat_count = sum(1 for r in records if r.category == cat)
            item = QListWidgetItem(f"  {cat} ({cat_count})")
            item.setData(Qt.ItemDataRole.UserRole, ("category", cat))
            self.sidebar.addItem(item)
            if current_key == ("category", cat):
                selected_row = self.sidebar.count() - 1

        self.sidebar.setCurrentRow(selected_row)
        self.sidebar.blockSignals(False)

    def _on_sidebar_changed(self, current: QListWidgetItem | None, _prev: QListWidgetItem | None) -> None:
        if current is None:
            return
        meta = current.data(Qt.ItemDataRole.UserRole)
        if not meta:
            return
        self._filter_kind, self._filter_value = meta
        self._rebuild_table()

    def _matches_filter(self, rec: DownloadRecord) -> bool:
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

        name_item = QTableWidgetItem(rec.filename)
        name_item.setData(Qt.ItemDataRole.UserRole, rec.id)
        name_item.setToolTip(rec.url)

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

        status_label = prog.phase if (prog and prog.phase and status == DownloadStatus.DOWNLOADING) else status.value.capitalize()
        if status == DownloadStatus.FAILED and rec.error_message:
            status_label = "Failed"
        status_item = QTableWidgetItem(status_label)
        if rec.error_message:
            status_item.setToolTip(rec.error_message)

        date_str = datetime.fromtimestamp(rec.created_at).strftime("%Y-%m-%d %H:%M")
        date_item = _SortableItem(date_str)
        date_item.setData(Qt.ItemDataRole.UserRole, rec.created_at)

        self.table.setItem(row, self.COL_FILENAME, name_item)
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

        if status == DownloadStatus.FAILED and rec.error_message:
            status_text = "Failed"
        elif prog and prog.phase and status == DownloadStatus.DOWNLOADING:
            status_text = prog.phase
        else:
            status_text = status.value.capitalize()
        status_item.setText(status_text)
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

    def _on_engine_ready(self, settings: AppSettings) -> None:
        self._on_settings_applied(settings)
        if self._bridge.bridge_port > 0:
            self.bridge_status_label.setText(f"Extension Bridge: 127.0.0.1:{self._bridge.bridge_port}")

    def _on_bridge_ready(self, port: int, _token: str) -> None:
        self.bridge_status_label.setText(f"Extension Bridge: 127.0.0.1:{port}")

    def _on_downloads_loaded(self, records: list[DownloadRecord]) -> None:
        self._records = {r.id: r for r in records}
        for dl_id in list(self._progress.keys()):
            if dl_id not in self._records:
                self._progress.pop(dl_id, None)
        self._populate_sidebar()
        self._rebuild_table()

    def _on_download_upserted(self, rec: DownloadRecord) -> None:
        self._records[rec.id] = rec
        self._populate_sidebar()
        row = self._find_row_for_id(rec.id)
        if self._matches_filter(rec):
            if row is None:
                self._rebuild_table()
            else:
                name_item = self.table.item(row, self.COL_FILENAME)
                if name_item is not None and name_item.text() != rec.filename:
                    name_item.setText(rec.filename)
                self._update_row_in_place(row, rec, self._progress.get(rec.id))
        elif row is not None:
            self._rebuild_table()
        self._update_toolbar_states()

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

    def _on_settings_applied(self, settings: AppSettings) -> None:
        self._settings = settings.normalized()
        self._apply_theme(self._settings.theme)
        self._update_disk_space_label()

    def _on_error(self, message: str) -> None:
        self.statusBar().showMessage(message, 5000)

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

    def _open_settings(self) -> None:
        dlg = SettingsDialog(
            self._settings,
            bridge_port=self._bridge.bridge_port,
            bridge_token=self._bridge.bridge_token,
            on_regenerate_token=self._bridge.regenerate_bridge_token,
            on_open_site_logins=self._open_site_logins,
            on_check_updates=self._bridge.check_for_updates,
            on_update_ytdlp=self._bridge.update_ytdlp_async,
            parent=self,
        )
        self._bridge.bridge_ready.connect(dlg.update_bridge_info)
        self._bridge.ytdlp_update_finished.connect(dlg.on_ytdlp_update_result)
        try:
            if dlg.exec() == SettingsDialog.DialogCode.Accepted and dlg.saved_settings is not None:
                if dlg.saved_settings.start_with_windows != self._settings.start_with_windows:
                    set_windows_autostart(dlg.saved_settings.start_with_windows)
                self._bridge.save_settings(dlg.saved_settings)
        finally:
            for sig, slot in (
                (self._bridge.bridge_ready, dlg.update_bridge_info),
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
        self.statusBar().showMessage(f"Video link fetch failed: {message}", 7000)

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
            self.statusBar().showMessage(
                f"yt-dlp update available: v{latest} (installed: v{current or 'none'}) — update in Settings > Media",
                9000,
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
        self.statusBar().showMessage(summary, 7000)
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

    def _on_housekeeping_tick(self) -> None:
        active = [
            r for r in self._records.values()
            if r.status in (DownloadStatus.DOWNLOADING, DownloadStatus.PROBING)
        ]
        total_speed = sum(
            self._progress[r.id].speed_bps
            for r in active
            if r.id in self._progress
        )
        self.total_speed_label.setText(f"Total Speed: {format_speed(total_speed)}")
        self.active_count_label.setText(f"Active: {len(active)}")
        self._update_disk_space_label()
        self._evaluate_scheduler()

    def _update_disk_space_label(self) -> None:
        target = Path(self._settings.default_download_dir)
        try:
            probe_dir = target if target.exists() else Path.home()
            usage = shutil.disk_usage(probe_dir)
            self.disk_space_label.setText(f"Free Disk: {format_bytes(usage.free)}")
        except OSError:
            self.disk_space_label.setText("Free Disk: --")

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

    def _apply_theme(self, theme: str) -> None:
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.setStyleSheet(get_stylesheet(theme))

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
        self.tray_icon.hide()
        self._bridge.stop()
        super().closeEvent(event)
        app = QApplication.instance()
        if app is not None:
            app.quit()
