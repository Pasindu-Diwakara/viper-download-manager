"""Tests for the upgraded yt-dlp media downloader, formats, cookies, phases, and dialog."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtWidgets import QApplication

from vdm.gui.bridge import EngineBridge
from vdm.gui.media_dialog import MediaDownloadDialog
from vdm.gui.settings_dialog import SettingsDialog
from vdm.gui.settings_store import AppSettings
from vdm.media.ffmpeg_tools import (
    find_ffmpeg_executable,
    find_ffprobe_executable,
    get_bundled_bin_dirs,
    require_ffmpeg_tools,
)
from vdm.media.ytdlp_client import (
    MediaDownloadOptions,
    MediaFormatOption,
    MediaPlaylistItem,
    MediaProbeResult,
    SubtitleTrack,
    _build_format_options,
    _download_media_sync,
    detect_media_platform,
    translate_ytdlp_error,
)
from vdm.media.ytdlp_updater import get_ytdlp_version


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


def _make_sample_png_bytes() -> bytes:
    img = QImage(32, 18, QImage.Format.Format_RGBA8888)
    img.fill(0xFF39FF14)
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


class TestMediaUpgrade(unittest.TestCase):
    """Verify yt-dlp client upgrades and redesigned MediaDownloadDialog."""

    def test_detect_media_platform(self) -> None:
        self.assertEqual(detect_media_platform("https://www.youtube.com/watch?v=abc"), "YouTube")
        self.assertEqual(detect_media_platform("https://youtu.be/abc"), "YouTube")
        self.assertEqual(detect_media_platform("https://www.facebook.com/watch/?v=123"), "Facebook")
        self.assertEqual(detect_media_platform("https://www.tiktok.com/@user/video/1"), "TikTok")
        self.assertEqual(detect_media_platform("https://www.instagram.com/reel/xyz/"), "Instagram")
        self.assertEqual(detect_media_platform("https://x.com/user/status/123"), "Twitter / X")
        self.assertEqual(detect_media_platform("https://vimeo.com/12345"), "Vimeo")
        self.assertEqual(detect_media_platform("https://cdn.example/stream.m3u8?t=1"), "HLS Stream (.m3u8)")

    def test_translate_ytdlp_error_messages(self) -> None:
        self.assertIn("Browser Cookies", translate_ytdlp_error("ERROR: Private video. Sign in if you've been granted access"))
        self.assertIn("geo-blocked", translate_ytdlp_error("ERROR: Video is not available in your country").lower())
        self.assertIn("removed", translate_ytdlp_error("ERROR: [youtube] Video unavailable. This video has been removed").lower())
        self.assertIn("429", translate_ytdlp_error("HTTP Error 429: Too Many Requests"))

    def test_build_format_options_144p_to_8k(self) -> None:
        fake_info = {
            "duration": 120,
            "formats": [
                {"format_id": "140", "vcodec": "none", "acodec": "mp4a.40.2", "abr": 128, "ext": "m4a", "filesize": 2_000_000},
                {"format_id": "160", "vcodec": "avc1.4d400c", "acodec": "none", "height": 144, "fps": 30, "tbr": 120, "ext": "mp4"},
                {"format_id": "136", "vcodec": "avc1.4d401f", "acodec": "none", "height": 720, "fps": 60, "tbr": 1800, "ext": "mp4"},
                {"format_id": "137", "vcodec": "avc1.640028", "acodec": "none", "height": 1080, "fps": 60, "tbr": 3500, "ext": "mp4", "filesize": 50_000_000},
                {"format_id": "401", "vcodec": "av01.0.16M.08", "acodec": "none", "height": 2160, "fps": 60, "tbr": 14000, "ext": "mp4"},
                {"format_id": "571", "vcodec": "av01.0.17M.08", "acodec": "none", "height": 4320, "fps": 60, "tbr": 38000, "ext": "mp4"},
            ],
        }
        options = _build_format_options(fake_info)
        labels = [o.label for o in options]
        self.assertTrue(labels[0].startswith("Best available"))
        self.assertTrue(any("4320p (8K)" in lbl and "60fps" in lbl and "AV1" in lbl for lbl in labels))
        self.assertTrue(any("2160p (4K)" in lbl for lbl in labels))
        self.assertTrue(any("1080p" in lbl and "H.264" in lbl for lbl in labels))
        self.assertTrue(any("144p" in lbl for lbl in labels))

    def test_download_media_sync_options_cookies_phases_and_audio(self) -> None:
        captured_opts: list[dict[str, object]] = []
        observed_phases: list[str] = []

        with tempfile.TemporaryDirectory() as tmp:
            expected_out = Path(tmp) / "My Track.mp3"
            expected_out.write_bytes(b"ID3test")

            class _FakeYDL:
                def __init__(self, opts: dict[str, object]) -> None:
                    captured_opts.append(opts)
                    self.opts = opts

                def __enter__(self) -> _FakeYDL:
                    return self

                def __exit__(self, *_a: object) -> None:
                    pass

                def prepare_filename(self, _info: dict[str, object]) -> str:
                    return str(Path(tmp) / "My Track.webm")

                def extract_info(self, _url: str, download: bool = True) -> dict[str, object]:
                    for hook in self.opts.get("progress_hooks", []):  # type: ignore[attr-defined]
                        hook({"status": "downloading", "downloaded_bytes": 512, "total_bytes": 1024, "speed": 2048.0, "eta": 1})
                    for pphook in self.opts.get("postprocessor_hooks", []):  # type: ignore[attr-defined]
                        pphook({"postprocessor": "Merger", "status": "started", "info_dict": {}})
                        pphook({"postprocessor": "FFmpegExtractAudio", "status": "started", "info_dict": {"filepath": str(expected_out)}})
                        pphook({"postprocessor": "FFmpegExtractAudio", "status": "finished", "info_dict": {"filepath": str(expected_out)}})
                    return {"title": "My Track"}

            opts = MediaDownloadOptions(
                url="https://youtube.com/watch?v=test",
                title="My Track",
                dest_dir=Path(tmp),
                audio_only=True,
                audio_format="mp3",
                audio_bitrate="320",
                download_subtitles=True,
                subtitle_lang="en",
                embed_thumbnail=True,
                embed_metadata=True,
                cookies_browser="chrome",
            )
            with patch("yt_dlp.YoutubeDL", _FakeYDL):
                out = _download_media_sync(
                    options=opts,
                    progress_hook=lambda d: observed_phases.append(str(d.get("vdm_phase"))),
                    cancel_flag=None,
                )

            self.assertEqual(out, expected_out)
            self.assertEqual(observed_phases, ["Downloading", "Merging", "Converting", "Converting"])
            ydl_opts = captured_opts[0]
            self.assertEqual(ydl_opts["cookiesfrombrowser"], ("chrome",))
            self.assertTrue(ydl_opts["writethumbnail"])
            self.assertTrue(ydl_opts["writesubtitles"])
            pp_keys = [p["key"] for p in ydl_opts["postprocessors"]]  # type: ignore[index]
            self.assertIn("FFmpegExtractAudio", pp_keys)
            self.assertIn("FFmpegMetadata", pp_keys)
            self.assertIn("EmbedThumbnail", pp_keys)

    def test_redesigned_media_dialog_playlist_and_tabs(self) -> None:
        _ensure_qapp()
        with tempfile.TemporaryDirectory() as tmp:
            bridge = EngineBridge(db_path=Path(tmp) / "media_ui.db")
            bridge.start()
            try:
                dlg = MediaDownloadDialog(bridge=bridge, default_dir=tmp)
                dlg.url_edit.setText("https://www.youtube.com/playlist?list=PL123")
                self.assertIn("YouTube", dlg.platform_badge.text())

                dlg._probe_tag = "tag-1"
                probe = MediaProbeResult(
                    url="https://www.youtube.com/playlist?list=PL123",
                    title="Awesome Playlist",
                    platform="YouTube",
                    uploader="VDM Channel",
                    duration=365,
                    thumbnail_bytes=_make_sample_png_bytes(),
                    is_playlist=True,
                    entries=[
                        MediaPlaylistItem("Track One", "https://youtu.be/1", 180),
                        MediaPlaylistItem("Track Two", "https://youtu.be/2", 185),
                    ],
                    formats=[
                        MediaFormatOption("bv*+ba/b", "Best available • 1080p", ext="mp4", needs_audio_merge=True),
                    ],
                    subtitles=[SubtitleTrack("en", "English")],
                )
                dlg._on_probe_ok("tag-1", probe)

                self.assertEqual(dlg.title_label.text(), "Awesome Playlist")
                self.assertIn("VDM Channel", dlg.channel_label.text())
                self.assertFalse(dlg.thumb_label.pixmap().isNull())
                self.assertEqual(dlg.items_list.count(), 2)

                # Enable "Download whole playlist as MP3", subtitles, metadata, and Edge cookies
                dlg.playlist_mp3_check.setChecked(True)
                dlg.subs_check.setChecked(True)
                dlg.embed_thumb_check.setChecked(True)
                dlg.embed_meta_check.setChecked(True)
                idx_edge = dlg.cookies_combo.findData("edge")
                dlg.cookies_combo.setCurrentIndex(idx_edge)

                dlg._submit()
                self.assertEqual(len(dlg.selected_jobs), 2)
                first = dlg.selected_jobs[0]
                self.assertTrue(first.audio_only)
                self.assertEqual(first.audio_format, "mp3")
                self.assertEqual(first.cookies_browser, "edge")
                self.assertTrue(first.download_subtitles)
                self.assertTrue(first.embed_thumbnail)
                self.assertTrue(first.embed_metadata)
            finally:
                bridge.stop()

    def test_bundled_ffmpeg_detection_and_media_settings_tab(self) -> None:
        _ensure_qapp()
        ff = find_ffmpeg_executable()
        fp = find_ffprobe_executable()
        self.assertIsNotNone(ff)
        self.assertIsNotNone(fp)
        assert ff and fp
        self.assertTrue(any(Path(ff).parent == d for d in get_bundled_bin_dirs()))
        self.assertTrue(any(Path(fp).parent == d for d in get_bundled_bin_dirs()))
        self.assertIsNotNone(get_ytdlp_version())

        with patch("vdm.media.ffmpeg_tools.find_ffmpeg_executable", return_value=None):
            with patch("vdm.media.ffmpeg_tools.find_ffprobe_executable", return_value=None):
                with self.assertRaises(RuntimeError) as ctx:
                    require_ffmpeg_tools()
                self.assertIn("bin/", str(ctx.exception))

        s = AppSettings(
            default_video_quality="1080p",
            default_audio_format="flac",
            default_video_dir="C:/Videos",
            default_music_dir="C:/Music",
            check_ytdlp_on_startup=True,
        )
        dlg = SettingsDialog(s)
        dlg._on_save()
        self.assertIsNotNone(dlg.saved_settings)
        assert dlg.saved_settings is not None
        self.assertEqual(dlg.saved_settings.default_video_quality, "1080p")
        self.assertEqual(dlg.saved_settings.default_audio_format, "flac")
        self.assertEqual(dlg.saved_settings.default_video_dir, "C:/Videos")
        self.assertEqual(dlg.saved_settings.default_music_dir, "C:/Music")
        self.assertTrue(dlg.saved_settings.check_ytdlp_on_startup)

    def test_prepopulated_picker_and_bridge_media_phases_off_gui_thread(self) -> None:
        _ensure_qapp()
        probe = MediaProbeResult(
            url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            title="Pre-probed Video",
            platform="YouTube",
            uploader="Test Channel",
            duration=212,
            thumbnail_bytes=_make_sample_png_bytes(),
            is_playlist=False,
            entries=[MediaPlaylistItem("Pre-probed Video", "https://www.youtube.com/watch?v=dQw4w9WgXcQ", 212)],
            formats=[
                MediaFormatOption("bv*+ba/b", "Best available • 2160p (4K)", ext="mp4", height=2160, needs_audio_merge=True),
                MediaFormatOption("bv*[height<=144]+ba/b[height<=144]", "144p", ext="mp4", height=144, needs_audio_merge=True),
            ],
            subtitles=[SubtitleTrack("en", "English")],
        )
        with tempfile.TemporaryDirectory() as tmp:
            bridge = EngineBridge(db_path=Path(tmp) / "bridge_media.db")
            bridge.start()
            try:
                with patch.object(bridge, "probe_media_url") as mock_probe:
                    dlg = MediaDownloadDialog(
                        bridge=bridge,
                        default_dir=tmp,
                        initial_probe_result=probe,
                    )
                    mock_probe.assert_not_called()

                self.assertEqual(dlg.title_label.text(), "Pre-probed Video")
                self.assertIn("03:32", dlg.duration_label.text())
                self.assertFalse(dlg.thumb_label.pixmap().isNull())
                self.assertEqual(
                    [dlg.container_combo.itemData(i) for i in range(dlg.container_combo.count())],
                    ["mp4", "mkv", "webm"],
                )
                audio_fmts = [dlg.audio_format_combo.itemData(i) for i in range(dlg.audio_format_combo.count())]
                for fmt in ("mp3", "m4a", "wav", "flac"):
                    self.assertIn(fmt, audio_fmts)
                audio_rates = [dlg.audio_bitrate_combo.itemData(i) for i in range(dlg.audio_bitrate_combo.count())]
                self.assertEqual(audio_rates, ["128", "192", "256", "320"])

                # Run EngineBridge.add_media_download off GUI thread with mocked yt_dlp
                expected_out = Path(tmp) / "Pre-probed Video.mp4"
                expected_out.write_bytes(b"MP4DATA")

                class _FakeBridgeYDL:
                    def __init__(self, opts: dict[str, object]) -> None:
                        self.opts = opts

                    def __enter__(self) -> _FakeBridgeYDL:
                        return self

                    def __exit__(self, *_a: object) -> None:
                        pass

                    def prepare_filename(self, _info: dict[str, object]) -> str:
                        return str(expected_out)

                    def extract_info(self, _url: str, download: bool = True) -> dict[str, object]:
                        for hook in self.opts.get("progress_hooks", []):  # type: ignore[attr-defined]
                            hook({"status": "downloading", "downloaded_bytes": 400, "total_bytes": 1000, "speed": 500.0, "eta": 1})
                        for pphook in self.opts.get("postprocessor_hooks", []):  # type: ignore[attr-defined]
                            pphook({"postprocessor": "Merger", "status": "started", "info_dict": {}})
                            pphook({"postprocessor": "FFmpegMetadata", "status": "started", "info_dict": {"filepath": str(expected_out)}})
                            pphook({"postprocessor": "FFmpegMetadata", "status": "finished", "info_dict": {"filepath": str(expected_out)}})
                        return {"title": "Pre-probed Video"}

                phases_seen: list[str] = []
                done_records: list[object] = []

                bridge.progress_received.connect(lambda ev: phases_seen.append(str(ev.phase or "")))
                bridge.download_added.connect(done_records.append)

                with patch("yt_dlp.YoutubeDL", _FakeBridgeYDL):
                    bridge.add_media_download(
                        MediaDownloadOptions(
                            url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                            title="Pre-probed Video",
                            dest_dir=Path(tmp),
                            embed_metadata=True,
                        )
                    )
                    import time as _time
                    deadline = _time.monotonic() + 5.0
                    while _time.monotonic() < deadline:
                        QApplication.processEvents()
                        if any(getattr(r, "status", None) and r.status.value == "completed" for r in done_records):
                            break
                        _time.sleep(0.02)

                self.assertIn("Downloading", phases_seen)
                self.assertIn("Merging", phases_seen)
                self.assertIn("Converting", phases_seen)
                completed = [r for r in done_records if r.status.value == "completed"]
                self.assertTrue(completed)
                self.assertEqual(completed[-1].source_site, "YouTube")
            finally:
                bridge.stop()


if __name__ == "__main__":
    unittest.main()
