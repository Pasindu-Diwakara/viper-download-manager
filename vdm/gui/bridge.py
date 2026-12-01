"""Thread-safe Qt <-> asyncio bridge hosting DownloadEngine, LocalBridgeServer, and Media tasks."""

from __future__ import annotations

import asyncio
import concurrent.futures
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Coroutine, TypeVar

from PySide6.QtCore import QObject, Signal

from vdm.core.engine import DownloadEngine, DownloadRequest
from vdm.core.events import ProgressEvent, StatusChangeEvent
from vdm.core.post_process import run_post_download_hook
from vdm.core.probe import RemoteFileInfo, build_request_headers
from vdm.db.models import DownloadRecord, DownloadStats, DownloadStatus, SegmentRecord
from vdm.gui.settings_store import AppSettings, load_app_settings, save_app_settings
from vdm.media.hls import download_hls_stream, parse_m3u8
from vdm.media.ytdlp_client import (
    MediaDownloadOptions,
    MediaFormatOption,
    MediaPlaylistItem,
    MediaProbeResult,
    download_media,
    is_ytdlp_available,
    probe_media,
)
from vdm.media.ytdlp_updater import check_ytdlp_update, update_ytdlp
from vdm.server.api import LocalBridgeServer
from vdm.utils.categories import classify_filename, classify_source_site
from vdm.utils.credentials import delete_site_login, list_site_logins, save_site_login
from vdm.utils.filename import filename_from_url, resolve_unique_path, sanitize_filename
from vdm.utils.paths import get_app_data_dir
from vdm.utils.updater import check_for_updates

T = TypeVar("T")


class EngineBridge(QObject):
    """Owns the background asyncio loop and relays engine events via Qt signals."""

    engine_ready = Signal(object)  # AppSettings
    bridge_ready = Signal(int, str)  # port, token
    extension_connected = Signal(float)  # unix timestamp of latest authenticated request
    downloads_loaded = Signal(list)  # list[DownloadRecord]
    download_added = Signal(object)  # DownloadRecord
    progress_received = Signal(object)  # ProgressEvent
    status_changed = Signal(object)  # StatusChangeEvent
    segments_loaded = Signal(str, list)  # download_id, list[SegmentRecord]
    probe_finished = Signal(str, object)  # request_tag, RemoteFileInfo
    probe_failed = Signal(str, str)  # request_tag, error_message
    media_probe_finished = Signal(str, object)  # request_tag, MediaProbeResult
    media_probe_failed = Signal(str, str)  # request_tag, error_message
    settings_saved = Signal(object)  # AppSettings
    site_logins_loaded = Signal(list)  # list[SiteLoginEntry]
    hook_completed = Signal(str, str, bool, str)  # dl_id, filename, ok, message
    update_check_finished = Signal(object)  # UpdateInfo
    update_check_failed = Signal(str)
    ytdlp_update_finished = Signal(bool, str, str)  # ok, message, new_version
    ytdlp_startup_check_result = Signal(str, str, bool)  # current, latest, available
    stats_updated = Signal(object)  # DownloadStats
    unlocked_themes_loaded = Signal(dict)  # dict[str, bool]
    themes_unlocked = Signal(list)  # list[str]
    error_occurred = Signal(str)

    def __init__(self, db_path: Path | str | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._db_path = db_path
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._engine: DownloadEngine | None = None
        self._server: LocalBridgeServer | None = None
        self._settings = AppSettings().normalized()
        self._bridge_port: int = 0
        self._bridge_token: str = ""
        self._ready_event = threading.Event()
        self._startup_error: BaseException | None = None
        self._media_cancels: dict[str, threading.Event] = {}
        self._stats: DownloadStats | None = None
        self._unlocked_themes: dict[str, bool] = {}
        self._last_extension_connected_at: float | None = None

    @property
    def last_extension_connected_at(self) -> float | None:
        """Return Unix timestamp of the most recent authenticated extension connection."""
        return self._last_extension_connected_at

    @property
    def current_stats(self) -> DownloadStats | None:
        """Return the most recently loaded/updated cumulative download stats."""
        return self._stats

    @property
    def unlocked_themes(self) -> dict[str, bool]:
        """Return a snapshot of `{theme_id: notified}` loaded from SQLite."""
        return dict(self._unlocked_themes)

    @property
    def current_settings(self) -> AppSettings:
        """Return the loaded application settings."""
        return self._settings

    @property
    def bridge_port(self) -> int:
        """Return the local extension bridge port."""
        return self._bridge_port

    @property
    def bridge_token(self) -> str:
        """Return the local extension bridge auth token."""
        return self._bridge_token

    def start(self) -> None:
        """Spawn the background asyncio thread and initialize DownloadEngine."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._startup_error = None
        self._ready_event.clear()
        self._thread = threading.Thread(
            target=self._thread_main,
            name="vdm-engine-loop",
            daemon=True,
        )
        self._thread.start()
        if not self._ready_event.wait(timeout=15.0):
            raise TimeoutError("Timed out waiting for VDM engine initialization.")
        if self._startup_error is not None:
            raise RuntimeError(f"Engine startup failed: {self._startup_error}") from self._startup_error

    def stop(self) -> None:
        """Gracefully close LocalBridgeServer + DownloadEngine and stop the asyncio thread."""
        if self._loop is None or self._engine is None:
            return
        for cancel_evt in self._media_cancels.values():
            cancel_evt.set()

        async def _shutdown() -> None:
            if self._server is not None:
                await self._server.stop()
                self._server = None
            if self._engine is not None:
                await self._engine.close()

        try:
            future = asyncio.run_coroutine_threadsafe(_shutdown(), self._loop)
            future.result(timeout=10.0)
        except Exception:
            pass
        if self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=5.0)
        self._loop = None
        self._engine = None

    def _thread_main(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop

        engine = DownloadEngine(db_path=self._db_path)
        engine.on_progress(self._on_engine_progress)
        engine.on_status_change(self._on_engine_status)
        self._engine = engine
        server = LocalBridgeServer(engine, on_extension_activity=self._on_extension_activity)
        self._server = server

        async def _boot() -> None:
            try:
                await engine.start()
                settings = await load_app_settings(engine.db)
                self._settings = settings
                self._apply_engine_settings(settings)
                bridge_cfg = await server.start()
                self._bridge_port = bridge_cfg.port
                self._bridge_token = bridge_cfg.token
                self.engine_ready.emit(settings)
                self.bridge_ready.emit(bridge_cfg.port, bridge_cfg.token)
                records = await engine.list_downloads()
                self.downloads_loaded.emit(records)
                await self._boot_sync_stats_and_unlocks()
                if settings.check_ytdlp_on_startup:
                    asyncio.create_task(self._startup_check_ytdlp(settings.proxy_url))
            except BaseException as exc:
                self._startup_error = exc
            finally:
                self._ready_event.set()

        loop.run_until_complete(_boot())
        if self._startup_error is not None:
            loop.close()
            return
        try:
            loop.run_forever()
        finally:
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()

    def _apply_engine_settings(self, settings: AppSettings) -> None:
        if self._engine is None:
            return
        self._settings = settings
        self._engine.set_global_speed_limit(settings.global_speed_limit_kbps * 1024)
        self._engine.set_max_concurrent_downloads(settings.max_concurrent_downloads)
        self._engine.set_proxy_url(settings.proxy_url)

    def _on_engine_progress(self, event: ProgressEvent) -> None:
        self.progress_received.emit(event)

    def _on_extension_activity(self, timestamp: float, _origin: str) -> None:
        self._last_extension_connected_at = timestamp
        self.extension_connected.emit(timestamp)

    def _on_engine_status(self, event: StatusChangeEvent) -> None:
        self.status_changed.emit(event)
        if self._engine is not None and self._loop is not None:
            asyncio.run_coroutine_threadsafe(
                self._handle_status_followup(event),
                self._loop,
            )

    async def _handle_status_followup(self, event: StatusChangeEvent) -> None:
        if self._engine is None:
            return
        rec = await self._engine.get_download(event.download_id)
        if rec is not None:
            self.download_added.emit(rec)
            if event.new_status == DownloadStatus.COMPLETED:
                await self._sync_stats_and_unlocks()
                await self._maybe_run_virus_hook(rec)

    async def _boot_sync_stats_and_unlocks(self) -> None:
        if self._engine is None:
            return
        from vdm.gui.themes.manager import ThemeManager

        stats = await self._engine.db.get_download_stats()
        unlocked_map = await self._engine.db.list_unlocked_themes()
        mgr = ThemeManager.instance()
        mgr.set_unlocked_themes(unlocked_map.keys())
        newly = mgr.set_stats(stats)
        for tid in newly:
            await self._engine.db.unlock_theme(tid, notified=True)
            unlocked_map[tid] = True
        self._stats = stats
        self._unlocked_themes = dict(unlocked_map)
        self.stats_updated.emit(stats)
        self.unlocked_themes_loaded.emit(unlocked_map)

    async def _sync_stats_and_unlocks(self) -> None:
        if self._engine is None:
            return
        from vdm.gui.themes.manager import ThemeManager

        stats = await self._engine.db.get_download_stats()
        existing = await self._engine.db.list_unlocked_themes()
        mgr = ThemeManager.instance()
        mgr.set_unlocked_themes(existing.keys())
        newly = mgr.set_stats(stats)
        truly_new: list[str] = []
        for tid in newly:
            if await self._engine.db.unlock_theme(tid, notified=False):
                truly_new.append(tid)
                existing[tid] = False
        self._stats = stats
        self._unlocked_themes = dict(existing)
        self.stats_updated.emit(stats)
        if truly_new:
            self.themes_unlocked.emit(truly_new)

    def mark_theme_notified(self, theme_id: str) -> None:
        """Persist that a theme-unlock notification was shown so it won't repeat."""
        if self._engine is None:
            return
        self._unlocked_themes[theme_id] = True
        self._submit(self._engine.db.mark_theme_notified(theme_id), "Failed to mark theme notified")

    async def _maybe_run_virus_hook(self, rec: DownloadRecord) -> None:
        if not self._settings.virus_scan_enabled or not self._settings.virus_scan_command:
            return
        final_path = Path(rec.final_path)
        if not final_path.exists():
            return
        try:
            res = await run_post_download_hook(self._settings.virus_scan_command, final_path)
            msg = res.output or (
                "Scan clean (exit 0)." if res.ok else f"Scanner exited with code {res.exit_code}."
            )
            self.hook_completed.emit(rec.id, rec.filename, res.ok, msg)
        except Exception as exc:
            self.hook_completed.emit(rec.id, rec.filename, False, f"Hook error: {exc}")

    def _submit(
        self,
        coro: Coroutine[Any, Any, T],
        on_error_prefix: str = "Operation failed",
    ) -> concurrent.futures.Future[T] | None:
        if self._loop is None or not self._loop.is_running():
            return None
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)

        def _done(fut: concurrent.futures.Future[T]) -> None:
            if fut.cancelled():
                return
            exc = fut.exception()
            if exc is not None:
                self.error_occurred.emit(f"{on_error_prefix}: {exc}")

        future.add_done_callback(_done)
        return future

    # ------------------------------------------------------------------
    # GUI -> Engine Commands (Non-blocking)
    # ------------------------------------------------------------------

    def refresh_downloads(self) -> None:
        """Reload all download rows from SQLite."""
        if self._engine is None:
            return

        async def _task() -> None:
            assert self._engine is not None
            records = await self._engine.list_downloads()
            self.downloads_loaded.emit(records)

        self._submit(_task(), "Failed to load downloads")

    def probe_url(
        self,
        request_tag: str,
        url: str,
        headers: dict[str, str] | None = None,
        cookies: str | None = None,
        user_agent: str | None = None,
        referer: str | None = None,
        auth_user: str | None = None,
        auth_pass: str | None = None,
    ) -> None:
        """Probe URL metadata asynchronously and emit `probe_finished` / `probe_failed`."""
        if self._engine is None:
            return

        async def _task() -> None:
            assert self._engine is not None
            try:
                info: RemoteFileInfo = await self._engine.probe(
                    url=url,
                    headers=headers,
                    cookies=cookies,
                    user_agent=user_agent,
                    referer=referer,
                    auth_user=auth_user,
                    auth_pass=auth_pass,
                )
                self.probe_finished.emit(request_tag, info)
            except Exception as exc:
                self.probe_failed.emit(request_tag, str(exc))

        self._submit(_task(), "Probe failed")

    def probe_media_url(
        self,
        request_tag: str,
        url: str,
        cookies_browser: str | None = None,
    ) -> None:
        """Probe HLS (.m3u8) or yt-dlp video/playlist URL for available qualities."""
        if self._engine is None:
            return

        async def _task() -> None:
            assert self._engine is not None
            try:
                if ".m3u8" in url.lower().split("?", 1)[0]:
                    session, http_proxy = await self._engine._get_session_and_proxy()
                    headers = build_request_headers()
                    async with session.get(url, headers=headers, proxy=http_proxy) as resp:
                        text = await resp.text()
                    playlist = parse_m3u8(text, url)
                    formats: list[MediaFormatOption] = []
                    if playlist.is_master and playlist.variants:
                        for idx, var in enumerate(playlist.variants):
                            formats.append(
                                MediaFormatOption(
                                    format_spec=f"hls:{idx}",
                                    label=f"HLS {var.label}",
                                    ext="mp4",
                                )
                            )
                    else:
                        formats.append(
                            MediaFormatOption(
                                format_spec="hls:0",
                                label=f"HLS Stream ({len(playlist.segments)} segments)",
                                ext="mp4",
                            )
                        )
                    title = Path(filename_from_url(url)).stem or "hls_stream"
                    result = MediaProbeResult(
                        url=url,
                        title=title,
                        platform="HLS Stream (.m3u8)",
                        is_playlist=False,
                        entries=[MediaPlaylistItem(title=title, url=url)],
                        formats=formats,
                    )
                    self.media_probe_finished.emit(request_tag, result)
                    return

                if not is_ytdlp_available():
                    raise RuntimeError("yt-dlp is not installed.")
                result = await probe_media(
                    url,
                    proxy_url=self._engine.proxy_url,
                    cookies_browser=cookies_browser,
                )
                self.media_probe_finished.emit(request_tag, result)
            except Exception as exc:
                self.media_probe_failed.emit(request_tag, str(exc))

        self._submit(_task(), "Media probe failed")

    def add_media_download(self, options: MediaDownloadOptions) -> None:
        """Download an HLS `.m3u8` stream or yt-dlp media item off the GUI thread."""
        if self._engine is None:
            return

        async def _task() -> None:
            assert self._engine is not None
            dl_id = uuid.uuid4().hex
            dest = Path(options.dest_dir)
            dest.mkdir(parents=True, exist_ok=True)
            ext = options.audio_format if options.audio_only else options.container
            safe_stem = sanitize_filename(options.title or "media")
            if not safe_stem.lower().endswith(f".{ext}"):
                target_name = f"{safe_stem}.{ext}"
            else:
                target_name = safe_stem
            final_path = resolve_unique_path(dest, target_name)

            thumb_path_str = ""
            if options.thumbnail_bytes:
                try:
                    thumb_dir = get_app_data_dir(create=True) / "thumbnails"
                    thumb_dir.mkdir(parents=True, exist_ok=True)
                    thumb_file = thumb_dir / f"{dl_id}.jpg"
                    thumb_file.write_bytes(options.thumbnail_bytes)
                    thumb_path_str = str(thumb_file)
                except OSError:
                    thumb_path_str = ""

            now = time.time()
            rec = DownloadRecord(
                id=dl_id,
                url=options.url,
                dest_dir=str(dest),
                filename=final_path.name,
                part_path=str(final_path) + ".part",
                final_path=str(final_path),
                category="Music" if options.audio_only else "Video",
                status=DownloadStatus.DOWNLOADING,
                num_segments=1,
                created_at=now,
                updated_at=now,
                source_site=classify_source_site(options.url),
                media_quality=options.quality_label,
                thumbnail_path=thumb_path_str,
            )
            await self._engine.db.upsert_download(rec)
            self.download_added.emit(rec)
            self.status_changed.emit(
                StatusChangeEvent(dl_id, DownloadStatus.QUEUED, DownloadStatus.DOWNLOADING)
            )

            cancel_flag = threading.Event()
            self._media_cancels[dl_id] = cancel_flag

            try:
                if options.format_spec.startswith("hls:") or ".m3u8" in options.url.lower().split("?", 1)[0]:
                    variant_idx = 0
                    if options.format_spec.startswith("hls:"):
                        try:
                            variant_idx = int(options.format_spec.split(":", 1)[1])
                        except ValueError:
                            variant_idx = 0
                    session, http_proxy = await self._engine._get_session_and_proxy()

                    def _hls_progress(done_segs: int, total_segs: int, total_bytes: int, speed_bps: float) -> None:
                        est_total = (
                            int((total_bytes / done_segs) * total_segs)
                            if done_segs > 0
                            else None
                        )
                        eta = (
                            ((total_segs - done_segs) * (total_bytes / done_segs)) / speed_bps
                            if done_segs > 0 and speed_bps > 0
                            else None
                        )
                        rec.downloaded_bytes = total_bytes
                        rec.total_size = est_total
                        self.progress_received.emit(
                            ProgressEvent(
                                download_id=dl_id,
                                filename=rec.filename,
                                status=DownloadStatus.DOWNLOADING,
                                downloaded_bytes=total_bytes,
                                total_size=est_total,
                                speed_bps=speed_bps,
                                eta_seconds=eta,
                                active_connections=1,
                                phase="Downloading" if done_segs < total_segs else "Merging",
                            )
                        )

                    out_file = await download_hls_stream(
                        session=session,
                        playlist_url=options.url,
                        dest_path=final_path,
                        headers=build_request_headers(),
                        proxy=http_proxy,
                        variant_index=variant_idx,
                        on_progress=_hls_progress,
                        cancel_event=None,
                    )
                else:
                    loop = asyncio.get_running_loop()
                    last_emit_ts = 0.0
                    last_phase = ""

                    def _ytdlp_hook(d: dict[str, Any]) -> None:
                        nonlocal last_emit_ts, last_phase
                        phase = str(d.get("vdm_phase") or "Downloading")
                        status = d.get("status")
                        if status == "postprocessing":
                            last_phase = phase
                            last_emit_ts = time.monotonic()
                            ev = ProgressEvent(
                                download_id=dl_id,
                                filename=rec.filename,
                                status=DownloadStatus.DOWNLOADING,
                                downloaded_bytes=rec.downloaded_bytes,
                                total_size=rec.total_size or rec.downloaded_bytes,
                                speed_bps=0.0,
                                eta_seconds=0.0,
                                active_connections=0,
                                phase=phase,
                            )
                            loop.call_soon_threadsafe(self.progress_received.emit, ev)
                            return

                        if status != "downloading":
                            return
                        now_mono = time.monotonic()
                        if phase == last_phase and (now_mono - last_emit_ts) < 0.1:
                            return
                        last_emit_ts = now_mono
                        last_phase = phase
                        dl_bytes = int(d.get("downloaded_bytes") or 0)
                        tot = d.get("total_bytes") or d.get("total_bytes_estimate")
                        tot_int = int(tot) if tot else None
                        spd = float(d.get("speed") or 0.0)
                        eta = float(d["eta"]) if d.get("eta") is not None else None
                        rec.downloaded_bytes = dl_bytes
                        rec.total_size = tot_int
                        ev = ProgressEvent(
                            download_id=dl_id,
                            filename=rec.filename,
                            status=DownloadStatus.DOWNLOADING,
                            downloaded_bytes=dl_bytes,
                            total_size=tot_int,
                            speed_bps=spd,
                            eta_seconds=eta,
                            active_connections=1,
                            phase=phase,
                        )
                        loop.call_soon_threadsafe(self.progress_received.emit, ev)

                    run_options = MediaDownloadOptions(
                        url=options.url,
                        title=options.title,
                        dest_dir=dest,
                        format_spec=options.format_spec,
                        container=options.container,
                        audio_only=options.audio_only,
                        audio_format=options.audio_format,
                        audio_bitrate=options.audio_bitrate,
                        download_subtitles=options.download_subtitles,
                        subtitle_lang=options.subtitle_lang,
                        embed_thumbnail=options.embed_thumbnail,
                        embed_metadata=options.embed_metadata,
                        cookies_browser=options.cookies_browser,
                        proxy_url=options.proxy_url or self._engine.proxy_url,
                        needs_audio_merge=options.needs_audio_merge,
                    )
                    out_file = await download_media(
                        options=run_options,
                        progress_hook=_ytdlp_hook,
                        cancel_flag=cancel_flag,
                    )

                actual_size = out_file.stat().st_size if out_file.exists() else rec.downloaded_bytes
                rec.filename = out_file.name
                rec.final_path = str(out_file)
                rec.category = classify_filename(out_file.name)
                rec.downloaded_bytes = actual_size
                rec.total_size = actual_size
                rec.status = DownloadStatus.COMPLETED
                rec.completed_at = time.time()
                rec.updated_at = rec.completed_at
                await self._engine.db.upsert_download(rec)
                day_str = datetime.fromtimestamp(rec.completed_at).strftime("%Y-%m-%d")
                await self._engine.db.record_download_completed(
                    rec.id,
                    bytes_count=actual_size,
                    is_video=(rec.category == "Video"),
                    is_media=True,
                    day_str=day_str,
                )
                self.download_added.emit(rec)
                self.status_changed.emit(
                    StatusChangeEvent(dl_id, DownloadStatus.DOWNLOADING, DownloadStatus.COMPLETED)
                )
                await self._sync_stats_and_unlocks()
                await self._maybe_run_virus_hook(rec)
            except Exception as exc:
                rec.status = DownloadStatus.FAILED
                rec.error_message = str(exc)
                rec.updated_at = time.time()
                await self._engine.db.upsert_download(rec)
                self.download_added.emit(rec)
                self.status_changed.emit(
                    StatusChangeEvent(
                        dl_id,
                        DownloadStatus.DOWNLOADING,
                        DownloadStatus.FAILED,
                        error_message=str(exc),
                    )
                )
            finally:
                self._media_cancels.pop(dl_id, None)

        self._submit(_task(), "Media download failed")

    def add_download(self, request: DownloadRequest, start_immediately: bool = True) -> None:
        """Add a new download and emit `download_added`."""
        if self._engine is None:
            return

        async def _task() -> None:
            assert self._engine is not None
            dl_id = await self._engine.add_download(request, start_immediately=start_immediately)
            rec = await self._engine.get_download(dl_id)
            if rec is not None:
                self.download_added.emit(rec)

        self._submit(_task(), "Failed to add download")

    def add_batch_downloads(
        self,
        requests: list[DownloadRequest],
        start_immediately: bool = True,
    ) -> None:
        """Add a batch of downloads sequentially into SQLite & engine."""
        if self._engine is None or not requests:
            return

        async def _task() -> None:
            assert self._engine is not None
            for req in requests:
                dl_id = await self._engine.add_download(req, start_immediately=start_immediately)
                rec = await self._engine.get_download(dl_id)
                if rec is not None:
                    self.download_added.emit(rec)

        self._submit(_task(), "Failed to add batch downloads")

    def resume_download(self, download_id: str) -> None:
        """Start or resume a download."""
        if self._engine is None:
            return

        async def _task() -> None:
            assert self._engine is not None
            await self._engine.resume_download(download_id)
            await self._sync_stats_and_unlocks()

        self._submit(_task(), "Failed to resume download")

    def pause_download(self, download_id: str) -> None:
        """Pause a running or queued download."""
        if self._engine is None:
            return
        self._submit(self._engine.pause_download(download_id), "Failed to pause download")

    def pause_all(self) -> None:
        """Pause all active and queued downloads."""
        if self._engine is None:
            return

        async def _task() -> None:
            assert self._engine is not None
            await self._engine.pause_all()
            records = await self._engine.list_downloads()
            self.downloads_loaded.emit(records)

        self._submit(_task(), "Failed to pause all downloads")

    def start_queue(self) -> None:
        """Start all queued downloads up to concurrency limit."""
        if self._engine is None:
            return
        self._submit(self._engine.start_queued_downloads(), "Failed to start queue")

    def delete_download(self, download_id: str, delete_file: bool = False) -> None:
        """Delete a download entry (and optionally its local file)."""
        if self._engine is None:
            return
        cancel_evt = self._media_cancels.get(download_id)
        if cancel_evt is not None:
            cancel_evt.set()

        async def _task() -> None:
            assert self._engine is not None
            await self._engine.delete_download(download_id, delete_file=delete_file)
            records = await self._engine.list_downloads()
            self.downloads_loaded.emit(records)

        self._submit(_task(), "Failed to delete download")

    def request_segments(self, download_id: str) -> None:
        """Load segments for a download and emit `segments_loaded`."""
        if self._engine is None:
            return

        async def _task() -> None:
            assert self._engine is not None
            segs: list[SegmentRecord] = await self._engine.get_segments(download_id)
            self.segments_loaded.emit(download_id, segs)

        self._submit(_task(), "Failed to load segments")

    def save_settings(self, settings: AppSettings) -> None:
        """Persist settings to SQLite and apply runtime limits immediately."""
        if self._engine is None:
            return

        async def _task() -> None:
            assert self._engine is not None
            saved = await save_app_settings(self._engine.db, settings)
            self._apply_engine_settings(saved)
            self.settings_saved.emit(saved)

        self._submit(_task(), "Failed to save settings")

    def regenerate_bridge_token(self) -> None:
        """Rotate the extension bridge auth token and notify the GUI."""
        if self._server is None:
            return

        async def _task() -> None:
            assert self._server is not None
            new_token = await self._server.regenerate_token()
            self._bridge_token = new_token
            self.bridge_ready.emit(self._bridge_port, new_token)

        self._submit(_task(), "Failed to regenerate extension token")

    def load_site_logins(self) -> None:
        """Load saved site login metadata (domains & usernames)."""
        if self._engine is None:
            return

        async def _task() -> None:
            assert self._engine is not None
            entries = await list_site_logins(self._engine.db)
            self.site_logins_loaded.emit(entries)

        self._submit(_task(), "Failed to load site logins")

    def save_site_login(self, domain: str, username: str, password: str) -> None:
        """Save a site login into the OS keyring and refresh list."""
        if self._engine is None:
            return

        async def _task() -> None:
            assert self._engine is not None
            await save_site_login(self._engine.db, domain, username, password)
            entries = await list_site_logins(self._engine.db)
            self.site_logins_loaded.emit(entries)

        self._submit(_task(), "Failed to save site login")

    def delete_site_login(self, domain: str, username: str) -> None:
        """Delete a site login from OS keyring and refresh list."""
        if self._engine is None:
            return

        async def _task() -> None:
            assert self._engine is not None
            await delete_site_login(self._engine.db, domain, username)
            entries = await list_site_logins(self._engine.db)
            self.site_logins_loaded.emit(entries)

        self._submit(_task(), "Failed to delete site login")

    def check_for_updates(self, repo: str | None = None) -> None:
        """Check GitHub Releases API asynchronously for a newer VDM release."""
        if self._engine is None:
            return
        target_repo = (repo or self._settings.github_repo).strip()

        async def _task() -> None:
            assert self._engine is not None
            try:
                info = await check_for_updates(
                    repo=target_repo,
                    proxy_url=self._engine.proxy_url,
                )
                self.update_check_finished.emit(info)
            except Exception as exc:
                self.update_check_failed.emit(str(exc))

        self._submit(_task(), "Update check failed")

    async def _startup_check_ytdlp(self, proxy_url: str) -> None:
        try:
            current, latest, available = await check_ytdlp_update(proxy_url=proxy_url or None)
            self.ytdlp_startup_check_result.emit(current or "", latest, available)
        except Exception:
            pass

    def update_ytdlp_async(self) -> None:
        """Update yt-dlp in the background and emit `ytdlp_update_finished`."""
        if self._engine is None:
            return

        async def _task() -> None:
            assert self._engine is not None
            try:
                ok, msg, new_ver = await update_ytdlp(proxy_url=self._engine.proxy_url)
                self.ytdlp_update_finished.emit(ok, msg, new_ver or "")
            except Exception as exc:
                self.ytdlp_update_finished.emit(False, f"yt-dlp update failed: {exc}", "")

        self._submit(_task(), "yt-dlp update failed")
