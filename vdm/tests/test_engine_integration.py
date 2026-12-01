"""Integration tests for DownloadEngine against a local aiohttp test server."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import tempfile
import time
import unittest
from pathlib import Path

from aiohttp import web

from vdm.core.engine import DownloadEngine, DownloadRequest
from vdm.core.events import ProgressEvent, StatusChangeEvent
from vdm.db.models import DownloadStatus


class _LocalTestServer:
    """In-process HTTP server simulating Range, non-Range, redirects, auth, and flaky responses."""

    def __init__(self, payload: bytes) -> None:
        self.payload = payload
        self.etag = '"test-etag-v1"'
        self.last_modified = "Wed, 01 Jan 2025 12:00:00 GMT"
        self.flaky_remaining = 0
        self.observed_headers: list[dict[str, str]] = []
        self.range_requests_count = 0
        self.app = web.Application()
        self.app.router.add_route("*", "/file.bin", self._handle_ranged)
        self.app.router.add_route("*", "/no-range.bin", self._handle_no_range)
        self.app.router.add_route("*", "/redirect", self._handle_redirect)
        self.app.router.add_route("*", "/head-405.bin", self._handle_head_405)
        self.app.router.add_route("*", "/flaky.bin", self._handle_flaky)
        self.app.router.add_route("*", "/protected.bin", self._handle_protected)
        self.app.router.add_route("*", "/slow.bin", self._handle_slow)
        self._runner: web.AppRunner | None = None
        self.base_url = ""

    async def __aenter__(self) -> _LocalTestServer:
        self._runner = web.AppRunner(self.app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        sockets = site._server.sockets  # type: ignore[union-attr]
        port = sockets[0].getsockname()[1]
        self.base_url = f"http://127.0.0.1:{port}"
        return self

    async def __aexit__(self, *_args: object) -> None:
        if self._runner is not None:
            await self._runner.cleanup()

    def _record_headers(self, request: web.Request) -> None:
        self.observed_headers.append({k.lower(): v for k, v in request.headers.items()})

    async def _handle_ranged(self, request: web.Request) -> web.StreamResponse:
        self._record_headers(request)
        headers = {
            "Accept-Ranges": "bytes",
            "ETag": self.etag,
            "Last-Modified": self.last_modified,
            "Content-Type": "application/octet-stream",
        }
        if request.method == "HEAD":
            headers["Content-Length"] = str(len(self.payload))
            return web.Response(status=200, headers=headers)

        range_hdr = request.headers.get("Range")
        if range_hdr and range_hdr.startswith("bytes="):
            self.range_requests_count += 1
            spec = range_hdr.removeprefix("bytes=").split(",")[0]
            start_s, end_s = spec.split("-", 1)
            start = int(start_s)
            end = int(end_s) if end_s else len(self.payload) - 1
            end = min(end, len(self.payload) - 1)
            slice_bytes = self.payload[start : end + 1]
            headers["Content-Range"] = f"bytes {start}-{end}/{len(self.payload)}"
            headers["Content-Length"] = str(len(slice_bytes))
            return web.Response(status=206, body=slice_bytes, headers=headers)

        headers["Content-Length"] = str(len(self.payload))
        return web.Response(status=200, body=self.payload, headers=headers)

    async def _handle_no_range(self, request: web.Request) -> web.StreamResponse:
        headers = {
            "Content-Length": str(len(self.payload)),
            "Content-Type": "application/octet-stream",
        }
        if request.method == "HEAD":
            return web.Response(status=200, headers=headers)
        return web.Response(status=200, body=self.payload, headers=headers)

    async def _handle_redirect(self, request: web.Request) -> web.StreamResponse:
        raise web.HTTPFound(location=f"{self.base_url}/head-405.bin")

    async def _handle_head_405(self, request: web.Request) -> web.StreamResponse:
        if request.method == "HEAD":
            return web.Response(status=405)
        headers = {
            "Accept-Ranges": "bytes",
            "Content-Disposition": 'attachment; filename="custom-redirected.bin"',
            "ETag": self.etag,
        }
        range_hdr = request.headers.get("Range")
        if range_hdr and range_hdr.startswith("bytes="):
            start_s, end_s = range_hdr.removeprefix("bytes=").split("-", 1)
            start = int(start_s)
            end = min(int(end_s), len(self.payload) - 1)
            slice_bytes = self.payload[start : end + 1]
            headers["Content-Range"] = f"bytes {start}-{end}/{len(self.payload)}"
            headers["Content-Length"] = str(len(slice_bytes))
            return web.Response(status=206, body=slice_bytes, headers=headers)
        headers["Content-Length"] = str(len(self.payload))
        return web.Response(status=200, body=self.payload, headers=headers)

    async def _handle_flaky(self, request: web.Request) -> web.StreamResponse:
        if request.method == "GET" and self.flaky_remaining > 0:
            range_hdr = request.headers.get("Range", "")
            # Let probe Range=0-0 succeed, fail on actual segment transfers first.
            if range_hdr != "bytes=0-0":
                self.flaky_remaining -= 1
                return web.Response(status=503, text="Temporarily busy")
        return await self._handle_ranged(request)

    async def _handle_protected(self, request: web.Request) -> web.StreamResponse:
        self._record_headers(request)
        expected = "Basic " + base64.b64encode(b"vdm:secret123").decode("ascii")
        if request.headers.get("Authorization") != expected:
            return web.Response(status=401, headers={"WWW-Authenticate": 'Basic realm="VDM"'})
        if request.headers.get("X-Custom-Token") != "alpha-9":
            return web.Response(status=403)
        if request.headers.get("User-Agent") != "CustomAgent/2.0":
            return web.Response(status=403)
        if request.headers.get("Referer") != "https://portal.example/":
            return web.Response(status=403)
        if "sid=xyz" not in request.headers.get("Cookie", ""):
            return web.Response(status=403)
        return await self._handle_ranged(request)

    async def _handle_slow(self, request: web.Request) -> web.StreamResponse:
        if request.method == "HEAD":
            return web.Response(
                status=200,
                headers={
                    "Accept-Ranges": "bytes",
                    "Content-Length": str(len(self.payload)),
                    "ETag": self.etag,
                },
            )
        range_hdr = request.headers.get("Range", "bytes=0-")
        start_s, end_s = range_hdr.removeprefix("bytes=").split("-", 1)
        start = int(start_s)
        end = min(int(end_s) if end_s else len(self.payload) - 1, len(self.payload) - 1)
        resp = web.StreamResponse(
            status=206,
            headers={
                "Accept-Ranges": "bytes",
                "ETag": self.etag,
                "Content-Range": f"bytes {start}-{end}/{len(self.payload)}",
                "Content-Length": str(end - start + 1),
            },
        )
        await resp.prepare(request)
        pos = start
        chunk = 16 * 1024
        try:
            while pos <= end:
                upper = min(pos + chunk, end + 1)
                await resp.write(self.payload[pos:upper])
                pos = upper
                await asyncio.sleep(0.02)
            await resp.write_eof()
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        return resp


class TestDownloadEngineIntegration(unittest.IsolatedAsyncioTestCase):
    """End-to-end engine tests using an in-process HTTP server."""

    def setUp(self) -> None:
        self.payload = os.urandom(512 * 1024 + 333)
        self.sha256 = hashlib.sha256(self.payload).hexdigest()
        self.md5 = hashlib.md5(self.payload).hexdigest()

    async def test_segmented_download_with_checksum_and_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "test.db"
            progress_events: list[ProgressEvent] = []
            status_events: list[StatusChangeEvent] = []

            async with _LocalTestServer(self.payload) as srv:
                engine = DownloadEngine(db_path=db_path, min_split_remaining=32 * 1024)
                engine.on_progress(progress_events.append)
                engine.on_status_change(status_events.append)
                await engine.start()
                try:
                    dl_id = await engine.add_download(
                        DownloadRequest(
                            url=f"{srv.base_url}/file.bin",
                            dest_dir=tmp,
                            segments=8,
                            checksum_algo="sha256",
                            checksum_expected=self.sha256,
                        )
                    )
                    rec = await engine.wait_for_download(dl_id)
                    self.assertEqual(rec.status, DownloadStatus.COMPLETED)
                    self.assertEqual(rec.downloaded_bytes, len(self.payload))
                    self.assertTrue(Path(rec.final_path).exists())
                    self.assertFalse(Path(rec.part_path).exists())
                    self.assertEqual(Path(rec.final_path).read_bytes(), self.payload)
                    self.assertGreaterEqual(srv.range_requests_count, 8)
                finally:
                    await engine.close()

            statuses = [ev.new_status for ev in status_events]
            self.assertIn(DownloadStatus.QUEUED, statuses)
            self.assertIn(DownloadStatus.PROBING, statuses)
            self.assertIn(DownloadStatus.DOWNLOADING, statuses)
            self.assertEqual(statuses[-1], DownloadStatus.COMPLETED)
            self.assertTrue(any(ev.status == DownloadStatus.COMPLETED for ev in progress_events))

    async def test_head_405_redirect_and_content_disposition(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            async with _LocalTestServer(self.payload) as srv:
                engine = DownloadEngine(db_path=Path(tmp) / "test.db")
                await engine.start()
                try:
                    dl_id = await engine.add_download(
                        DownloadRequest(
                            url=f"{srv.base_url}/redirect",
                            dest_dir=tmp,
                            segments=4,
                            checksum_algo="md5",
                            checksum_expected=self.md5,
                        )
                    )
                    rec = await engine.wait_for_download(dl_id)
                    self.assertEqual(rec.status, DownloadStatus.COMPLETED)
                    self.assertEqual(rec.filename, "custom-redirected.bin")
                    self.assertEqual(Path(rec.final_path).read_bytes(), self.payload)
                finally:
                    await engine.close()

    async def test_non_range_single_connection_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            async with _LocalTestServer(self.payload) as srv:
                engine = DownloadEngine(db_path=Path(tmp) / "test.db")
                await engine.start()
                try:
                    dl_id = await engine.add_download(
                        DownloadRequest(
                            url=f"{srv.base_url}/no-range.bin",
                            dest_dir=tmp,
                            segments=8,
                        )
                    )
                    rec = await engine.wait_for_download(dl_id)
                    segs = await engine.get_segments(dl_id)
                    self.assertEqual(rec.status, DownloadStatus.COMPLETED)
                    self.assertFalse(rec.supports_ranges)
                    self.assertEqual(len(segs), 1)
                    self.assertEqual(Path(rec.final_path).read_bytes(), self.payload)
                finally:
                    await engine.close()

    async def test_pause_and_resume_across_engine_restart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "resume.db"
            async with _LocalTestServer(self.payload) as srv:
                progress_ready = asyncio.Event()
                engine1 = DownloadEngine(db_path=db_path)

                def _on_progress(ev: ProgressEvent) -> None:
                    if ev.downloaded_bytes > 0:
                        progress_ready.set()

                engine1.on_progress(_on_progress)
                await engine1.start()
                try:
                    dl_id = await engine1.add_download(
                        DownloadRequest(
                            url=f"{srv.base_url}/slow.bin",
                            dest_dir=tmp,
                            segments=4,
                        )
                    )
                    await asyncio.wait_for(progress_ready.wait(), timeout=5.0)
                    await engine1.pause_download(dl_id)
                    paused_rec = await engine1.wait_for_download(dl_id)
                    self.assertEqual(paused_rec.status, DownloadStatus.PAUSED)
                    self.assertTrue(Path(paused_rec.part_path).exists())
                    paused_bytes = paused_rec.downloaded_bytes
                    self.assertGreater(paused_bytes, 0)
                    self.assertLess(paused_bytes, len(self.payload))
                finally:
                    await engine1.close()

                # Simulate app restart with a brand-new DownloadEngine instance.
                engine2 = DownloadEngine(db_path=db_path)
                await engine2.start()
                try:
                    await engine2.resume_download(dl_id)
                    completed_rec = await engine2.wait_for_download(dl_id)
                    self.assertEqual(completed_rec.status, DownloadStatus.COMPLETED)
                    self.assertEqual(Path(completed_rec.final_path).read_bytes(), self.payload)
                finally:
                    await engine2.close()

    async def test_retries_on_transient_503(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            async with _LocalTestServer(self.payload) as srv:
                srv.flaky_remaining = 3
                engine = DownloadEngine(
                    db_path=Path(tmp) / "retry.db",
                    max_retries=5,
                    backoff_base=0.02,
                )
                await engine.start()
                try:
                    dl_id = await engine.add_download(
                        DownloadRequest(
                            url=f"{srv.base_url}/flaky.bin",
                            dest_dir=tmp,
                            segments=4,
                        )
                    )
                    rec = await engine.wait_for_download(dl_id)
                    self.assertEqual(rec.status, DownloadStatus.COMPLETED)
                    self.assertEqual(srv.flaky_remaining, 0)
                    self.assertEqual(Path(rec.final_path).read_bytes(), self.payload)
                finally:
                    await engine.close()

    async def test_custom_headers_cookies_and_basic_auth(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            async with _LocalTestServer(self.payload) as srv:
                engine = DownloadEngine(db_path=Path(tmp) / "auth.db")
                await engine.start()
                try:
                    dl_id = await engine.add_download(
                        DownloadRequest(
                            url=f"{srv.base_url}/protected.bin",
                            dest_dir=tmp,
                            segments=4,
                            headers={"X-Custom-Token": "alpha-9"},
                            cookies={"sid": "xyz"},
                            user_agent="CustomAgent/2.0",
                            referer="https://portal.example/",
                            auth_user="vdm",
                            auth_pass="secret123",
                        )
                    )
                    rec = await engine.wait_for_download(dl_id)
                    self.assertEqual(rec.status, DownloadStatus.COMPLETED)
                    self.assertEqual(Path(rec.final_path).read_bytes(), self.payload)
                finally:
                    await engine.close()

    async def test_checksum_mismatch_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            async with _LocalTestServer(self.payload) as srv:
                engine = DownloadEngine(db_path=Path(tmp) / "badsum.db")
                await engine.start()
                try:
                    dl_id = await engine.add_download(
                        DownloadRequest(
                            url=f"{srv.base_url}/file.bin",
                            dest_dir=tmp,
                            segments=4,
                            checksum_algo="sha256",
                            checksum_expected="0" * 64,
                        )
                    )
                    rec = await engine.wait_for_download(dl_id)
                    self.assertEqual(rec.status, DownloadStatus.FAILED)
                    self.assertIn("checksum mismatch", (rec.error_message or "").lower())
                finally:
                    await engine.close()

    async def test_speed_limiter(self) -> None:
        small_payload = os.urandom(128 * 1024)
        with tempfile.TemporaryDirectory() as tmp:
            async with _LocalTestServer(small_payload) as srv:
                engine = DownloadEngine(db_path=Path(tmp) / "limit.db")
                await engine.start()
                try:
                    t0 = time.monotonic()
                    dl_id = await engine.add_download(
                        DownloadRequest(
                            url=f"{srv.base_url}/file.bin",
                            dest_dir=tmp,
                            segments=4,
                            speed_limit_bps=128 * 1024,  # 128 KB/s (initial 64 KB burst -> ~0.5s)
                        )
                    )
                    rec = await engine.wait_for_download(dl_id)
                    elapsed = time.monotonic() - t0
                    self.assertEqual(rec.status, DownloadStatus.COMPLETED)
                    self.assertGreaterEqual(elapsed, 0.35)
                finally:
                    await engine.close()


if __name__ == "__main__":
    unittest.main()
