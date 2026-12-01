"""Redesigned Video / Playlist / HLS (.m3u8) downloader dialog."""

from __future__ import annotations

import uuid
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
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
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from vdm.gui.bridge import EngineBridge
from vdm.gui.themes.manager import set_widget_tone
from vdm.media.ytdlp_client import (
    SUPPORTED_AUDIO_BITRATES,
    SUPPORTED_AUDIO_FORMATS,
    SUPPORTED_CONTAINERS,
    SUPPORTED_COOKIE_BROWSERS,
    MediaDownloadOptions,
    MediaFormatOption,
    MediaProbeResult,
    detect_media_platform,
)
from vdm.utils.filename import format_duration


class MediaDownloadDialog(QDialog):
    """Full-featured yt-dlp & HLS media downloader dialog (runs probing off GUI thread)."""

    def __init__(
        self,
        bridge: EngineBridge,
        default_dir: str,
        initial_url: str = "",
        default_video_quality: str = "Best available",
        default_audio_format: str = "mp3",
        default_video_dir: str = "",
        default_music_dir: str = "",
        initial_probe_result: MediaProbeResult | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Video Downloader")
        self.resize(700, 640)
        self._bridge = bridge
        self._probe_tag = ""
        self._probe_result: MediaProbeResult | None = None
        self._default_video_quality = default_video_quality
        self._default_audio_format = default_audio_format.lower()
        self._default_video_dir = default_video_dir.strip() or default_dir
        self._default_music_dir = default_music_dir.strip() or default_dir
        self._user_edited_dir = False
        self.selected_jobs: list[MediaDownloadOptions] = []

        start_url = initial_probe_result.url if initial_probe_result is not None else initial_url
        self._build_ui(self._default_video_dir, start_url)
        self._bridge.media_probe_finished.connect(self._on_probe_ok)
        self._bridge.media_probe_failed.connect(self._on_probe_err)

        if initial_probe_result is not None:
            self._on_url_text_changed(initial_probe_result.url)
            self._apply_probe_result(initial_probe_result)
        elif initial_url:
            self._on_url_text_changed(initial_url)
            self._trigger_probe()

    def _build_ui(self, default_dir: str, initial_url: str) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(10)

        # --- URL + Browser Cookies Bar ---
        top_box = QGroupBox("Media URL & Authentication")
        top_form = QFormLayout(top_box)

        url_row = QHBoxLayout()
        self.url_edit = QLineEdit(initial_url)
        self.url_edit.setPlaceholderText(
            "Paste YouTube, Facebook, TikTok, Instagram, X, Vimeo, or .m3u8 URL..."
        )
        self.url_edit.textChanged.connect(self._on_url_text_changed)
        self.fetch_btn = QPushButton("Fetch Info")
        self.fetch_btn.setObjectName("PrimaryButton")
        self.fetch_btn.clicked.connect(self._trigger_probe)
        url_row.addWidget(self.url_edit, 1)
        url_row.addWidget(self.fetch_btn)
        top_form.addRow("URL:", url_row)

        detect_row = QHBoxLayout()
        self.platform_badge = QLabel("Platform: Waiting for URL")
        set_widget_tone(self.platform_badge, "accent")
        self.platform_badge.setStyleSheet("font-weight: 600; font-size: 12px;")
        self.cookies_combo = QComboBox()
        for browser in SUPPORTED_COOKIE_BROWSERS:
            label = "None (Public)" if browser == "none" else browser.capitalize()
            self.cookies_combo.addItem(label, browser)
        self.cookies_combo.setToolTip(
            "Use cookies from your browser for age-restricted, login-only, or private Facebook videos."
        )
        detect_row.addWidget(self.platform_badge, 1)
        detect_row.addWidget(QLabel("Browser Cookies:"))
        detect_row.addWidget(self.cookies_combo)
        top_form.addRow("", detect_row)

        self.status_label = QLabel("Paste a supported media URL and click Fetch Info.")
        self.status_label.setWordWrap(True)
        set_widget_tone(self.status_label, "muted")
        self.status_label.setStyleSheet("font-size: 12px;")
        top_form.addRow("Status:", self.status_label)
        root.addWidget(top_box)

        # --- Metadata Card (Thumbnail + Title + Channel + Duration) ---
        meta_box = QGroupBox("Media Info")
        meta_layout = QHBoxLayout(meta_box)

        self.thumb_label = QLabel("No Preview")
        self.thumb_label.setObjectName("ThumbPreview")
        self.thumb_label.setFixedSize(168, 94)
        self.thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        meta_layout.addWidget(self.thumb_label)

        meta_details = QVBoxLayout()
        self.title_label = QLabel("—")
        self.title_label.setStyleSheet("font-size: 14px; font-weight: 700;")
        self.title_label.setWordWrap(True)
        self.channel_label = QLabel("Channel: —")
        set_widget_tone(self.channel_label, "muted")
        self.channel_label.setStyleSheet("font-size: 12px;")
        self.duration_label = QLabel("Duration: —")
        set_widget_tone(self.duration_label, "muted")
        self.duration_label.setStyleSheet("font-size: 12px;")
        meta_details.addWidget(self.title_label)
        meta_details.addWidget(self.channel_label)
        meta_details.addWidget(self.duration_label)
        meta_details.addStretch(1)
        meta_layout.addLayout(meta_details, 1)
        root.addWidget(meta_box)

        # --- Format Tabs: [Video] [Audio only] ---
        self.mode_tabs = QTabWidget()

        video_tab = QWidget()
        v_form = QFormLayout(video_tab)
        self.quality_combo = QComboBox()
        self.quality_combo.setEnabled(False)
        v_form.addRow("Video Quality:", self.quality_combo)

        self.container_combo = QComboBox()
        for ext in SUPPORTED_CONTAINERS:
            self.container_combo.addItem(ext.upper(), ext)
        v_form.addRow("Container:", self.container_combo)
        self.mode_tabs.addTab(video_tab, "Video")

        audio_tab = QWidget()
        a_form = QFormLayout(audio_tab)
        self.audio_format_combo = QComboBox()
        for fmt in SUPPORTED_AUDIO_FORMATS:
            self.audio_format_combo.addItem(fmt.upper(), fmt)
        idx_def_audio = self.audio_format_combo.findData(self._default_audio_format)
        if idx_def_audio >= 0:
            self.audio_format_combo.setCurrentIndex(idx_def_audio)
        self.audio_format_combo.currentIndexChanged.connect(self._on_audio_format_changed)
        a_form.addRow("Audio Format:", self.audio_format_combo)

        self.audio_bitrate_combo = QComboBox()
        for kbps in SUPPORTED_AUDIO_BITRATES:
            self.audio_bitrate_combo.addItem(f"{kbps} kbps", kbps)
        self.audio_bitrate_combo.setCurrentText("192 kbps")
        a_form.addRow("Bitrate:", self.audio_bitrate_combo)
        self.mode_tabs.addTab(audio_tab, "Audio only")
        self.mode_tabs.currentChanged.connect(self._on_mode_tab_changed)

        root.addWidget(self.mode_tabs)

        # --- Extras: Subtitles, Embed Thumbnail, Embed Metadata ---
        extras_box = QGroupBox("Post-Processing & Subtitles")
        extras_row = QHBoxLayout(extras_box)
        self.subs_check = QCheckBox("Download subtitles")
        self.subs_check.toggled.connect(self._on_subs_toggled)
        self.subs_lang_combo = QComboBox()
        self.subs_lang_combo.setEnabled(False)
        for code in ("en", "es", "fr", "de", "pt", "ar", "hi", "ja", "ko", "zh"):
            self.subs_lang_combo.addItem(code, code)

        self.embed_thumb_check = QCheckBox("Embed thumbnail")
        self.embed_meta_check = QCheckBox("Embed metadata")
        self.embed_meta_check.setChecked(True)

        extras_row.addWidget(self.subs_check)
        extras_row.addWidget(self.subs_lang_combo)
        extras_row.addSpacing(12)
        extras_row.addWidget(self.embed_thumb_check)
        extras_row.addWidget(self.embed_meta_check)
        extras_row.addStretch(1)
        root.addWidget(extras_box)

        # --- Playlist / Channel Items ---
        pl_box = QGroupBox("Playlist / Channel Items")
        pl_layout = QVBoxLayout(pl_box)
        pl_controls = QHBoxLayout()
        self.select_all_btn = QPushButton("Select All")
        self.select_all_btn.clicked.connect(self._toggle_all)
        self.playlist_mp3_check = QCheckBox("Download whole playlist as MP3")
        self.playlist_mp3_check.toggled.connect(self._on_playlist_mp3_toggled)
        pl_controls.addWidget(self.select_all_btn)
        pl_controls.addSpacing(12)
        pl_controls.addWidget(self.playlist_mp3_check)
        pl_controls.addStretch(1)
        pl_layout.addLayout(pl_controls)

        self.items_list = QListWidget()
        self.items_list.setMinimumHeight(110)
        pl_layout.addWidget(self.items_list, 1)
        root.addWidget(pl_box, 1)

        # --- Save Folder & Actions ---
        dir_row = QHBoxLayout()
        dir_row.addWidget(QLabel("Save Folder:"))
        self.dir_edit = QLineEdit(default_dir)
        browse_btn = QPushButton("Browse...")
        browse_btn.clicked.connect(self._browse_dir)
        dir_row.addWidget(self.dir_edit, 1)
        dir_row.addWidget(browse_btn)
        root.addLayout(dir_row)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        self.download_btn = QPushButton("Download")
        self.download_btn.setObjectName("PrimaryButton")
        self.download_btn.setEnabled(False)
        self.download_btn.clicked.connect(self._submit)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(self.download_btn)
        root.addLayout(btn_row)

    def _on_url_text_changed(self, text: str) -> None:
        platform = detect_media_platform(text)
        if platform:
            self.platform_badge.setText(f"Detected: {platform}")
            set_widget_tone(self.platform_badge, "accent")
            self.platform_badge.setStyleSheet("font-weight: 600; font-size: 12px;")
        else:
            self.platform_badge.setText("Platform: Enter an http:// or https:// link")
            set_widget_tone(self.platform_badge, "muted")
            self.platform_badge.setStyleSheet("font-size: 12px;")

    def _on_audio_format_changed(self) -> None:
        fmt = str(self.audio_format_combo.currentData() or "mp3")
        is_lossless = fmt in ("wav", "flac")
        self.audio_bitrate_combo.setEnabled(not is_lossless)

    def _on_subs_toggled(self, checked: bool) -> None:
        self.subs_lang_combo.setEnabled(checked)

    def _on_playlist_mp3_toggled(self, checked: bool) -> None:
        if checked:
            self.mode_tabs.setCurrentIndex(1)
            self.audio_format_combo.setCurrentText("MP3")

    def _on_mode_tab_changed(self, index: int) -> None:
        if self._user_edited_dir:
            return
        self.dir_edit.setText(self._default_music_dir if index == 1 else self._default_video_dir)

    def _browse_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Choose Folder", self.dir_edit.text())
        if chosen:
            self._user_edited_dir = True
            self.dir_edit.setText(chosen)

    def _trigger_probe(self) -> None:
        url = self.url_edit.text().strip()
        if not url.startswith(("http://", "https://")):
            QMessageBox.warning(self, "Invalid URL", "Please enter a valid http:// or https:// URL.")
            return

        self._probe_tag = uuid.uuid4().hex
        self.fetch_btn.setEnabled(False)
        self.download_btn.setEnabled(False)
        self.status_label.setText("Fetching info...")
        set_widget_tone(self.status_label, "accent")
        self.status_label.setStyleSheet("font-weight: 600; font-size: 12px;")
        cookies_browser = str(self.cookies_combo.currentData() or "none")
        self._bridge.probe_media_url(self._probe_tag, url, cookies_browser=cookies_browser)

    def _on_probe_ok(self, tag: str, result: MediaProbeResult) -> None:
        if tag != self._probe_tag:
            return
        self._apply_probe_result(result)

    def _apply_probe_result(self, result: MediaProbeResult) -> None:
        self.fetch_btn.setEnabled(True)
        self._probe_result = result

        kind = f"Playlist ({len(result.entries)} items)" if result.is_playlist else "Ready"
        self.status_label.setText(f"{kind} • {result.platform}")
        set_widget_tone(self.status_label, "success")
        self.status_label.setStyleSheet("font-size: 12px;")

        self.title_label.setText(result.title)
        self.channel_label.setText(f"Channel: {result.uploader or 'Unknown'}")
        if result.duration:
            dur_str = format_duration(result.duration)
            if result.is_playlist:
                dur_str = f"{dur_str} ({len(result.entries)} items)"
        else:
            dur_str = "Playlist / Live"
        self.duration_label.setText(f"Duration: {dur_str}")

        if result.thumbnail_bytes:
            pixmap = QPixmap()
            if pixmap.loadFromData(result.thumbnail_bytes):
                scaled = pixmap.scaled(
                    self.thumb_label.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self.thumb_label.setPixmap(scaled)
        else:
            self.thumb_label.setPixmap(QPixmap())
            self.thumb_label.setText("No Preview")

        self.quality_combo.clear()
        for opt in result.formats:
            self.quality_combo.addItem(opt.label, opt)
        self.quality_combo.setEnabled(bool(result.formats))
        self._select_default_video_quality()

        if result.subtitles:
            self.subs_lang_combo.clear()
            for tr in result.subtitles:
                label = f"{tr.lang} ({tr.name}{' - auto' if tr.is_auto else ''})"
                self.subs_lang_combo.addItem(label, tr.lang)

        self.items_list.clear()
        for entry in result.entries:
            dur = f" [{format_duration(entry.duration)}]" if entry.duration else ""
            item = QListWidgetItem(f"{entry.title}{dur}")
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            item.setData(Qt.ItemDataRole.UserRole, entry)
            self.items_list.addItem(item)

        self.playlist_mp3_check.setEnabled(result.is_playlist or len(result.entries) > 1)
        self.download_btn.setEnabled(self.items_list.count() > 0)

    def _select_default_video_quality(self) -> None:
        pref = self._default_video_quality.lower()
        if not pref or pref == "best available":
            return
        # Extract e.g. "1080p" from "1080p" or "2160p (4K)"
        key = pref.split(" ", 1)[0]
        for idx in range(self.quality_combo.count()):
            if key in self.quality_combo.itemText(idx).lower():
                self.quality_combo.setCurrentIndex(idx)
                return

    def _on_probe_err(self, tag: str, message: str) -> None:
        if tag != self._probe_tag:
            return
        self.fetch_btn.setEnabled(True)
        self.status_label.setText(f"Error: {message}")
        set_widget_tone(self.status_label, "error")
        self.status_label.setStyleSheet("font-size: 12px;")

    def _toggle_all(self) -> None:
        if self.items_list.count() == 0:
            return
        all_checked = all(
            self.items_list.item(i).checkState() == Qt.CheckState.Checked
            for i in range(self.items_list.count())
        )
        target = Qt.CheckState.Unchecked if all_checked else Qt.CheckState.Checked
        for i in range(self.items_list.count()):
            self.items_list.item(i).setCheckState(target)
        self.select_all_btn.setText("Select All" if all_checked else "Deselect All")

    def _submit(self) -> None:
        dest_dir = Path(self.dir_edit.text().strip() or ".")
        cookies_browser = str(self.cookies_combo.currentData() or "none")
        cookies_val = None if cookies_browser == "none" else cookies_browser

        audio_only = (self.mode_tabs.currentIndex() == 1) or self.playlist_mp3_check.isChecked()
        audio_format = "mp3" if self.playlist_mp3_check.isChecked() else str(
            self.audio_format_combo.currentData() or "mp3"
        )
        audio_bitrate = str(self.audio_bitrate_combo.currentData() or "192")
        container = str(self.container_combo.currentData() or "mp4")

        opt = self.quality_combo.currentData()
        format_spec = opt.format_spec if isinstance(opt, MediaFormatOption) else "bv*+ba/b"
        needs_merge = opt.needs_audio_merge if isinstance(opt, MediaFormatOption) else True

        if audio_only:
            if audio_format in ("wav", "flac"):
                quality_label = audio_format.upper()
            else:
                quality_label = f"{audio_format.upper()} {audio_bitrate}k"
        else:
            res = ""
            if isinstance(opt, MediaFormatOption):
                if opt.height:
                    res = "4K" if opt.height >= 2160 else f"{opt.height}p"
                elif "HLS" in opt.label:
                    res = "HLS"
            quality_label = f"{res} {container.upper()}".strip() if res else f"Best {container.upper()}"
        thumb_bytes = self._probe_result.thumbnail_bytes if self._probe_result is not None else None

        sub_lang = str(self.subs_lang_combo.currentData() or "en")

        jobs: list[MediaDownloadOptions] = []
        for i in range(self.items_list.count()):
            item = self.items_list.item(i)
            if item.checkState() != Qt.CheckState.Checked:
                continue
            entry = item.data(Qt.ItemDataRole.UserRole)
            jobs.append(
                MediaDownloadOptions(
                    url=entry.url,
                    title=entry.title,
                    dest_dir=dest_dir,
                    format_spec=format_spec,
                    container=container,
                    audio_only=audio_only,
                    audio_format=audio_format,
                    audio_bitrate=audio_bitrate,
                    download_subtitles=self.subs_check.isChecked(),
                    subtitle_lang=sub_lang,
                    embed_thumbnail=self.embed_thumb_check.isChecked(),
                    embed_metadata=self.embed_meta_check.isChecked(),
                    cookies_browser=cookies_val,
                    needs_audio_merge=needs_merge,
                    quality_label=quality_label,
                    thumbnail_bytes=thumb_bytes,
                )
            )

        if not jobs:
            QMessageBox.warning(self, "Nothing Selected", "Select at least one item to download.")
            return
        self.selected_jobs = jobs
        self.accept()

    def done(self, result: int) -> None:
        """Disconnect bridge signals when the dialog closes."""
        for sig, slot in (
            (self._bridge.media_probe_finished, self._on_probe_ok),
            (self._bridge.media_probe_failed, self._on_probe_err),
        ):
            try:
                sig.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        super().done(result)
