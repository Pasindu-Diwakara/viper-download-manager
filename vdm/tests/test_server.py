"""Unit and integration tests for the local 127.0.0.1 extension bridge server."""

from __future__ import annotations

import io
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import aiohttp
from aiohttp import web

from vdm.core.engine import DownloadEngine
from vdm.db.models import DownloadStatus
from vdm.server.api import LocalBridgeServer, is_allowed_origin
from vdm.server.native_host import read_native_message, write_native_message


class TestBridgeServer(unittest.IsolatedAsyncioTestCase):
    """Tests for LocalBridgeServer auth, origin filtering, and endpoints."""

    async def test_origin_validation_helper(self) -> None:
        self.assertTrue(is_allowed_origin(None))
        self.assertTrue(is_allowed_origin("chrome-extension://abcdef123456"))
        self.assertTrue(is_allowed_origin("moz-extension://1234-5678"))
        self.assertTrue(is_allowed_origin("http://127.0.0.1:5173"))
        self.assertTrue(is_allowed_origin("http://localhost:3000"))
        self.assertFalse(is_allowed_origin("https://evil.example.com"))
        self.assertFalse(is_allowed_origin("http://192.168.1.50:8080"))

    async def test_auth_origin_status_and_add_endpoints(self) -> None:
        payload = b"vdm-bridge-payload-" * 512

        async def _serve_file(request: web.Request) -> web.Response:
            if request.headers.get("X-Bridge-Check") != "yes":
                return web.Response(status=403)
            if request.headers.get("Referer") != "https://source.example/":
                return web.Response(status=403)
            if request.headers.get("User-Agent") != "TestBrowser/1.0":
                return web.Response(status=403)
            if "auth=ok" not in request.headers.get("Cookie", ""):
                return web.Response(status=403)
            return web.Response(
                status=200,
                body=payload,
                headers={"Content-Length": str(len(payload))},
            )

        app = web.Application()
        app.router.add_route("*", "/bundle.bin", _serve_file)
        file_runner = web.AppRunner(app)
        await file_runner.setup()
        file_site = web.TCPSite(file_runner, "127.0.0.1", 0)
        await file_site.start()
        file_port = file_site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

        try:
            with tempfile.TemporaryDirectory() as tmp:
                db_path = Path(tmp) / "bridge.db"
                engine = DownloadEngine(db_path=db_path)
                await engine.start()
                server = LocalBridgeServer(engine, default_dest_dir=tmp)
                cfg = await server.start()

                try:
                    self.assertGreater(cfg.port, 0)
                    self.assertTrue(len(cfg.token) >= 32)
                    saved_port = await engine.db.get_setting("bridge_port")
                    self.assertEqual(saved_port, str(cfg.port))

                    connector = aiohttp.TCPConnector(resolver=aiohttp.ThreadedResolver())
                    async with aiohttp.ClientSession(connector=connector) as client:
                        # 1. Missing token -> 401
                        async with client.get(f"{server.base_url}/status") as resp:
                            self.assertEqual(resp.status, 401)

                        # 2. Wrong token -> 401
                        async with client.get(
                            f"{server.base_url}/status",
                            headers={"X-VDM-Token": "wrong-token"},
                        ) as resp:
                            self.assertEqual(resp.status, 401)

                        # 3. Non-local Origin -> 403 even with valid token
                        async with client.get(
                            f"{server.base_url}/status",
                            headers={
                                "X-VDM-Token": cfg.token,
                                "Origin": "https://evil.example",
                            },
                        ) as resp:
                            self.assertEqual(resp.status, 403)

                        # 4. Valid extension Origin + token -> 200
                        async with client.get(
                            f"{server.base_url}/status",
                            headers={
                                "X-VDM-Token": cfg.token,
                                "Origin": "chrome-extension://vdmtest",
                            },
                        ) as resp:
                            self.assertEqual(resp.status, 200)
                            data = await resp.json()
                            self.assertTrue(data["ok"])
                            self.assertEqual(data["port"], cfg.port)

                        # 5. POST /add forwards headers, cookies, referer, user-agent
                        async with client.post(
                            f"{server.base_url}/add",
                            headers={
                                "X-VDM-Token": cfg.token,
                                "Origin": "moz-extension://vdmtest",
                            },
                            json={
                                "url": f"http://127.0.0.1:{file_port}/bundle.bin",
                                "filename": "from-ext.bin",
                                "referer": "https://source.example/",
                                "cookies": "auth=ok",
                                "headers": {"X-Bridge-Check": "yes"},
                                "user-agent": "TestBrowser/1.0",
                            },
                        ) as resp:
                            self.assertEqual(resp.status, 201)
                            added = await resp.json()
                            self.assertTrue(added["ok"])
                            dl_id = added["download_id"]

                        rec = await engine.wait_for_download(dl_id)
                        self.assertEqual(rec.status, DownloadStatus.COMPLETED)

                        # 6. POST /add-batch (queued without auto-start)
                        async with client.post(
                            f"{server.base_url}/add-batch",
                            headers={"X-VDM-Token": cfg.token},
                            json={
                                "start_now": False,
                                "items": [
                                    {"url": f"http://127.0.0.1:{file_port}/bundle.bin", "filename": "b1.bin"},
                                    {"url": f"http://127.0.0.1:{file_port}/bundle.bin", "filename": "b2.bin"},
                                ],
                            },
                        ) as resp:
                            self.assertEqual(resp.status, 201)
                            batch_res = await resp.json()
                            self.assertEqual(batch_res["count"], 2)

                        # 7. Token rotation invalidates old token
                        old_token = cfg.token
                        new_token = await server.regenerate_token()
                        self.assertNotEqual(new_token, old_token)
                        async with client.get(
                            f"{server.base_url}/status",
                            headers={"X-VDM-Token": old_token},
                        ) as resp:
                            self.assertEqual(resp.status, 401)
                        async with client.get(
                            f"{server.base_url}/status",
                            headers={"X-VDM-Token": new_token},
                        ) as resp:
                            self.assertEqual(resp.status, 200)
                finally:
                    await server.stop()
                    await engine.close()
        finally:
            await file_runner.cleanup()

    def test_native_messaging_framing_roundtrip(self) -> None:
        buf = io.BytesIO()

        class _FakeBuffer:
            def __init__(self, stream: io.BytesIO) -> None:
                self.buffer = stream

        fake_out = _FakeBuffer(buf)
        with patch.object(sys, "stdout", fake_out):
            write_native_message({"action": "status", "ok": True})

        raw = buf.getvalue()
        length = struct.unpack("<I", raw[:4])[0]
        self.assertEqual(json.loads(raw[4 : 4 + length].decode("utf-8")), {"action": "status", "ok": True})

        buf.seek(0)
        fake_in = _FakeBuffer(buf)
        with patch.object(sys, "stdin", fake_in):
            decoded = read_native_message()
        self.assertEqual(decoded, {"action": "status", "ok": True})


if __name__ == "__main__":
    unittest.main()
