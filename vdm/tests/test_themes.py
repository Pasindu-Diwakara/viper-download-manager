"""Tests for the JSON theme engine, unlock rules, SQLite stats, custom import/export, and UI."""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from aiohttp import web
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QMouseEvent
from PySide6.QtWidgets import QApplication

from vdm.core.engine import DownloadEngine, DownloadRequest
from vdm.db.models import DownloadStats, DownloadStatus
from vdm.db.repository import Database
from vdm.gui.bridge import EngineBridge
from vdm.gui.main_window import MainWindow
from vdm.gui.settings_dialog import SettingsDialog
from vdm.gui.settings_store import AppSettings
from vdm.gui.themes import (
    DEFAULT_LIGHT_THEME_ID,
    DEFAULT_THEME_ID,
    REQUIRED_COLOR_KEYS,
    SUPPORTED_RARITIES,
    ThemeManager,
    get_default_themes_dir,
)


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


def _relative_luminance(hex_color: str) -> float:
    c = QColor(hex_color)

    def _lin(ch: int) -> float:
        s = ch / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    return 0.2126 * _lin(c.red()) + 0.7152 * _lin(c.green()) + 0.0722 * _lin(c.blue())


def _contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    l1 = _relative_luminance(fg_hex)
    l2 = _relative_luminance(bg_hex)
    bright, dark = (l1, l2) if l1 >= l2 else (l2, l1)
    return (bright + 0.05) / (dark + 0.05)


class TestThemeEngine(unittest.TestCase):
    """Verify all 13 theme files, validation fallbacks, unlock rules, lock blocking, and import/export."""

    def test_all_13_builtin_theme_files_load_and_meet_contrast(self) -> None:
        with tempfile.TemporaryDirectory() as custom_tmp:
            manager = ThemeManager(themes_dir=get_default_themes_dir(), custom_themes_dir=custom_tmp)
            themes = {t.id: t for t in manager.list_themes()}

            expected_ids = {
                "viper_green",
                "sahara_horned_viper",
                "blue_pit_viper",
                "bush_viper",
                "eyelash_viper",
                "gaboon_viper",
                "sidewinder",
                "green_tree_viper",
                "russells_viper",
                "rhinoceros_viper",
                "european_adder",
                "temple_viper",
                "saw_scaled_viper",
            }
            self.assertEqual(set(themes.keys()), expected_ids)

            self.assertEqual(themes["viper_green"].colors.bg, "#0D1117")
            self.assertEqual(themes["viper_green"].colors.accent, "#39D353")
            self.assertEqual(themes["sahara_horned_viper"].colors.bg, "#F4E9D8")
            self.assertEqual(themes["sahara_horned_viper"].colors.surface, "#E8D5B5")
            self.assertEqual(themes["sahara_horned_viper"].colors.accent, "#C2571A")
            self.assertEqual(themes["blue_pit_viper"].colors.bg, "#0A1020")
            self.assertEqual(themes["blue_pit_viper"].colors.accent, "#00AEEF")

            self.assertFalse(themes["viper_green"].locked)
            self.assertFalse(themes["sahara_horned_viper"].locked)
            self.assertFalse(themes["blue_pit_viper"].locked)
            self.assertEqual(themes["saw_scaled_viper"].rarity, "legendary")
            self.assertTrue(themes["sidewinder"].is_light)
            self.assertTrue(themes["green_tree_viper"].is_light)

            for t in themes.values():
                self.assertIn(t.rarity, SUPPORTED_RARITIES)
                self.assertTrue(t.species_note.strip())
                for key in REQUIRED_COLOR_KEYS:
                    self.assertTrue(getattr(t.colors, key).startswith("#"))
                self.assertGreaterEqual(_contrast_ratio(t.colors.text, t.colors.bg), 4.5)
                self.assertGreaterEqual(_contrast_ratio(t.colors.text, t.colors.surface), 4.5)
                self.assertGreaterEqual(_contrast_ratio(t.colors.text, t.colors.surface_alt), 4.5)
                self.assertGreaterEqual(_contrast_ratio(t.colors.text_muted, t.colors.bg), 4.0)

    def test_missing_keys_and_corrupt_json_fall_back_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "broken.json").write_text("{not valid json", encoding="utf-8")
            (root / "missing_key.json").write_text(
                json.dumps(
                    {
                        "id": "incomplete",
                        "name": "Incomplete",
                        "species_note": "Missing colors",
                        "mode": "dark",
                        "colors": {"bg": "#111111"},
                    }
                ),
                encoding="utf-8",
            )
            bad_colors = {k: "#222222" for k in REQUIRED_COLOR_KEYS}
            bad_colors["accent"] = "not-a-color"
            (root / "bad_hex.json").write_text(
                json.dumps(
                    {
                        "id": "bad_hex",
                        "name": "Bad Hex",
                        "species_note": "Invalid color",
                        "mode": "dark",
                        "colors": bad_colors,
                    }
                ),
                encoding="utf-8",
            )
            # Locked theme missing unlock rule
            (root / "bad_unlock.json").write_text(
                json.dumps(
                    {
                        "id": "bad_unlock",
                        "name": "Bad Unlock",
                        "species_note": "Missing rule",
                        "mode": "dark",
                        "locked": True,
                        "colors": {k: "#222222" for k in REQUIRED_COLOR_KEYS},
                    }
                ),
                encoding="utf-8",
            )

            manager = ThemeManager(themes_dir=root, custom_themes_dir=root / "_custom")
            self.assertEqual([t.id for t in manager.list_themes()], [DEFAULT_THEME_ID])
            self.assertEqual(manager.get_theme("incomplete").id, DEFAULT_THEME_ID)
            self.assertEqual(manager.get_theme("bad_hex").id, DEFAULT_THEME_ID)
            self.assertEqual(manager.get_theme("bad_unlock").id, DEFAULT_THEME_ID)
            self.assertEqual(manager.get_theme("does_not_exist").id, DEFAULT_THEME_ID)

    def test_all_unlock_rule_types_and_progress_formatting(self) -> None:
        with tempfile.TemporaryDirectory() as custom_tmp:
            manager = ThemeManager(themes_dir=get_default_themes_dir(), custom_themes_dir=custom_tmp)

            # Initially all 10 unlockable themes are locked, 3 free themes unlocked
            for free_id in ("viper_green", "sahara_horned_viper", "blue_pit_viper"):
                self.assertTrue(manager.is_theme_unlocked(free_id))
            for locked_id in (
                "bush_viper",
                "eyelash_viper",
                "gaboon_viper",
                "sidewinder",
                "green_tree_viper",
                "russells_viper",
                "rhinoceros_viper",
                "european_adder",
                "temple_viper",
                "saw_scaled_viper",
            ):
                self.assertFalse(manager.is_theme_unlocked(locked_id))

            # 1. first_media_download -> bush_viper
            newly = manager.set_stats(DownloadStats(media_completed_count=1))
            self.assertEqual(newly, ["bush_viper"])
            self.assertTrue(manager.is_theme_unlocked("bush_viper"))

            # 2. completed_downloads -> eyelash_viper (25), european_adder (100)
            newly = manager.set_stats(DownloadStats(media_completed_count=1, completed_count=25))
            self.assertIn("eyelash_viper", newly)
            self.assertNotIn("european_adder", newly)
            newly = manager.set_stats(DownloadStats(media_completed_count=1, completed_count=100))
            self.assertIn("european_adder", newly)

            # 3. total_bytes -> gaboon (5 GB), russells (10 GB), temple (50 GB), saw_scaled (100 GB)
            gb = 1024**3
            gaboon_partial = manager.set_stats(DownloadStats(total_bytes=int(3.2 * gb)))
            self.assertNotIn("gaboon_viper", gaboon_partial)
            prog = manager.get_unlock_progress("gaboon_viper")
            self.assertIn("/ 5 GB", prog.progress_text)
            self.assertFalse(prog.unlocked)

            newly = manager.set_stats(DownloadStats(total_bytes=5 * gb))
            self.assertIn("gaboon_viper", newly)
            self.assertNotIn("russells_viper", newly)

            newly = manager.set_stats(DownloadStats(total_bytes=10 * gb))
            self.assertIn("russells_viper", newly)
            newly = manager.set_stats(DownloadStats(total_bytes=50 * gb))
            self.assertIn("temple_viper", newly)
            newly = manager.set_stats(DownloadStats(total_bytes=100 * gb))
            self.assertIn("saw_scaled_viper", newly)

            # 4. resumed_downloads -> sidewinder (10)
            newly = manager.set_stats(DownloadStats(resume_count=10))
            self.assertIn("sidewinder", newly)

            # 5. completed_videos -> green_tree_viper (25)
            newly = manager.set_stats(DownloadStats(video_count=25))
            self.assertIn("green_tree_viper", newly)

            # 6. active_days -> rhinoceros_viper (7)
            days = tuple(f"2026-12-0{i}" for i in range(1, 8))
            newly = manager.set_stats(DownloadStats(active_days=days))
            self.assertIn("rhinoceros_viper", newly)

    def test_locked_themes_blocked_from_applying_and_custom_import_export(self) -> None:
        app = _ensure_qapp()
        with tempfile.TemporaryDirectory() as custom_tmp:
            manager = ThemeManager(themes_dir=get_default_themes_dir(), custom_themes_dir=custom_tmp)
            manager.apply_theme("viper_green", app=app)

            # Direct apply_theme on locked theme is blocked
            result = manager.apply_theme("gaboon_viper", app=app)
            self.assertEqual(result.id, "viper_green")
            self.assertEqual(manager.current_theme.id, "viper_green")

            # Locked card click in Settings > Appearance shows preview dialog, does not apply
            dlg = SettingsDialog(AppSettings(), theme_manager=manager)
            gaboon_card = dlg.theme_cards["gaboon_viper"]
            self.assertTrue(gaboon_card.is_locked)
            self.assertEqual(gaboon_card.rarity_badge.text(), "Common")
            self.assertIn("5 GB", gaboon_card.req_label.text())

            with patch("PySide6.QtWidgets.QDialog.exec", return_value=0) as mock_preview_exec:
                click_evt = QMouseEvent(
                    QMouseEvent.Type.MouseButtonPress,
                    QPointF(10.0, 10.0),
                    QPointF(10.0, 10.0),
                    Qt.MouseButton.LeftButton,
                    Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier,
                )
                gaboon_card.mousePressEvent(click_evt)
                mock_preview_exec.assert_called_once()
            self.assertEqual(manager.current_theme.id, "viper_green")

            # Export current theme -> import as always-unlocked custom theme
            export_path = Path(custom_tmp) / "exported.json"
            manager.export_theme("blue_pit_viper", export_path)
            self.assertTrue(export_path.is_file())

            # Modify exported JSON to test custom theme validation & forced-unlocked behavior
            exported_data = json.loads(export_path.read_text(encoding="utf-8"))
            exported_data["id"] = "my_custom_snake"
            exported_data["name"] = "My Custom Snake"
            exported_data["locked"] = True  # Must still be forced unlocked on import
            exported_data["unlock"] = {"type": "total_bytes", "value": 999999}
            custom_src = Path(custom_tmp) / "custom_src.json"
            custom_src.write_text(json.dumps(exported_data), encoding="utf-8")

            imported = manager.import_theme(custom_src)
            self.assertEqual(imported.id, "my_custom_snake")
            self.assertTrue(imported.is_custom)
            self.assertFalse(imported.locked)
            self.assertTrue(manager.is_theme_unlocked("my_custom_snake"))
            applied_custom = manager.apply_theme("my_custom_snake", app=app)
            self.assertEqual(applied_custom.id, "my_custom_snake")

    def test_unlock_toast_tray_and_no_repeat_after_restart(self) -> None:
        app = _ensure_qapp()
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "unlocks.db"
            manager = ThemeManager(themes_dir=get_default_themes_dir(), custom_themes_dir=Path(tmp) / "custom")

            bridge1 = EngineBridge(db_path=db_path)
            bridge1.start()
            try:
                win = MainWindow(bridge=bridge1, initial_settings=bridge1.current_settings, theme_manager=manager)
                win._force_quit = True
                win.show()
                app.processEvents()

                with (
                    patch("PySide6.QtWidgets.QSystemTrayIcon.isSystemTrayAvailable", return_value=True),
                    patch.object(win.tray_icon, "showMessage") as mock_tray,
                ):
                    win._on_themes_unlocked(["gaboon_viper"])
                    app.processEvents()
                    self.assertTrue(win.unlock_toast.isVisible())
                    self.assertEqual(win.unlock_toast.message_label.text(), "New theme unlocked: Gaboon Viper")
                    self.assertEqual(win.unlock_toast.apply_btn.text(), "Apply now")
                    mock_tray.assert_called_once()
                    self.assertIn("Gaboon Viper", mock_tray.call_args.args[1])

                # Clicking "Apply now" applies Gaboon Viper live
                win.unlock_toast.apply_btn.click()
                self.assertEqual(manager.current_theme.id, "gaboon_viper")

                # Wait for async DB writes (mark_theme_notified + save_settings)
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    app.processEvents()
                    if bridge1.current_settings.theme == "gaboon_viper":
                        break
                    time.sleep(0.02)
                # Give executor a moment to flush SQLite writes before closing bridge1
                time.sleep(0.15)
                app.processEvents()

                win.close()
            finally:
                bridge1.stop()

            # Restart: unlocked theme restored, notification NOT repeated
            manager2 = ThemeManager(themes_dir=get_default_themes_dir(), custom_themes_dir=Path(tmp) / "custom")
            bridge2 = EngineBridge(db_path=db_path)
            unlocked_signals: list[list[str]] = []
            bridge2.themes_unlocked.connect(unlocked_signals.append)
            bridge2.start()
            try:
                app.processEvents()
                self.assertEqual(unlocked_signals, [])
                self.assertEqual(bridge2.current_settings.theme, "gaboon_viper")
                self.assertTrue(bridge2.unlocked_themes.get("gaboon_viper"))
                win2 = MainWindow(bridge=bridge2, initial_settings=bridge2.current_settings, theme_manager=manager2)
                win2._force_quit = True
                win2.show()
                app.processEvents()
                self.assertEqual(manager2.current_theme.id, "gaboon_viper")
                self.assertFalse(win2.unlock_toast.isVisible())
                win2.close()
            finally:
                bridge2.stop()

    def test_follow_windows_mode_and_settings_restore(self) -> None:
        manager = ThemeManager(themes_dir=get_default_themes_dir())
        with patch("vdm.gui.themes.manager.detect_windows_theme_mode", return_value="light"):
            self.assertEqual(
                manager.resolve_effective_theme_id("viper_green", follow_windows_theme=True),
                DEFAULT_LIGHT_THEME_ID,
            )
        with patch("vdm.gui.themes.manager.detect_windows_theme_mode", return_value="dark"):
            self.assertEqual(
                manager.resolve_effective_theme_id("sahara_horned_viper", follow_windows_theme=True),
                DEFAULT_THEME_ID,
            )


class TestDownloadStatsTracking(unittest.IsolatedAsyncioTestCase):
    """Verify SQLite download stats never double-count and never count failed/cancelled downloads."""

    async def test_stats_no_double_counting_and_skip_failed_cancelled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "stats.db")
            await db.initialize()
            try:
                s1, added1 = await db.record_download_completed(
                    "dl-1", bytes_count=1024, is_video=True, is_media=True, day_str="2026-12-01"
                )
                self.assertTrue(added1)
                self.assertEqual(s1.total_bytes, 1024)
                self.assertEqual(s1.completed_count, 1)
                self.assertEqual(s1.video_count, 1)
                self.assertEqual(s1.media_completed_count, 1)
                self.assertEqual(s1.active_days, ("2026-12-01",))

                # Recording the same download_id again must NOT double-count
                s2, added2 = await db.record_download_completed(
                    "dl-1", bytes_count=1024, is_video=True, is_media=True, day_str="2026-12-01"
                )
                self.assertFalse(added2)
                self.assertEqual(s2.total_bytes, 1024)
                self.assertEqual(s2.completed_count, 1)

                # Resuming the same download twice must NOT double-count
                r1, res_added1 = await db.record_download_resumed("dl-2", day_str="2026-12-02")
                self.assertTrue(res_added1)
                self.assertEqual(r1.resume_count, 1)
                self.assertEqual(r1.active_days, ("2026-12-01", "2026-12-02"))

                r2, res_added2 = await db.record_download_resumed("dl-2", day_str="2026-12-02")
                self.assertFalse(res_added2)
                self.assertEqual(r2.resume_count, 1)
            finally:
                await db.close()

    async def test_engine_counts_completed_and_paused_resume_never_failed_or_cancelled(self) -> None:
        payload = b"V" * 4096

        async def _handle_ok(_req: web.Request) -> web.Response:
            return web.Response(body=payload, headers={"Content-Length": str(len(payload))})

        async def _handle_fail(_req: web.Request) -> web.Response:
            return web.Response(status=404, text="Not Found")

        app = web.Application()
        app.router.add_get("/video.mp4", _handle_ok)
        app.router.add_get("/missing.zip", _handle_fail)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

        with tempfile.TemporaryDirectory() as tmp:
            engine = DownloadEngine(db_path=Path(tmp) / "eng_stats.db")
            await engine.start()
            try:
                # 1. Completed video download
                dl_ok = await engine.add_download(
                    DownloadRequest(url=f"http://127.0.0.1:{port}/video.mp4", dest_dir=tmp, filename="video.mp4"),
                    start_immediately=True,
                )
                rec_ok = await engine.wait_for_download(dl_ok)
                self.assertEqual(rec_ok.status, DownloadStatus.COMPLETED)

                # 2. Failed download (404)
                dl_fail = await engine.add_download(
                    DownloadRequest(url=f"http://127.0.0.1:{port}/missing.zip", dest_dir=tmp, filename="missing.zip"),
                    start_immediately=True,
                )
                rec_fail = await engine.wait_for_download(dl_fail)
                self.assertEqual(rec_fail.status, DownloadStatus.FAILED)

                # 3. Cancelled download (never started -> cancelled, never counted)
                dl_cancel = await engine.add_download(
                    DownloadRequest(url=f"http://127.0.0.1:{port}/video.mp4", dest_dir=tmp, filename="cancelled.mp4"),
                    start_immediately=False,
                )
                await engine.cancel_download(dl_cancel)
                rec_cancel = await engine.get_download(dl_cancel)
                assert rec_cancel is not None
                self.assertEqual(rec_cancel.status, DownloadStatus.CANCELLED)

                # 4. Paused download -> resumed -> counted once for resume
                dl_pause = await engine.add_download(
                    DownloadRequest(url=f"http://127.0.0.1:{port}/video.mp4", dest_dir=tmp, filename="paused.mp4"),
                    start_immediately=False,
                )
                rec_p = await engine.get_download(dl_pause)
                assert rec_p is not None
                await engine._set_status(rec_p, DownloadStatus.PAUSED)
                await engine.resume_download(dl_pause)
                await engine.wait_for_download(dl_pause)

                stats = await engine.db.get_download_stats()
                self.assertEqual(stats.completed_count, 2)
                self.assertEqual(stats.total_bytes, 4096 * 2)
                self.assertEqual(stats.video_count, 2)
                self.assertEqual(stats.resume_count, 1)
            finally:
                await engine.close()
                await runner.cleanup()


if __name__ == "__main__":
    unittest.main()
