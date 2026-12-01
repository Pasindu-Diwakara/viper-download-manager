"""Download category and source-site classification helpers."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse

CATEGORY_EXTENSIONS: dict[str, set[str]] = {
    "Programs": {".exe", ".msi", ".msix", ".appx", ".dmg", ".pkg", ".deb", ".rpm", ".appimage", ".bat", ".sh"},
    "Compressed": {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".zst", ".iso"},
    "Documents": {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".md", ".csv", ".epub"},
    "Music": {".mp3", ".flac", ".wav", ".aac", ".ogg", ".opus", ".m4a", ".wma"},
    "Video": {".mp4", ".mkv", ".webm", ".avi", ".mov", ".wmv", ".flv", ".m4v"},
    "Images": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".ico", ".tiff"},
}

SOCIAL_MEDIA_SITES: tuple[str, ...] = (
    "YouTube",
    "Facebook",
    "TikTok",
    "Instagram",
    "Twitter/X",
    "Other Sites",
)


def classify_filename(filename: str) -> str:
    """Classify a filename into a VDM category."""
    ext = Path(filename).suffix.lower()
    for category, extensions in CATEGORY_EXTENSIONS.items():
        if ext in extensions:
            return category
    return "Other"


def classify_source_site(url: str) -> str:
    """Classify a download URL into one of VDM's sidebar Social Media source sites."""
    lower_url = (url or "").strip().lower()
    if not lower_url:
        return "Other Sites"
    host = (urlparse(lower_url).hostname or "").removeprefix("www.")
    if not host:
        return "Other Sites"

    if (
        host in ("youtu.be", "youtube.com", "m.youtube.com", "music.youtube.com", "shorts.youtube.com", "youtube-nocookie.com")
        or host.endswith((".youtube.com", ".youtube-nocookie.com"))
    ):
        return "YouTube"
    if (
        host in ("facebook.com", "m.facebook.com", "web.facebook.com", "fb.watch", "fb.com")
        or host.endswith((".facebook.com", ".fb.com"))
    ):
        return "Facebook"
    if host in ("tiktok.com", "vm.tiktok.com", "vt.tiktok.com") or host.endswith(".tiktok.com"):
        return "TikTok"
    if host in ("instagram.com", "instagr.am") or host.endswith(".instagram.com"):
        return "Instagram"
    if (
        host in ("twitter.com", "x.com", "mobile.twitter.com", "fxtwitter.com", "vxtwitter.com", "t.co")
        or host.endswith((".twitter.com", ".x.com"))
    ):
        return "Twitter/X"
    return "Other Sites"


def normalize_source_site(site: str | None, fallback_url: str = "") -> str:
    """Normalize a stored or detected source-site label into `SOCIAL_MEDIA_SITES`."""
    cleaned = (site or "").strip()
    if cleaned in SOCIAL_MEDIA_SITES:
        return cleaned
    low = cleaned.lower()
    if low in ("twitter / x", "twitter/x", "twitter", "x"):
        return "Twitter/X"
    if low == "youtube":
        return "YouTube"
    if low == "facebook":
        return "Facebook"
    if low == "tiktok":
        return "TikTok"
    if low == "instagram":
        return "Instagram"
    if fallback_url:
        return classify_source_site(fallback_url)
    return "Other Sites"

