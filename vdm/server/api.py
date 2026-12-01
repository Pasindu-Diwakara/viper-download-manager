"""Local 127.0.0.1 HTTP API server for VDM browser extension communication."""

from __future__ import annotations

import hmac
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from aiohttp import web

from vdm import __app_name__, __version__
from vdm.core.engine import DownloadEngine, DownloadRequest
from vdm.db.models import DownloadStatus
from vdm.gui.settings_store import load_app_settings
from vdm.server.config import (
    BridgeConfig,
    load_or_create_bridge_config,
    regenerate_bridge_token,
    save_bridge_port,
)
from vdm.utils.logging import get_logger

logger = get_logger("vdm.server.api")

_ALLOWED_ORIGIN_SCHEMES = {
    "chrome-extension",
    "moz-extension",
    "extension",
    "safari-web-extension",
}


def is_allowed_origin(origin: str | None) -> bool:
    """Return True if the request Origin is absent or from a browser extension / loopback."""
    if not origin:
        return True
    parsed = urlparse(origin)
    if parsed.scheme in _ALLOWED_ORIGIN_SCHEMES:
        return True
    if parsed.scheme in ("http", "https") and parsed.hostname in ("127.0.0.1", "localhost", "::1"):
        return True
    return False


class LocalBridgeServer:
    """Loopback-only aiohttp HTTP server authenticated with a random token."""

    def __init__(
        self,
        engine: DownloadEngine,
        preferred_port: int | None = None,
        token: str | None = None,
        default_dest_dir: Path | str | None = None,
        on_extension_activity: Callable[[float, str], None] | None = None,
    ) -> None:
        self.engine = engine
        self._preferred_port = preferred_port
        self._default_dest_dir = Path(default_dest_dir) if default_dest_dir else None
        self._on_extension_activity = on_extension_activity
        self._config = BridgeConfig(host="127.0.0.1", port=preferred_port or 0, token=token or "")
        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None
        self._bound_port: int = 0
        self._last_extension_seen: float | None = None

    @property
    def last_extension_seen(self) -> float | None:
        """Return Unix timestamp of the latest authenticated bridge request, or None."""
        return self._last_extension_seen

    @property
    def port(self) -> int:
        """Return the currently bound 127.0.0.1 port."""
        return self._bound_port

    @property
    def token(self) -> str:
        """Return the current shared auth token."""
        return self._config.token

    @property
    def base_url(self) -> str:
        """Return the local HTTP base URL."""
        return f"http://127.0.0.1:{self._bound_port}"

    async def start(self) -> BridgeConfig:
        """Load/generate config and bind the HTTP server strictly on 127.0.0.1."""
        if self._runner is not None:
            return self._config

        loaded = await load_or_create_bridge_config(self.engine.db)
        if self._preferred_port is not None:
            loaded.port = self._preferred_port
        if self._config.token:
            loaded.token = self._config.token
        self._config = loaded

        app = web.Application(middlewares=[self._security_middleware])
        app.router.add_route("OPTIONS", "/{tail:.*}", self._handle_options)
        app.router.add_post("/add", self._handle_add)
        app.router.add_post("/add-batch", self._handle_add_batch)
        app.router.add_get("/status", self._handle_status)

        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()

        try:
            self._site = web.TCPSite(self._runner, "127.0.0.1", self._config.port)
            await self._site.start()
        except OSError:
            # Stored port may be occupied by another process; fall back to ephemeral random port.
            self._site = web.TCPSite(self._runner, "127.0.0.1", 0)
            await self._site.start()

        sockets = self._site._server.sockets  # type: ignore[union-attr]
        self._bound_port = int(sockets[0].getsockname()[1])
        if self._bound_port != self._config.port:
            self._config.port = self._bound_port
            if self._preferred_port is None:
                await save_bridge_port(self.engine.db, self._bound_port)

        logger.info("Local extension bridge listening on http://127.0.0.1:%d", self._bound_port)
        return self._config

    async def stop(self) -> None:
        """Shut down the local HTTP bridge server cleanly."""
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
            self._site = None
            self._bound_port = 0

    async def regenerate_token(self) -> str:
        """Rotate the auth token in SQLite and memory."""
        new_token = await regenerate_bridge_token(self.engine.db)
        self._config.token = new_token
        return new_token

    @web.middleware
    async def _security_middleware(
        self,
        request: web.Request,
        handler: Any,
    ) -> web.StreamResponse:
        # 1. Verify TCP peer is loopback.
        if request.remote not in ("127.0.0.1", "::1", None):
            return web.json_response({"ok": False, "error": "Non-local client rejected"}, status=403)

        # 2. Verify Origin header (reject arbitrary web origins).
        origin = request.headers.get("Origin")
        if not is_allowed_origin(origin):
            return web.json_response({"ok": False, "error": "Non-local origin rejected"}, status=403)

        # Preflight OPTIONS does not carry custom auth headers yet, only origin check.
        if request.method == "OPTIONS":
            resp = await handler(request)
            self._attach_cors_headers(resp, origin)
            return resp

        # 3. Verify shared auth token using constant-time comparison.
        supplied = request.headers.get("X-VDM-Token", "")
        if not supplied:
            auth_hdr = request.headers.get("Authorization", "")
            if auth_hdr.lower().startswith("bearer "):
                supplied = auth_hdr[7:].strip()

        if not self._config.token or not hmac.compare_digest(supplied, self._config.token):
            resp = web.json_response({"ok": False, "error": "Invalid or missing auth token"}, status=401)
            self._attach_cors_headers(resp, origin)
            return resp

        self._last_extension_seen = time.time()
        if self._on_extension_activity is not None:
            try:
                self._on_extension_activity(self._last_extension_seen, origin or "local")
            except Exception:
                pass

        resp = await handler(request)
        self._attach_cors_headers(resp, origin)
        return resp

    @staticmethod
    def _attach_cors_headers(resp: web.StreamResponse, origin: str | None) -> None:
        if origin and is_allowed_origin(origin):
            resp.headers["Access-Control-Allow-Origin"] = origin
            resp.headers["Vary"] = "Origin"
            resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            resp.headers["Access-Control-Allow-Headers"] = "Content-Type, X-VDM-Token, Authorization"

    async def _handle_options(self, _request: web.Request) -> web.Response:
        return web.Response(status=204)

    async def _resolve_dest_dir(self) -> Path:
        if self._default_dest_dir is not None:
            return self._default_dest_dir
        settings = await load_app_settings(self.engine.db)
        return Path(settings.default_download_dir)

    def _parse_download_payload(
        self,
        data: dict[str, Any],
        default_dest_dir: Path,
    ) -> DownloadRequest:
        url = str(data.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            raise ValueError("Field 'url' must start with http:// or https://")

        filename = data.get("filename")
        referer = data.get("referer")
        cookies = data.get("cookies")
        user_agent = data.get("user_agent") or data.get("user-agent")
        raw_headers = data.get("headers")

        headers: dict[str, str] | None = None
        if isinstance(raw_headers, dict):
            headers = {str(k): str(v) for k, v in raw_headers.items()}

        segments = data.get("segments")
        seg_count = int(segments) if isinstance(segments, int) and segments > 0 else 8

        return DownloadRequest(
            url=url,
            dest_dir=default_dest_dir,
            filename=str(filename).strip() if filename else None,
            referer=str(referer).strip() if referer else None,
            cookies=cookies if isinstance(cookies, (str, dict)) else None,
            user_agent=str(user_agent).strip() if user_agent else None,
            headers=headers,
            segments=seg_count,
        )

    async def _handle_add(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("JSON body must be an object")
            dest_dir = await self._resolve_dest_dir()
            dl_req = self._parse_download_payload(body, dest_dir)
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

        start_now = bool(body.get("start_now", True))
        download_id = await self.engine.add_download(dl_req, start_immediately=start_now)
        rec = await self.engine.get_download(download_id)
        return web.json_response(
            {
                "ok": True,
                "download_id": download_id,
                "filename": rec.filename if rec else (dl_req.filename or "download"),
                "status": rec.status.value if rec else "queued",
            },
            status=201,
        )

    async def _handle_add_batch(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
            items = body.get("items") if isinstance(body, dict) else None
            if not isinstance(items, list) or not items:
                raise ValueError("Field 'items' must be a non-empty list")
            dest_dir = await self._resolve_dest_dir()
            requests = [
                self._parse_download_payload(item, dest_dir)
                for item in items
                if isinstance(item, dict)
            ]
            if not requests:
                raise ValueError("No valid download items provided")
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

        start_now = bool(body.get("start_now", True))
        ids: list[str] = []
        for dl_req in requests:
            dl_id = await self.engine.add_download(dl_req, start_immediately=start_now)
            ids.append(dl_id)

        return web.json_response({"ok": True, "download_ids": ids, "count": len(ids)}, status=201)

    async def _handle_status(self, _request: web.Request) -> web.Response:
        records = await self.engine.list_downloads()
        active_count = sum(
            1 for r in records if r.status in (DownloadStatus.DOWNLOADING, DownloadStatus.PROBING)
        )
        queued_count = sum(1 for r in records if r.status == DownloadStatus.QUEUED)
        completed_count = sum(1 for r in records if r.status == DownloadStatus.COMPLETED)

        recent = [
            {
                "id": r.id,
                "filename": r.filename,
                "status": r.status.value,
                "downloaded_bytes": r.downloaded_bytes,
                "total_size": r.total_size,
            }
            for r in records[:10]
        ]

        return web.json_response(
            {
                "ok": True,
                "app": __app_name__,
                "version": __version__,
                "port": self._bound_port,
                "active_count": active_count,
                "queued_count": queued_count,
                "completed_count": completed_count,
                "total_count": len(records),
                "recent": recent,
            }
        )
