"""Progress, speed, ETA, and status change events for VDM."""

from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from vdm.db.models import DownloadStatus, SegmentStatus


@dataclass(slots=True)
class SegmentSnapshot:
    """Lightweight read-only snapshot of a segment's progress."""

    segment_index: int
    start_byte: int
    end_byte: int
    downloaded_bytes: int
    status: SegmentStatus


@dataclass(slots=True)
class ProgressEvent:
    """Periodic progress update emitted by the download engine."""

    download_id: str
    filename: str
    status: DownloadStatus
    downloaded_bytes: int
    total_size: int | None
    speed_bps: float
    eta_seconds: float | None
    active_connections: int
    segments: list[SegmentSnapshot] = field(default_factory=list)
    final_path: str | None = None
    error_message: str | None = None
    phase: str | None = None

    @property
    def percent(self) -> float | None:
        """Return completion percentage [0.0, 100.0] if total_size is known."""
        if self.total_size is None or self.total_size <= 0:
            return None
        return min(100.0, (self.downloaded_bytes / self.total_size) * 100.0)


@dataclass(slots=True)
class StatusChangeEvent:
    """Event emitted whenever a download transitions between statuses."""

    download_id: str
    old_status: DownloadStatus | None
    new_status: DownloadStatus
    error_message: str | None = None


ProgressCallback = Callable[[ProgressEvent], None | Awaitable[None]]
StatusCallback = Callable[[StatusChangeEvent], None | Awaitable[None]]


class EventBus:
    """Dispatches engine events to registered sync or async listeners."""

    def __init__(self) -> None:
        self._progress_listeners: list[ProgressCallback] = []
        self._status_listeners: list[StatusCallback] = []

    def on_progress(self, callback: ProgressCallback) -> None:
        """Register a listener for ProgressEvent updates."""
        self._progress_listeners.append(callback)

    def on_status_change(self, callback: StatusCallback) -> None:
        """Register a listener for StatusChangeEvent updates."""
        self._status_listeners.append(callback)

    async def emit_progress(self, event: ProgressEvent) -> None:
        """Emit a ProgressEvent to all registered listeners."""
        for cb in list(self._progress_listeners):
            result = cb(event)
            if inspect.isawaitable(result):
                await result

    async def emit_status_change(self, event: StatusChangeEvent) -> None:
        """Emit a StatusChangeEvent to all registered listeners."""
        for cb in list(self._status_listeners):
            result = cb(event)
            if inspect.isawaitable(result):
                await result
