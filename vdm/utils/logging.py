"""Rotating file logging and sanitized debug diagnostics for VDM."""

from __future__ import annotations

import logging
import platform
import sys
from collections import deque
from logging.handlers import RotatingFileHandler
from pathlib import Path

from vdm import __version__
from vdm.utils.paths import get_default_log_dir

_CONFIGURED = False
_ACTIVE_LOG_FILE: Path | None = None


def get_log_file_path() -> Path:
    """Return the active rotating log file path without creating directories."""
    if _ACTIVE_LOG_FILE is not None:
        return _ACTIVE_LOG_FILE
    return get_default_log_dir(create=False) / "vdm.log"


def configure_logging(
    level: int = logging.INFO,
    log_file: Path | None = None,
    enable_console: bool = False,
) -> None:
    """Configure root logger for VDM with rotating file output once."""
    global _CONFIGURED, _ACTIVE_LOG_FILE
    logger = logging.getLogger("vdm")
    logger.setLevel(level)

    if _CONFIGURED:
        return

    formatter = logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    if enable_console and sys.stderr is not None:
        console = logging.StreamHandler(sys.stderr)
        console.setFormatter(formatter)
        logger.addHandler(console)

    try:
        target_file = log_file or (get_default_log_dir() / "vdm.log")
        target_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            target_file,
            maxBytes=5 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
        _ACTIVE_LOG_FILE = target_file
    except OSError:
        # Gracefully skip file logging if the log directory is read-only.
        if not enable_console:
            logger.addHandler(logging.NullHandler())

    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    """Return a namespaced logger under `vdm`."""
    return logging.getLogger(name)


def collect_debug_info(extra: dict[str, object] | None = None, tail_lines: int = 50) -> str:
    """Collect sanitized environment, dependency, and recent log lines for bug reports."""
    deps: list[str] = []
    for mod in ("aiohttp", "aiohttp_socks", "PySide6", "keyring", "yt_dlp", "cryptography"):
        try:
            loaded = __import__(mod)
            ver = getattr(loaded, "__version__", "installed")
            deps.append(f"{mod}: {ver}")
        except ImportError:
            deps.append(f"{mod}: not installed")

    lines = [
        f"VDM: v{__version__}",
        f"Python: {sys.version.split()[0]} ({platform.architecture()[0]})",
        f"OS: {platform.platform()}",
        f"Log file: {get_log_file_path()}",
        "Dependencies: " + ", ".join(deps),
    ]
    if extra:
        for k, v in extra.items():
            lines.append(f"{k}: {v}")

    log_path = get_log_file_path()
    try:
        if log_path.exists():
            with log_path.open("r", encoding="utf-8", errors="replace") as handle:
                recent = list(deque(handle, maxlen=tail_lines))
            if recent:
                lines.append("")
                lines.append(f"--- Last {len(recent)} log lines ---")
                lines.extend(line.rstrip("\r\n") for line in recent)
        else:
            lines.append("(Log file not created yet)")
    except OSError as exc:
        lines.append(f"(Unable to read log file: {exc})")

    return "\n".join(lines)
