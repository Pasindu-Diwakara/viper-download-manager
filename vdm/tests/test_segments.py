"""Unit tests for segment planning, dynamic splitting, and resume validation."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from vdm.core.probe import RemoteFileInfo
from vdm.core.segments import (
    build_initial_segments,
    can_resume_download,
    clamp_segments,
    try_split_largest_segment,
)
from vdm.db.models import DownloadRecord, SegmentRecord, SegmentStatus


class TestSegments(unittest.TestCase):
    """Tests for segment partitioning, dynamic splitting, and resume checks."""

    def test_clamp_segments_bounds(self) -> None:
        self.assertEqual(clamp_segments(0), 1)
        self.assertEqual(clamp_segments(-5), 1)
        self.assertEqual(clamp_segments(8), 8)
        self.assertEqual(clamp_segments(32), 32)
        self.assertEqual(clamp_segments(99), 32)

    def test_build_initial_segments_contiguous_coverage(self) -> None:
        total_size = 10_003  # Non-multiple of 8 to test remainder distribution.
        segs = build_initial_segments(
            download_id="dl1",
            total_size=total_size,
            supports_ranges=True,
            num_segments=8,
            min_segment_size=1024,
        )
        self.assertEqual(len(segs), 8)
        self.assertEqual(segs[0].start_byte, 0)
        self.assertEqual(segs[-1].end_byte, total_size - 1)

        covered = 0
        for idx, seg in enumerate(segs):
            self.assertEqual(seg.segment_index, idx)
            self.assertEqual(seg.status, SegmentStatus.PENDING)
            if idx > 0:
                self.assertEqual(seg.start_byte, segs[idx - 1].end_byte + 1)
            covered += (seg.end_byte - seg.start_byte + 1)
        self.assertEqual(covered, total_size)

    def test_build_initial_segments_non_range_fallback(self) -> None:
        segs = build_initial_segments(
            download_id="dl2",
            total_size=500_000,
            supports_ranges=False,
            num_segments=8,
        )
        self.assertEqual(len(segs), 1)
        self.assertEqual(segs[0].start_byte, 0)
        self.assertEqual(segs[0].end_byte, 499_999)

    def test_build_initial_segments_unknown_size(self) -> None:
        segs = build_initial_segments(
            download_id="dl3",
            total_size=None,
            supports_ranges=False,
            num_segments=8,
        )
        self.assertEqual(len(segs), 1)
        self.assertEqual(segs[0].start_byte, 0)
        self.assertEqual(segs[0].end_byte, -1)

    def test_dynamic_split_largest_segment(self) -> None:
        segs = [
            SegmentRecord("dl4", 0, 0, 99_999, downloaded_bytes=100_000, status=SegmentStatus.COMPLETED),
            SegmentRecord("dl4", 1, 100_000, 299_999, downloaded_bytes=20_000, status=SegmentStatus.DOWNLOADING),
            SegmentRecord("dl4", 2, 300_000, 399_999, downloaded_bytes=80_000, status=SegmentStatus.DOWNLOADING),
        ]

        new_seg = try_split_largest_segment("dl4", segs, min_split_remaining=32_768)
        self.assertIsNotNone(new_seg)
        assert new_seg is not None

        # Segment 1 had 180,000 bytes left (cursor=120,000 .. 299,999), split at 120,000 + 90,000 = 210,000.
        self.assertEqual(segs[1].end_byte, 209_999)
        self.assertEqual(new_seg.segment_index, 3)
        self.assertEqual(new_seg.start_byte, 210_000)
        self.assertEqual(new_seg.end_byte, 299_999)
        self.assertEqual(new_seg.downloaded_bytes, 0)
        self.assertEqual(new_seg.status, SegmentStatus.PENDING)

        # Total bytes covered across all segments remains unchanged (400,000).
        total_covered = sum(s.end_byte - s.start_byte + 1 for s in segs)
        self.assertEqual(total_covered, 400_000)

    def test_dynamic_split_respects_threshold(self) -> None:
        segs = [
            SegmentRecord("dl5", 0, 0, 20_000, downloaded_bytes=10_000, status=SegmentStatus.DOWNLOADING),
        ]
        self.assertIsNone(try_split_largest_segment("dl5", segs, min_split_remaining=32_768))

    def test_can_resume_download_validators(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            part_path = Path(tmp) / "file.bin.part"
            part_path.write_bytes(b"0" * 1024)

            record = DownloadRecord(
                id="dl6",
                url="https://example.com/file.bin",
                dest_dir=tmp,
                filename="file.bin",
                part_path=str(part_path),
                final_path=str(Path(tmp) / "file.bin"),
                total_size=1024,
                supports_ranges=True,
                etag='"abc123"',
                last_modified="Mon, 01 Jan 2026 00:00:00 GMT",
            )
            segs = [SegmentRecord("dl6", 0, 0, 1023, downloaded_bytes=512, status=SegmentStatus.PAUSED)]

            matching = RemoteFileInfo(
                url=record.url,
                final_url=record.url,
                total_size=1024,
                supports_ranges=True,
                filename="file.bin",
                etag='"abc123"',
                last_modified="Mon, 01 Jan 2026 00:00:00 GMT",
            )
            self.assertTrue(can_resume_download(record, matching, segs, part_path))

            # ETag mismatch invalidates resume.
            changed_etag = RemoteFileInfo(
                url=record.url,
                final_url=record.url,
                total_size=1024,
                supports_ranges=True,
                filename="file.bin",
                etag='"different"',
            )
            self.assertFalse(can_resume_download(record, changed_etag, segs, part_path))

            # Missing .part file invalidates resume.
            part_path.unlink()
            self.assertFalse(can_resume_download(record, matching, segs, part_path))


if __name__ == "__main__":
    unittest.main()
