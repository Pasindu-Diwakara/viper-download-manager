"""Optional yt-dlp and HLS (.m3u8) media extraction modules."""

from vdm.media.ffmpeg_tools import (
    find_ffmpeg_executable,
    find_ffprobe_executable,
    get_ffmpeg_status,
    require_ffmpeg_tools,
)
from vdm.media.hls import (
    HlsPlaylist,
    HlsSegment,
    HlsVariant,
    download_hls_stream,
    parse_m3u8,
)
from vdm.media.ytdlp_updater import (
    activate_ytdlp_override,
    check_ytdlp_update,
    get_ytdlp_version,
    update_ytdlp,
)
from vdm.media.ytdlp_client import (
    SUPPORTED_AUDIO_BITRATES,
    SUPPORTED_AUDIO_FORMATS,
    SUPPORTED_CONTAINERS,
    SUPPORTED_COOKIE_BROWSERS,
    MediaDownloadOptions,
    MediaFormatOption,
    MediaPlaylistItem,
    MediaProbeResult,
    SubtitleTrack,
    detect_media_platform,
    download_media,
    is_ytdlp_available,
    probe_media,
    translate_ytdlp_error,
)

__all__ = [
    "HlsPlaylist",
    "HlsSegment",
    "HlsVariant",
    "MediaDownloadOptions",
    "MediaFormatOption",
    "MediaPlaylistItem",
    "MediaProbeResult",
    "SUPPORTED_AUDIO_BITRATES",
    "SUPPORTED_AUDIO_FORMATS",
    "SUPPORTED_CONTAINERS",
    "SUPPORTED_COOKIE_BROWSERS",
    "SubtitleTrack",
    "activate_ytdlp_override",
    "check_ytdlp_update",
    "detect_media_platform",
    "download_hls_stream",
    "download_media",
    "find_ffmpeg_executable",
    "find_ffprobe_executable",
    "get_ffmpeg_status",
    "get_ytdlp_version",
    "is_ytdlp_available",
    "parse_m3u8",
    "probe_media",
    "require_ffmpeg_tools",
    "translate_ytdlp_error",
    "update_ytdlp",
]
