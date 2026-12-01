"""yt-dlp Python library wrapper for multi-site media probing, merging, and conversion."""

from __future__ import annotations

import asyncio
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import aiohttp

from vdm.media.ffmpeg_tools import find_ffmpeg_executable, require_ffmpeg_tools
from vdm.media.ytdlp_updater import activate_ytdlp_override
from vdm.utils.filename import format_bytes, sanitize_filename

SUPPORTED_CONTAINERS = ("mp4", "mkv", "webm")
SUPPORTED_AUDIO_FORMATS = ("mp3", "m4a", "aac", "wav", "flac", "opus")
SUPPORTED_AUDIO_BITRATES = ("128", "192", "256", "320")
SUPPORTED_COOKIE_BROWSERS = ("none", "chrome", "edge", "firefox", "brave", "opera")


@dataclass(slots=True)
class MediaFormatOption:
    """Selectable quality/format entry returned from media probing."""

    format_spec: str
    label: str
    ext: str = "mp4"
    audio_only: bool = False
    height: int | None = None
    fps: float | None = None
    vcodec: str | None = None
    acodec: str | None = None
    filesize: int | None = None
    needs_audio_merge: bool = False


@dataclass(slots=True)
class SubtitleTrack:
    """Available subtitle language track."""

    lang: str
    name: str
    is_auto: bool = False


@dataclass(slots=True)
class MediaPlaylistItem:
    """One video entry inside a probed playlist, channel, or single-video result."""

    title: str
    url: str
    duration: int | None = None
    uploader: str = ""


@dataclass(slots=True)
class MediaProbeResult:
    """Extracted metadata, thumbnail, formats, subtitles, and playlist entries."""

    url: str
    title: str
    platform: str = "Supported Media Site"
    uploader: str = ""
    duration: int | None = None
    thumbnail_url: str | None = None
    thumbnail_bytes: bytes | None = None
    is_playlist: bool = False
    entries: list[MediaPlaylistItem] = field(default_factory=list)
    formats: list[MediaFormatOption] = field(default_factory=list)
    subtitles: list[SubtitleTrack] = field(default_factory=list)


@dataclass(slots=True)
class MediaDownloadOptions:
    """Complete download & post-processing configuration for one media item."""

    url: str
    title: str
    dest_dir: Path
    format_spec: str = "bv*+ba/b"
    container: str = "mp4"
    audio_only: bool = False
    audio_format: str = "mp3"
    audio_bitrate: str = "192"
    download_subtitles: bool = False
    subtitle_lang: str = "en"
    embed_thumbnail: bool = False
    embed_metadata: bool = False
    cookies_browser: str | None = None
    proxy_url: str | None = None
    needs_audio_merge: bool = True
    quality_label: str = ""
    thumbnail_bytes: bytes | None = None


def is_ytdlp_available() -> bool:
    """Return True if `yt_dlp` is importable."""
    activate_ytdlp_override()
    try:
        import yt_dlp  # noqa: F401
        return True
    except ImportError:
        return False


def detect_media_platform(url: str) -> str:
    """Identify the platform or stream type from a URL."""
    lower_url = (url or "").strip().lower()
    if not lower_url.startswith(("http://", "https://")):
        return ""
    if ".m3u8" in lower_url.split("?", 1)[0]:
        return "HLS Stream (.m3u8)"

    host = (urlparse(lower_url).hostname or "").removeprefix("www.")
    if host in ("youtu.be", "youtube.com", "m.youtube.com", "music.youtube.com") or host.endswith(".youtube.com"):
        return "YouTube"
    if host in ("facebook.com", "m.facebook.com", "web.facebook.com", "fb.watch") or host.endswith(".facebook.com"):
        return "Facebook"
    if host in ("tiktok.com", "vm.tiktok.com", "vt.tiktok.com") or host.endswith(".tiktok.com"):
        return "TikTok"
    if host in ("instagram.com",) or host.endswith(".instagram.com"):
        return "Instagram"
    if host in ("twitter.com", "x.com", "mobile.twitter.com"):
        return "Twitter / X"
    if host in ("vimeo.com", "player.vimeo.com"):
        return "Vimeo"
    if host in ("twitch.tv", "clips.twitch.tv") or host.endswith(".twitch.tv"):
        return "Twitch"
    if host in ("dailymotion.com", "dai.ly") or host.endswith(".dailymotion.com"):
        return "Dailymotion"
    if host in ("soundcloud.com", "on.soundcloud.com") or host.endswith(".soundcloud.com"):
        return "SoundCloud"
    return f"Media Site ({host})" if host else "Supported Media Site"


def translate_ytdlp_error(exc: Exception | str) -> str:
    """Map raw yt-dlp/network errors into clear, actionable user messages."""
    raw = str(exc or "").strip()
    low = raw.lower()

    if any(
        k in low
        for k in (
            "private video",
            "this video is private",
            "sign in to confirm your age",
            "sign in to confirm you're not a bot",
            "login required",
            "you must log in",
            "use --cookies",
            "cookies-from-browser",
            "members-only",
            "registered users",
            "this content isn't available",
            "checkpoint",
        )
    ):
        return (
            "Private or login-required video. Select your browser under "
            "'Browser Cookies' (Chrome/Edge/Firefox) where you are signed in and try again."
        )

    if any(
        k in low
        for k in (
            "geo-restricted",
            "geo restricted",
            "not available in your country",
            "blocked it in your country",
            "uploader has not made this video available in your country",
            "geoblocked",
        )
    ):
        return (
            "This video is geo-blocked in your region. Try using a VPN or configuring "
            "a proxy in VDM Settings."
        )

    if any(
        k in low
        for k in (
            "video unavailable",
            "has been removed",
            "removed by the uploader",
            "account associated with this video has been terminated",
            "this video has been deleted",
            "http error 404",
            "does not exist",
        )
    ):
        return "This video has been removed, deleted, or is no longer available."

    if "429" in low or "too many requests" in low or "rate limit" in low:
        return (
            "Rate limited by the server (HTTP 429). Wait a few minutes, or try using "
            "Browser Cookies or a proxy before retrying."
        )

    if "could not copy" in low and "cookie" in low:
        return (
            "Could not read browser cookies (the browser database may be locked). "
            "Close the browser briefly or pick another browser profile."
        )

    cleaned = re.sub(r"^ERROR:\s*(\[[^\]]+\]\s*)?", "", raw)
    return cleaned or "Unknown yt-dlp error."


def _short_codec(codec: str | None) -> str:
    if not codec or codec == "none":
        return ""
    c = codec.lower()
    if c.startswith("avc1") or c == "h264":
        return "H.264"
    if c.startswith("av01"):
        return "AV1"
    if c.startswith("vp9") or c.startswith("vp09"):
        return "VP9"
    if c.startswith(("hev1", "hvc1")) or c == "hevc":
        return "H.265"
    if c.startswith("mp4a"):
        return "AAC"
    return codec.split(".", 1)[0].upper()


def _estimate_fmt_size(fmt: dict[str, Any], duration: int | None) -> int | None:
    size = fmt.get("filesize") or fmt.get("filesize_approx")
    if isinstance(size, (int, float)) and size > 0:
        return int(size)
    tbr = fmt.get("tbr") or fmt.get("vbr") or fmt.get("abr")
    if isinstance(tbr, (int, float)) and tbr > 0 and duration and duration > 0:
        return int((tbr * 1000 / 8) * duration)
    return None


def _resolution_tag(height: int) -> str:
    if height >= 4320:
        return f"{height}p (8K)"
    if height >= 2160:
        return f"{height}p (4K)"
    if height >= 1440:
        return f"{height}p (2K)"
    return f"{height}p"


def _build_format_options(info: dict[str, Any]) -> list[MediaFormatOption]:
    has_ffmpeg = find_ffmpeg_executable() is not None
    duration = int(info["duration"]) if isinstance(info.get("duration"), (int, float)) else None
    raw_formats = info.get("formats") or []

    best_audio_fmt: dict[str, Any] | None = None
    for fmt in raw_formats:
        if (fmt.get("vcodec") in (None, "none")) and (fmt.get("acodec") not in (None, "none")):
            if best_audio_fmt is None or (fmt.get("abr") or 0) > (best_audio_fmt.get("abr") or 0):
                best_audio_fmt = fmt
    best_audio_size = _estimate_fmt_size(best_audio_fmt, duration) if best_audio_fmt else None
    best_audio_codec = _short_codec(best_audio_fmt.get("acodec")) if best_audio_fmt else "AAC/Opus"

    # Pick the best video stream per resolution height (from 144p up to 8K).
    best_by_height: dict[int, dict[str, Any]] = {}
    for fmt in raw_formats:
        raw_h = fmt.get("height")
        vcodec = fmt.get("vcodec")
        if not isinstance(raw_h, (int, float)) or raw_h <= 0 or not vcodec or vcodec == "none":
            continue
        h = int(raw_h)
        prev = best_by_height.get(h)
        score = (float(fmt.get("fps") or 0), float(fmt.get("tbr") or fmt.get("vbr") or 0))
        prev_score = (
            (float(prev.get("fps") or 0), float(prev.get("tbr") or prev.get("vbr") or 0))
            if prev
            else (-1.0, -1.0)
        )
        if score > prev_score:
            best_by_height[h] = fmt

    options: list[MediaFormatOption] = []
    if has_ffmpeg:
        max_h = max(best_by_height.keys(), default=None)
        top_fmt = best_by_height.get(max_h) if max_h else None
        top_v = _short_codec(top_fmt.get("vcodec")) if top_fmt else "Auto"
        top_fps = int(top_fmt["fps"]) if top_fmt and top_fmt.get("fps") else None
        top_v_size = _estimate_fmt_size(top_fmt, duration) if top_fmt else None
        top_est = (top_v_size + (best_audio_size or 0)) if top_v_size else None

        best_parts = ["Best available"]
        if max_h:
            best_parts.append(_resolution_tag(max_h))
        if top_fps:
            best_parts.append(f"{top_fps}fps")
        if top_v:
            best_parts.append(f"{top_v}+{best_audio_codec}")
        if top_est:
            best_parts.append(f"~{format_bytes(top_est)}")

        options.append(
            MediaFormatOption(
                format_spec="bv*+ba/b",
                label=" • ".join(best_parts),
                ext="mp4",
                height=max_h,
                fps=top_fps,
                vcodec=top_v,
                acodec=best_audio_codec,
                filesize=top_est,
                needs_audio_merge=True,
            )
        )

        for h in sorted(best_by_height.keys(), reverse=True):
            fmt = best_by_height[h]
            fps = float(fmt["fps"]) if fmt.get("fps") else None
            vcodec = _short_codec(fmt.get("vcodec"))
            acodec = _short_codec(fmt.get("acodec")) or best_audio_codec
            v_size = _estimate_fmt_size(fmt, duration)
            has_inline_audio = fmt.get("acodec") not in (None, "none")
            est_size = v_size if (has_inline_audio or not v_size) else v_size + (best_audio_size or 0)

            parts = [_resolution_tag(h)]
            if fps:
                parts.append(f"{int(fps)}fps")
            codec_label = f"{vcodec}+{acodec}" if vcodec and acodec else (vcodec or acodec)
            if codec_label:
                parts.append(codec_label)
            if est_size:
                parts.append(f"~{format_bytes(est_size)}")

            options.append(
                MediaFormatOption(
                    format_spec=f"bv*[height<={h}]+ba/b[height<={h}]",
                    label=" • ".join(parts),
                    ext="mp4",
                    height=h,
                    fps=fps,
                    vcodec=vcodec,
                    acodec=acodec,
                    filesize=est_size,
                    needs_audio_merge=True,
                )
            )
    else:
        options.append(
            MediaFormatOption(
                format_spec="b",
                label="Best single stream (install ffmpeg for 1080p+ merging)",
                ext="mp4",
                needs_audio_merge=False,
            )
        )

    # Include top individual formats (especially useful when picking an exact stream).
    seen_ids: set[str] = set()
    for fmt in reversed(raw_formats):
        fid = str(fmt.get("format_id") or "")
        if not fid or fid in seen_ids:
            continue
        vcodec_raw = fmt.get("vcodec") or "none"
        acodec_raw = fmt.get("acodec") or "none"
        if vcodec_raw == "none":
            continue
        seen_ids.add(fid)
        h = fmt.get("height")
        fps = float(fmt["fps"]) if fmt.get("fps") else None
        vcodec = _short_codec(vcodec_raw)
        acodec = _short_codec(acodec_raw)
        ext = str(fmt.get("ext") or "mp4")
        est_size = _estimate_fmt_size(fmt, duration)
        needs_merge = acodec_raw == "none" and has_ffmpeg

        parts = [_resolution_tag(h) if isinstance(h, int) else "Video"]
        if fps:
            parts.append(f"{int(fps)}fps")
        parts.append(f"{vcodec}+{best_audio_codec}" if needs_merge else (f"{vcodec}+{acodec}" if acodec else vcodec))
        parts.append(f"[{ext} #{fid}]")
        if est_size:
            parts.append(f"~{format_bytes(est_size)}")

        options.append(
            MediaFormatOption(
                format_spec=f"{fid}+ba/{fid}" if needs_merge else fid,
                label=" • ".join(parts),
                ext=ext,
                height=h if isinstance(h, int) else None,
                fps=fps,
                vcodec=vcodec,
                acodec=best_audio_codec if needs_merge else acodec,
                filesize=est_size,
                needs_audio_merge=needs_merge,
            )
        )
        if len(options) >= 24:
            break

    return options


def _extract_subtitles(info: dict[str, Any]) -> list[SubtitleTrack]:
    tracks: list[SubtitleTrack] = []
    seen: set[str] = set()
    for is_auto, key in ((False, "subtitles"), (True, "automatic_captions")):
        mapping = info.get(key)
        if not isinstance(mapping, dict):
            continue
        for lang, items in mapping.items():
            if not lang or lang in seen:
                continue
            seen.add(lang)
            name = lang
            if isinstance(items, list) and items and isinstance(items[0], dict):
                name = str(items[0].get("name") or lang)
            tracks.append(SubtitleTrack(lang=str(lang), name=name, is_auto=is_auto))
    return tracks[:40]


def _apply_cookie_and_proxy_opts(
    opts: dict[str, Any],
    cookies_browser: str | None,
    proxy_url: str | None,
) -> None:
    if proxy_url:
        opts["proxy"] = proxy_url
    if cookies_browser and cookies_browser.lower() != "none":
        opts["cookiesfrombrowser"] = (cookies_browser.lower(),)


def _probe_media_sync(
    url: str,
    proxy_url: str | None,
    cookies_browser: str | None,
) -> MediaProbeResult:
    activate_ytdlp_override()
    import yt_dlp

    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": "in_playlist",
        "skip_download": True,
    }
    _apply_cookie_and_proxy_opts(opts, cookies_browser, proxy_url)

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:
        raise RuntimeError(translate_ytdlp_error(exc)) from exc

    if not isinstance(info, dict):
        raise RuntimeError("yt-dlp could not extract metadata for this URL.")

    platform = detect_media_platform(url) or str(info.get("extractor_key") or "Media Site")
    thumb_url = info.get("thumbnail")
    if not thumb_url and isinstance(info.get("thumbnails"), list) and info["thumbnails"]:
        last_thumb = info["thumbnails"][-1]
        if isinstance(last_thumb, dict):
            thumb_url = last_thumb.get("url")

    if info.get("_type") == "playlist" or "entries" in info:
        entries: list[MediaPlaylistItem] = []
        for entry in info.get("entries") or []:
            if not isinstance(entry, dict):
                continue
            entry_url = entry.get("webpage_url") or entry.get("url") or ""
            if not entry_url:
                continue
            if not str(entry_url).startswith(("http://", "https://")):
                ie_key = str(entry.get("ie_key") or "").lower()
                if "youtube" in ie_key:
                    entry_url = f"https://www.youtube.com/watch?v={entry_url}"
            entries.append(
                MediaPlaylistItem(
                    title=str(entry.get("title") or "Untitled"),
                    url=str(entry_url),
                    duration=int(entry["duration"]) if entry.get("duration") else None,
                    uploader=str(entry.get("uploader") or entry.get("channel") or ""),
                )
            )
            if not thumb_url and entry.get("thumbnail"):
                thumb_url = entry.get("thumbnail")

        playlist_formats = [
            MediaFormatOption("bv*+ba/b", "Best available (Video + Audio)", ext="mp4", needs_audio_merge=True),
            MediaFormatOption("bv*[height<=2160]+ba/b[height<=2160]", "2160p (4K) • Video + Audio", ext="mp4", height=2160, needs_audio_merge=True),
            MediaFormatOption("bv*[height<=1440]+ba/b[height<=1440]", "1440p (2K) • Video + Audio", ext="mp4", height=1440, needs_audio_merge=True),
            MediaFormatOption("bv*[height<=1080]+ba/b[height<=1080]", "1080p • Video + Audio", ext="mp4", height=1080, needs_audio_merge=True),
            MediaFormatOption("bv*[height<=720]+ba/b[height<=720]", "720p • Video + Audio", ext="mp4", height=720, needs_audio_merge=True),
            MediaFormatOption("bv*[height<=480]+ba/b[height<=480]", "480p • Video + Audio", ext="mp4", height=480, needs_audio_merge=True),
            MediaFormatOption("bv*[height<=360]+ba/b[height<=360]", "360p • Video + Audio", ext="mp4", height=360, needs_audio_merge=True),
            MediaFormatOption("bv*[height<=240]+ba/b[height<=240]", "240p • Video + Audio", ext="mp4", height=240, needs_audio_merge=True),
            MediaFormatOption("bv*[height<=144]+ba/b[height<=144]", "144p • Video + Audio", ext="mp4", height=144, needs_audio_merge=True),
        ]
        pl_duration = (
            int(info["duration"])
            if isinstance(info.get("duration"), (int, float))
            else (sum(e.duration for e in entries if e.duration) or None)
        )
        return MediaProbeResult(
            url=url,
            title=str(info.get("title") or "Playlist"),
            platform=platform,
            uploader=str(info.get("uploader") or info.get("channel") or ""),
            duration=pl_duration,
            thumbnail_url=str(thumb_url) if thumb_url else None,
            is_playlist=True,
            entries=entries,
            formats=playlist_formats,
            subtitles=[SubtitleTrack("en", "English")],
        )

    duration = int(info["duration"]) if isinstance(info.get("duration"), (int, float)) else None
    uploader = str(info.get("channel") or info.get("uploader") or "")
    title = str(info.get("title") or "Video")
    return MediaProbeResult(
        url=url,
        title=title,
        platform=platform,
        uploader=uploader,
        duration=duration,
        thumbnail_url=str(thumb_url) if thumb_url else None,
        is_playlist=False,
        entries=[MediaPlaylistItem(title=title, url=url, duration=duration, uploader=uploader)],
        formats=_build_format_options(info),
        subtitles=_extract_subtitles(info),
    )


async def _fetch_thumbnail_bytes(thumb_url: str | None, proxy_url: str | None) -> bytes | None:
    if not thumb_url or not thumb_url.startswith(("http://", "https://")):
        return None
    try:
        connector: aiohttp.BaseConnector
        req_proxy: str | None = None
        if proxy_url and proxy_url.lower().startswith(("socks4://", "socks5://", "socks5h://")):
            from aiohttp_socks import ProxyConnector

            connector = ProxyConnector.from_url(proxy_url, rdns=True)
        else:
            connector = aiohttp.TCPConnector(resolver=aiohttp.ThreadedResolver())
            req_proxy = proxy_url or None

        async with aiohttp.ClientSession(connector=connector) as session:
            async with session.get(
                thumb_url,
                proxy=req_proxy,
                timeout=aiohttp.ClientTimeout(total=8.0),
            ) as resp:
                if resp.status == 200:
                    data = await resp.read()
                    return data if len(data) <= 4 * 1024 * 1024 else None
    except Exception:
        return None
    return None


async def probe_media(
    url: str,
    proxy_url: str | None = None,
    cookies_browser: str | None = None,
) -> MediaProbeResult:
    """Probe a video/playlist/channel URL and download its preview thumbnail off the GUI thread."""
    result = await asyncio.to_thread(_probe_media_sync, url, proxy_url, cookies_browser)
    if result.thumbnail_url:
        result.thumbnail_bytes = await _fetch_thumbnail_bytes(result.thumbnail_url, proxy_url)
    return result


MediaProgressHook = Callable[[dict[str, Any]], None]


def _download_media_sync(
    options: MediaDownloadOptions,
    progress_hook: MediaProgressHook | None,
    cancel_flag: threading.Event | None,
) -> Path:
    activate_ytdlp_override()
    import yt_dlp

    options.dest_dir.mkdir(parents=True, exist_ok=True)
    needs_ffmpeg = (
        options.audio_only
        or options.needs_audio_merge
        or options.embed_thumbnail
        or options.embed_metadata
        or options.download_subtitles
        or "+" in options.format_spec
    )
    if needs_ffmpeg:
        ffmpeg_exe, _ffprobe_exe = require_ffmpeg_tools()
    else:
        ffmpeg_exe = find_ffmpeg_executable()
    recorded_files: list[Path] = []
    final_filepath: Path | None = None

    def _progress_hook(status_dict: dict[str, Any]) -> None:
        if cancel_flag is not None and cancel_flag.is_set():
            raise yt_dlp.utils.DownloadCancelled("Cancelled by user")
        if status_dict.get("status") == "finished" and status_dict.get("filename"):
            recorded_files.append(Path(status_dict["filename"]))
        if progress_hook is not None:
            payload = dict(status_dict)
            payload["vdm_phase"] = "Downloading"
            progress_hook(payload)

    def _pp_hook(pp_dict: dict[str, Any]) -> None:
        nonlocal final_filepath
        if cancel_flag is not None and cancel_flag.is_set():
            raise yt_dlp.utils.DownloadCancelled("Cancelled by user")
        pp_name = str(pp_dict.get("postprocessor") or "")
        status = str(pp_dict.get("status") or "")
        info_dict = pp_dict.get("info_dict")
        if status == "finished" and isinstance(info_dict, dict) and info_dict.get("filepath"):
            final_filepath = Path(str(info_dict["filepath"]))

        phase = "Converting"
        if "merger" in pp_name.lower():
            phase = "Merging"
        elif "extractaudio" in pp_name.lower() or "convert" in pp_name.lower():
            phase = "Converting"
        elif "embed" in pp_name.lower() or "metadata" in pp_name.lower():
            phase = "Converting"

        if progress_hook is not None and status in ("started", "processing", "finished"):
            progress_hook({"status": "postprocessing", "vdm_phase": phase})

    target_ext = options.audio_format.lower() if options.audio_only else options.container.lower()
    format_expr = "ba/b" if options.audio_only else options.format_spec

    postprocessors: list[dict[str, Any]] = []
    if options.audio_only:
        codec = target_ext if target_ext in SUPPORTED_AUDIO_FORMATS else "mp3"
        postprocessors.append(
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": codec,
                "preferredquality": options.audio_bitrate,
            }
        )

    if (
        not options.audio_only
        and ffmpeg_exe
        and not options.needs_audio_merge
        and "+" not in options.format_spec
        and target_ext in SUPPORTED_CONTAINERS
    ):
        postprocessors.append({"key": "FFmpegVideoRemuxer", "preferedformat": target_ext})

    if options.download_subtitles and not options.audio_only and ffmpeg_exe:
        postprocessors.append({"key": "FFmpegEmbedSubtitle"})

    if options.embed_metadata and ffmpeg_exe:
        postprocessors.append({"key": "FFmpegMetadata", "add_metadata": True})

    if options.embed_thumbnail and ffmpeg_exe and target_ext in ("mp4", "mkv", "mp3", "m4a", "flac", "opus"):
        postprocessors.append({"key": "EmbedThumbnail"})

    opts: dict[str, Any] = {
        "format": format_expr,
        "outtmpl": str(options.dest_dir / "%(title).180B.%(ext)s"),
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "progress_hooks": [_progress_hook],
        "postprocessor_hooks": [_pp_hook],
    }
    if ffmpeg_exe:
        opts["ffmpeg_location"] = str(Path(ffmpeg_exe).parent)
    if not options.audio_only and ffmpeg_exe:
        opts["merge_output_format"] = target_ext if target_ext in SUPPORTED_CONTAINERS else "mp4"
    if options.download_subtitles:
        opts["writesubtitles"] = True
        opts["writeautomaticsub"] = True
        opts["subtitleslangs"] = [options.subtitle_lang or "en"]
        opts["subtitlesformat"] = "srt/vtt/best"
    if options.embed_thumbnail:
        opts["writethumbnail"] = True
    if postprocessors:
        opts["postprocessors"] = postprocessors

    _apply_cookie_and_proxy_opts(opts, options.cookies_browser, options.proxy_url)

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(options.url, download=True)
            if final_filepath is not None and final_filepath.exists():
                return final_filepath
            if isinstance(info, dict):
                requested = info.get("requested_downloads")
                if isinstance(requested, list) and requested and isinstance(requested[0], dict):
                    fp = requested[0].get("filepath")
                    if fp and Path(fp).exists():
                        return Path(fp)
                prepared = Path(ydl.prepare_filename(info))
                candidate = prepared.with_suffix(f".{target_ext}")
                if candidate.exists():
                    return candidate
                if prepared.exists():
                    return prepared
                safe_stem = sanitize_filename(str(info.get("title") or ""))
                for path in options.dest_dir.glob(f"{safe_stem}*"):
                    if path.is_file() and path.suffix.lower() not in (".jpg", ".png", ".webp", ".vtt", ".srt"):
                        return path
    except Exception as exc:
        raise RuntimeError(translate_ytdlp_error(exc)) from exc

    if recorded_files:
        last = recorded_files[-1]
        if last.exists():
            return last
    raise RuntimeError("Media download finished but output file could not be located.")


async def download_media(
    options: MediaDownloadOptions,
    progress_hook: MediaProgressHook | None = None,
    cancel_flag: threading.Event | None = None,
) -> Path:
    """Download, merge, convert, and tag media via yt-dlp in a worker thread."""
    return await asyncio.to_thread(
        _download_media_sync,
        options,
        progress_hook,
        cancel_flag,
    )
