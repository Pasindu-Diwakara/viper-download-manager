"""Bottom dashboard telemetry strip with stat cards and live speed sparkline graph."""

from __future__ import annotations

from collections import deque

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from vdm.gui.themes.manager import Theme, ThemeManager
from vdm.utils.filename import format_bytes, format_speed


class SpeedSparklineWidget(QWidget):
    """Compact live rolling speed graph rendered with QPainter."""

    def __init__(self, max_samples: int = 45, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._samples: deque[float] = deque([0.0] * max_samples, maxlen=max_samples)
        self._theme: Theme = ThemeManager.instance().current_theme
        self.setMinimumSize(110, 34)
        self.setMaximumHeight(42)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_theme(self, theme: Theme | str) -> None:
        """Apply theme color tokens and repaint."""
        self._theme = theme if isinstance(theme, Theme) else ThemeManager.instance().get_theme(theme)
        self.update()

    def push_speed(self, speed_bps: float) -> None:
        """Append a speed sample (bytes/sec) and schedule a repaint."""
        self._samples.append(max(0.0, float(speed_bps)))
        self.update()

    @property
    def samples(self) -> list[float]:
        """Return current speed samples (for inspection/testing)."""
        return list(self._samples)

    def paintEvent(self, _event: object) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(self.rect()).adjusted(2, 3, -2, -3)
        if rect.width() <= 4 or rect.height() <= 4:
            painter.end()
            return

        # Subtle background & baseline from theme tokens
        c = self._theme.colors
        bg = QColor(c.surface_alt if self._theme.is_light else c.bg)
        border = QColor(c.border)
        painter.setPen(QPen(border, 1.0))
        painter.setBrush(bg)
        painter.drawRoundedRect(rect, 6, 6)

        inner = rect.adjusted(4, 5, -4, -4)
        values = list(self._samples)
        peak = max(values) if values else 0.0
        scale_max = max(peak, 1024.0)

        n = len(values)
        if n < 2:
            painter.end()
            return

        step_x = inner.width() / float(n - 1)
        points: list[QPointF] = []
        for idx, val in enumerate(values):
            x = inner.left() + idx * step_x
            ratio = min(1.0, val / scale_max)
            y = inner.bottom() - ratio * inner.height()
            points.append(QPointF(x, y))

        line_path = QPainterPath(points[0])
        for pt in points[1:]:
            line_path.lineTo(pt)

        area_path = QPainterPath(line_path)
        area_path.lineTo(QPointF(points[-1].x(), inner.bottom()))
        area_path.lineTo(QPointF(points[0].x(), inner.bottom()))
        area_path.closeSubpath()

        accent = QColor(c.accent)
        grad = QLinearGradient(0, inner.top(), 0, inner.bottom())
        top_fill = QColor(accent)
        top_fill.setAlpha(90 if not self._theme.is_light else 75)
        bot_fill = QColor(accent)
        bot_fill.setAlpha(6)
        grad.setColorAt(0.0, top_fill)
        grad.setColorAt(1.0, bot_fill)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(grad)
        painter.drawPath(area_path)

        painter.setPen(QPen(accent, 1.8))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(line_path)

        painter.end()


class _StatCard(QFrame):
    """Compact metric tile inside the dashboard strip."""

    def __init__(self, title: str, initial_value: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("StatCard")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(12, 8, 12, 8)
        self._layout.setSpacing(10)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(2)

        self.title_label = QLabel(title)
        self.title_label.setObjectName("StatCardTitle")
        self.value_label = QLabel(initial_value)
        self.value_label.setObjectName("StatCardValue")

        text_col.addWidget(self.title_label)
        text_col.addWidget(self.value_label)
        self._layout.addLayout(text_col, 1)


class DashboardStrip(QFrame):
    """Responsive dashboard strip showing live speed + graph, active, completed today, and free disk."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DashboardStrip")
        self._build_ui()

    def _build_ui(self) -> None:
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(10)

        # Card 1: Total Speed + Live Sparkline
        self.speed_card = _StatCard("TOTAL SPEED", "0 B/s")
        self.speed_graph = SpeedSparklineWidget()
        self.speed_card._layout.addWidget(self.speed_graph, 1)

        # Card 2: Active Downloads
        self.active_card = _StatCard("ACTIVE DOWNLOADS", "0")

        # Card 3: Completed Today
        self.completed_today_card = _StatCard("COMPLETED TODAY", "0")

        # Card 4: Free Disk
        self.disk_card = _StatCard("FREE DISK", "--")

        row.addWidget(self.speed_card, 2)
        row.addWidget(self.active_card, 1)
        row.addWidget(self.completed_today_card, 1)
        row.addWidget(self.disk_card, 1)

    def set_theme(self, theme: Theme | str) -> None:
        """Update custom-painted sparkline colors for the active theme."""
        self.speed_graph.set_theme(theme)

    def update_metrics(
        self,
        total_speed_bps: float,
        active_count: int,
        completed_today: int,
        free_bytes: int | None,
    ) -> None:
        """Refresh dashboard card labels and push a speed sample to the live graph."""
        self.speed_card.value_label.setText(format_speed(total_speed_bps))
        self.speed_graph.push_speed(total_speed_bps)
        self.active_card.value_label.setText(str(active_count))
        self.completed_today_card.value_label.setText(str(completed_today))
        self.disk_card.value_label.setText(format_bytes(free_bytes) if free_bytes is not None else "--")
