"""Custom painted progress bar delegate, status chip delegate, and live segment map widget."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QModelIndex, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QStyleOptionViewItem, QStyledItemDelegate, QWidget

from vdm.core.events import SegmentSnapshot
from vdm.db.models import SegmentStatus
from vdm.gui.icons import get_file_type_icon, get_toolbar_icon
from vdm.gui.themes.manager import Theme, ThemeManager, blend_hex


def _resolve_theme(theme_or_id: Theme | str) -> Theme:
    if isinstance(theme_or_id, Theme):
        return theme_or_id
    return ThemeManager.instance().get_theme(theme_or_id)


class MediaTitleDelegate(QStyledItemDelegate):
    """Paints a rounded video thumbnail, source-site icon badge, and elided title in column 0."""

    ROLE_THUMB_PATH = Qt.ItemDataRole.UserRole + 20
    ROLE_SOURCE_SITE = Qt.ItemDataRole.UserRole + 21
    ROLE_CATEGORY = Qt.ItemDataRole.UserRole + 22

    _SITE_ICONS: dict[str, tuple[str, str]] = {
        "YouTube": ("youtube", "error"),
        "Facebook": ("facebook", "accent"),
        "TikTok": ("tiktok", "accent_hover"),
        "Instagram": ("instagram", "warning"),
        "Twitter/X": ("twitter_x", "accent"),
        "Other Sites": ("globe", "text_muted"),
    }

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme: Theme = ThemeManager.instance().current_theme
        self._thumb_cache: dict[str, QPixmap] = {}

    def set_theme(self, theme: Theme | str) -> None:
        """Update delegate colors from a `Theme` or theme ID."""
        self._theme = _resolve_theme(theme)

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        base = super().sizeHint(option, index)
        return QSize(max(220, base.width()), max(44, base.height()))

    def _load_thumbnail(self, path_str: str) -> QPixmap | None:
        if not path_str:
            return None
        cached = self._thumb_cache.get(path_str)
        if cached is not None:
            return cached if not cached.isNull() else None
        p = Path(path_str)
        if not p.is_file():
            return None
        pix = QPixmap(str(p))
        if pix.isNull():
            return None
        if len(self._thumb_cache) > 200:
            self._thumb_cache.clear()
        self._thumb_cache[path_str] = pix
        return pix

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex,
    ) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        title = opt.text
        opt.text = ""
        opt.icon = opt.icon.__class__()
        style = opt.widget.style() if opt.widget else None
        if style is not None:
            style.drawControl(style.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)

        c = self._theme.colors
        thumb_path = str(index.data(self.ROLE_THUMB_PATH) or "")
        source_site = str(index.data(self.ROLE_SOURCE_SITE) or "Other Sites")
        category = str(index.data(self.ROLE_CATEGORY) or "Other")

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        cell = QRectF(option.rect).adjusted(10, 5, -8, -5)
        thumb_w = 46.0
        thumb_h = min(28.0, max(20.0, cell.height()))
        thumb_y = cell.center().y() - thumb_h / 2.0
        thumb_rect = QRectF(cell.left(), thumb_y, thumb_w, thumb_h)

        # Rounded thumbnail (saved video thumbnail if present, else subtle media card)
        thumb_pix = self._load_thumbnail(thumb_path)
        clip = QPainterPath()
        clip.addRoundedRect(thumb_rect, 5.0, 5.0)
        painter.save()
        painter.setClipPath(clip)
        if thumb_pix is not None:
            scaled = thumb_pix.scaled(
                int(thumb_w * 2),
                int(thumb_h * 2),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            sx = max(0, (scaled.width() - int(thumb_w * 2)) // 2)
            sy = max(0, (scaled.height() - int(thumb_h * 2)) // 2)
            painter.drawPixmap(thumb_rect.toRect(), scaled.copy(sx, sy, int(thumb_w * 2), int(thumb_h * 2)))
        else:
            painter.fillRect(thumb_rect, QColor(c.surface_alt))
            placeholder_icon = get_file_type_icon(title, category, size=16, colors=c)
            icon_box = QRectF(thumb_rect.center().x() - 8, thumb_rect.center().y() - 8, 16, 16)
            placeholder_icon.paint(painter, icon_box.toRect(), Qt.AlignmentFlag.AlignCenter)
        painter.restore()
        painter.setPen(QPen(QColor(c.border), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(thumb_rect, 5.0, 5.0)

        # Crisp source site icon
        icon_name, token_name = self._SITE_ICONS.get(source_site, ("globe", "text_muted"))
        site_color = str(getattr(c, token_name))
        site_icon = get_toolbar_icon(icon_name, color=site_color, size=16)
        site_rect = QRectF(thumb_rect.right() + 9.0, cell.center().y() - 8.0, 16.0, 16.0)
        site_icon.paint(painter, site_rect.toRect(), Qt.AlignmentFlag.AlignCenter)

        # Elided title text
        text_left = site_rect.right() + 8.0
        text_rect = QRectF(text_left, cell.top(), max(20.0, cell.right() - text_left), cell.height())
        font = painter.font()
        font.setWeight(font.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(c.text))
        fm = QFontMetrics(font)
        elided = fm.elidedText(title, Qt.TextElideMode.ElideRight, int(text_rect.width()))
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)
        painter.restore()


class TableProgressDelegate(QStyledItemDelegate):
    """Lightweight QPainter rounded thin progress bar rendered inside the main downloads table."""

    ROLE_PERCENT = Qt.ItemDataRole.UserRole + 10
    ROLE_STATUS = Qt.ItemDataRole.UserRole + 11

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme: Theme = ThemeManager.instance().current_theme

    @property
    def _is_light(self) -> bool:
        return self._theme.is_light

    def set_theme(self, theme: Theme | str) -> None:
        """Update delegate colors from a `Theme` or theme ID."""
        self._theme = _resolve_theme(theme)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex,
    ) -> None:
        super().paint(painter, option, index)
        c = self._theme.colors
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

        cell = QRectF(option.rect).adjusted(10, 4, -10, -4)
        text_width = 48.0
        bar_width = max(32.0, cell.width() - text_width - 8.0)
        bar_height = 7.0
        bar_y = cell.center().y() - bar_height / 2.0
        track_rect = QRectF(cell.left(), bar_y, bar_width, bar_height)
        radius = bar_height / 2.0

        # Thin rounded track background
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(c.progress_track))
        painter.drawRoundedRect(track_rect, radius, radius)

        # Fill color by download status
        if status == "completed":
            fill_color = QColor(c.success)
        elif status in ("failed", "cancelled"):
            fill_color = QColor(c.error)
        elif status == "paused":
            fill_color = QColor(c.warning)
        else:
            fill_color = QColor(c.progress_fill)

        if pct_val > 0.0:
            fill_w = max(bar_height, bar_width * (pct_val / 100.0))
            fill_w = min(bar_width, fill_w)
            fill_rect = QRectF(track_rect.left(), track_rect.top(), fill_w, bar_height)
            painter.setBrush(fill_color)
            painter.drawRoundedRect(fill_rect, radius, radius)
        elif unknown and status == "downloading":
            pulse_w = min(bar_width * 0.35, 36.0)
            pulse_rect = QRectF(track_rect.left(), track_rect.top(), pulse_w, bar_height)
            painter.setBrush(fill_color)
            painter.drawRoundedRect(pulse_rect, radius, radius)

        # Crisp right-aligned percentage label
        label = (
            "Live"
            if (unknown and status == "downloading")
            else f"{pct_val:.0f}%"
            if pct_val in (0.0, 100.0)
            else f"{pct_val:.1f}%"
        )
        painter.setPen(QColor(c.text))
        font = painter.font()
        font.setPointSize(9)
        font.setWeight(font.Weight.DemiBold)
        painter.setFont(font)
        text_rect = QRectF(track_rect.right() + 8.0, cell.top(), text_width, cell.height())
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, label)
        painter.restore()


class StatusChipDelegate(QStyledItemDelegate):
    """Paints theme-tokenized colored pill status chips (Downloading, Completed, Failed, Paused, etc.)."""

    ROLE_STATUS = Qt.ItemDataRole.UserRole + 12

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme: Theme = ThemeManager.instance().current_theme

    @property
    def _is_light(self) -> bool:
        return self._theme.is_light

    def set_theme(self, theme: Theme | str) -> None:
        """Update chip palette from a `Theme` or theme ID."""
        self._theme = _resolve_theme(theme)

    def _chip_colors(self, label: str, status: str) -> tuple[QColor, QColor, QColor]:
        c = self._theme.colors
        low_label = label.lower()
        key = low_label if low_label in ("merging", "converting") else status.lower()

        if key in ("downloading", "probing"):
            token = c.accent
        elif key == "merging":
            token = c.accent_hover
        elif key == "converting":
            token = blend_hex(c.accent, c.warning, 0.35)
        elif key in ("done", "completed"):
            token = c.success
        elif key in ("failed", "cancelled"):
            token = c.error
        elif key == "paused":
            token = c.warning
        else:
            token = c.text_muted

        bg_hex = blend_hex(c.surface, token, 0.16)
        border_hex = blend_hex(c.surface, token, 0.50)
        return QColor(bg_hex), QColor(border_hex), QColor(token)

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        text = str(index.data(Qt.ItemDataRole.DisplayRole) or "Queued")
        fm = QFontMetrics(option.font)
        return QSize(max(106, fm.horizontalAdvance(text) + 34), 30)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex,
    ) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = opt.text
        opt.text = ""
        style = opt.widget.style() if opt.widget else None
        if style is not None:
            style.drawControl(style.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)

        status = str(index.data(self.ROLE_STATUS) or text).lower()
        bg, border, fg = self._chip_colors(text, status)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        font = painter.font()
        font.setPointSize(9)
        font.setWeight(font.Weight.DemiBold)
        painter.setFont(font)

        fm = QFontMetrics(font)
        chip_w = min(option.rect.width() - 12, max(78, fm.horizontalAdvance(text) + 26))
        chip_h = 22
        chip_x = option.rect.left() + max(6.0, (option.rect.width() - chip_w) / 2.0)
        chip_y = option.rect.top() + (option.rect.height() - chip_h) / 2.0
        chip_rect = QRectF(chip_x, chip_y, chip_w, chip_h)

        painter.setPen(QPen(border, 1.0))
        painter.setBrush(bg)
        painter.drawRoundedRect(chip_rect, chip_h / 2.0, chip_h / 2.0)

        dot_r = 3.0
        dot_cx = chip_rect.left() + 10.0
        dot_cy = chip_rect.center().y()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fg)
        painter.drawEllipse(QRectF(dot_cx - dot_r, dot_cy - dot_r, dot_r * 2, dot_r * 2))

        text_rect = QRectF(chip_rect.left() + 17.0, chip_rect.top(), chip_rect.width() - 23.0, chip_h)
        painter.setPen(fg)
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()


class SegmentMapWidget(QWidget):
    """Visualizes byte-range segments across the entire file in real time."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._total_size: int | None = None
        self._segments: list[SegmentSnapshot] = []
        self._theme: Theme = ThemeManager.instance().current_theme
        ThemeManager.instance().theme_changed.connect(self.set_theme)
        self.setMinimumHeight(34)
        self.setMaximumHeight(42)

    def set_theme(self, theme: Theme | str) -> None:
        """Apply theme tokens and repaint."""
        self._theme = _resolve_theme(theme)
        self.update()

    def set_segments(self, total_size: int | None, segments: list[SegmentSnapshot]) -> None:
        """Update displayed byte-range segments and repaint."""
        self._total_size = total_size
        self._segments = list(segments)
        self.update()

    def paintEvent(self, _event: object) -> None:
        c = self._theme.colors
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        outer = QRectF(self.rect()).adjusted(1, 2, -1, -2)
        painter.setPen(QPen(QColor(c.border), 1))
        painter.setBrush(QColor(c.surface))
        painter.drawRoundedRect(outer, 6, 6)

        if not self._segments:
            painter.setPen(QColor(c.text_muted))
            painter.drawText(outer, Qt.AlignmentFlag.AlignCenter, "No segment data yet")
            painter.end()
            return

        total = self._total_size
        if total is None or total <= 0:
            seg = self._segments[0]
            color = QColor(c.success) if seg.status == SegmentStatus.COMPLETED else QColor(c.progress_fill)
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

            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(c.progress_track))
            painter.drawRect(QRectF(x0, inner.top(), max(1.0, seg_w - 1.0), inner.height()))

            done = min(seg.downloaded_bytes, seg_len)
            if done > 0:
                done_w = max(1.5, (done / total) * width)
                if seg.status == SegmentStatus.COMPLETED:
                    color = QColor(c.success)
                elif seg.status == SegmentStatus.FAILED:
                    color = QColor(c.error)
                elif seg.status == SegmentStatus.PAUSED:
                    color = QColor(c.warning)
                else:
                    color = QColor(c.progress_fill)
                painter.setBrush(color)
                painter.drawRect(QRectF(x0, inner.top(), min(seg_w, done_w), inner.height()))

        painter.end()
