"""Runtime version checker and self-updater for yt-dlp."""

from __future__ import annotations

import asyncio
import importlib
import sys
from pathlib import Path

import aiohttp

from vdm.utils.paths import get_app_data_dir

PYPI_YTDLP_URL = "https://pypi.org/pypi/yt-dlp/json"


def _get_override_wheel_path() -> Path:
    return get_app_data_dir(create=True) / "yt_dlp_override" / "yt_dlp.whl"


def activate_ytdlp_override() -> None:
    """Prepend user-updated yt-dlp wheel (if any) onto `sys.path` for frozen builds."""
    try:
        override = get_app_data_dir(create=False) / "yt_dlp_override" / "yt_dlp.whl"
        if override.is_file():
            s = str(override)
            if s not in sys.path:
                sys.path.insert(0, s)
    except OSError:
        pass


def get_ytdlp_version() -> str | None:
    """Return installed `yt-dlp` version string, or None if unavailable."""
    activate_ytdlp_override()
    try:
        import yt_dlp.version

        importlib.reload(yt_dlp.version)
        return str(yt_dlp.version.__version__)
    except Exception:
        return None


def _parse_calver(ver: str) -> tuple[int, ...]:
    parts: list[int] = []
    for token in (ver or "").strip().split("."):
        digits = "".join(ch for ch in token if ch.isdigit())
        if digits:
            parts.append(int(digits))
    return tuple(parts)


async def _fetch_pypi_latest_wheel(proxy_url: str | None) -> tuple[str, str | None]:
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
            PYPI_YTDLP_URL,
            proxy=req_proxy,
            timeout=aiohttp.ClientTimeout(total=12.0),
        ) as resp:
            if resp.status >= 400:
                raise RuntimeError(f"PyPI returned HTTP {resp.status}")
            data = await resp.json()

    latest = str(data.get("info", {}).get("version") or "").strip()
    wheel_url: str | None = None
    for item in data.get("urls") or []:
        if isinstance(item, dict) and item.get("packagetype") == "bdist_wheel":
            wheel_url = str(item.get("url") or "")
            break
    if not latest:
        raise RuntimeError("Could not determine latest yt-dlp version from PyPI.")
    return latest, wheel_url


async def check_ytdlp_update(proxy_url: str | None = None) -> tuple[str | None, str, bool]:
    """Return `(current_version, latest_version, update_available)`."""
    current = get_ytdlp_version()
    latest, _ = await _fetch_pypi_latest_wheel(proxy_url)
    has_update = current is None or _parse_calver(latest) > _parse_calver(current)
    return current, latest, has_update


async def update_ytdlp(proxy_url: str | None = None) -> tuple[bool, str, str | None]:
    """Update `yt-dlp` via pip (source) or PyPI wheel override (frozen .exe).

    Returns `(ok, message, new_version)`.
    """
    if not getattr(sys, "frozen", False):
        args = [sys.executable, "-m", "pip", "install", "--upgrade", "yt-dlp"]
        if proxy_url:
            args.extend(["--proxy", proxy_url])
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        stdout_bytes, _ = await proc.communicate()
        output = stdout_bytes.decode("utf-8", errors="replace").strip()
        if proc.returncode != 0:
            return False, f"pip upgrade failed: {output[-400:]}", get_ytdlp_version()

        # Reload yt_dlp modules so current process picks up new version immediately.
        for mod_name in list(sys.modules.keys()):
            if mod_name == "yt_dlp" or mod_name.startswith("yt_dlp."):
                sys.modules.pop(mod_name, None)
        new_ver = get_ytdlp_version()
        return True, f"Updated yt-dlp to v{new_ver}.", new_ver

    # Frozen PyInstaller build: download latest pure-Python wheel from PyPI into override dir.
    latest, wheel_url = await _fetch_pypi_latest_wheel(proxy_url)
    current = get_ytdlp_version()
    if current and _parse_calver(latest) <= _parse_calver(current):
        return True, f"yt-dlp is already up to date (v{current}).", current
    if not wheel_url:
        return False, "No wheel download URL returned by PyPI.", current

    connector: aiohttp.BaseConnector
    req_proxy: str | None = None
    if proxy_url and proxy_url.lower().startswith(("socks4://", "socks5://", "socks5h://")):
        from aiohttp_socks import ProxyConnector

        connector = ProxyConnector.from_url(proxy_url, rdns=True)
    else:
        connector = aiohttp.TCPConnector(resolver=aiohttp.ThreadedResolver())
        req_proxy = proxy_url or None

    async with aiohttp.ClientSession(connector=connector) as session:
        async with session.get(wheel_url, proxy=req_proxy, timeout=aiohttp.ClientTimeout(total=60.0)) as resp:
            if resp.status >= 400:
                return False, f"Failed downloading yt-dlp wheel (HTTP {resp.status}).", current
            wheel_bytes = await resp.read()

    override_path = _get_override_wheel_path()
    override_path.parent.mkdir(parents=True, exist_ok=True)
    override_path.write_bytes(wheel_bytes)

    for mod_name in list(sys.modules.keys()):
        if mod_name == "yt_dlp" or mod_name.startswith("yt_dlp."):
            sys.modules.pop(mod_name, None)
    activate_ytdlp_override()
    new_ver = get_ytdlp_version()
    return True, f"Updated yt-dlp to v{new_ver or latest}.", new_ver or latest
