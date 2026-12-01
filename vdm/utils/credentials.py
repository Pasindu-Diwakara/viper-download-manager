"""Site login credential manager backed by the OS keyring."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from urllib.parse import urlparse

from vdm.db.repository import Database
from vdm.utils.logging import get_logger

logger = get_logger("vdm.utils.credentials")

KEYRING_SERVICE = "VDM"
_LEGACY_KEYRING_SERVICE = "ViperDL"
SITE_LOGINS_INDEX_KEY = "site_logins_index_v1"


@dataclass(slots=True)
class SiteLoginEntry:
    """Metadata for a saved site login (password lives strictly in OS keyring)."""

    domain: str
    username: str


def _keyring_available() -> bool:
    try:
        import keyring  # noqa: F401
        return True
    except ImportError:
        return False


def _keyring_account_key(domain: str, username: str) -> str:
    return f"{domain.strip().lower()}|{username}"


async def list_site_logins(db: Database) -> list[SiteLoginEntry]:
    """List saved `(domain, username)` pairs stored in SQLite index."""
    raw = await db.get_setting(SITE_LOGINS_INDEX_KEY)
    if not raw:
        return []
    try:
        items = json.loads(raw)
        if not isinstance(items, list):
            return []
        entries: list[SiteLoginEntry] = []
        for item in items:
            if isinstance(item, dict) and item.get("domain") and item.get("username") is not None:
                entries.append(
                    SiteLoginEntry(
                        domain=str(item["domain"]).strip().lower(),
                        username=str(item["username"]),
                    )
                )
        return entries
    except (json.JSONDecodeError, TypeError):
        return []


async def _save_index(db: Database, entries: list[SiteLoginEntry]) -> None:
    payload = [asdict(e) for e in entries]
    await db.set_setting(SITE_LOGINS_INDEX_KEY, json.dumps(payload))


async def save_site_login(
    db: Database,
    domain: str,
    username: str,
    password: str,
) -> SiteLoginEntry:
    """Store a site credential in the OS keyring and record its index in SQLite."""
    clean_domain = domain.strip().lower()
    if "://" in clean_domain:
        clean_domain = (urlparse(clean_domain).hostname or clean_domain).lower()
    if not clean_domain or not username:
        raise ValueError("Domain and username are required.")

    import keyring

    keyring.set_password(
        KEYRING_SERVICE,
        _keyring_account_key(clean_domain, username),
        password,
    )

    entries = await list_site_logins(db)
    entries = [e for e in entries if e.domain != clean_domain]
    new_entry = SiteLoginEntry(domain=clean_domain, username=username)
    entries.append(new_entry)
    entries.sort(key=lambda e: e.domain)
    await _save_index(db, entries)
    return new_entry


async def delete_site_login(db: Database, domain: str, username: str) -> None:
    """Remove a site login from the OS keyring and SQLite index."""
    clean_domain = domain.strip().lower()
    try:
        import keyring

        account_key = _keyring_account_key(clean_domain, username)
        for service in (KEYRING_SERVICE, _LEGACY_KEYRING_SERVICE):
            try:
                keyring.delete_password(service, account_key)
            except Exception:
                pass
    except Exception as exc:
        logger.debug("Keyring delete note for %s: %s", clean_domain, exc)

    entries = await list_site_logins(db)
    entries = [e for e in entries if not (e.domain == clean_domain and e.username == username)]
    await _save_index(db, entries)


async def get_credentials_for_url(db: Database, url: str) -> tuple[str, str] | None:
    """Look up matching `(username, password)` for `url` from the OS keyring."""
    if not _keyring_available():
        return None
    host = (urlparse(url).hostname or "").lower()
    if not host:
        return None

    entries = await list_site_logins(db)
    matched: SiteLoginEntry | None = None
    # Prefer exact domain match first, then parent domain suffix match.
    for entry in entries:
        if host == entry.domain:
            matched = entry
            break
    if matched is None:
        for entry in sorted(entries, key=lambda e: len(e.domain), reverse=True):
            if host.endswith("." + entry.domain):
                matched = entry
                break

    if matched is None:
        return None

    import keyring

    account_key = _keyring_account_key(matched.domain, matched.username)
    try:
        password = keyring.get_password(KEYRING_SERVICE, account_key)
        if password is None:
            password = keyring.get_password(_LEGACY_KEYRING_SERVICE, account_key)
            if password is not None:
                try:
                    keyring.set_password(KEYRING_SERVICE, account_key, password)
                except Exception:
                    pass
    except Exception as exc:
        logger.warning("Failed to read keyring entry for %s: %s", matched.domain, exc)
        return None

    if password is None:
        return None
    return (matched.username, password)
