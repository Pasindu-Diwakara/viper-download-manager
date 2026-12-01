"""Custom painted progress bar delegate and live segment map widget."""

from __future__ import annotations

from PySide6.QtCore import QModelIndex, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QStyleOptionViewItem, QStyledItemDelegate, QWidget

from vdm.core.events import SegmentSnapshot
from vdm.db.models import SegmentStatus


class TableProgressDelegate(QStyledItemDelegate):
    """Lightweight QPainter progress bar rendered inside the main downloads table."""

    ROLE_PERCENT = Qt.ItemDataRole.UserRole + 10
    ROLE_STATUS = Qt.ItemDataRole.UserRole + 11

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex,
    ) -> None:
        super().paint(painter, option, index)
        pct = index.data(self.ROLE_PERCENT)
        status = str(index.data(self.ROLE_STATUS) or "")
        if pct is None:
            pct_val = 0.0
            unknown = True
        else:
            pct_val = max(0.0, min(100.0, float(pct)))
            unknown = False

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(option.rect).adjusted(8, 7, -8, -7)
        radius = 5.0

        # Track background
        painter.setPen(QPen(QColor("#283342"), 1))
        painter.setBrush(QColor("#141b23"))
        painter.drawRoundedRect(rect, radius, radius)

        # Fill color by download status
        if status == "completed":
            fill_color = QColor("#22c55e")
        elif status == "failed" or status == "cancelled":
            fill_color = QColor("#ef4444")
        elif status == "paused":
            fill_color = QColor("#f59e0b")
        else:
            fill_color = QColor("#39FF14")

        if pct_val > 0.0:
            fill_width = max(radius * 2, rect.width() * (pct_val / 100.0))
            fill_width = min(rect.width(), fill_width)
            fill_rect = QRectF(rect.left(), rect.top(), fill_width, rect.height())
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fill_color)
            painter.drawRoundedRect(fill_rect, radius, radius)

        # Centered percentage label
        label = "Streaming..." if (unknown and status == "downloading") else f"{pct_val:.1f}%"
        painter.setPen(QColor("#ffffff") if pct_val < 55.0 else QColor("#09110a"))
        font = painter.font()
        font.setPointSize(9)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
        painter.restore()


class SegmentMapWidget(QWidget):
    """Visualizes byte-range segments across the entire file in real time."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._total_size: int | None = None
        self._segments: list[SegmentSnapshot] = []
        self.setMinimumHeight(34)
        self.setMaximumHeight(42)

    def set_segments(self, total_size: int | None, segments: list[SegmentSnapshot]) -> None:
        """Update displayed byte-range segments and repaint."""
        self._total_size = total_size
        self._segments = list(segments)
        self.update()

    def paintEvent(self, _event: object) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        outer = QRectF(self.rect()).adjusted(1, 2, -1, -2)
        painter.setPen(QPen(QColor("#2a3545"), 1))
        painter.setBrush(QColor("#11171f"))
        painter.drawRoundedRect(outer, 6, 6)

        if not self._segments:
            painter.setPen(QColor("#6b7a8c"))
            painter.drawText(outer, Qt.AlignmentFlag.AlignCenter, "No segment data yet")
            painter.end()
            return

        total = self._total_size
        if total is None or total <= 0:
            # Indeterminate single-stream fill
            seg = self._segments[0]
            color = (
                QColor("#22c55e")
                if seg.status == SegmentStatus.COMPLETED
                else QColor("#39FF14")
            )
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawRoundedRect(outer.adjusted(2, 2, -2, -2), 4, 4)
            painter.end()
            return

        inner = outer.adjusted(3, 3, -3, -3)
        width = inner.width()
        for seg in self._segments:
            if seg.end_byte < seg.start_byte:
                continue
            seg_len = seg.end_byte - seg.start_byte + 1
            x0 = inner.left() + (seg.start_byte / total) * width
            seg_w = max(1.5, (seg_len / total) * width)

            # Segment boundary background
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#1f2937"))
            painter.drawRect(QRectF(x0, inner.top(), max(1.0, seg_w - 1.0), inner.height()))

            # Downloaded portion inside segment
            done = min(seg.downloaded_bytes, seg_len)
            if done > 0:
                done_w = max(1.5, (done / total) * width)
                if seg.status == SegmentStatus.COMPLETED:
                    color = QColor("#22c55e")
                elif seg.status == SegmentStatus.FAILED:
                    color = QColor("#ef4444")
                elif seg.status == SegmentStatus.PAUSED:
                    color = QColor("#f59e0b")
                else:
                    color = QColor("#39FF14")
                painter.setBrush(color)
                painter.drawRect(QRectF(x0, inner.top(), min(seg_w, done_w), inner.height()))

        painter.end()
