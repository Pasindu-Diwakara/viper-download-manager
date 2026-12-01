"""Pre-allocated random-access `.part` file writer with disk-space validation."""

from __future__ import annotations

import asyncio
import errno
import shutil
import threading
from pathlib import Path
from typing import BinaryIO

from vdm.core.exceptions import DiskFullError


class PartFileWriter:
    """Thread-safe random-access file writer for segmented downloads."""

    def __init__(self, part_path: Path, total_size: int | None, resume: bool = False) -> None:
        self.part_path = part_path
        self.total_size = total_size
        self.resume = resume
        self._lock = threading.Lock()
        self._file: BinaryIO | None = None

    def _open_sync(self) -> None:
        self.part_path.parent.mkdir(parents=True, exist_ok=True)

        if self.total_size is not None and self.total_size >= 0:
            usage = shutil.disk_usage(self.part_path.parent)
            existing_size = self.part_path.stat().st_size if self.part_path.exists() else 0
            needed = max(0, self.total_size - existing_size)
            if usage.free < needed:
                raise DiskFullError(
                    f"Insufficient disk space in {self.part_path.parent}: "
                    f"need {needed} bytes, only {usage.free} bytes free."
                )

        if self.resume and self.part_path.exists():
            handle = self.part_path.open("r+b")
        else:
            handle = self.part_path.open("w+b")

        try:
            if self.total_size is not None and self.total_size > 0:
                current_size = self.part_path.stat().st_size
                if not self.resume or current_size < self.total_size:
                    handle.truncate(self.total_size)
        except OSError as exc:
            handle.close()
            if exc.errno == errno.ENOSPC:
                raise DiskFullError(f"Disk full while allocating {self.part_path}") from exc
            raise

        self._file = handle

    async def open(self) -> None:
        """Open and pre-allocate the `.part` file."""
        await asyncio.to_thread(self._open_sync)

    def _write_at_sync(self, offset: int, data: bytes) -> None:
        if self._file is None:
            raise RuntimeError("PartFileWriter is not open.")
        with self._lock:
            try:
                self._file.seek(offset)
                self._file.write(data)
            except OSError as exc:
                if exc.errno == errno.ENOSPC:
                    raise DiskFullError(f"Disk full while writing to {self.part_path}") from exc
                raise

    async def write_at(self, offset: int, data: bytes) -> None:
        """Write `data` at byte `offset` safely without blocking the event loop."""
        if not data:
            return
        await asyncio.to_thread(self._write_at_sync, offset, data)

    def _truncate_sync(self, size: int) -> None:
        if self._file is None:
            return
        with self._lock:
            self._file.seek(0)
            self._file.truncate(size)

    async def truncate(self, size: int = 0) -> None:
        """Truncate the `.part` file cleanly (used on non-range retry resets)."""
        await asyncio.to_thread(self._truncate_sync, size)

    def _flush_and_close_sync(self) -> None:
        with self._lock:
            if self._file is not None:
                try:
                    self._file.flush()
                finally:
                    self._file.close()
                    self._file = None

    async def close(self) -> None:
        """Flush and close the underlying file handle."""
        await asyncio.to_thread(self._flush_and_close_sync)
