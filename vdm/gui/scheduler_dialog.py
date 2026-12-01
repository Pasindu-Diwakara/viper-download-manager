"""Scheduler & queue control dialog."""

from __future__ import annotations

from PySide6.QtCore import QTime
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from vdm.gui.settings_store import AppSettings
from vdm.gui.themes.manager import set_widget_tone


class SchedulerDialog(QDialog):
    """Configure download queue timing and start/stop queued downloads."""

    def __init__(self, settings: AppSettings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Download Scheduler")
        self.setMinimumWidth(400)
        self._settings = settings
        self.updated_settings: AppSettings | None = None
        self.action_requested: str | None = None  # "start_queue" | "stop_queue" | None

        self._build_ui(settings)

    def _build_ui(self, s: AppSettings) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(12)

        win_box = QGroupBox("Scheduled Queue Window")
        form = QFormLayout(win_box)

        self.enable_check = QCheckBox("Enable automatic queue schedule")
        self.enable_check.setChecked(s.scheduler_enabled)
        form.addRow("", self.enable_check)

        self.start_time = QTimeEdit(QTime.fromString(s.scheduler_start_time, "HH:mm"))
        self.start_time.setDisplayFormat("HH:mm")
        self.stop_time = QTimeEdit(QTime.fromString(s.scheduler_stop_time, "HH:mm"))
        self.stop_time.setDisplayFormat("HH:mm")

        form.addRow("Start Queue At:", self.start_time)
        form.addRow("Pause Queue At:", self.stop_time)

        note = QLabel(
            "When enabled, VDM automatically starts queued downloads inside this "
            "time window and pauses active transfers outside it."
        )
        note.setWordWrap(True)
        set_widget_tone(note, "muted")
        note.setStyleSheet("font-size: 12px;")
        form.addRow(note)
        root.addWidget(win_box)

        queue_box = QGroupBox("Manual Queue Actions")
        q_row = QHBoxLayout(queue_box)
        start_now_btn = QPushButton("Start Queued Now")
        start_now_btn.setObjectName("PrimaryButton")
        start_now_btn.clicked.connect(lambda: self._apply(action="start_queue"))
        stop_now_btn = QPushButton("Pause All Active")
        stop_now_btn.clicked.connect(lambda: self._apply(action="stop_queue"))
        q_row.addWidget(start_now_btn)
        q_row.addWidget(stop_now_btn)
        root.addWidget(queue_box)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("Save Schedule")
        save_btn.setObjectName("PrimaryButton")
        save_btn.clicked.connect(lambda: self._apply(action=None))
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(save_btn)
        root.addLayout(btn_row)

    def _apply(self, action: str | None) -> None:
        self.action_requested = action
        self.updated_settings = AppSettings(
            default_download_dir=self._settings.default_download_dir,
            max_concurrent_downloads=self._settings.max_concurrent_downloads,
            default_segments=self._settings.default_segments,
            global_speed_limit_kbps=self._settings.global_speed_limit_kbps,
            proxy_url=self._settings.proxy_url,
            theme=self._settings.theme,
            follow_windows_theme=self._settings.follow_windows_theme,
            start_with_windows=self._settings.start_with_windows,
            clipboard_monitor=self._settings.clipboard_monitor,
            notifications_enabled=self._settings.notifications_enabled,
            minimize_to_tray=self._settings.minimize_to_tray,
            start_minimized=self._settings.start_minimized,
            scheduler_enabled=self.enable_check.isChecked(),
            scheduler_start_time=self.start_time.time().toString("HH:mm"),
            scheduler_stop_time=self.stop_time.time().toString("HH:mm"),
            virus_scan_enabled=self._settings.virus_scan_enabled,
            virus_scan_command=self._settings.virus_scan_command,
            github_repo=self._settings.github_repo,
            default_video_quality=self._settings.default_video_quality,
            default_audio_format=self._settings.default_audio_format,
            default_video_dir=self._settings.default_video_dir,
            default_music_dir=self._settings.default_music_dir,
            check_ytdlp_on_startup=self._settings.check_ytdlp_on_startup,
        ).normalized()
        self.accept()
