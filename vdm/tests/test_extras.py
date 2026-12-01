"""Tests for Phase 5 extra features: HLS, yt-dlp helpers, keyring logins, hooks, updater, and dialogs."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import aiohttp
from aiohttp import web
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from PySide6.QtWidgets import QApplication

from vdm.core.engine import DownloadEngine, DownloadRequest
from vdm.core.post_process import build_hook_argv, run_post_download_hook
from vdm.db.models import DownloadStatus
from vdm.db.repository import Database
from vdm.gui.batch_dialog import BatchDownloadDialog, extract_urls_from_text
from vdm.gui.bridge import EngineBridge
from vdm.gui.logins_dialog import SiteLoginsDialog
from vdm.gui.media_dialog import MediaDownloadDialog
from vdm.media.hls import download_hls_stream, find_ffmpeg_executable, parse_m3u8
from vdm.media.ytdlp_client import is_ytdlp_available
from vdm.utils.credentials import (
    delete_site_login,
    get_credentials_for_url,
    list_site_logins,
    save_site_login,
)
from vdm.utils.updater import check_for_updates, is_newer_version, parse_semver


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


def _encrypt_aes128_cbc(plaintext: bytes, key: bytes, iv: bytes) -> bytes:
    padder = padding.PKCS7(128).padder()
    padded = padder.update(plaintext) + padder.finalize()
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    enc = cipher.encryptor()
    return enc.update(padded) + enc.finalize()


class _FakeKeyring:
    """In-memory keyring replacement so tests never touch Windows Credential Manager."""

    def __init__(self) -> None:
        self.store: dict[tuple[str, str], str] = {}

    def set_password(self, service: str, username: str, password: str) -> None:
        self.store[(service, username)] = password

    def get_password(self, service: str, username: str) -> str | None:
        return self.store.get((service, username))

    def delete_password(self, service: str, username: str) -> None:
        self.store.pop((service, username), None)


class TestExtras(unittest.IsolatedAsyncioTestCase):
    """Tests for HLS, credentials, post-download hook, updater, batch, and media dialogs."""

    def test_parse_m3u8_master_and_media(self) -> None:
        master = """#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=800000,RESOLUTION=640x360
low/index.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=2500000,RESOLUTION=1280x720
high/index.m3u8
"""
        parsed = parse_m3u8(master, "https://cdn.example.com/video/master.m3u8")
        self.assertTrue(parsed.is_master)
        self.assertEqual(len(parsed.variants), 2)
        self.assertEqual(parsed.variants[0].resolution, "1280x720")
        self.assertEqual(parsed.variants[0].url, "https://cdn.example.com/video/high/index.m3u8")

    async def test_encrypted_hls_download_end_to_end(self) -> None:
        key = os.urandom(16)
        chunk0 = b"TS_CHUNK_ZERO_" * 200
        chunk1 = b"TS_CHUNK_ONE__" * 200
        iv0 = (10).to_bytes(16, "big")
        iv1 = (11).to_bytes(16, "big")
        enc0 = _encrypt_aes128_cbc(chunk0, key, iv0)
        enc1 = _encrypt_aes128_cbc(chunk1, key, iv1)

        master_m3u8 = (
            "#EXTM3U\n"
            "#EXT-X-STREAM-INF:BANDWIDTH=1500000,RESOLUTION=1280x720\n"
            "/media.m3u8\n"
        )
        media_m3u8 = (
            "#EXTM3U\n"
            "#EXT-X-MEDIA-SEQUENCE:10\n"
            '#EXT-X-KEY:METHOD=AES-128,URI="/key.bin"\n'
            "#EXTINF:4.0,\n"
            "/seg0.ts\n"
            "#EXTINF:4.0,\n"
            "/seg1.ts\n"
            "#EXT-X-ENDLIST\n"
        )

        app = web.Application()
        app.router.add_get("/master.m3u8", lambda _r: web.Response(text=master_m3u8))
        app.router.add_get("/media.m3u8", lambda _r: web.Response(text=media_m3u8))
        app.router.add_get("/key.bin", lambda _r: web.Response(body=key))
        app.router.add_get("/seg0.ts", lambda _r: web.Response(body=enc0))
        app.router.add_get("/seg1.ts", lambda _r: web.Response(body=enc1))

        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

        try:
            with tempfile.TemporaryDirectory() as tmp:
                out_ts = Path(tmp) / "stream.ts"
                connector = aiohttp.TCPConnector(resolver=aiohttp.ThreadedResolver())
                progress_calls: list[tuple[int, int]] = []
                async with aiohttp.ClientSession(connector=connector) as session:
                    final_path = await download_hls_stream(
                        session=session,
                        playlist_url=f"http://127.0.0.1:{port}/master.m3u8",
                        dest_path=out_ts,
                        on_progress=lambda d, t, _b, _s: progress_calls.append((d, t)),
                    )
                self.assertEqual(final_path.read_bytes(), chunk0 + chunk1)
                self.assertEqual(len(progress_calls), 2)
        finally:
            await runner.cleanup()

    async def test_site_login_manager_and_auto_auth(self) -> None:
        fake_kr = _FakeKeyring()
        payload = b"authenticated-secret-bytes" * 64

        async def _serve(request: web.Request) -> web.Response:
            auth = request.headers.get("Authorization", "")
            if not auth.startswith("Basic "):
                return web.Response(status=401)
            import base64

            decoded = base64.b64decode(auth[6:]).decode("utf-8")
            if decoded != "alice:hunter2":
                return web.Response(status=403)
            return web.Response(status=200, body=payload, headers={"Content-Length": str(len(payload))})

        app = web.Application()
        app.router.add_route("*", "/secret.bin", _serve)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

        try:
            with tempfile.TemporaryDirectory() as tmp:
                db_path = Path(tmp) / "creds.db"
                with patch.dict("sys.modules", {"keyring": fake_kr}):
                    db = Database(db_path)
                    await db.initialize()
                    await save_site_login(db, "127.0.0.1", "alice", "hunter2")
                    entries = await list_site_logins(db)
                    self.assertEqual(len(entries), 1)
                    self.assertEqual(entries[0].username, "alice")
                    self.assertEqual(
                        await get_credentials_for_url(db, f"http://127.0.0.1:{port}/secret.bin"),
                        ("alice", "hunter2"),
                    )
                    await db.close()

                    engine = DownloadEngine(db_path=db_path)
                    await engine.start()
                    try:
                        dl_id = await engine.add_download(
                            DownloadRequest(url=f"http://127.0.0.1:{port}/secret.bin", dest_dir=tmp)
                        )
                        rec = await engine.wait_for_download(dl_id)
                        self.assertEqual(rec.status, DownloadStatus.COMPLETED)
                        self.assertEqual(Path(rec.final_path).read_bytes(), payload)

                        await delete_site_login(engine.db, "127.0.0.1", "alice")
                        self.assertEqual(await list_site_logins(engine.db), [])
                    finally:
                        await engine.close()
        finally:
            await runner.cleanup()

    async def test_post_download_hook_executes_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / "my file (1).zip"
            sample.write_bytes(b"abc")
            cmd = f'"{sys.executable}" -c "import sys; print(sys.argv[1])" "{{file}}"'
            argv = build_hook_argv(cmd, sample)
            self.assertEqual(argv[-1], str(sample))

            res = await run_post_download_hook(cmd, sample)
            self.assertTrue(res.ok)
            self.assertEqual(res.exit_code, 0)
            self.assertIn(str(sample), res.output)

            fail_cmd = f'"{sys.executable}" -c "import sys; sys.exit(2)" "{{file}}"'
            fail_res = await run_post_download_hook(fail_cmd, sample)
            self.assertFalse(fail_res.ok)
            self.assertEqual(fail_res.exit_code, 2)

    async def test_updater_semver_and_github_response(self) -> None:
        self.assertEqual(parse_semver("v1.4.2"), (1, 4, 2))
        self.assertTrue(is_newer_version("v0.2.0", "0.1.0"))
        self.assertFalse(is_newer_version("v0.1.0", "0.1.0"))

        app = web.Application()
        app.router.add_get(
            "/repos/vdm/vdm/releases/latest",
            lambda _r: web.json_response(
                {
                    "tag_name": "v9.9.9",
                    "name": "VDM 9.9.9",
                    "html_url": "https://github.com/vdm/vdm/releases/tag/v9.9.9",
                    "body": "Speed improvements",
                }
            ),
        )
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

        try:
            # Intercept GitHub host via aiohttp ClientSession.get URL rewrite? Better: patch URL prefix.
            orig_get = aiohttp.ClientSession.get

            def _local_get(self_sess: aiohttp.ClientSession, url: str, *args: object, **kwargs: object) -> object:
                rewritten = url.replace("https://api.github.com", f"http://127.0.0.1:{port}")
                return orig_get(self_sess, rewritten, *args, **kwargs)

            with patch.object(aiohttp.ClientSession, "get", _local_get):
                info = await check_for_updates(repo="vdm/vdm", current_version="0.1.0")
            self.assertTrue(info.update_available)
            self.assertEqual(info.latest_version, "9.9.9")
        finally:
            await runner.cleanup()

    def test_batch_extraction_and_phase5_dialogs(self) -> None:
        _ensure_qapp()
        urls = extract_urls_from_text(
            "# comment\nhttps://a.example/1.zip\n\nftp://ignored\nhttps://a.example/1.zip\nhttp://b.example/2.iso\n"
        )
        self.assertEqual(urls, ["https://a.example/1.zip", "http://b.example/2.iso"])
        self.assertTrue(is_ytdlp_available())
        self.assertIsNotNone(find_ffmpeg_executable())

        with tempfile.TemporaryDirectory() as tmp:
            bridge = EngineBridge(db_path=Path(tmp) / "ui.db")
            bridge.start()
            try:
                batch_dlg = BatchDownloadDialog(default_dir=tmp)
                batch_dlg.urls_edit.setPlainText("https://example.com/a.zip\nhttps://example.com/b.zip")
                batch_dlg._submit(start_now=False)
                self.assertEqual(len(batch_dlg.result_requests), 2)
                self.assertFalse(batch_dlg.start_immediately)

                media_dlg = MediaDownloadDialog(bridge=bridge, default_dir=tmp)
                self.assertIsNotNone(media_dlg.quality_combo)

                logins_dlg = SiteLoginsDialog(bridge=bridge)
                self.assertIsNotNone(logins_dlg.table)
            finally:
                bridge.stop()


if __name__ == "__main__":
    unittest.main()
