"""Bridge server configuration (random port & auth token persisted in SQLite)."""

from __future__ import annotations

import secrets
from dataclasses import dataclass

from vdm.db.repository import Database

BRIDGE_PORT_KEY = "bridge_port"
BRIDGE_TOKEN_KEY = "bridge_token"


@dataclass(slots=True)
class BridgeConfig:
    """Persisted host/port/token settings for the local extension bridge."""

    host: str = "127.0.0.1"
    port: int = 0
    token: str = ""


async def load_or_create_bridge_config(db: Database) -> BridgeConfig:
    """Load persisted bridge port & auth token, generating a random token on first run."""
    raw_port = await db.get_setting(BRIDGE_PORT_KEY)
    token = await db.get_setting(BRIDGE_TOKEN_KEY)

    port = 0
    if raw_port:
        try:
            parsed = int(raw_port)
            if 1024 <= parsed <= 65535:
                port = parsed
        except ValueError:
            port = 0

    if not token:
        token = secrets.token_urlsafe(32)
        await db.set_setting(BRIDGE_TOKEN_KEY, token)

    return BridgeConfig(host="127.0.0.1", port=port, token=token)


async def save_bridge_port(db: Database, port: int) -> None:
    """Persist the bound port so future runs reuse the same local port."""
    await db.set_setting(BRIDGE_PORT_KEY, str(int(port)))


async def regenerate_bridge_token(db: Database) -> str:
    """Generate and persist a fresh 256-bit auth token."""
    token = secrets.token_urlsafe(32)
    await db.set_setting(BRIDGE_TOKEN_KEY, token)
    return token
