"""In-app toast notification for newly unlocked themes with an 'Apply now' action."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QWidget

from vdm.gui.icons import get_toolbar_icon
from vdm.gui.themes.manager import Theme, ThemeManager, set_widget_tone


class UnlockToastWidget(QFrame):
    """Floating overlay toast announcing a newly unlocked theme with an 'Apply now' button."""

    apply_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("UnlockToast")
        self._theme_id: str = ""
        self._auto_hide_timer = QTimer(self)
        self._auto_hide_timer.setSingleShot(True)
        self._auto_hide_timer.setInterval(12000)
        self._auto_hide_timer.timeout.connect(self.hide)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 10, 10, 10)
        layout.setSpacing(10)

        self.icon_label = QLabel()
        self.icon_label.setFixedSize(20, 20)
        layout.addWidget(self.icon_label)

        self.message_label = QLabel("")
        self.message_label.setStyleSheet("font-weight: 600; font-size: 13px;")
        layout.addWidget(self.message_label, 1)

        self.apply_btn = QPushButton("Apply now")
        self.apply_btn.setObjectName("PrimaryButton")
        self.apply_btn.clicked.connect(self._on_apply_clicked)
        layout.addWidget(self.apply_btn)

        self.close_btn = QPushButton("×")
        self.close_btn.setFixedWidth(28)
        self.close_btn.setToolTip("Dismiss")
        self.close_btn.clicked.connect(self.hide)
        layout.addWidget(self.close_btn)

        self.set_theme(ThemeManager.instance().current_theme)
        self.hide()

    def set_theme(self, theme: Theme) -> None:
        """Refresh toast icon accent for the active theme."""
        self.icon_label.setPixmap(
            get_toolbar_icon("sparkle", color=theme.colors.accent, size=18).pixmap(18, 18)
        )
        set_widget_tone(self.message_label, "text")

    def show_unlocked(self, theme: Theme) -> None:
        """Display the toast for a newly unlocked `Theme`."""
        self._theme_id = theme.id
        self.message_label.setText(f"New theme unlocked: {theme.name}")
        self.adjustSize()
        self.show()
        self.raise_()
        self._auto_hide_timer.start()

    def _on_apply_clicked(self) -> None:
        self._auto_hide_timer.stop()
        if self._theme_id:
            self.apply_requested.emit(self._theme_id)
        self.hide()
