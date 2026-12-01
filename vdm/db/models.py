"""SQLite domain models and status enums for VDM."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class DownloadStatus(StrEnum):
    """Lifecycle states of a download task."""

    QUEUED = "queued"
    PROBING = "probing"
    DOWNLOADING = "downloading"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class SegmentStatus(StrEnum):
    """Lifecycle states of an individual byte-range segment."""

    PENDING = "pending"
    DOWNLOADING = "downloading"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass(slots=True)
class DownloadRecord:
    """Persistent representation of a download job."""

    id: str
    url: str
    dest_dir: str
    filename: str
    part_path: str
    final_path: str
    final_url: str | None = None
    total_size: int | None = None
    downloaded_bytes: int = 0
    supports_ranges: bool = False
    num_segments: int = 8
    etag: str | None = None
    last_modified: str | None = None
    mime_type: str | None = None
    category: str = "Other"
    status: DownloadStatus = DownloadStatus.QUEUED
    error_message: str | None = None
    headers_json: str = "{}"
    auth_user: str | None = None
    auth_pass: str | None = None
    speed_limit_bps: int = 0
    checksum_algo: str | None = None
    checksum_expected: str | None = None
    created_at: float = 0.0
    updated_at: float = 0.0
    completed_at: float | None = None
    source_site: str = ""
    media_quality: str = ""
    thumbnail_path: str = ""


@dataclass(slots=True)
class SegmentRecord:
    """Persistent representation of one byte-range segment."""

    download_id: str
    segment_index: int
    start_byte: int
    end_byte: int
    downloaded_bytes: int = 0
    status: SegmentStatus = SegmentStatus.PENDING
    updated_at: float = 0.0
    id: int | None = field(default=None)

    @property
    def total_bytes(self) -> int | None:
        """Return total length of this segment, or None if open-ended."""
        if self.end_byte < 0:
            return None
        return max(0, self.end_byte - self.start_byte + 1)

    @property
    def next_byte(self) -> int:
        """Return the next byte offset that needs to be downloaded."""
        return self.start_byte + self.downloaded_bytes

    @property
    def remaining_bytes(self) -> int | None:
        """Return remaining bytes in this segment, or None if open-ended."""
        if self.end_byte < 0:
            return None
        return max(0, self.end_byte - self.next_byte + 1)


@dataclass(slots=True)
class DownloadStats:
    """Cumulative persistent download telemetry used for theme unlock rules."""

    total_bytes: int = 0
    completed_count: int = 0
    video_count: int = 0
    media_completed_count: int = 0
    resume_count: int = 0
    active_days: tuple[str, ...] = ()
