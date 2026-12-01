"""GitHub Releases update checker for VDM."""

from __future__ import annotations

import re
from dataclasses import dataclass

import aiohttp

from vdm import __version__

DEFAULT_GITHUB_REPO = "vdm/vdm"
_SEMVER_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")


@dataclass(slots=True)
class UpdateInfo:
    """Result of checking the GitHub Releases API."""

    current_version: str
    latest_version: str
    update_available: bool
    release_url: str
    release_name: str
    notes: str = ""


def parse_semver(version_str: str) -> tuple[int, int, int]:
    """Parse a version tag like `v1.2.3` into a 3-tuple of ints."""
    match = _SEMVER_RE.search(version_str or "")
    if not match:
        return (0, 0, 0)
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def is_newer_version(latest: str, current: str = __version__) -> bool:
    """Return True if `latest` represents a strictly higher semver than `current`."""
    return parse_semver(latest) > parse_semver(current)


async def check_for_updates(
    repo: str = DEFAULT_GITHUB_REPO,
    current_version: str = __version__,
    proxy_url: str | None = None,
    timeout_seconds: float = 10.0,
) -> UpdateInfo:
    """Query the GitHub Releases API `/releases/latest` endpoint."""
    cleaned_repo = repo.strip().strip("/")
    if "/" not in cleaned_repo:
        raise ValueError(f"Invalid GitHub repository slug: {repo!r}")

    api_url = f"https://api.github.com/repos/{cleaned_repo}/releases/latest"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"VDM/{current_version}",
    }

    connector: aiohttp.BaseConnector
    request_proxy: str | None = None
    if proxy_url and proxy_url.lower().startswith(("socks4://", "socks5://", "socks5h://")):
        from aiohttp_socks import ProxyConnector

        connector = ProxyConnector.from_url(proxy_url, rdns=True)
    else:
        connector = aiohttp.TCPConnector(resolver=aiohttp.ThreadedResolver())
        request_proxy = proxy_url or None

    async with aiohttp.ClientSession(connector=connector) as session:
        async with session.get(
            api_url,
            headers=headers,
            proxy=request_proxy,
            timeout=aiohttp.ClientTimeout(total=timeout_seconds),
        ) as resp:
            if resp.status == 404:
                raise RuntimeError(f"No published releases found for {cleaned_repo}.")
            if resp.status >= 400:
                raise RuntimeError(f"GitHub API returned HTTP {resp.status} ({resp.reason}).")
            data = await resp.json()

    tag = str(data.get("tag_name") or "").strip()
    latest = tag.lstrip("vV") or current_version
    release_url = str(data.get("html_url") or f"https://github.com/{cleaned_repo}/releases")
    release_name = str(data.get("name") or tag or latest)
    notes = str(data.get("body") or "").strip()

    return UpdateInfo(
        current_version=current_version,
        latest_version=latest,
        update_available=is_newer_version(latest, current_version),
        release_url=release_url,
        release_name=release_name,
        notes=notes[:1500],
    )
