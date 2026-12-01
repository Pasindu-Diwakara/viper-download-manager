"""Custom PySide6 widgets for VDM."""

from vdm.gui.widgets.paste_bar import PasteVideoLinkBar, PasteVideoLineEdit
from vdm.gui.widgets.segment_bar import SegmentMapWidget, TableProgressDelegate

__all__ = [
    "PasteVideoLineEdit",
    "PasteVideoLinkBar",
    "SegmentMapWidget",
    "TableProgressDelegate",
]
