"""Top 'Paste video link' bar supporting paste, drag-and-drop, and auto site detection."""

from __future__ import annotations

from urllib.parse import urlparse

from PySide6.QtCore import QMimeData, Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent, QKeyEvent, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from vdm.media.ytdlp_client import detect_media_platform


def extract_http_url(raw: str) -> str:
    """Extract the first http(s) URL from pasted or dropped text."""
    text = (raw or "").strip()
    if not text:
        return ""
    for line in text.splitlines():
        candidate = line.strip()
        if candidate.startswith(("http://", "https://")):
            return candidate
    return ""


def extract_url_from_mime(mime: QMimeData | None) -> str:
    """Return an http(s) URL from drag-and-drop QMimeData, or empty string."""
    if mime is None:
        return ""
    if mime.hasUrls():
        for qurl in mime.urls():
            candidate = qurl.toString().strip()
            if candidate.startswith(("http://", "https://")):
                return candidate
    if mime.hasText():
        return extract_http_url(mime.text())
    return ""


def is_triggerable_url(url: str) -> bool:
    """Return True if `url` looks like a complete http(s) URL with a valid host."""
    cleaned = (url or "").strip()
    if not cleaned.startswith(("http://", "https://")) or "\n" in cleaned or " " in cleaned:
        return False
    host = urlparse(cleaned).hostname or ""
    return "." in host and len(host) >= 3


class PasteVideoLineEdit(QLineEdit):
    """Line edit that auto-triggers site detection and fetch on paste or drag-and-drop."""

    link_activated = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setClearButtonEnabled(True)
        self._last_text = ""
        self._suppress_auto_once = False
        self.textChanged.connect(self._on_text_changed)
        self.returnPressed.connect(self._on_return_pressed)

    def set_text_quiet(self, text: str) -> None:
        """Set text without triggering automatic paste-fetch."""
        self._suppress_auto_once = True
        try:
            self.setText(text)
            self._last_text = text
        finally:
            self._suppress_auto_once = False

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if extract_url_from_mime(event.mimeData()):
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if extract_url_from_mime(event.mimeData()):
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        url = extract_url_from_mime(event.mimeData())
        if url:
            event.acceptProposedAction()
            self.set_text_quiet(url)
            if is_triggerable_url(url):
                self.link_activated.emit(url)
            return
        super().dropEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        is_paste = event.matches(QKeySequence.StandardKey.Paste)
        if is_paste:
            self._suppress_auto_once = True
        try:
            super().keyPressEvent(event)
        finally:
            if is_paste:
                self._suppress_auto_once = False
        if is_paste:
            cleaned = extract_http_url(self.text())
            if cleaned and cleaned != self.text():
                self.set_text_quiet(cleaned)
            if is_triggerable_url(cleaned):
                self.link_activated.emit(cleaned)

    def paste(self) -> None:
        """Override programmatic paste() to auto-trigger fetch when a URL is pasted."""
        self._suppress_auto_once = True
        try:
            super().paste()
        finally:
            self._suppress_auto_once = False
        cleaned = extract_http_url(self.text())
        if cleaned and cleaned != self.text():
            self.set_text_quiet(cleaned)
        if is_triggerable_url(cleaned):
            self.link_activated.emit(cleaned)

    def _on_text_changed(self, text: str) -> None:
        prev = self._last_text
        self._last_text = text
        if self._suppress_auto_once:
            return
        cleaned = text.strip()
        # Context-menu paste or programmatic setText inserts >3 chars at once.
        if (len(cleaned) - len(prev.strip())) > 3 and is_triggerable_url(cleaned):
            self.link_activated.emit(cleaned)

    def _on_return_pressed(self) -> None:
        cleaned = self.text().strip()
        if is_triggerable_url(cleaned):
            self.link_activated.emit(cleaned)


class PasteVideoLinkBar(QFrame):
    """Top bar for pasting or dropping any video/playlist link."""

    link_submitted = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PasteVideoBar")
        self.setAcceptDrops(True)
        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 8, 10, 8)
        outer.setSpacing(4)

        row = QHBoxLayout()
        row.setSpacing(8)

        self.title_label = QLabel("Paste video link")
        self.title_label.setObjectName("PasteBarTitle")
        self.title_label.setStyleSheet("font-weight: 700;")

        self.url_edit = PasteVideoLineEdit()
        self.url_edit.setPlaceholderText(
            "Paste or drop any video / playlist link (YouTube, Facebook, TikTok, Instagram, Twitter/X, ...)"
        )
        self.url_edit.textChanged.connect(self._update_site_badge)
        self.url_edit.link_activated.connect(self._emit_link)

        self.site_badge = QLabel("Auto-detect")
        self.site_badge.setObjectName("SiteBadge")
        self.site_badge.setMinimumWidth(120)
        self.site_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._style_badge_idle()

        self.paste_btn = QPushButton("Paste")
        self.paste_btn.setToolTip("Paste URL from clipboard and fetch video info")
        self.paste_btn.clicked.connect(self._paste_from_clipboard)

        self.fetch_btn = QPushButton("Fetch Info")
        self.fetch_btn.setObjectName("PrimaryButton")
        self.fetch_btn.setToolTip("Auto-detect site, fetch media info, and open quality picker")
        self.fetch_btn.clicked.connect(self._on_fetch_clicked)

        row.addWidget(self.title_label)
        row.addWidget(self.url_edit, 1)
        row.addWidget(self.site_badge)
        row.addWidget(self.paste_btn)
        row.addWidget(self.fetch_btn)
        outer.addLayout(row)

        self.status_label = QLabel("")
        self.status_label.setObjectName("PasteBarStatus")
        self.status_label.setStyleSheet("color: #9aa8b8; font-size: 12px;")
        self.status_label.setVisible(False)
        outer.addWidget(self.status_label)

    def _style_badge_idle(self) -> None:
        self.site_badge.setStyleSheet(
            "background-color: #1a222d; color: #9aa8b8; border: 1px solid #283342; "
            "border-radius: 6px; padding: 4px 8px; font-size: 12px;"
        )

    def _style_badge_detected(self) -> None:
        self.site_badge.setStyleSheet(
            "background-color: #173316; color: #39FF14; border: 1px solid #39FF14; "
            "border-radius: 6px; padding: 4px 8px; font-size: 12px; font-weight: 600;"
        )

    def _update_site_badge(self, text: str) -> None:
        platform = detect_media_platform(text)
        if platform:
            self.site_badge.setText(platform)
            self._style_badge_detected()
        else:
            self.site_badge.setText("Auto-detect")
            self._style_badge_idle()

    def _emit_link(self, url: str) -> None:
        cleaned = url.strip()
        if cleaned:
            self._update_site_badge(cleaned)
            self.link_submitted.emit(cleaned)

    def _paste_from_clipboard(self) -> None:
        clip = QApplication.clipboard()
        if clip is None:
            return
        url = extract_http_url(clip.text())
        if not url:
            self.set_status("Clipboard does not contain an http:// or https:// link.", is_error=True)
            return
        self.url_edit.set_text_quiet(url)
        self._update_site_badge(url)
        if is_triggerable_url(url):
            self.link_submitted.emit(url)

    def _on_fetch_clicked(self) -> None:
        cleaned = self.url_edit.text().strip()
        if not is_triggerable_url(cleaned):
            self.set_status("Enter or drop a valid http:// or https:// video link.", is_error=True)
            return
        self.link_submitted.emit(cleaned)

    def set_loading(self, loading: bool, message: str = "") -> None:
        """Update loading state while probing media metadata off the GUI thread."""
        self.fetch_btn.setEnabled(not loading)
        self.paste_btn.setEnabled(not loading)
        if message:
            self.status_label.setText(message)
            self.status_label.setStyleSheet("color: #39FF14; font-size: 12px; font-weight: 600;")
            self.status_label.setVisible(True)
        elif not loading:
            self.status_label.setVisible(False)
            self.status_label.setText("")

    def set_status(self, message: str, is_error: bool = False) -> None:
        """Display an informational or error status line under the paste bar."""
        self.fetch_btn.setEnabled(True)
        self.paste_btn.setEnabled(True)
        if not message:
            self.status_label.setVisible(False)
            self.status_label.setText("")
            return
        color = "#f87171" if is_error else "#4ade80"
        self.status_label.setStyleSheet(f"color: {color}; font-size: 12px;")
        self.status_label.setText(message)
        self.status_label.setVisible(True)

    def clear_input(self) -> None:
        """Reset the input and status after queuing a download."""
        self.url_edit.set_text_quiet("")
        self._update_site_badge("")
        self.set_status("")

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if extract_url_from_mime(event.mimeData()):
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if extract_url_from_mime(event.mimeData()):
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        url = extract_url_from_mime(event.mimeData())
        if url:
            event.acceptProposedAction()
            self.url_edit.set_text_quiet(url)
            self._update_site_badge(url)
            if is_triggerable_url(url):
                self.link_submitted.emit(url)
            return
        super().dropEvent(event)
