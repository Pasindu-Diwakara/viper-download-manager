"""Remote file probing via HTTP HEAD with GET Range 0-0 fallback."""

from __future__ import annotations

import base64
import re
import time
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from typing import Mapping

import aiohttp

from vdm.core.exceptions import ProbeError
from vdm.utils.filename import filename_from_url, parse_content_disposition

_CONTENT_RANGE_RE = re.compile(r"bytes\s+(?:\d+-\d+|\*)/(\d+|\*)", re.IGNORECASE)
DEFAULT_USER_AGENT = "VDM/0.1"


def encode_basic_auth_header(username: str, password: str = "") -> str:
    """Encode HTTP Basic Auth credentials into an Authorization header value."""
    token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    return f"Basic {token}"


@dataclass(slots=True)
class RemoteFileInfo:
    """Metadata discovered by probing a remote download URL."""

    url: str
    final_url: str
    total_size: int | None
    supports_ranges: bool
    filename: str
    etag: str | None = None
    last_modified: str | None = None
    mime_type: str | None = None
    status_code: int = 200


def build_request_headers(
    custom_headers: Mapping[str, str] | None = None,
    cookies: Mapping[str, str] | str | None = None,
    user_agent: str | None = None,
    referer: str | None = None,
) -> dict[str, str]:
    """Build normalized HTTP headers for probe and transfer requests."""
    headers: dict[str, str] = {
        "User-Agent": user_agent or DEFAULT_USER_AGENT,
        # Request raw bytes so Content-Length and byte ranges always align.
        "Accept-Encoding": "identity",
    }
    if referer:
        headers["Referer"] = referer
    if cookies:
        if isinstance(cookies, str):
            headers["Cookie"] = cookies
        else:
            cookie_pairs = [f"{k}={v}" for k, v in cookies.items()]
            if cookie_pairs:
                headers["Cookie"] = "; ".join(cookie_pairs)
    if custom_headers:
        for k, v in custom_headers.items():
            headers[str(k)] = str(v)
    return headers


def parse_retry_after(value: str | None) -> float | None:
    """Parse an HTTP Retry-After header (seconds or HTTP-date) into delay seconds."""
    if not value:
        return None
    stripped = value.strip()
    if stripped.isdigit():
        return max(0.0, float(int(stripped)))
    try:
        dt = parsedate_to_datetime(stripped)
        return max(0.0, dt.timestamp() - time.time())
    except (TypeError, ValueError):
        return None


def _parse_int_header(value: str | None) -> int | None:
    if not value:
        return None
    try:
        parsed = int(value.strip())
        return parsed if parsed >= 0 else None
    except ValueError:
        return None


def _parse_content_range_total(header: str | None) -> int | None:
    if not header:
        return None
    match = _CONTENT_RANGE_RE.search(header)
    if not match:
        return None
    total_str = match.group(1)
    if total_str == "*":
        return None
    return int(total_str)


def _extract_filename(headers: Mapping[str, str], final_url: str) -> str:
    cd_name = parse_content_disposition(headers.get("Content-Disposition"))
    if cd_name:
        return cd_name
    return filename_from_url(final_url)


def _extract_mime(headers: Mapping[str, str]) -> str | None:
    raw = headers.get("Content-Type")
    if not raw:
        return None
    return raw.split(";", 1)[0].strip().lower() or None


async def probe_url(
    session: aiohttp.ClientSession,
    url: str,
    headers: Mapping[str, str] | None = None,
    timeout_seconds: float = 30.0,
    proxy: str | None = None,
) -> RemoteFileInfo:
    """Inspect remote file size, filename, Range support, and redirects.

    Tries `HEAD` first; falls back to `GET` with `Range: bytes=0-0` if `HEAD` is
    rejected or omits `Content-Length` / `Accept-Ranges`.
    """
    req_headers = dict(headers or {})
    timeout = aiohttp.ClientTimeout(total=timeout_seconds)

    head_info: RemoteFileInfo | None = None
    try:
        async with session.head(
            url,
            headers=req_headers,
            allow_redirects=True,
            timeout=timeout,
            proxy=proxy or None,
        ) as resp:
            if resp.status in (200, 206):
                total_size = _parse_int_header(resp.headers.get("Content-Length"))
                accept_ranges = resp.headers.get("Accept-Ranges", "").strip().lower() == "bytes"
                final_url = str(resp.url)
                head_info = RemoteFileInfo(
                    url=url,
                    final_url=final_url,
                    total_size=total_size,
                    supports_ranges=accept_ranges,
                    filename=_extract_filename(resp.headers, final_url),
                    etag=resp.headers.get("ETag"),
                    last_modified=resp.headers.get("Last-Modified"),
                    mime_type=_extract_mime(resp.headers),
                    status_code=resp.status,
                )
                if total_size is not None and accept_ranges:
                    return head_info
            elif resp.status not in (400, 403, 405, 501):
                retry_after = parse_retry_after(resp.headers.get("Retry-After"))
                raise ProbeError(
                    f"HEAD request failed with HTTP {resp.status} ({resp.reason})",
                    status_code=resp.status,
                    retry_after=retry_after,
                )
    except aiohttp.ClientError as exc:
        if head_info is None:
            # Fall through to Range GET probe in case server rejects HEAD connections.
            last_exc: Exception | None = exc
        else:
            last_exc = None
    else:
        last_exc = None

    # Fallback: GET with Range: bytes=0-0
    range_headers = dict(req_headers)
    range_headers["Range"] = "bytes=0-0"
    try:
        async with session.get(
            url,
            headers=range_headers,
            allow_redirects=True,
            timeout=timeout,
            proxy=proxy or None,
        ) as resp:
            final_url = str(resp.url)
            if resp.status == 206:
                total_size = _parse_content_range_total(resp.headers.get("Content-Range"))
                if total_size is None:
                    total_size = _parse_int_header(resp.headers.get("Content-Length"))
                return RemoteFileInfo(
                    url=url,
                    final_url=final_url,
                    total_size=total_size,
                    supports_ranges=True,
                    filename=_extract_filename(resp.headers, final_url),
                    etag=resp.headers.get("ETag") or (head_info.etag if head_info else None),
                    last_modified=(
                        resp.headers.get("Last-Modified")
                        or (head_info.last_modified if head_info else None)
                    ),
                    mime_type=_extract_mime(resp.headers),
                    status_code=resp.status,
                )

            if resp.status == 200:
                total_size = _parse_int_header(resp.headers.get("Content-Length"))
                if total_size is None and head_info is not None:
                    total_size = head_info.total_size
                return RemoteFileInfo(
                    url=url,
                    final_url=final_url,
                    total_size=total_size,
                    supports_ranges=False,
                    filename=_extract_filename(resp.headers, final_url),
                    etag=resp.headers.get("ETag") or (head_info.etag if head_info else None),
                    last_modified=(
                        resp.headers.get("Last-Modified")
                        or (head_info.last_modified if head_info else None)
                    ),
                    mime_type=_extract_mime(resp.headers),
                    status_code=resp.status,
                )

            if resp.status == 416:
                # 0-byte empty file often returns 416 with Content-Range: bytes */0.
                total_size = _parse_content_range_total(resp.headers.get("Content-Range"))
                if total_size == 0:
                    return RemoteFileInfo(
                        url=url,
                        final_url=final_url,
                        total_size=0,
                        supports_ranges=True,
                        filename=_extract_filename(resp.headers, final_url),
                        etag=resp.headers.get("ETag"),
                        last_modified=resp.headers.get("Last-Modified"),
                        mime_type=_extract_mime(resp.headers),
                        status_code=resp.status,
                    )

            retry_after = parse_retry_after(resp.headers.get("Retry-After"))
            raise ProbeError(
                f"GET Range probe failed with HTTP {resp.status} ({resp.reason})",
                status_code=resp.status,
                retry_after=retry_after,
            )
    except aiohttp.ClientError as exc:
        if head_info is not None:
            return head_info
        raise ProbeError(f"Network error while probing URL: {exc}") from (last_exc or exc)
