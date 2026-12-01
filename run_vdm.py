"""Top-level launcher for VDM (used both directly and as PyInstaller entry point)."""

from __future__ import annotations

import multiprocessing
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from vdm.gui.app import run_gui  # noqa: E402


def main() -> int:
    """Start the VDM desktop application."""
    multiprocessing.freeze_support()
    return run_gui()


if __name__ == "__main__":
    sys.exit(main())
