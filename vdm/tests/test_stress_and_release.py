"""Stress, large-file, slow-server, connection-drop, logging, and release asset tests."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import tempfile
import tracemalloc
import unittest
from pathlib import Path

from aiohttp import web

from vdm.core.engine import DownloadEngine, DownloadRequest
from vdm.db.models import DownloadStatus
from vdm.utils.logging import collect_debug_info


class TestStressAndRelease(unittest.IsolatedAsyncioTestCase):
    """Verify resilience under large files, slow servers, connection drops, and release files."""

    async def test_large_16mb_file_16_segments_bounded_memory(self) -> None:
        size = 16 * 1024 * 1024 + 777
        payload = os.urandom(size)
        expected_sha256 = hashlib.sha256(payload).hexdigest()

        async def _serve_range(request: web.Request) -> web.Response:
            headers = {
                "Accept-Ranges": "bytes",
                "ETag": '"large-16mb"',
                "Content-Type": "application/octet-stream",
            }
            if request.method == "HEAD":
                headers["Content-Length"] = str(size)
                return web.Response(status=200, headers=headers)

            range_hdr = request.headers.get("Range")
            if range_hdr and range_hdr.startswith("bytes="):
                spec = range_hdr.removeprefix("bytes=").split(",")[0]
                start_s, end_s = spec.split("-", 1)
                start = int(start_s)
                end = min(int(end_s) if end_s else size - 1, size - 1)
                body = payload[start : end + 1]
                headers["Content-Range"] = f"bytes {start}-{end}/{size}"
                headers["Content-Length"] = str(len(body))
                return web.Response(status=206, body=body, headers=headers)

            headers["Content-Length"] = str(size)
            return web.Response(status=200, body=payload, headers=headers)

        app = web.Application()
        app.router.add_route("*", "/large16m.bin", _serve_range)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

        try:
            with tempfile.TemporaryDirectory() as tmp:
                engine = DownloadEngine(db_path=Path(tmp) / "large.db")
                await engine.start()
                tracemalloc.start()
                try:
                    dl_id = await engine.add_download(
                        DownloadRequest(
                            url=f"http://127.0.0.1:{port}/large16m.bin",
                            dest_dir=tmp,
                            segments=16,
                            checksum_algo="sha256",
                            checksum_expected=expected_sha256,
                        )
                    )
                    rec = await engine.wait_for_download(dl_id)
                    _cur, peak = tracemalloc.get_traced_memory()
                finally:
                    tracemalloc.stop()
                    await engine.close()

                self.assertEqual(rec.status, DownloadStatus.COMPLETED)
                self.assertEqual(rec.downloaded_bytes, size)
                self.assertEqual(Path(rec.final_path).stat().st_size, size)
                # Engine + SQLite + 16 workers should stay well below 48 MB traced Python memory.
                self.assertLess(peak, 48 * 1024 * 1024)
        finally:
            await runner.cleanup()

    async def test_slow_server_and_midstream_drops_range_and_no_range(self) -> None:
        payload = os.urandom(384 * 1024 + 91)
        expected_sha = hashlib.sha256(payload).hexdigest()
        ranged_drop_done = False
        no_range_attempts = 0

        async def _serve_ranged_drop(request: web.Request) -> web.StreamResponse:
            nonlocal ranged_drop_done
            if request.method == "HEAD":
                return web.Response(
                    status=200,
                    headers={
                        "Accept-Ranges": "bytes",
                        "Content-Length": str(len(payload)),
                        "ETag": '"drop-test"',
                    },
                )
            range_hdr = request.headers.get("Range", "bytes=0-")
            start_s, end_s = range_hdr.removeprefix("bytes=").split("-", 1)
            start = int(start_s)
            end = min(int(end_s) if end_s else len(payload) - 1, len(payload) - 1)
            resp = web.StreamResponse(
                status=206,
                headers={
                    "Accept-Ranges": "bytes",
                    "ETag": '"drop-test"',
                    "Content-Range": f"bytes {start}-{end}/{len(payload)}",
                    "Content-Length": str(end - start + 1),
                },
            )
            await resp.prepare(request)
            mid = start + (end - start + 1) // 2
            await resp.write(payload[start:mid])
            await asyncio.sleep(0.03)
            if not ranged_drop_done and start == 0:
                ranged_drop_done = True
                # Force abrupt transport close mid-segment to simulate connection drop.
                if request.transport is not None:
                    request.transport.close()
                return resp
            await resp.write(payload[mid : end + 1])
            await resp.write_eof()
            return resp

        async def _serve_no_range_drop(request: web.Request) -> web.StreamResponse:
            nonlocal no_range_attempts
            if request.method == "HEAD":
                return web.Response(
                    status=200,
                    headers={"Content-Length": str(len(payload))},
                )
            no_range_attempts += 1
            resp = web.StreamResponse(
                status=200,
                headers={"Content-Length": str(len(payload))},
            )
            await resp.prepare(request)
            half = len(payload) // 2
            await resp.write(payload[:half])
            await asyncio.sleep(0.03)
            if no_range_attempts == 1:
                if request.transport is not None:
                    request.transport.close()
                return resp
            await resp.write(payload[half:])
            await resp.write_eof()
            return resp

        app = web.Application()
        app.router.add_route("*", "/drop-ranged.bin", _serve_ranged_drop)
        app.router.add_route("*", "/drop-norange.bin", _serve_no_range_drop)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

        try:
            with tempfile.TemporaryDirectory() as tmp:
                engine = DownloadEngine(db_path=Path(tmp) / "drops.db", backoff_base=0.02)
                await engine.start()
                try:
                    id1 = await engine.add_download(
                        DownloadRequest(
                            url=f"http://127.0.0.1:{port}/drop-ranged.bin",
                            dest_dir=tmp,
                            segments=4,
                            checksum_algo="sha256",
                            checksum_expected=expected_sha,
                        )
                    )
                    id2 = await engine.add_download(
                        DownloadRequest(
                            url=f"http://127.0.0.1:{port}/drop-norange.bin",
                            dest_dir=tmp,
                            segments=4,
                            checksum_algo="sha256",
                            checksum_expected=expected_sha,
                        )
                    )
                    r1 = await engine.wait_for_download(id1)
                    r2 = await engine.wait_for_download(id2)
                    self.assertEqual(r1.status, DownloadStatus.COMPLETED)
                    self.assertEqual(r2.status, DownloadStatus.COMPLETED)
                    self.assertTrue(ranged_drop_done)
                    self.assertGreaterEqual(no_range_attempts, 2)
                    self.assertEqual(Path(r1.final_path).read_bytes(), payload)
                    self.assertEqual(Path(r2.final_path).read_bytes(), payload)
                finally:
                    await engine.close()
        finally:
            await runner.cleanup()

    def test_collect_debug_info_and_release_files_exist(self) -> None:
        info = collect_debug_info(extra={"TestMode": "unit"})
        self.assertIn("VDM:", info)
        self.assertIn("TestMode: unit", info)
        self.assertIn("aiohttp:", info)

        root = Path(__file__).resolve().parents[2]
        expected_files = [
            "LICENSE",
            "CONTRIBUTING.md",
            "CHANGELOG.md",
            "README.md",
            "assets/vdm.svg",
            "assets/vdm.ico",
            "packaging/vdm.spec",
            "packaging/vdm.iss",
            ".github/workflows/release-windows.yml",
        ]
        for rel in expected_files:
            self.assertTrue((root / rel).exists(), f"Missing release artifact: {rel}")

        # Verify ICO magic header (00 00 01 00)
        ico_bytes = (root / "assets/vdm.ico").read_bytes()
        self.assertEqual(ico_bytes[:4], b"\x00\x00\x01\x00")


if __name__ == "__main__":
    unittest.main()
