"""Quiet empty-state placeholder focused on browser extension & top paste bar."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from vdm.gui.icons import get_toolbar_icon
from vdm.gui.themes.manager import Theme, ThemeManager, blend_hex, set_widget_tone
from vdm.gui.widgets.paste_bar import extract_url_from_mime, is_triggerable_url

_DEFAULT_EMPTY_TEXT = "Open a video in your browser and click the VDM button, or paste a link above."


class EmptyStateWidget(QWidget):
    """Quiet empty-state message with subtle icon and drag-and-drop fallback."""

    link_submitted = Signal(str)
    add_url_clicked = Signal()
    show_all_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 24, 24, 24)
        outer.addStretch(1)

        center = QVBoxLayout()
        center.setSpacing(10)
        center.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.icon_label = QLabel()
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        center.addWidget(self.icon_label)

        self.message_label = QLabel(_DEFAULT_EMPTY_TEXT)
        self.message_label.setObjectName("QuietEmptyText")
        self.message_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.message_label.setWordWrap(True)
        set_widget_tone(self.message_label, "muted")
        center.addWidget(self.message_label)

        btn_row = QHBoxLayout()
        btn_row.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.show_all_btn = QPushButton("Show All Downloads")
        self.show_all_btn.clicked.connect(self.show_all_clicked.emit)
        self.show_all_btn.setVisible(False)
        btn_row.addWidget(self.show_all_btn)
        center.addLayout(btn_row)

        outer.addLayout(center)
        outer.addStretch(1)

        self.set_theme(ThemeManager.instance().current_theme)

    def set_theme(self, theme: Theme | str) -> None:
        """Refresh faint icon tint from the active theme."""
        resolved = theme if isinstance(theme, Theme) else ThemeManager.instance().get_theme(theme)
        faint_color = blend_hex(resolved.colors.bg, resolved.colors.text_muted, 0.55)
        self.icon_label.setPixmap(get_toolbar_icon("video", color=faint_color, size=32).pixmap(32, 32))

    def set_filtered_mode(self, has_any_records: bool) -> None:
        """Adjust quiet message when records exist but current filter has no matches."""
        if has_any_records:
            self.message_label.setText("No downloads match this filter or search.")
            self.show_all_btn.setVisible(True)
        else:
            self.message_label.setText(_DEFAULT_EMPTY_TEXT)
            self.show_all_btn.setVisible(False)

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
            if is_triggerable_url(url):
                self.link_submitted.emit(url)
            return
        super().dropEvent(event)
