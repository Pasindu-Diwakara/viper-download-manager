"""GUI smoke and integration tests (offscreen Qt + EngineBridge)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QApplication

from vdm.core.events import ProgressEvent, SegmentSnapshot
from vdm.db.models import DownloadRecord, DownloadStatus, SegmentStatus
from vdm.db.repository import Database
from vdm.gui.add_url_dialog import AddUrlDialog
from vdm.gui.bridge import EngineBridge
from vdm.gui.details_dialog import DownloadDetailsDialog
from vdm.gui.main_window import MainWindow
from vdm.gui.media_dialog import MediaDownloadDialog
from vdm.gui.scheduler_dialog import SchedulerDialog
from vdm.gui.settings_dialog import SettingsDialog
from vdm.gui.settings_store import AppSettings, load_app_settings, save_app_settings
from vdm.gui.widgets.segment_bar import SegmentMapWidget
from vdm.media.ytdlp_client import MediaFormatOption, MediaPlaylistItem, MediaProbeResult
from unittest.mock import patch


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


class TestGuiComponents(unittest.TestCase):
    """Verify GUI windows, dialogs, themes, and bridge lifecycle in offscreen mode."""

    def test_mainwindow_dialogs_and_filtering(self) -> None:
        _ensure_qapp()
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "gui.db"
            bridge = EngineBridge(db_path=db_path)
            bridge.start()
            try:
                settings = AppSettings(default_download_dir=tmp, theme="dark").normalized()
                win = MainWindow(bridge=bridge, initial_settings=settings)
                win._force_quit = True
                self.assertEqual(win.windowTitle(), "VDM")
                self.assertEqual(win.tray_icon.toolTip(), "VDM")
                about_dlg = win._build_about_dialog()
                self.assertEqual(about_dlg.windowTitle(), "About VDM")
                self.assertIn("VDM", about_dlg.text())

                rec1 = DownloadRecord(
                    id="id1",
                    url="https://example.com/app.exe",
                    dest_dir=tmp,
                    filename="app.exe",
                    part_path=str(Path(tmp) / "app.exe.part"),
                    final_path=str(Path(tmp) / "app.exe"),
                    total_size=1_000_000,
                    downloaded_bytes=1_000_000,
                    category="Programs",
                    status=DownloadStatus.COMPLETED,
                    created_at=1000.0,
                )
                rec2 = DownloadRecord(
                    id="id2",
                    url="https://example.com/video.mp4",
                    dest_dir=tmp,
                    filename="video.mp4",
                    part_path=str(Path(tmp) / "video.mp4.part"),
                    final_path=str(Path(tmp) / "video.mp4"),
                    total_size=2_000_000,
                    downloaded_bytes=500_000,
                    category="Video",
                    status=DownloadStatus.DOWNLOADING,
                    created_at=2000.0,
                )
                win._on_downloads_loaded([rec1, rec2])
                self.assertEqual(win.table.rowCount(), 2)

                # Simulate live progress update
                win._on_progress_received(
                    ProgressEvent(
                        download_id="id2",
                        filename="video.mp4",
                        status=DownloadStatus.DOWNLOADING,
                        downloaded_bytes=1_000_000,
                        total_size=2_000_000,
                        speed_bps=250_000.0,
                        eta_seconds=4.0,
                        active_connections=8,
                        segments=[
                            SegmentSnapshot(0, 0, 999_999, 750_000, SegmentStatus.DOWNLOADING),
                            SegmentSnapshot(1, 1_000_000, 1_999_999, 250_000, SegmentStatus.DOWNLOADING),
                        ],
                    )
                )
                win._on_housekeeping_tick()
                self.assertIn("Total Speed:", win.total_speed_label.text())

                # Filter by Completed
                win._filter_kind, win._filter_value = "status", "completed"
                win._rebuild_table()
                self.assertEqual(win.table.rowCount(), 1)
                self.assertEqual(win.table.item(0, MainWindow.COL_FILENAME).text(), "app.exe")

                # Filter by Category: Video
                win._filter_kind, win._filter_value = "category", "Video"
                win._rebuild_table()
                self.assertEqual(win.table.rowCount(), 1)
                self.assertEqual(win.table.item(0, MainWindow.COL_FILENAME).text(), "video.mp4")

                # Instantiate dialogs & custom widgets cleanly
                add_dlg = AddUrlDialog(bridge=bridge, default_dir=tmp, parent=win)
                add_dlg.url_edit.setText("https://example.com/archive.zip")
                add_dlg._submit(start_now=False)
                self.assertIsNotNone(add_dlg.result_request)
                assert add_dlg.result_request is not None
                self.assertEqual(add_dlg.result_request.segments, 8)
                self.assertFalse(add_dlg.start_immediately)

                details_dlg = DownloadDetailsDialog(bridge=bridge, record=rec2, parent=win)
                details_dlg._on_progress(
                    ProgressEvent(
                        download_id="id2",
                        filename="video.mp4",
                        status=DownloadStatus.DOWNLOADING,
                        downloaded_bytes=1_200_000,
                        total_size=2_000_000,
                        speed_bps=250_000.0,
                        eta_seconds=3.2,
                        active_connections=4,
                        segments=[
                            SegmentSnapshot(0, 0, 999_999, 800_000, SegmentStatus.DOWNLOADING),
                            SegmentSnapshot(1, 1_000_000, 1_999_999, 400_000, SegmentStatus.DOWNLOADING),
                        ],
                    )
                )
                self.assertEqual(details_dlg.seg_table.rowCount(), 2)

                seg_map = SegmentMapWidget()
                seg_map.set_segments(
                    2_000_000,
                    [SegmentSnapshot(0, 0, 1_999_999, 1_000_000, SegmentStatus.DOWNLOADING)],
                )
                seg_map.repaint()

                settings_dlg = SettingsDialog(settings, parent=win)
                settings_dlg.theme_combo.setCurrentText("Light")
                settings_dlg._on_save()
                self.assertIsNotNone(settings_dlg.saved_settings)
                assert settings_dlg.saved_settings is not None
                self.assertEqual(settings_dlg.saved_settings.theme, "light")

                sched_dlg = SchedulerDialog(settings, parent=win)
                sched_dlg.enable_check.setChecked(True)
                sched_dlg._apply(action="start_queue")
                self.assertIsNotNone(sched_dlg.updated_settings)
                assert sched_dlg.updated_settings is not None
                self.assertTrue(sched_dlg.updated_settings.scheduler_enabled)
                self.assertEqual(sched_dlg.action_requested, "start_queue")

                QCoreApplication.processEvents()
                win.close()
            finally:
                bridge.stop()

    def test_social_media_sidebar_paste_bar_and_phases(self) -> None:
        _ensure_qapp()
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "social.db"
            bridge = EngineBridge(db_path=db_path)
            bridge.start()
            try:
                settings = AppSettings(default_download_dir=tmp, theme="dark").normalized()
                win = MainWindow(bridge=bridge, initial_settings=settings)
                win._force_quit = True

                # Toolbar button replaced "Video / HLS" with "Video Downloader"
                self.assertEqual(win.media_action.text(), "Video Downloader")

                # Populate records across all Social Media buckets
                records = [
                    DownloadRecord(
                        id="yt1", url="https://www.youtube.com/watch?v=111", dest_dir=tmp,
                        filename="yt.mp4", part_path=str(Path(tmp) / "yt.mp4.part"),
                        final_path=str(Path(tmp) / "yt.mp4"), category="Video",
                        status=DownloadStatus.DOWNLOADING, created_at=6000.0,
                    ),
                    DownloadRecord(
                        id="fb1", url="https://fb.watch/abc/", dest_dir=tmp,
                        filename="fb.mp4", part_path=str(Path(tmp) / "fb.mp4.part"),
                        final_path=str(Path(tmp) / "fb.mp4"), category="Video",
                        status=DownloadStatus.COMPLETED, created_at=5000.0,
                    ),
                    DownloadRecord(
                        id="tt1", url="https://www.tiktok.com/@u/video/1", dest_dir=tmp,
                        filename="tt.mp4", part_path=str(Path(tmp) / "tt.mp4.part"),
                        final_path=str(Path(tmp) / "tt.mp4"), category="Video",
                        status=DownloadStatus.COMPLETED, created_at=4000.0,
                    ),
                    DownloadRecord(
                        id="ig1", url="https://www.instagram.com/reel/xyz/", dest_dir=tmp,
                        filename="ig.mp4", part_path=str(Path(tmp) / "ig.mp4.part"),
                        final_path=str(Path(tmp) / "ig.mp4"), category="Video",
                        status=DownloadStatus.COMPLETED, created_at=3000.0,
                    ),
                    DownloadRecord(
                        id="tw1", url="https://x.com/user/status/999", dest_dir=tmp,
                        filename="tw.mp4", part_path=str(Path(tmp) / "tw.mp4.part"),
                        final_path=str(Path(tmp) / "tw.mp4"), category="Video",
                        status=DownloadStatus.COMPLETED, created_at=2000.0,
                    ),
                    DownloadRecord(
                        id="ot1", url="https://vimeo.com/55555", dest_dir=tmp,
                        filename="vm.mp4", part_path=str(Path(tmp) / "vm.mp4.part"),
                        final_path=str(Path(tmp) / "vm.mp4"), category="Video",
                        status=DownloadStatus.COMPLETED, created_at=1000.0,
                    ),
                ]
                win._on_downloads_loaded(records)

                # Verify "Social Media" section is above "CATEGORIES" with exact counts
                sidebar_texts = [win.sidebar.item(i).text() for i in range(win.sidebar.count())]
                sm_idx = sidebar_texts.index("Social Media")
                cat_idx = sidebar_texts.index("CATEGORIES")
                self.assertLess(sm_idx, cat_idx)
                for expected in (
                    "  YouTube (1)",
                    "  Facebook (1)",
                    "  TikTok (1)",
                    "  Instagram (1)",
                    "  Twitter/X (1)",
                    "  Other Sites (1)",
                ):
                    self.assertIn(expected, sidebar_texts[sm_idx + 1 : cat_idx])

                # Clicking a Social Media item filters the table
                yt_row = sidebar_texts.index("  YouTube (1)")
                win.sidebar.setCurrentRow(yt_row)
                self.assertEqual(win.table.rowCount(), 1)
                self.assertEqual(win.table.item(0, MainWindow.COL_FILENAME).text(), "yt.mp4")

                tw_row = sidebar_texts.index("  Twitter/X (1)")
                win.sidebar.setCurrentRow(tw_row)
                self.assertEqual(win.table.rowCount(), 1)
                self.assertEqual(win.table.item(0, MainWindow.COL_FILENAME).text(), "tw.mp4")

                # Verify phases render in the table Status column: Downloading -> Merging -> Converting
                win.sidebar.setCurrentRow(0)  # All
                for phase in ("Downloading", "Merging", "Converting"):
                    win._on_progress_received(
                        ProgressEvent(
                            download_id="yt1",
                            filename="yt.mp4",
                            status=DownloadStatus.DOWNLOADING,
                            downloaded_bytes=1024,
                            total_size=2048,
                            speed_bps=1000.0 if phase == "Downloading" else 0.0,
                            eta_seconds=1.0 if phase == "Downloading" else 0.0,
                            active_connections=1 if phase == "Downloading" else 0,
                            phase=phase,
                        )
                    )
                    yt_table_row = win._find_row_for_id("yt1")
                    self.assertIsNotNone(yt_table_row)
                    assert yt_table_row is not None
                    self.assertEqual(win.table.item(yt_table_row, MainWindow.COL_STATUS).text(), phase)

                # Paste / drop link on PasteVideoLinkBar auto-detects site, probes, and opens picker
                with patch.object(bridge, "probe_media_url") as mock_probe:
                    mime = QMimeData()
                    mime.setUrls([QUrl("https://www.tiktok.com/@creator/video/777")])
                    drop_evt = QDropEvent(
                        QPointF(10.0, 10.0),
                        Qt.DropAction.CopyAction,
                        mime,
                        Qt.MouseButton.LeftButton,
                        Qt.KeyboardModifier.NoModifier,
                    )
                    win.paste_bar.url_edit.dropEvent(drop_evt)
                    self.assertEqual(win.paste_bar.site_badge.text(), "TikTok")
                    mock_probe.assert_called_once()
                    probe_tag, probed_url = mock_probe.call_args.args[:2]
                    self.assertEqual(probed_url, "https://www.tiktok.com/@creator/video/777")

                # Simulate probe result arriving from background thread -> opens picker with metadata
                probe_res = MediaProbeResult(
                    url="https://www.tiktok.com/@creator/video/777",
                    title="Funny Clip",
                    platform="TikTok",
                    uploader="creator",
                    duration=42,
                    entries=[MediaPlaylistItem("Funny Clip", "https://www.tiktok.com/@creator/video/777", 42)],
                    formats=[MediaFormatOption("bv*+ba/b", "1080p • H.264+AAC", ext="mp4", height=1080, needs_audio_merge=True)],
                )
                with patch("vdm.gui.main_window.MediaDownloadDialog.exec", return_value=MediaDownloadDialog.DialogCode.Rejected) as mock_exec:
                    win._on_paste_probe_finished(probe_tag, probe_res)
                    mock_exec.assert_called_once()

                QCoreApplication.processEvents()
                win.close()
            finally:
                bridge.stop()


class TestAppSettingsPersistence(unittest.IsolatedAsyncioTestCase):
    """Verify AppSettings serialization in SQLite."""

    async def test_settings_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "settings.db")
            await db.initialize()
            try:
                custom = AppSettings(
                    default_download_dir=tmp,
                    max_concurrent_downloads=6,
                    default_segments=16,
                    global_speed_limit_kbps=2048,
                    proxy_url="http://127.0.0.1:8888",
                    theme="light",
                    clipboard_monitor=True,
                    notifications_enabled=False,
                    scheduler_enabled=True,
                    scheduler_start_time="01:30",
                    scheduler_stop_time="05:45",
                )
                await save_app_settings(db, custom)
                loaded = await load_app_settings(db)
                self.assertEqual(loaded.max_concurrent_downloads, 6)
                self.assertEqual(loaded.default_segments, 16)
                self.assertEqual(loaded.global_speed_limit_kbps, 2048)
                self.assertEqual(loaded.proxy_url, "http://127.0.0.1:8888")
                self.assertEqual(loaded.theme, "light")
                self.assertTrue(loaded.clipboard_monitor)
                self.assertFalse(loaded.notifications_enabled)
                self.assertTrue(loaded.scheduler_enabled)
                self.assertEqual(loaded.scheduler_start_time, "01:30")
                self.assertEqual(loaded.scheduler_stop_time, "05:45")

                rec = DownloadRecord(
                    id="src1",
                    url="https://youtu.be/abc",
                    dest_dir=tmp,
                    filename="clip.mp4",
                    part_path=str(Path(tmp) / "clip.mp4.part"),
                    final_path=str(Path(tmp) / "clip.mp4"),
                    source_site="YouTube",
                    created_at=100.0,
                    updated_at=100.0,
                )
                await db.upsert_download(rec)
                fetched = await db.get_download("src1")
                self.assertIsNotNone(fetched)
                assert fetched is not None
                self.assertEqual(fetched.source_site, "YouTube")
            finally:
                await db.close()


if __name__ == "__main__":
    unittest.main()
