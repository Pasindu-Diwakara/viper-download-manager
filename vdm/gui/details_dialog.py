"""Per-download details window with live segment-by-segment progress visualization."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from vdm.core.events import ProgressEvent, SegmentSnapshot
from vdm.db.models import DownloadRecord, DownloadStatus, SegmentRecord
from vdm.gui.bridge import EngineBridge
from vdm.gui.widgets.segment_bar import SegmentMapWidget, TableProgressDelegate
from vdm.utils.filename import format_bytes, format_duration, format_speed


class DownloadDetailsDialog(QDialog):
    """Live detail inspector showing segmented progress and transfer metadata."""

    def __init__(
        self,
        bridge: EngineBridge,
        record: DownloadRecord,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._bridge = bridge
        self._download_id = record.id
        self._record = record
        self.setWindowTitle(f"Details — {record.filename}")
        self.resize(700, 480)

        self._build_ui()
        self._apply_record(record)

        self._bridge.progress_received.connect(self._on_progress)
        self._bridge.download_added.connect(self._on_record_updated)
        self._bridge.segments_loaded.connect(self._on_segments_loaded)
        self._bridge.request_segments(self._download_id)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(10)

        info_box = QGroupBox("Download Summary")
        form = QFormLayout(info_box)
        self.file_label = QLabel()
        self.url_label = QLabel()
        self.url_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.url_label.setWordWrap(True)
        self.status_label = QLabel()
        self.size_label = QLabel()
        self.speed_eta_label = QLabel()
        self.path_label = QLabel()
        self.path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        form.addRow("Filename:", self.file_label)
        form.addRow("URL:", self.url_label)
        form.addRow("Status:", self.status_label)
        form.addRow("Progress:", self.size_label)
        form.addRow("Transfer:", self.speed_eta_label)
        form.addRow("Save Path:", self.path_label)
        root.addWidget(info_box)

        seg_box = QGroupBox("Segment Map & Live Connections")
        seg_layout = QVBoxLayout(seg_box)

        self.segment_map = SegmentMapWidget()
        seg_layout.addWidget(self.segment_map)

        self.seg_table = QTableWidget(0, 5)
        self.seg_table.setHorizontalHeaderLabels(["#", "Byte Range", "Downloaded", "Progress", "Status"])
        self.seg_table.verticalHeader().setVisible(False)
        self.seg_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.seg_table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.seg_table.setAlternatingRowColors(True)
        self.seg_table.setItemDelegateForColumn(3, TableProgressDelegate(self.seg_table))

        header = self.seg_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        seg_layout.addWidget(self.seg_table, 1)
        root.addWidget(seg_box, 1)

        btn_row = QHBoxLayout()
        self.toggle_btn = QPushButton("Pause")
        self.toggle_btn.clicked.connect(self._toggle_pause_resume)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(self.toggle_btn)
        btn_row.addStretch(1)
        btn_row.addWidget(close_btn)
        root.addLayout(btn_row)

    def _apply_record(self, rec: DownloadRecord) -> None:
        self._record = rec
        self.setWindowTitle(f"Details — {rec.filename}")
        self.file_label.setText(rec.filename)
        self.url_label.setText(rec.url)
        status_txt = rec.status.value.capitalize()
        if rec.error_message:
            status_txt += f" ({rec.error_message})"
        self.status_label.setText(status_txt)
        pct = (
            f" ({(rec.downloaded_bytes / rec.total_size) * 100.0:.1f}%)"
            if rec.total_size and rec.total_size > 0
            else ""
        )
        self.size_label.setText(f"{format_bytes(rec.downloaded_bytes)} / {format_bytes(rec.total_size)}{pct}")
        self.speed_eta_label.setText(
            f"Range support: {'Yes' if rec.supports_ranges else 'No (single stream)'}"
        )
        self.path_label.setText(rec.final_path)
        self._update_toggle_button(rec.status)

    def _update_toggle_button(self, status: DownloadStatus) -> None:
        if status == DownloadStatus.COMPLETED:
            self.toggle_btn.setEnabled(False)
            self.toggle_btn.setText("Completed")
        elif status in (DownloadStatus.DOWNLOADING, DownloadStatus.PROBING, DownloadStatus.QUEUED):
            self.toggle_btn.setEnabled(True)
            self.toggle_btn.setText("Pause")
        else:
            self.toggle_btn.setEnabled(True)
            self.toggle_btn.setText("Resume")

    def _toggle_pause_resume(self) -> None:
        if self._record.status in (DownloadStatus.DOWNLOADING, DownloadStatus.PROBING, DownloadStatus.QUEUED):
            self._bridge.pause_download(self._download_id)
        else:
            self._bridge.resume_download(self._download_id)

    def _on_record_updated(self, rec: DownloadRecord) -> None:
        if rec.id == self._download_id:
            self._apply_record(rec)

    def _on_segments_loaded(self, download_id: str, segs: list[SegmentRecord]) -> None:
        if download_id != self._download_id:
            return
        snapshots = [
            SegmentSnapshot(
                segment_index=s.segment_index,
                start_byte=s.start_byte,
                end_byte=s.end_byte,
                downloaded_bytes=s.downloaded_bytes,
                status=s.status,
            )
            for s in segs
        ]
        self._render_segments(self._record.total_size, snapshots)

    def _on_progress(self, event: ProgressEvent) -> None:
        if event.download_id != self._download_id:
            return
        pct_str = f" ({event.percent:.1f}%)" if event.percent is not None else ""
        self.status_label.setText(event.status.value.capitalize())
        self.size_label.setText(
            f"{format_bytes(event.downloaded_bytes)} / {format_bytes(event.total_size)}{pct_str}"
        )
        self.speed_eta_label.setText(
            f"{format_speed(event.speed_bps)} • ETA {format_duration(event.eta_seconds)} • "
            f"{event.active_connections} active connection(s)"
        )
        self._update_toggle_button(event.status)
        self._render_segments(event.total_size, event.segments)

    def _render_segments(self, total_size: int | None, segments: list[SegmentSnapshot]) -> None:
        self.segment_map.set_segments(total_size, segments)
        self.seg_table.setRowCount(len(segments))
        for row, seg in enumerate(segments):
            if seg.end_byte >= 0:
                seg_len = seg.end_byte - seg.start_byte + 1
                range_txt = f"{seg.start_byte:,} – {seg.end_byte:,}"
                pct = min(100.0, (seg.downloaded_bytes / seg_len) * 100.0) if seg_len > 0 else 100.0
                done_txt = f"{format_bytes(seg.downloaded_bytes)} / {format_bytes(seg_len)}"
            else:
                range_txt = "0 – unknown"
                pct = None
                done_txt = format_bytes(seg.downloaded_bytes)

            self.seg_table.setItem(row, 0, QTableWidgetItem(str(seg.segment_index + 1)))
            self.seg_table.setItem(row, 1, QTableWidgetItem(range_txt))
            self.seg_table.setItem(row, 2, QTableWidgetItem(done_txt))

            prog_item = QTableWidgetItem()
            prog_item.setData(TableProgressDelegate.ROLE_PERCENT, pct)
            prog_item.setData(TableProgressDelegate.ROLE_STATUS, seg.status.value)
            self.seg_table.setItem(row, 3, prog_item)

            self.seg_table.setItem(row, 4, QTableWidgetItem(seg.status.value.capitalize()))
