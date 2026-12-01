"""Entry point for `python -m vdm`."""

from __future__ import annotations

import sys

from vdm.gui.app import run_gui


def main() -> int:
    """Launch the VDM desktop GUI."""
    return run_gui()


if __name__ == "__main__":
    sys.exit(main())
