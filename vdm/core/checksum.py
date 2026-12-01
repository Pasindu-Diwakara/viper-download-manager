"""Checksum verification utilities (MD5 / SHA-256)."""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path

SUPPORTED_ALGORITHMS = {"md5", "sha256"}


def compute_file_digest_sync(path: Path, algorithm: str) -> str:
    """Compute hex digest of `path` using `md5` or `sha256`."""
    algo = algorithm.lower().strip()
    if algo not in SUPPORTED_ALGORITHMS:
        raise ValueError(f"Unsupported checksum algorithm: {algorithm!r}")
    with path.open("rb") as handle:
        digest = hashlib.file_digest(handle, algo)
    return digest.hexdigest().lower()


async def verify_file_checksum(path: Path, algorithm: str, expected_hex: str) -> tuple[bool, str]:
    """Verify file checksum asynchronously without blocking the event loop."""
    expected = expected_hex.strip().lower()
    actual = await asyncio.to_thread(compute_file_digest_sync, path, algorithm)
    return (actual == expected), actual
