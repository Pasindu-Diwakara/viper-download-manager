"""Optional Native Messaging host for Chromium/Firefox browser extensions.

Reads 4-byte little-endian length-prefixed JSON messages from stdin and forwards
requests to the running VDM local bridge server using the SQLite-stored
port and auth token.
"""

from __future__ import annotations

import asyncio
import json
import struct
import sys
from typing import Any

import aiohttp

from vdm.db.repository import Database
from vdm.server.config import load_or_create_bridge_config


def read_native_message() -> dict[str, Any] | None:
    """Read one Native Messaging frame from stdin, or None on EOF."""
    raw_len = sys.stdin.buffer.read(4)
    if len(raw_len) < 4:
        return None
    msg_len = struct.unpack("<I", raw_len)[0]
    if msg_len == 0 or msg_len > 16 * 1024 * 1024:
        return None
    payload = sys.stdin.buffer.read(msg_len)
    if len(payload) < msg_len:
        return None
    decoded = json.loads(payload.decode("utf-8"))
    return decoded if isinstance(decoded, dict) else None


def write_native_message(message: dict[str, Any]) -> None:
    """Write one Native Messaging frame to stdout."""
    encoded = json.dumps(message).encode("utf-8")
    sys.stdout.buffer.write(struct.pack("<I", len(encoded)))
    sys.stdout.buffer.write(encoded)
    sys.stdout.buffer.flush()


async def _dispatch_to_bridge(msg: dict[str, Any]) -> dict[str, Any]:
    db = Database()
    await db.initialize()
    try:
        cfg = await load_or_create_bridge_config(db)
    finally:
        await db.close()

    if cfg.port <= 0 or not cfg.token:
        return {"ok": False, "error": "VDM desktop app has not initialized the local bridge yet."}

    action = msg.get("action", "status")
    headers = {"X-VDM-Token": cfg.token}
    base_url = f"http://127.0.0.1:{cfg.port}"
    connector = aiohttp.TCPConnector(resolver=aiohttp.ThreadedResolver())

    try:
        async with aiohttp.ClientSession(connector=connector) as session:
            if action == "status":
                async with session.get(f"{base_url}/status", headers=headers, timeout=aiohttp.ClientTimeout(total=3)) as resp:
                    return dict(await resp.json())
            if action == "add":
                async with session.post(f"{base_url}/add", json=msg.get("payload", {}), headers=headers, timeout=aiohttp.ClientTimeout(total=5)) as resp:
                    return dict(await resp.json())
            if action == "get_pairing":
                return {"ok": True, "port": cfg.port, "token": cfg.token}
            return {"ok": False, "error": f"Unknown action: {action}"}
    except Exception as exc:
        return {"ok": False, "error": f"Bridge unreachable: {exc}"}


def main() -> int:
    """Native messaging host entry point (`python -m vdm.server.native_host`)."""
    while True:
        msg = read_native_message()
        if msg is None:
            break
        response = asyncio.run(_dispatch_to_bridge(msg))
        write_native_message(response)
    return 0


if __name__ == "__main__":
    sys.exit(main())
