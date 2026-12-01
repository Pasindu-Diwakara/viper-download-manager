"""Segment planning, dynamic work splitting, and resume validation."""

from __future__ import annotations

import time
from pathlib import Path

from vdm.core.probe import RemoteFileInfo
from vdm.db.models import DownloadRecord, SegmentRecord, SegmentStatus

MIN_SEGMENTS = 1
MAX_SEGMENTS = 32
DEFAULT_SEGMENTS = 8


def clamp_segments(num_segments: int) -> int:
    """Clamp requested segment count into [1, 32]."""
    return max(MIN_SEGMENTS, min(MAX_SEGMENTS, int(num_segments)))


def build_initial_segments(
    download_id: str,
    total_size: int | None,
    supports_ranges: bool,
    num_segments: int = DEFAULT_SEGMENTS,
    min_segment_size: int = 1024,
) -> list[SegmentRecord]:
    """Partition a download into contiguous byte-range segments.

    Falls back to a single segment if the server does not support HTTP Range
    requests or if `total_size` is unknown/empty.
    """
    now = time.time()
    if not supports_ranges or total_size is None or total_size <= 0:
        end_byte = total_size - 1 if (total_size is not None and total_size > 0) else -1
        return [
            SegmentRecord(
                download_id=download_id,
                segment_index=0,
                start_byte=0,
                end_byte=end_byte,
                downloaded_bytes=0,
                status=SegmentStatus.PENDING,
                updated_at=now,
            )
        ]

    requested = clamp_segments(num_segments)
    effective_count = min(requested, max(1, total_size // max(1, min_segment_size)))
    base_size, remainder = divmod(total_size, effective_count)

    segments: list[SegmentRecord] = []
    cursor = 0
    for idx in range(effective_count):
        seg_len = base_size + (1 if idx < remainder else 0)
        end = cursor + seg_len - 1
        segments.append(
            SegmentRecord(
                download_id=download_id,
                segment_index=idx,
                start_byte=cursor,
                end_byte=end,
                downloaded_bytes=0,
                status=SegmentStatus.PENDING,
                updated_at=now,
            )
        )
        cursor = end + 1

    return segments


def try_split_largest_segment(
    download_id: str,
    segments: list[SegmentRecord],
    min_split_remaining: int = 32 * 1024,
) -> SegmentRecord | None:
    """Split the largest unfinished segment in half to keep idle connections busy.

    Returns the newly created trailing segment, or `None` if no segment has
    enough remaining bytes (`>= min_split_remaining`) to warrant splitting.
    """
    best: SegmentRecord | None = None
    best_remaining = 0

    for seg in segments:
        if seg.status not in (SegmentStatus.PENDING, SegmentStatus.DOWNLOADING):
            continue
        rem = seg.remaining_bytes
        if rem is None or rem < min_split_remaining:
            continue
        if rem > best_remaining:
            best = seg
            best_remaining = rem

    if best is None:
        return None

    cursor = best.next_byte
    half = best_remaining // 2
    if half <= 0:
        return None

    split_start = cursor + half
    if split_start > best.end_byte:
        return None

    old_end = best.end_byte
    now = time.time()
    best.end_byte = split_start - 1
    best.updated_at = now

    next_index = max((s.segment_index for s in segments), default=-1) + 1
    new_segment = SegmentRecord(
        download_id=download_id,
        segment_index=next_index,
        start_byte=split_start,
        end_byte=old_end,
        downloaded_bytes=0,
        status=SegmentStatus.PENDING,
        updated_at=now,
    )
    segments.append(new_segment)
    return new_segment


def can_resume_download(
    record: DownloadRecord,
    remote: RemoteFileInfo,
    segments: list[SegmentRecord],
    part_path: Path,
) -> bool:
    """Return True if persisted segments and `.part` file can be safely resumed."""
    if not part_path.exists() or not segments:
        return False
    if not remote.supports_ranges:
        return False
    if record.total_size is None or remote.total_size != record.total_size:
        return False

    # Validate strong/weak server resource validators if previously recorded.
    if record.etag and remote.etag and record.etag != remote.etag:
        return False
    if record.last_modified and remote.last_modified and record.last_modified != remote.last_modified:
        return False

    return True
