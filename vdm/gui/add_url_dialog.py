"""Add URL dialog with async remote probing, folder picker, and auth/headers."""

from __future__ import annotations

import uuid
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from vdm.core.engine import DownloadRequest
from vdm.core.probe import RemoteFileInfo
from vdm.gui.bridge import EngineBridge
from vdm.gui.themes.manager import set_widget_tone
from vdm.utils.filename import format_bytes


class AddUrlDialog(QDialog):
    """Dialog for adding a new download URL with live metadata auto-detection."""

    def __init__(
        self,
        bridge: EngineBridge,
        default_dir: str,
        default_segments: int = 8,
        initial_url: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Add New Download")
        self.setMinimumWidth(560)
        self._bridge = bridge
        self._probe_tag = ""
        self._filename_user_edited = False

        self.result_request: DownloadRequest | None = None
        self.start_immediately: bool = True

        self._probe_debounce = QTimer(self)
        self._probe_debounce.setSingleShot(True)
        self._probe_debounce.setInterval(450)
        self._probe_debounce.timeout.connect(self._trigger_probe)

        self._build_ui(default_dir, default_segments, initial_url)
        self._bridge.probe_finished.connect(self._on_probe_finished)
        self._bridge.probe_failed.connect(self._on_probe_failed)

        if initial_url:
            self._probe_debounce.start()

    def _build_ui(self, default_dir: str, default_segments: int, initial_url: str) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(12)

        tabs = QTabWidget()
        root.addWidget(tabs)

        # --- General tab ---
        general_tab = QWidget()
        form = QFormLayout(general_tab)
        form.setSpacing(10)

        url_row = QHBoxLayout()
        self.url_edit = QLineEdit(initial_url)
        self.url_edit.setPlaceholderText("https://example.com/archive.zip")
        self.url_edit.textChanged.connect(self._on_url_changed)
        self.detect_btn = QPushButton("Detect")
        self.detect_btn.clicked.connect(self._trigger_probe)
        url_row.addWidget(self.url_edit, 1)
        url_row.addWidget(self.detect_btn)
        form.addRow("URL:", url_row)

        self.probe_status_label = QLabel("Paste an http:// or https:// URL to detect size & filename.")
        set_widget_tone(self.probe_status_label, "muted")
        self.probe_status_label.setStyleSheet("font-size: 12px;")
        form.addRow("", self.probe_status_label)

        self.filename_edit = QLineEdit()
        self.filename_edit.setPlaceholderText("Auto-detected from server or URL")
        self.filename_edit.textEdited.connect(self._on_filename_edited)
        form.addRow("Save As:", self.filename_edit)

        dir_row = QHBoxLayout()
        self.dir_edit = QLineEdit(default_dir)
        browse_btn = QPushButton("Browse...")
        browse_btn.clicked.connect(self._browse_folder)
        dir_row.addWidget(self.dir_edit, 1)
        dir_row.addWidget(browse_btn)
        form.addRow("Folder:", dir_row)

        opts_row = QHBoxLayout()
        self.segments_spin = QSpinBox()
        self.segments_spin.setRange(1, 32)
        self.segments_spin.setValue(max(1, min(32, default_segments)))
        self.speed_limit_spin = QSpinBox()
        self.speed_limit_spin.setRange(0, 1_000_000)
        self.speed_limit_spin.setSuffix(" KB/s (0 = max)")
        self.speed_limit_spin.setValue(0)
        opts_row.addWidget(QLabel("Segments:"))
        opts_row.addWidget(self.segments_spin)
        opts_row.addSpacing(16)
        opts_row.addWidget(QLabel("Speed Limit:"))
        opts_row.addWidget(self.speed_limit_spin, 1)
        form.addRow("Options:", opts_row)

        tabs.addTab(general_tab, "General")

        # --- Auth & Headers tab ---
        auth_tab = QWidget()
        auth_layout = QVBoxLayout(auth_tab)
        auth_form = QFormLayout()

        self.auth_check = QCheckBox("Use HTTP Basic Authentication")
        self.auth_user_edit = QLineEdit()
        self.auth_pass_edit = QLineEdit()
        self.auth_pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.auth_user_edit.setEnabled(False)
        self.auth_pass_edit.setEnabled(False)
        self.auth_check.toggled.connect(self.auth_user_edit.setEnabled)
        self.auth_check.toggled.connect(self.auth_pass_edit.setEnabled)

        auth_form.addRow("", self.auth_check)
        auth_form.addRow("Username:", self.auth_user_edit)
        auth_form.addRow("Password:", self.auth_pass_edit)

        self.ua_edit = QLineEdit()
        self.ua_edit.setPlaceholderText("Optional custom User-Agent")
        self.referer_edit = QLineEdit()
        self.referer_edit.setPlaceholderText("Optional Referer URL")
        self.cookies_edit = QLineEdit()
        self.cookies_edit.setPlaceholderText("Optional Cookie header (e.g. session=abc; token=123)")
        self.headers_edit = QPlainTextEdit()
        self.headers_edit.setPlaceholderText("Optional extra headers, one per line:\nAuthorization: Bearer ...\nX-Custom: value")
        self.headers_edit.setMaximumHeight(85)

        auth_form.addRow("User-Agent:", self.ua_edit)
        auth_form.addRow("Referer:", self.referer_edit)
        auth_form.addRow("Cookies:", self.cookies_edit)
        auth_form.addRow("Headers:", self.headers_edit)
        auth_layout.addLayout(auth_form)

        checksum_box = QGroupBox("Integrity Check (Optional)")
        chk_row = QHBoxLayout(checksum_box)
        self.checksum_algo_combo = QComboBox()
        self.checksum_algo_combo.addItems(["None", "sha256", "md5"])
        self.checksum_edit = QLineEdit()
        self.checksum_edit.setPlaceholderText("Expected hex digest")
        chk_row.addWidget(self.checksum_algo_combo)
        chk_row.addWidget(self.checksum_edit, 1)
        auth_layout.addWidget(checksum_box)

        tabs.addTab(auth_tab, "Auth, Headers & Checksum")

        # --- Bottom buttons ---
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        self.queue_btn = QPushButton("Add to Queue")
        self.queue_btn.clicked.connect(lambda: self._submit(start_now=False))
        self.start_btn = QPushButton("Start Now")
        self.start_btn.setObjectName("PrimaryButton")
        self.start_btn.setDefault(True)
        self.start_btn.clicked.connect(lambda: self._submit(start_now=True))

        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(self.queue_btn)
        btn_row.addWidget(self.start_btn)
        root.addLayout(btn_row)

        self.url_edit.setFocus()

    def _on_filename_edited(self, text: str) -> None:
        self._filename_user_edited = bool(text.strip())

    def _on_url_changed(self, text: str) -> None:
        cleaned = text.strip()
        if cleaned.startswith(("http://", "https://")):
            self._probe_debounce.start()
        else:
            self.probe_status_label.setText("Enter a valid http:// or https:// URL.")

    def _browse_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Choose Download Folder", self.dir_edit.text())
        if chosen:
            self.dir_edit.setText(chosen)

    def _parse_extra_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        for line in self.headers_edit.toPlainText().splitlines():
            stripped = line.strip()
            if not stripped or ":" not in stripped:
                continue
            k, v = stripped.split(":", 1)
            headers[k.strip()] = v.strip()
        return headers

    def _trigger_probe(self) -> None:
        url = self.url_edit.text().strip()
        if not url.startswith(("http://", "https://")):
            return
        self._probe_tag = uuid.uuid4().hex
        self.probe_status_label.setText("Detecting remote file metadata...")
        set_widget_tone(self.probe_status_label, "accent")
        self.probe_status_label.setStyleSheet("font-size: 12px;")

        auth_user = self.auth_user_edit.text().strip() if self.auth_check.isChecked() else None
        auth_pass = self.auth_pass_edit.text() if self.auth_check.isChecked() else None
        self._bridge.probe_url(
            request_tag=self._probe_tag,
            url=url,
            headers=self._parse_extra_headers() or None,
            cookies=self.cookies_edit.text().strip() or None,
            user_agent=self.ua_edit.text().strip() or None,
            referer=self.referer_edit.text().strip() or None,
            auth_user=auth_user,
            auth_pass=auth_pass,
        )

    def _on_probe_finished(self, tag: str, info: RemoteFileInfo) -> None:
        if tag != self._probe_tag:
            return
        size_txt = format_bytes(info.total_size)
        range_txt = "Segmented (Range OK)" if info.supports_ranges else "Single stream (No Range)"
        self.probe_status_label.setText(f"Detected: {info.filename} • {size_txt} • {range_txt}")
        set_widget_tone(self.probe_status_label, "success")
        self.probe_status_label.setStyleSheet("font-size: 12px;")
        if not self._filename_user_edited and info.filename:
            self.filename_edit.setText(info.filename)

    def _on_probe_failed(self, tag: str, message: str) -> None:
        if tag != self._probe_tag:
            return
        self.probe_status_label.setText(f"Auto-detect note: {message}")
        set_widget_tone(self.probe_status_label, "warning")
        self.probe_status_label.setStyleSheet("font-size: 12px;")

    def _submit(self, start_now: bool) -> None:
        url = self.url_edit.text().strip()
        if not url.startswith(("http://", "https://")):
            QMessageBox.warning(self, "Invalid URL", "Please enter a valid http:// or https:// URL.")
            return

        dest_dir = Path(self.dir_edit.text().strip() or ".")
        algo = self.checksum_algo_combo.currentText()
        expected = self.checksum_edit.text().strip()

        self.result_request = DownloadRequest(
            url=url,
            dest_dir=dest_dir,
            filename=self.filename_edit.text().strip() or None,
            segments=self.segments_spin.value(),
            headers=self._parse_extra_headers() or None,
            cookies=self.cookies_edit.text().strip() or None,
            user_agent=self.ua_edit.text().strip() or None,
            referer=self.referer_edit.text().strip() or None,
            auth_user=self.auth_user_edit.text().strip() if self.auth_check.isChecked() else None,
            auth_pass=self.auth_pass_edit.text() if self.auth_check.isChecked() else None,
            speed_limit_bps=self.speed_limit_spin.value() * 1024,
            checksum_algo=None if algo == "None" or not expected else algo,
            checksum_expected=expected or None,
        )
        self.start_immediately = start_now
        self.accept()
