"""Custom PySide6 widgets for VDM."""

from vdm.gui.widgets.dashboard_strip import DashboardStrip, SpeedSparklineWidget
from vdm.gui.widgets.empty_state import EmptyStateWidget
from vdm.gui.widgets.paste_bar import PasteVideoLinkBar, PasteVideoLineEdit
from vdm.gui.widgets.segment_bar import SegmentMapWidget, StatusChipDelegate, TableProgressDelegate
from vdm.gui.widgets.unlock_toast import UnlockToastWidget

__all__ = [
    "DashboardStrip",
    "EmptyStateWidget",
    "PasteVideoLineEdit",
    "PasteVideoLinkBar",
    "SegmentMapWidget",
    "SpeedSparklineWidget",
    "StatusChipDelegate",
    "TableProgressDelegate",
    "UnlockToastWidget",
]
