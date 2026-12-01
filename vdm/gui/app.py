"""Application bootstrap for the VDM PySide6 desktop GUI."""

from __future__ import annotations

import logging
import sys
import traceback
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from vdm.gui.bridge import EngineBridge
from vdm.gui.icons import get_app_icon
from vdm.gui.main_window import MainWindow
from vdm.gui.themes import DEFAULT_THEME_ID, ThemeManager
from vdm.utils.logging import configure_logging, get_logger
from vdm.utils.paths import get_app_data_dir

logger = get_logger("vdm.gui.app")


def _write_startup_error(trace_text: str) -> Path | None:
    """Persist startup crash details to `startup_error.log`."""
    candidates: list[Path] = []
    try:
        candidates.append(get_app_data_dir(create=True) / "startup_error.log")
    except OSError:
        pass
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / "startup_error.log")
    candidates.append(Path.cwd() / "startup_error.log")

    for target in candidates:
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(trace_text, encoding="utf-8")
            return target
        except OSError:
            continue
    return None


def run_gui(db_path: Path | str | None = None) -> int:
    """Launch the VDM desktop GUI application with full startup crash protection."""
    app: QApplication | None = None
    bridge: EngineBridge | None = None

    try:
        configure_logging(level=logging.INFO, enable_console=True)
        existing = QApplication.instance()
        app = existing if isinstance(existing, QApplication) else QApplication(sys.argv)

        app.setApplicationName("VDM")
        app.setOrganizationName("VDM")
        app.setWindowIcon(get_app_icon())
        theme_manager = ThemeManager.instance()
        theme_manager.apply_theme(DEFAULT_THEME_ID, app=app)
        app.setQuitOnLastWindowClosed(False)

        bridge = EngineBridge(db_path=db_path)
        bridge.start()

        settings = bridge.current_settings
        effective_theme = theme_manager.resolve_effective_theme_id(
            settings.theme,
            settings.follow_windows_theme,
        )
        theme_manager.apply_theme(effective_theme, app=app)
        window = MainWindow(bridge=bridge, initial_settings=settings, theme_manager=theme_manager)

        start_in_tray = settings.start_minimized and QSystemTrayIcon.isSystemTrayAvailable()
        if not start_in_tray:
            window.show_and_activate()
            QTimer.singleShot(120, window.show_and_activate)
        else:
            logger.info("Started minimized to system tray per user setting")

        return app.exec()
    except Exception as exc:
        trace_text = traceback.format_exc()
        logger.exception("Fatal startup error: %s", exc)
        log_path = _write_startup_error(trace_text)

        if app is None:
            existing = QApplication.instance()
            app = existing if isinstance(existing, QApplication) else QApplication(sys.argv)

        details = f"VDM failed to start:\n\n{exc}"
        if log_path is not None:
            details += f"\n\nCrash log written to:\n{log_path}"
        QMessageBox.critical(None, "VDM Startup Error", details)
        return 1
    finally:
        if bridge is not None:
            bridge.stop()
