"""Filename parsing, sanitization, collision resolution, and human formatting."""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote, urlparse

_INVALID_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_FILENAME_STAR_RE = re.compile(
    r"filename\*\s*=\s*(?:[A-Za-z0-9_-]+)?'(?:[A-Za-z0-9_-]*)'([^;]+)",
    re.IGNORECASE,
)
_FILENAME_QUOTED_RE = re.compile(r'filename\s*=\s*"([^"]+)"', re.IGNORECASE)
_FILENAME_PLAIN_RE = re.compile(r"filename\s*=\s*([^;\s]+)", re.IGNORECASE)

_WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def parse_content_disposition(header: str | None) -> str | None:
    """Extract a filename from an HTTP Content-Disposition header if present."""
    if not header:
        return None

    star_match = _FILENAME_STAR_RE.search(header)
    if star_match:
        raw = unquote(star_match.group(1).strip().strip('"'))
        cleaned = sanitize_filename(raw)
        if cleaned:
            return cleaned

    quoted_match = _FILENAME_QUOTED_RE.search(header)
    if quoted_match:
        raw = unquote(quoted_match.group(1).strip())
        cleaned = sanitize_filename(raw)
        if cleaned:
            return cleaned

    plain_match = _FILENAME_PLAIN_RE.search(header)
    if plain_match:
        raw = unquote(plain_match.group(1).strip().strip('"'))
        cleaned = sanitize_filename(raw)
        if cleaned:
            return cleaned

    return None


def filename_from_url(url: str) -> str:
    """Derive a safe filename from a URL path."""
    parsed = urlparse(url)
    raw_path = unquote(parsed.path or "")
    candidate = raw_path.rstrip("/").rsplit("/", 1)[-1]
    cleaned = sanitize_filename(candidate)
    return cleaned or "download"


def sanitize_filename(name: str) -> str:
    """Sanitize a filename across Windows/POSIX filesystems without path traversal."""
    # Take only the final path segment in case a remote header supplies directories.
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    base = _INVALID_CHARS_RE.sub("_", base).strip(" .")
    if not base or base in {".", ".."}:
        return "download"

    stem, dot, ext = base.partition(".")
    if stem.upper() in _WINDOWS_RESERVED:
        stem = f"_{stem}"
        base = f"{stem}{dot}{ext}" if dot else stem

    # Keep total length bounded for common filesystems.
    if len(base) > 240:
        p = Path(base)
        suffix = p.suffix[:32]
        base = p.stem[: 240 - len(suffix)] + suffix
    return base


def resolve_unique_path(directory: Path, filename: str) -> Path:
    """Return a non-colliding file path in `directory`, appending ` (n)` if needed."""
    directory.mkdir(parents=True, exist_ok=True)
    safe_name = sanitize_filename(filename)
    candidate = directory / safe_name
    part_candidate = directory / f"{safe_name}.part"
    if not candidate.exists() and not part_candidate.exists():
        return candidate

    p = Path(safe_name)
    stem = p.stem
    suffix = p.suffix
    counter = 1
    while True:
        numbered = f"{stem} ({counter}){suffix}"
        candidate = directory / numbered
        part_candidate = directory / f"{numbered}.part"
        if not candidate.exists() and not part_candidate.exists():
            return candidate
        counter += 1


def format_bytes(num_bytes: int | float | None) -> str:
    """Format byte counts into a compact human-readable string."""
    if num_bytes is None or num_bytes < 0:
        return "Unknown"
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            return f"{int(value)} {unit}" if unit == "B" else f"{value:.2f} {unit}"
        value /= 1024.0
    return f"{value:.2f} TB"


def format_speed(bytes_per_sec: float) -> str:
    """Format transfer speed in bytes/sec."""
    if bytes_per_sec <= 0:
        return "0 B/s"
    return f"{format_bytes(bytes_per_sec)}/s"


def format_duration(seconds: float | None) -> str:
    """Format seconds into `HH:MM:SS` or `MM:SS`."""
    if seconds is None or seconds < 0 or seconds == float("inf"):
        return "--:--"
    total = int(seconds)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours:d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"
