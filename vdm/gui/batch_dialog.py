"""Batch download dialog for pasting multiple URLs or importing a `.txt` list."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from vdm.core.engine import DownloadRequest
from vdm.gui.themes.manager import set_widget_tone


def extract_urls_from_text(raw_text: str) -> list[str]:
    """Extract unique valid `http://` or `https://` URLs from multi-line text."""
    seen: set[str] = set()
    urls: list[str] = []
    for line in raw_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith(("http://", "https://")) and stripped not in seen:
            seen.add(stripped)
            urls.append(stripped)
    return urls


class BatchDownloadDialog(QDialog):
    """Dialog to queue or start multiple URLs pasted or imported from `.txt`."""

    def __init__(
        self,
        default_dir: str,
        default_segments: int = 8,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Batch Download")
        self.resize(580, 440)
        self.result_requests: list[DownloadRequest] = []
        self.start_immediately: bool = True
        self._build_ui(default_dir, default_segments)

    def _build_ui(self, default_dir: str, default_segments: int) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(10)

        top_row = QHBoxLayout()
        top_row.addWidget(QLabel("Paste one URL per line (comments starting with # are ignored):"))
        top_row.addStretch(1)
        import_btn = QPushButton("Import .txt...")
        import_btn.clicked.connect(self._import_txt)
        top_row.addWidget(import_btn)
        root.addLayout(top_row)

        self.urls_edit = QPlainTextEdit()
        self.urls_edit.setPlaceholderText(
            "https://example.com/archive1.zip\nhttps://example.com/archive2.zip"
        )
        self.urls_edit.textChanged.connect(self._update_count)
        root.addWidget(self.urls_edit, 1)

        self.count_label = QLabel("0 valid URL(s) detected")
        set_widget_tone(self.count_label, "muted")
        self.count_label.setStyleSheet("font-size: 12px;")
        root.addWidget(self.count_label)

        form = QFormLayout()
        dir_row = QHBoxLayout()
        self.dir_edit = QLineEdit(default_dir)
        browse_btn = QPushButton("Browse...")
        browse_btn.clicked.connect(self._browse_dir)
        dir_row.addWidget(self.dir_edit, 1)
        dir_row.addWidget(browse_btn)
        form.addRow("Save Folder:", dir_row)

        self.segments_spin = QSpinBox()
        self.segments_spin.setRange(1, 32)
        self.segments_spin.setValue(max(1, min(32, default_segments)))
        form.addRow("Segments per File:", self.segments_spin)
        root.addLayout(form)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        queue_btn = QPushButton("Add All to Queue")
        queue_btn.clicked.connect(lambda: self._submit(start_now=False))
        start_btn = QPushButton("Start All Now")
        start_btn.setObjectName("PrimaryButton")
        start_btn.setDefault(True)
        start_btn.clicked.connect(lambda: self._submit(start_now=True))
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(queue_btn)
        btn_row.addWidget(start_btn)
        root.addLayout(btn_row)

    def _import_txt(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Import URLs from Text File",
            "",
            "Text Files (*.txt);;All Files (*)",
        )
        if not file_path:
            return
        content = Path(file_path).read_text(encoding="utf-8", errors="replace")
        existing = self.urls_edit.toPlainText().strip()
        combined = f"{existing}\n{content}".strip() if existing else content
        self.urls_edit.setPlainText(combined)

    def _browse_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Choose Folder", self.dir_edit.text())
        if chosen:
            self.dir_edit.setText(chosen)

    def _update_count(self) -> None:
        urls = extract_urls_from_text(self.urls_edit.toPlainText())
        self.count_label.setText(f"{len(urls)} valid URL(s) detected")

    def _submit(self, start_now: bool) -> None:
        urls = extract_urls_from_text(self.urls_edit.toPlainText())
        if not urls:
            QMessageBox.warning(self, "No Valid URLs", "Paste or import at least one http/https URL.")
            return
        dest_dir = Path(self.dir_edit.text().strip() or ".")
        segs = self.segments_spin.value()
        self.result_requests = [
            DownloadRequest(url=u, dest_dir=dest_dir, segments=segs) for u in urls
        ]
        self.start_immediately = start_now
        self.accept()
