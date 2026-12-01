"""Core download engine, segment manager, resume logic, speed limiter, and events."""

from vdm.core.checksum import SUPPORTED_ALGORITHMS, verify_file_checksum
from vdm.core.engine import DownloadEngine, DownloadRequest
from vdm.core.events import ProgressEvent, SegmentSnapshot, StatusChangeEvent
from vdm.core.exceptions import (
    DiskFullError,
    HttpStatusError,
    IntegrityError,
    ProbeError,
    VDMError,
)
from vdm.core.probe import RemoteFileInfo, build_request_headers, probe_url
from vdm.core.segments import (
    DEFAULT_SEGMENTS,
    MAX_SEGMENTS,
    MIN_SEGMENTS,
    build_initial_segments,
    can_resume_download,
    clamp_segments,
    try_split_largest_segment,
)
from vdm.core.speed_limiter import CompositeSpeedLimiter, TokenBucketLimiter

__all__ = [
    "CompositeSpeedLimiter",
    "DEFAULT_SEGMENTS",
    "DiskFullError",
    "DownloadEngine",
    "DownloadRequest",
    "HttpStatusError",
    "IntegrityError",
    "MAX_SEGMENTS",
    "MIN_SEGMENTS",
    "ProbeError",
    "ProgressEvent",
    "RemoteFileInfo",
    "SegmentSnapshot",
    "StatusChangeEvent",
    "SUPPORTED_ALGORITHMS",
    "TokenBucketLimiter",
    "VDMError",
    "build_initial_segments",
    "build_request_headers",
    "can_resume_download",
    "clamp_segments",
    "probe_url",
    "try_split_largest_segment",
    "verify_file_checksum",
]
