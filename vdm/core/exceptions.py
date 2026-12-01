"""Typed exceptions for the VDM download engine."""

from __future__ import annotations


class VDMError(Exception):
    """Base exception for VDM engine errors."""


class ProbeError(VDMError):
    """Raised when probing remote file metadata fails."""

    def __init__(
        self,
        message: str,
        status_code: int | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


class HttpStatusError(VDMError):
    """Raised when an HTTP transfer receives an unexpected error status."""

    def __init__(
        self,
        status_code: int,
        message: str,
        retry_after: float | None = None,
        retriable: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after
        self.retriable = retriable


class DiskFullError(VDMError):
    """Raised when available disk space is insufficient for the download."""


class IntegrityError(VDMError):
    """Raised when downloaded file size or checksum verification fails."""


class DownloadCancelledError(VDMError):
    """Raised internally when a download is paused or cancelled."""
