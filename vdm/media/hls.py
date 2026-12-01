"""Async HLS (.m3u8) playlist parser and concurrent segment downloader."""

from __future__ import annotations

import asyncio
import re
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable, Mapping
from urllib.parse import urljoin

import aiohttp

from vdm.media.ffmpeg_tools import find_ffmpeg_executable
from vdm.utils.logging import get_logger

logger = get_logger("vdm.media.hls")

_ATTR_RE = re.compile(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)')


@dataclass(slots=True)
class HlsVariant:
    """One quality stream inside an HLS master playlist."""

    url: str
    bandwidth: int
    resolution: str | None = None
    name: str | None = None

    @property
    def label(self) -> str:
        res = self.resolution or "Auto"
        kbps = self.bandwidth // 1000 if self.bandwidth else 0
        return f"{res} ({kbps} kbps)" if kbps else res


@dataclass(slots=True)
class HlsKeyInfo:
    """Encryption key metadata from `#EXT-X-KEY`."""

    method: str
    uri: str | None = None
    iv: bytes | None = None


@dataclass(slots=True)
class HlsSegment:
    """One media chunk inside an HLS media playlist."""

    index: int
    url: str
    duration: float
    key: HlsKeyInfo | None = None
    init_url: str | None = None


@dataclass(slots=True)
class HlsPlaylist:
    """Parsed HLS master or media playlist."""

    is_master: bool
    variants: list[HlsVariant] = field(default_factory=list)
    segments: list[HlsSegment] = field(default_factory=list)


def _parse_attrs(raw: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for match in _ATTR_RE.finditer(raw):
        key = match.group(1)
        val = match.group(2).strip()
        if len(val) >= 2 and val.startswith('"') and val.endswith('"'):
            val = val[1:-1]
        attrs[key] = val
    return attrs


def parse_m3u8(text: str, base_url: str) -> HlsPlaylist:
    """Parse an M3U8 playlist string into variants (master) or segments (media)."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if any(line.startswith("#EXT-X-STREAM-INF") for line in lines):
        variants: list[HlsVariant] = []
        pending_attrs: dict[str, str] | None = None
        for line in lines:
            if line.startswith("#EXT-X-STREAM-INF:"):
                pending_attrs = _parse_attrs(line.split(":", 1)[1])
            elif not line.startswith("#") and pending_attrs is not None:
                variants.append(
                    HlsVariant(
                        url=urljoin(base_url, line),
                        bandwidth=int(pending_attrs.get("BANDWIDTH", "0") or 0),
                        resolution=pending_attrs.get("RESOLUTION"),
                        name=pending_attrs.get("NAME"),
                    )
                )
                pending_attrs = None
        variants.sort(key=lambda v: v.bandwidth, reverse=True)
        return HlsPlaylist(is_master=True, variants=variants)

    segments: list[HlsSegment] = []
    current_key: HlsKeyInfo | None = None
    current_init_url: str | None = None
    pending_duration = 0.0
    media_seq = 0

    for line in lines:
        if line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            try:
                media_seq = int(line.split(":", 1)[1].strip())
            except ValueError:
                media_seq = 0
        elif line.startswith("#EXT-X-KEY:"):
            attrs = _parse_attrs(line.split(":", 1)[1])
            method = attrs.get("METHOD", "NONE").upper()
            if method == "NONE":
                current_key = None
            else:
                iv_hex = attrs.get("IV", "")
                iv_bytes: bytes | None = None
                if iv_hex.lower().startswith("0x"):
                    iv_bytes = bytes.fromhex(iv_hex[2:].zfill(32))
                uri = attrs.get("URI")
                current_key = HlsKeyInfo(
                    method=method,
                    uri=urljoin(base_url, uri) if uri else None,
                    iv=iv_bytes,
                )
        elif line.startswith("#EXT-X-MAP:"):
            attrs = _parse_attrs(line.split(":", 1)[1])
            uri = attrs.get("URI")
            if uri:
                current_init_url = urljoin(base_url, uri)
        elif line.startswith("#EXTINF:"):
            dur_part = line.split(":", 1)[1].split(",", 1)[0].strip()
            try:
                pending_duration = float(dur_part)
            except ValueError:
                pending_duration = 0.0
        elif not line.startswith("#"):
            seg_idx = len(segments)
            seq_num = media_seq + seg_idx
            seg_key = current_key
            if seg_key is not None and seg_key.iv is None:
                # RFC 8216: default IV is big-endian media sequence number.
                seg_key = HlsKeyInfo(
                    method=seg_key.method,
                    uri=seg_key.uri,
                    iv=seq_num.to_bytes(16, "big"),
                )
            segments.append(
                HlsSegment(
                    index=seg_idx,
                    url=urljoin(base_url, line),
                    duration=pending_duration,
                    key=seg_key,
                    init_url=current_init_url,
                )
            )
            pending_duration = 0.0

    return HlsPlaylist(is_master=False, segments=segments)


def _decrypt_aes128_cbc(data: bytes, key: bytes, iv: bytes) -> bytes:
    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    decryptor = cipher.decryptor()
    padded = decryptor.update(data) + decryptor.finalize()
    unpadder = padding.PKCS7(128).unpadder()
    return unpadder.update(padded) + unpadder.finalize()


async def _fetch_bytes(
    session: aiohttp.ClientSession,
    url: str,
    headers: Mapping[str, str],
    proxy: str | None,
    retries: int = 3,
) -> bytes:
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            async with session.get(
                url,
                headers=headers,
                proxy=proxy,
                timeout=aiohttp.ClientTimeout(total=60),
            ) as resp:
                if resp.status >= 400:
                    raise RuntimeError(f"HTTP {resp.status} fetching {url}")
                return await resp.read()
        except Exception as exc:
            last_exc = exc
            if attempt < retries:
                await asyncio.sleep(0.4 * (2**attempt))
    raise RuntimeError(f"HLS fetch failed for {url}: {last_exc}")


HlsProgressCallback = Callable[[int, int, int, float], None | Awaitable[None]]


async def download_hls_stream(
    session: aiohttp.ClientSession,
    playlist_url: str,
    dest_path: Path,
    headers: Mapping[str, str] | None = None,
    proxy: str | None = None,
    concurrency: int = 6,
    variant_index: int = 0,
    on_progress: HlsProgressCallback | None = None,
    cancel_event: asyncio.Event | None = None,
) -> Path:
    """Download an HLS `.m3u8` stream, decrypt AES-128 segments, and optionally remux with ffmpeg."""
    req_headers = dict(headers or {})
    playlist_text = (await _fetch_bytes(session, playlist_url, req_headers, proxy)).decode(
        "utf-8", errors="replace"
    )
    parsed = parse_m3u8(playlist_text, playlist_url)

    if parsed.is_master:
        if not parsed.variants:
            raise RuntimeError("HLS master playlist contains no variants.")
        chosen = parsed.variants[max(0, min(variant_index, len(parsed.variants) - 1))]
        media_text = (await _fetch_bytes(session, chosen.url, req_headers, proxy)).decode(
            "utf-8", errors="replace"
        )
        parsed = parse_m3u8(media_text, chosen.url)

    if not parsed.segments:
        raise RuntimeError("HLS playlist contains no media segments.")

    key_cache: dict[str, bytes] = {}
    init_cache: dict[str, bytes] = {}
    sem = asyncio.Semaphore(max(1, min(16, concurrency)))
    total_segs = len(parsed.segments)
    completed_segs = 0
    total_bytes = 0
    start_time = time.monotonic()

    with tempfile.TemporaryDirectory(prefix="vdm-hls-") as tmp_dir:
        tmp_root = Path(tmp_dir)
        seg_files: dict[int, Path] = {}

        async def _download_one(seg: HlsSegment) -> None:
            nonlocal completed_segs, total_bytes
            if cancel_event is not None and cancel_event.is_set():
                raise asyncio.CancelledError()

            async with sem:
                raw = await _fetch_bytes(session, seg.url, req_headers, proxy)
                if seg.key and seg.key.method == "AES-128" and seg.key.uri:
                    if seg.key.uri not in key_cache:
                        key_cache[seg.key.uri] = await _fetch_bytes(
                            session, seg.key.uri, req_headers, proxy
                        )
                    iv = seg.key.iv or seg.index.to_bytes(16, "big")
                    raw = _decrypt_aes128_cbc(raw, key_cache[seg.key.uri], iv)

                out_seg = tmp_root / f"seg_{seg.index:06d}.bin"
                out_seg.write_bytes(raw)
                seg_files[seg.index] = out_seg

                completed_segs += 1
                total_bytes += len(raw)
                elapsed = max(0.05, time.monotonic() - start_time)
                speed_bps = total_bytes / elapsed
                if on_progress is not None:
                    res = on_progress(completed_segs, total_segs, total_bytes, speed_bps)
                    if asyncio.iscoroutine(res):
                        await res

        # Prefetch any fMP4 init segments first
        for seg in parsed.segments:
            if seg.init_url and seg.init_url not in init_cache:
                init_cache[seg.init_url] = await _fetch_bytes(
                    session, seg.init_url, req_headers, proxy
                )

        await asyncio.gather(*(_download_one(s) for s in parsed.segments))

        combined_ts = tmp_root / "combined.ts"
        with combined_ts.open("wb") as out_handle:
            written_init: set[str] = set()
            for idx in range(total_segs):
                seg = parsed.segments[idx]
                if seg.init_url and seg.init_url not in written_init:
                    out_handle.write(init_cache[seg.init_url])
                    written_init.add(seg.init_url)
                out_handle.write(seg_files[idx].read_bytes())

        dest_path.parent.mkdir(parents=True, exist_ok=True)
        ffmpeg_exe = find_ffmpeg_executable()
        if dest_path.suffix.lower() == ".mp4" and ffmpeg_exe:
            proc = await asyncio.create_subprocess_exec(
                ffmpeg_exe,
                "-y",
                "-i",
                str(combined_ts),
                "-c",
                "copy",
                "-bsf:a",
                "aac_adtstoasc",
                str(dest_path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, stderr = await proc.communicate()
            if proc.returncode == 0 and dest_path.exists():
                return dest_path
            logger.warning("ffmpeg remux failed, falling back to .ts: %s", stderr.decode(errors="ignore"))
            dest_path = dest_path.with_suffix(".ts")

        shutil.move(str(combined_ts), str(dest_path))
        return dest_path
