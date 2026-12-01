"""Segmented async download engine with persistence, dynamic splitting, and retries."""

from __future__ import annotations

import asyncio
import contextlib
import json
import random
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Mapping

import aiohttp

from vdm.core.checksum import SUPPORTED_ALGORITHMS, verify_file_checksum
from vdm.core.events import (
    EventBus,
    ProgressCallback,
    ProgressEvent,
    SegmentSnapshot,
    StatusCallback,
    StatusChangeEvent,
)
from vdm.core.exceptions import (
    DiskFullError,
    DownloadCancelledError,
    HttpStatusError,
    IntegrityError,
    ProbeError,
)
from vdm.core.file_writer import PartFileWriter
from vdm.core.probe import (
    RemoteFileInfo,
    build_request_headers,
    encode_basic_auth_header,
    parse_retry_after,
    probe_url,
)
from vdm.core.segments import (
    DEFAULT_SEGMENTS,
    build_initial_segments,
    can_resume_download,
    clamp_segments,
    try_split_largest_segment,
)
from vdm.core.speed_limiter import CompositeSpeedLimiter, TokenBucketLimiter
from vdm.db.models import DownloadRecord, DownloadStatus, SegmentRecord, SegmentStatus
from vdm.db.repository import Database
from vdm.utils.categories import classify_filename, classify_source_site
from vdm.utils.credentials import get_credentials_for_url
from vdm.utils.filename import resolve_unique_path, sanitize_filename
from vdm.utils.logging import get_logger
from vdm.utils.paths import get_default_db_path, get_default_downloads_dir

logger = get_logger("vdm.core.engine")

CHUNK_SIZE = 128 * 1024
MAX_RETRIES_PER_SEGMENT = 5
BACKOFF_BASE_SECONDS = 0.5
PERSIST_INTERVAL_SECONDS = 1.0
PROGRESS_INTERVAL_SECONDS = 0.25


@dataclass(slots=True)
class DownloadRequest:
    """User/API parameters describing a new download."""

    url: str
    dest_dir: Path | str | None = None
    filename: str | None = None
    segments: int = DEFAULT_SEGMENTS
    headers: dict[str, str] | None = None
    cookies: dict[str, str] | str | None = None
    user_agent: str | None = None
    referer: str | None = None
    auth_user: str | None = None
    auth_pass: str | None = None
    speed_limit_bps: int = 0
    checksum_algo: str | None = None
    checksum_expected: str | None = None


@dataclass(slots=True)
class _ActiveJob:
    """In-memory runtime state for an actively executing download."""

    download_id: str
    task: asyncio.Task[None] | None = None
    limiter: TokenBucketLimiter = field(default_factory=TokenBucketLimiter)
    pause_requested: bool = False
    cancel_requested: bool = False
    delete_part_on_cancel: bool = False
    worker_tasks: set[asyncio.Task[None]] = field(default_factory=set)
    active_connections: int = 0
    speed_samples: list[tuple[float, int]] = field(default_factory=list)


class DownloadEngine:
    """High-speed segmented download manager engine running on asyncio."""

    def __init__(
        self,
        db_path: Path | str | None = None,
        global_speed_limit_bps: int = 0,
        max_concurrent_downloads: int = 4,
        proxy_url: str | None = None,
        max_retries: int = MAX_RETRIES_PER_SEGMENT,
        min_segment_size: int = 1024,
        min_split_remaining: int = 64 * 1024,
        backoff_base: float = BACKOFF_BASE_SECONDS,
    ) -> None:
        self.db = Database(db_path or get_default_db_path())
        self.events = EventBus()
        self.global_limiter = TokenBucketLimiter(global_speed_limit_bps)
        self.max_concurrent_downloads = max(1, int(max_concurrent_downloads))
        self.proxy_url = proxy_url.strip() if proxy_url else None
        self.max_retries = max(0, max_retries)
        self.min_segment_size = max(1, min_segment_size)
        self.min_split_remaining = max(1024, min_split_remaining)
        self.backoff_base = max(0.01, backoff_base)

        self._session: aiohttp.ClientSession | None = None
        self._socks_session: aiohttp.ClientSession | None = None
        self._socks_proxy_url: str | None = None
        self._jobs: dict[str, _ActiveJob] = {}
        self._pending_start_queue: list[str] = []
        self._started = False

    def on_progress(self, callback: ProgressCallback) -> None:
        """Register a progress callback."""
        self.events.on_progress(callback)

    def on_status_change(self, callback: StatusCallback) -> None:
        """Register a status change callback."""
        self.events.on_status_change(callback)

    async def start(self) -> None:
        """Initialize the database and HTTP client session."""
        if self._started:
            return
        await self.db.initialize()
        try:
            connector = aiohttp.TCPConnector(
                limit=128,
                limit_per_host=32,
                resolver=aiohttp.ThreadedResolver(),
                enable_cleanup_closed=True,
            )
            self._session = aiohttp.ClientSession(connector=connector)
            self._started = True
        except BaseException:
            await self.db.close()
            raise

    async def close(self) -> None:
        """Pause any active downloads gracefully and release all resources."""
        active_ids = list(self._jobs.keys())
        for download_id in active_ids:
            await self.pause_download(download_id)

        if self._socks_session is not None:
            await self._socks_session.close()
            self._socks_session = None
            self._socks_proxy_url = None

        if self._session is not None:
            await self._session.close()
            self._session = None

        await self.db.close()
        self._started = False

    def _require_session(self) -> aiohttp.ClientSession:
        if self._session is None:
            raise RuntimeError("DownloadEngine is not started. Call await engine.start() first.")
        return self._session

    async def _get_session_and_proxy(self) -> tuple[aiohttp.ClientSession, str | None]:
        """Return `(ClientSession, http_proxy)` supporting both HTTP and SOCKS5 proxies."""
        proxy = self.proxy_url
        if not proxy:
            return self._require_session(), None

        lower = proxy.lower()
        if lower.startswith(("socks4://", "socks5://", "socks5h://")):
            if self._socks_session is None or self._socks_proxy_url != proxy:
                if self._socks_session is not None:
                    await self._socks_session.close()
                from aiohttp_socks import ProxyConnector

                connector = ProxyConnector.from_url(proxy, limit=128, rdns=True)
                self._socks_session = aiohttp.ClientSession(connector=connector)
                self._socks_proxy_url = proxy
            return self._socks_session, None

        return self._require_session(), proxy

    def set_global_speed_limit(self, bytes_per_sec: int) -> None:
        """Set global download speed limit in bytes/sec (0 = unlimited)."""
        self.global_limiter.set_rate(bytes_per_sec)

    def set_download_speed_limit(self, download_id: str, bytes_per_sec: int) -> None:
        """Set per-download speed limit in bytes/sec (0 = unlimited)."""
        job = self._jobs.get(download_id)
        if job is not None:
            job.limiter.set_rate(bytes_per_sec)

    def set_max_concurrent_downloads(self, limit: int) -> None:
        """Update max simultaneous active downloads and promote queued items if capacity grew."""
        self.max_concurrent_downloads = max(1, int(limit))
        if self._started:
            asyncio.create_task(self._promote_pending_queue())

    def set_proxy_url(self, proxy_url: str | None) -> None:
        """Configure HTTP/HTTPS/SOCKS5 proxy URL for subsequent probes and transfers."""
        cleaned = (proxy_url or "").strip()
        self.proxy_url = cleaned or None

    async def probe(
        self,
        url: str,
        headers: Mapping[str, str] | None = None,
        cookies: Mapping[str, str] | str | None = None,
        user_agent: str | None = None,
        referer: str | None = None,
        auth_user: str | None = None,
        auth_pass: str | None = None,
    ) -> RemoteFileInfo:
        """Probe remote metadata for a URL using the engine's HTTP session."""
        if not self._started:
            await self.start()
        req_headers = build_request_headers(
            custom_headers=headers,
            cookies=cookies,
            user_agent=user_agent,
            referer=referer,
        )
        if auth_user is None:
            creds = await get_credentials_for_url(self.db, url)
            if creds is not None:
                auth_user, auth_pass = creds
        if auth_user is not None and "Authorization" not in req_headers:
            req_headers["Authorization"] = encode_basic_auth_header(auth_user, auth_pass or "")
        session, http_proxy = await self._get_session_and_proxy()
        return await probe_url(
            session,
            url,
            headers=req_headers,
            proxy=http_proxy,
        )

    async def add_download(
        self,
        request: DownloadRequest,
        start_immediately: bool = True,
    ) -> str:
        """Create a new download record and optionally begin downloading immediately."""
        if not self._started:
            await self.start()

        if request.checksum_algo and request.checksum_algo.lower() not in SUPPORTED_ALGORITHMS:
            raise ValueError(f"Unsupported checksum algorithm: {request.checksum_algo}")

        dest_dir = Path(request.dest_dir) if request.dest_dir else get_default_downloads_dir()
        dest_dir.mkdir(parents=True, exist_ok=True)

        req_headers = build_request_headers(
            custom_headers=request.headers,
            cookies=request.cookies,
            user_agent=request.user_agent,
            referer=request.referer,
        )

        initial_name = sanitize_filename(request.filename) if request.filename else "download"
        initial_final_path = dest_dir / initial_name
        initial_part_path = dest_dir / f"{initial_name}.part"

        now = time.time()
        download_id = uuid.uuid4().hex
        record = DownloadRecord(
            id=download_id,
            url=request.url,
            dest_dir=str(dest_dir),
            filename=initial_name,
            part_path=str(initial_part_path),
            final_path=str(initial_final_path),
            num_segments=clamp_segments(request.segments),
            category=classify_filename(initial_name),
            status=DownloadStatus.QUEUED,
            headers_json=json.dumps(req_headers),
            auth_user=request.auth_user,
            auth_pass=request.auth_pass,
            speed_limit_bps=max(0, int(request.speed_limit_bps)),
            checksum_algo=request.checksum_algo.lower() if request.checksum_algo else None,
            checksum_expected=request.checksum_expected.strip().lower()
            if request.checksum_expected
            else None,
            created_at=now,
            updated_at=now,
            source_site=classify_source_site(request.url),
        )
        await self.db.upsert_download(record)
        await self.events.emit_status_change(
            StatusChangeEvent(
                download_id=download_id,
                old_status=None,
                new_status=DownloadStatus.QUEUED,
            )
        )

        if start_immediately:
            await self.start_download(download_id)

        return download_id

    async def start_download(self, download_id: str) -> None:
        """Start or resume a download task by ID (respecting concurrency limit)."""
        if not self._started:
            await self.start()

        existing_job = self._jobs.get(download_id)
        if existing_job is not None and existing_job.task is not None and not existing_job.task.done():
            return

        record = await self.db.get_download(download_id)
        if record is None:
            raise KeyError(f"Unknown download ID: {download_id}")
        if record.status == DownloadStatus.COMPLETED:
            return

        if len(self._jobs) >= self.max_concurrent_downloads:
            if download_id not in self._pending_start_queue:
                self._pending_start_queue.append(download_id)
            if record.status != DownloadStatus.QUEUED:
                await self._set_status(record, DownloadStatus.QUEUED)
            return

        if download_id in self._pending_start_queue:
            self._pending_start_queue.remove(download_id)

        job = _ActiveJob(
            download_id=download_id,
            limiter=TokenBucketLimiter(record.speed_limit_bps),
        )
        self._jobs[download_id] = job
        job.task = asyncio.create_task(
            self._run_download(download_id, job),
            name=f"vdm-job-{download_id[:8]}",
        )

    async def _promote_pending_queue(self) -> None:
        """Start queued auto-start downloads while active slots remain."""
        while self._pending_start_queue and len(self._jobs) < self.max_concurrent_downloads:
            next_id = self._pending_start_queue.pop(0)
            rec = await self.db.get_download(next_id)
            if rec is not None and rec.status not in (
                DownloadStatus.COMPLETED,
                DownloadStatus.CANCELLED,
                DownloadStatus.PAUSED,
            ):
                await self.start_download(next_id)

    async def start_queued_downloads(self) -> None:
        """Enqueue all DB items currently in QUEUED status and start up to concurrency cap."""
        queued = await self.db.list_downloads(status=DownloadStatus.QUEUED)
        # Start oldest queued items first.
        for rec in reversed(queued):
            if rec.id not in self._jobs and rec.id not in self._pending_start_queue:
                self._pending_start_queue.append(rec.id)
        await self._promote_pending_queue()

    async def pause_all(self) -> None:
        """Pause every active download and clear pending auto-start queue."""
        self._pending_start_queue.clear()
        for download_id in list(self._jobs.keys()):
            await self.pause_download(download_id)
        queued = await self.db.list_downloads(status=DownloadStatus.QUEUED)
        for rec in queued:
            await self._set_status(rec, DownloadStatus.PAUSED)

    async def delete_download(self, download_id: str, delete_file: bool = False) -> None:
        """Stop (if running) and delete a download record from SQLite (optionally deleting file)."""
        if download_id in self._pending_start_queue:
            self._pending_start_queue.remove(download_id)

        job = self._jobs.get(download_id)
        if job is not None and job.task is not None and not job.task.done():
            job.cancel_requested = True
            job.delete_part_on_cancel = True
            for worker in list(job.worker_tasks):
                worker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await job.task

        record = await self.db.get_download(download_id)
        if record is not None:
            part_path = Path(record.part_path)
            part_path.unlink(missing_ok=True)
            if delete_file:
                Path(record.final_path).unlink(missing_ok=True)
            await self.db.delete_download(download_id)

    async def resume_download(self, download_id: str) -> None:
        """Resume a paused or failed download (works across app restarts)."""
        rec = await self.db.get_download(download_id)
        if rec is not None and rec.status == DownloadStatus.PAUSED:
            await self.db.record_download_resumed(download_id)
        await self.start_download(download_id)

    async def wait_for_download(self, download_id: str) -> DownloadRecord:
        """Await completion (or pause/failure) of a running download and return its record."""
        job = self._jobs.get(download_id)
        if job is not None and job.task is not None:
            await job.task
        record = await self.db.get_download(download_id)
        if record is None:
            raise KeyError(f"Unknown download ID: {download_id}")
        return record

    async def pause_download(self, download_id: str) -> None:
        """Pause an active download, persisting exact segment progress to SQLite."""
        if download_id in self._pending_start_queue:
            self._pending_start_queue.remove(download_id)

        job = self._jobs.get(download_id)
        if job is None or job.task is None or job.task.done():
            record = await self.db.get_download(download_id)
            if record and record.status in (DownloadStatus.DOWNLOADING, DownloadStatus.PROBING, DownloadStatus.QUEUED):
                await self._set_status(record, DownloadStatus.PAUSED)
            return

        job.pause_requested = True
        for worker in list(job.worker_tasks):
            worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await job.task

    async def cancel_download(self, download_id: str, delete_part: bool = False) -> None:
        """Cancel a download and optionally remove its `.part` staging file."""
        if download_id in self._pending_start_queue:
            self._pending_start_queue.remove(download_id)

        job = self._jobs.get(download_id)
        if job is not None and job.task is not None and not job.task.done():
            job.cancel_requested = True
            job.delete_part_on_cancel = delete_part
            for worker in list(job.worker_tasks):
                worker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await job.task
            return

        record = await self.db.get_download(download_id)
        if record is None:
            return
        await self._set_status(record, DownloadStatus.CANCELLED)
        if delete_part:
            part_path = Path(record.part_path)
            if part_path.exists():
                part_path.unlink(missing_ok=True)

    async def get_download(self, download_id: str) -> DownloadRecord | None:
        """Fetch download metadata from SQLite."""
        return await self.db.get_download(download_id)

    async def get_segments(self, download_id: str) -> list[SegmentRecord]:
        """Fetch segment metadata from SQLite."""
        return await self.db.get_segments(download_id)

    async def list_downloads(
        self,
        status: DownloadStatus | None = None,
        category: str | None = None,
    ) -> list[DownloadRecord]:
        """List downloads stored in SQLite."""
        return await self.db.list_downloads(status=status, category=category)

    # ------------------------------------------------------------------
    # Internal Execution Pipeline
    # ------------------------------------------------------------------

    async def _set_status(
        self,
        record: DownloadRecord,
        new_status: DownloadStatus,
        error_message: str | None = None,
    ) -> None:
        old_status = record.status
        record.status = new_status
        record.error_message = error_message
        record.updated_at = time.time()
        if new_status == DownloadStatus.COMPLETED:
            record.completed_at = record.updated_at
        await self.db.upsert_download(record)
        if new_status == DownloadStatus.COMPLETED and old_status != DownloadStatus.COMPLETED:
            day_str = datetime.fromtimestamp(record.completed_at or record.updated_at).strftime("%Y-%m-%d")
            await self.db.record_download_completed(
                record.id,
                bytes_count=record.downloaded_bytes,
                is_video=(record.category == "Video"),
                is_media=False,
                day_str=day_str,
            )
        if old_status != new_status:
            await self.events.emit_status_change(
                StatusChangeEvent(
                    download_id=record.id,
                    old_status=old_status,
                    new_status=new_status,
                    error_message=error_message,
                )
            )

    @staticmethod
    def _load_headers(record: DownloadRecord) -> dict[str, str]:
        headers: dict[str, str]
        try:
            parsed = json.loads(record.headers_json)
            if isinstance(parsed, dict):
                headers = {str(k): str(v) for k, v in parsed.items()}
            else:
                headers = build_request_headers()
        except json.JSONDecodeError:
            headers = build_request_headers()

        if record.auth_user is not None and "Authorization" not in headers:
            headers["Authorization"] = encode_basic_auth_header(
                record.auth_user,
                record.auth_pass or "",
            )
        return headers

    async def _run_download(self, download_id: str, job: _ActiveJob) -> None:
        session = self._require_session()
        record = await self.db.get_download(download_id)
        if record is None:
            self._jobs.pop(download_id, None)
            return

        writer: PartFileWriter | None = None
        telemetry_task: asyncio.Task[None] | None = None
        segments: list[SegmentRecord] = []

        try:
            await self._set_status(record, DownloadStatus.PROBING)
            headers = self._load_headers(record)
            if "Authorization" not in headers and record.auth_user is None:
                creds = await get_credentials_for_url(self.db, record.url)
                if creds is not None:
                    headers["Authorization"] = encode_basic_auth_header(creds[0], creds[1])

            session, http_proxy = await self._get_session_and_proxy()
            remote = await probe_url(
                session,
                record.url,
                headers=headers,
                proxy=http_proxy,
            )
            if job.pause_requested or job.cancel_requested:
                raise DownloadCancelledError()

            existing_segments = await self.db.get_segments(download_id)
            can_resume = can_resume_download(
                record,
                remote,
                existing_segments,
                Path(record.part_path),
            )

            record.final_url = remote.final_url
            record.total_size = remote.total_size
            record.supports_ranges = remote.supports_ranges
            record.etag = remote.etag
            record.last_modified = remote.last_modified
            record.mime_type = remote.mime_type

            if can_resume:
                segments = existing_segments
                for seg in segments:
                    if seg.status == SegmentStatus.DOWNLOADING:
                        seg.status = SegmentStatus.PAUSED
                record.downloaded_bytes = sum(s.downloaded_bytes for s in segments)
            else:
                # Resolve filename if not explicitly overridden by user (or if first probe).
                dest_dir = Path(record.dest_dir)
                if record.filename == "download" or not existing_segments:
                    chosen_name = (
                        record.filename
                        if record.filename and record.filename != "download"
                        else remote.filename
                    )
                    unique_final = resolve_unique_path(dest_dir, chosen_name)
                    record.filename = unique_final.name
                    record.final_path = str(unique_final)
                    record.part_path = str(dest_dir / f"{unique_final.name}.part")
                    record.category = classify_filename(unique_final.name)

                segments = build_initial_segments(
                    download_id=download_id,
                    total_size=remote.total_size,
                    supports_ranges=remote.supports_ranges,
                    num_segments=record.num_segments,
                    min_segment_size=self.min_segment_size,
                )
                record.downloaded_bytes = 0
                await self.db.replace_segments(download_id, segments)

            part_path = Path(record.part_path)
            writer = PartFileWriter(part_path, remote.total_size, resume=can_resume)
            await writer.open()

            await self._set_status(record, DownloadStatus.DOWNLOADING)

            # Handle 0-byte empty file immediately.
            if remote.total_size == 0:
                for seg in segments:
                    seg.status = SegmentStatus.COMPLETED
                await self.db.save_progress(download_id, 0, segments)
                await writer.close()
                writer = None
                await self._finalize_file(record, segments, job)
                return

            seg_lock = asyncio.Lock()
            inflight_bytes: dict[int, int] = {}
            composite_limiter = CompositeSpeedLimiter(self.global_limiter, job.limiter)

            stop_telemetry = asyncio.Event()
            telemetry_task = asyncio.create_task(
                self._telemetry_loop(record, segments, job, stop_telemetry),
                name=f"vdm-telemetry-{download_id[:8]}",
            )

            if remote.supports_ranges and remote.total_size is not None and remote.total_size > 0:
                worker_count = clamp_segments(record.num_segments)
            else:
                worker_count = 1

            for idx in range(worker_count):
                worker = asyncio.create_task(
                    self._worker_loop(
                        session=session,
                        record=record,
                        remote=remote,
                        headers=headers,
                        segments=segments,
                        seg_lock=seg_lock,
                        inflight_bytes=inflight_bytes,
                        writer=writer,
                        limiter=composite_limiter,
                        job=job,
                    ),
                    name=f"vdm-w{idx}-{download_id[:8]}",
                )
                job.worker_tasks.add(worker)

            results = await asyncio.gather(*job.worker_tasks, return_exceptions=True)

            stop_telemetry.set()
            if telemetry_task is not None:
                with contextlib.suppress(asyncio.CancelledError):
                    await telemetry_task

            if job.pause_requested or job.cancel_requested:
                raise DownloadCancelledError()

            for res in results:
                if isinstance(res, BaseException) and not isinstance(res, asyncio.CancelledError):
                    raise res

            total_downloaded = sum(s.downloaded_bytes for s in segments)
            record.downloaded_bytes = total_downloaded
            await self.db.save_progress(download_id, total_downloaded, segments)

            await writer.close()
            writer = None

            await self._finalize_file(record, segments, job)

        except (DownloadCancelledError, asyncio.CancelledError):
            if writer is not None:
                await writer.close()
                writer = None
            total_downloaded = sum(s.downloaded_bytes for s in segments) if segments else record.downloaded_bytes
            record.downloaded_bytes = total_downloaded
            for seg in segments:
                if seg.status == SegmentStatus.DOWNLOADING:
                    seg.status = SegmentStatus.PAUSED
            if segments:
                await self.db.save_progress(download_id, total_downloaded, segments)

            if job.cancel_requested:
                await self._set_status(record, DownloadStatus.CANCELLED)
                if job.delete_part_on_cancel:
                    Path(record.part_path).unlink(missing_ok=True)
            else:
                await self._set_status(record, DownloadStatus.PAUSED)
                await self._emit_snapshot(record, segments, job)

        except (ProbeError, HttpStatusError, DiskFullError, IntegrityError, OSError, aiohttp.ClientError) as exc:
            logger.warning("Download %s failed: %s", download_id, exc)
            if writer is not None:
                with contextlib.suppress(Exception):
                    await writer.close()
            if segments:
                for seg in segments:
                    if seg.status == SegmentStatus.DOWNLOADING:
                        seg.status = SegmentStatus.FAILED
                total_downloaded = sum(s.downloaded_bytes for s in segments)
                record.downloaded_bytes = total_downloaded
                await self.db.save_progress(download_id, total_downloaded, segments)
            await self._set_status(record, DownloadStatus.FAILED, error_message=str(exc))
            await self._emit_snapshot(record, segments, job)

        finally:
            if telemetry_task is not None and not telemetry_task.done():
                telemetry_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await telemetry_task
            if writer is not None:
                with contextlib.suppress(Exception):
                    await writer.close()
            self._jobs.pop(download_id, None)
            if self._started and self._pending_start_queue:
                asyncio.create_task(self._promote_pending_queue())

    async def _worker_loop(
        self,
        session: aiohttp.ClientSession,
        record: DownloadRecord,
        remote: RemoteFileInfo,
        headers: Mapping[str, str],
        segments: list[SegmentRecord],
        seg_lock: asyncio.Lock,
        inflight_bytes: dict[int, int],
        writer: PartFileWriter,
        limiter: CompositeSpeedLimiter,
        job: _ActiveJob,
    ) -> None:
        """Pull pending segments or dynamically split large remaining segments."""
        while not job.pause_requested and not job.cancel_requested:
            seg: SegmentRecord | None = None
            async with seg_lock:
                for candidate in segments:
                    if candidate.status in (SegmentStatus.PENDING, SegmentStatus.PAUSED):
                        seg = candidate
                        break
                if seg is None and remote.supports_ranges and remote.total_size:
                    seg = self._split_largest_locked(record.id, segments, inflight_bytes)
                if seg is None:
                    return
                seg.status = SegmentStatus.DOWNLOADING
                seg.updated_at = time.time()

            job.active_connections += 1
            try:
                await self._download_segment_with_retries(
                    session=session,
                    record=record,
                    remote=remote,
                    headers=headers,
                    seg=seg,
                    seg_lock=seg_lock,
                    inflight_bytes=inflight_bytes,
                    writer=writer,
                    limiter=limiter,
                    job=job,
                )
            finally:
                job.active_connections = max(0, job.active_connections - 1)

    def _split_largest_locked(
        self,
        download_id: str,
        segments: list[SegmentRecord],
        inflight_bytes: dict[int, int],
    ) -> SegmentRecord | None:
        """Split the largest remaining segment, accounting for any in-flight buffer write."""
        best: SegmentRecord | None = None
        best_safe_remaining = 0

        for seg in segments:
            if seg.status not in (SegmentStatus.PENDING, SegmentStatus.DOWNLOADING):
                continue
            if seg.end_byte < 0:
                continue
            inflight = inflight_bytes.get(seg.segment_index, 0)
            safe_cursor = seg.next_byte + inflight
            safe_rem = max(0, seg.end_byte - safe_cursor + 1)
            if safe_rem >= self.min_split_remaining and safe_rem > best_safe_remaining:
                best = seg
                best_safe_remaining = safe_rem

        if best is None:
            return None

        inflight = inflight_bytes.get(best.segment_index, 0)
        safe_cursor = best.next_byte + inflight
        half = best_safe_remaining // 2
        if half <= 0:
            return None

        split_start = safe_cursor + half
        if split_start > best.end_byte:
            return None

        old_end = best.end_byte
        now = time.time()
        best.end_byte = split_start - 1
        best.updated_at = now

        next_index = max((s.segment_index for s in segments), default=-1) + 1
        new_seg = SegmentRecord(
            download_id=download_id,
            segment_index=next_index,
            start_byte=split_start,
            end_byte=old_end,
            downloaded_bytes=0,
            status=SegmentStatus.PENDING,
            updated_at=now,
        )
        segments.append(new_seg)
        return new_seg

    async def _download_segment_with_retries(
        self,
        session: aiohttp.ClientSession,
        record: DownloadRecord,
        remote: RemoteFileInfo,
        headers: Mapping[str, str],
        seg: SegmentRecord,
        seg_lock: asyncio.Lock,
        inflight_bytes: dict[int, int],
        writer: PartFileWriter,
        limiter: CompositeSpeedLimiter,
        job: _ActiveJob,
    ) -> None:
        """Download one segment with exponential backoff retries."""
        attempt = 0
        while True:
            if job.pause_requested or job.cancel_requested:
                raise DownloadCancelledError()

            try:
                await self._stream_segment(
                    session=session,
                    remote=remote,
                    headers=headers,
                    seg=seg,
                    seg_lock=seg_lock,
                    inflight_bytes=inflight_bytes,
                    writer=writer,
                    limiter=limiter,
                    job=job,
                )
                return
            except (DownloadCancelledError, asyncio.CancelledError):
                raise
            except DiskFullError:
                raise
            except HttpStatusError as exc:
                if not exc.retriable or attempt >= self.max_retries:
                    raise
                delay = (
                    exc.retry_after
                    if exc.retry_after is not None
                    else self.backoff_base * (2**attempt) + random.uniform(0.0, 0.25)
                )
                attempt += 1
                logger.debug(
                    "Segment %d retry %d/%d after HTTP %d (sleep %.2fs)",
                    seg.segment_index,
                    attempt,
                    self.max_retries,
                    exc.status_code,
                    delay,
                )
                await asyncio.sleep(delay)
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                if attempt >= self.max_retries:
                    raise HttpStatusError(
                        0,
                        f"Segment {seg.segment_index} failed after {self.max_retries} retries: {exc}",
                        retriable=False,
                    ) from exc
                delay = self.backoff_base * (2**attempt) + random.uniform(0.0, 0.25)
                attempt += 1
                logger.debug(
                    "Segment %d retry %d/%d after network error %s (sleep %.2fs)",
                    seg.segment_index,
                    attempt,
                    self.max_retries,
                    exc,
                    delay,
                )
                await asyncio.sleep(delay)

    async def _stream_segment(
        self,
        session: aiohttp.ClientSession,
        remote: RemoteFileInfo,
        headers: Mapping[str, str],
        seg: SegmentRecord,
        seg_lock: asyncio.Lock,
        inflight_bytes: dict[int, int],
        writer: PartFileWriter,
        limiter: CompositeSpeedLimiter,
        job: _ActiveJob,
    ) -> None:
        """Perform a single HTTP GET transfer for `seg`."""
        req_headers = dict(headers)
        use_range = remote.supports_ranges and seg.end_byte >= 0

        if use_range:
            if seg.next_byte > seg.end_byte:
                seg.status = SegmentStatus.COMPLETED
                return
            req_headers["Range"] = f"bytes={seg.next_byte}-{seg.end_byte}"
        else:
            # Non-range fallback restarts from byte 0 if retried.
            if seg.downloaded_bytes > 0:
                await writer.truncate(0)
            seg.downloaded_bytes = 0

        timeout = aiohttp.ClientTimeout(sock_connect=30.0, sock_read=60.0)
        target_url = remote.final_url or remote.url

        session, http_proxy = await self._get_session_and_proxy()
        async with session.get(
            target_url,
            headers=req_headers,
            allow_redirects=True,
            timeout=timeout,
            proxy=http_proxy,
        ) as resp:
            if resp.status in (429, 500, 502, 503, 504):
                retry_after = parse_retry_after(resp.headers.get("Retry-After"))
                raise HttpStatusError(
                    resp.status,
                    f"Transient HTTP {resp.status} ({resp.reason})",
                    retry_after=retry_after,
                    retriable=True,
                )
            if resp.status >= 400:
                raise HttpStatusError(
                    resp.status,
                    f"HTTP {resp.status} ({resp.reason})",
                    retriable=False,
                )
            if use_range and resp.status == 200 and seg.start_byte > 0:
                raise HttpStatusError(
                    200,
                    "Server returned 200 OK instead of 206 Partial Content for Range request.",
                    retriable=False,
                )

            async for raw_chunk in resp.content.iter_chunked(CHUNK_SIZE):
                if job.pause_requested or job.cancel_requested:
                    raise DownloadCancelledError()
                if not raw_chunk:
                    continue

                async with seg_lock:
                    cursor = seg.next_byte
                    if seg.end_byte >= 0:
                        remaining = seg.end_byte - cursor + 1
                        if remaining <= 0:
                            seg.status = SegmentStatus.COMPLETED
                            seg.updated_at = time.time()
                            return
                        chunk = raw_chunk[:remaining] if len(raw_chunk) > remaining else raw_chunk
                    else:
                        chunk = raw_chunk
                    inflight_bytes[seg.segment_index] = len(chunk)

                try:
                    await limiter.acquire(len(chunk))
                    await writer.write_at(cursor, chunk)
                finally:
                    inflight_bytes[seg.segment_index] = 0

                async with seg_lock:
                    seg.downloaded_bytes += len(chunk)
                    seg.updated_at = time.time()
                    if seg.end_byte >= 0 and seg.next_byte > seg.end_byte:
                        seg.status = SegmentStatus.COMPLETED
                        return

            async with seg_lock:
                if seg.end_byte < 0 or seg.next_byte > seg.end_byte:
                    seg.status = SegmentStatus.COMPLETED
                    seg.updated_at = time.time()
                else:
                    raise aiohttp.ClientPayloadError(
                        f"Incomplete segment {seg.segment_index}: "
                        f"got {seg.downloaded_bytes} bytes, expected {seg.total_bytes}"
                    )

    async def _telemetry_loop(
        self,
        record: DownloadRecord,
        segments: list[SegmentRecord],
        job: _ActiveJob,
        stop_event: asyncio.Event,
    ) -> None:
        """Persist segment state every 1s and emit smooth progress events."""
        last_persist = time.monotonic()
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=PROGRESS_INTERVAL_SECONDS)
            except asyncio.TimeoutError:
                pass

            if stop_event.is_set():
                break

            now = time.monotonic()
            total_downloaded = sum(s.downloaded_bytes for s in segments)
            record.downloaded_bytes = total_downloaded

            if now - last_persist >= PERSIST_INTERVAL_SECONDS:
                await self.db.save_progress(record.id, total_downloaded, list(segments))
                last_persist = now

            await self._emit_snapshot(record, segments, job)

    async def _emit_snapshot(
        self,
        record: DownloadRecord,
        segments: list[SegmentRecord],
        job: _ActiveJob,
    ) -> None:
        now = time.monotonic()
        total_downloaded = sum(s.downloaded_bytes for s in segments) if segments else record.downloaded_bytes

        job.speed_samples.append((now, total_downloaded))
        cutoff = now - 3.0
        while len(job.speed_samples) > 2 and job.speed_samples[0][0] < cutoff:
            job.speed_samples.pop(0)

        speed_bps = 0.0
        if len(job.speed_samples) >= 2:
            t0, b0 = job.speed_samples[0]
            t1, b1 = job.speed_samples[-1]
            dt = t1 - t0
            if dt > 0.05 and b1 >= b0:
                speed_bps = (b1 - b0) / dt

        eta_seconds: float | None = None
        if record.total_size is not None and speed_bps > 0:
            remaining = max(0, record.total_size - total_downloaded)
            eta_seconds = remaining / speed_bps

        snapshots = [
            SegmentSnapshot(
                segment_index=s.segment_index,
                start_byte=s.start_byte,
                end_byte=s.end_byte,
                downloaded_bytes=s.downloaded_bytes,
                status=s.status,
            )
            for s in segments
        ]

        await self.events.emit_progress(
            ProgressEvent(
                download_id=record.id,
                filename=record.filename,
                status=record.status,
                downloaded_bytes=total_downloaded,
                total_size=record.total_size,
                speed_bps=speed_bps,
                eta_seconds=eta_seconds,
                active_connections=job.active_connections,
                segments=snapshots,
                final_path=record.final_path if record.status == DownloadStatus.COMPLETED else None,
                error_message=record.error_message,
            )
        )

    async def _finalize_file(
        self,
        record: DownloadRecord,
        segments: list[SegmentRecord],
        job: _ActiveJob,
    ) -> None:
        """Verify file size & optional checksum, then rename `.part` to final path."""
        part_path = Path(record.part_path)
        if not part_path.exists():
            raise IntegrityError(f"Staging file missing before finalization: {part_path}")

        actual_size = part_path.stat().st_size
        if record.total_size is not None and actual_size != record.total_size:
            raise IntegrityError(
                f"File size mismatch: expected {record.total_size} bytes, got {actual_size} bytes."
            )

        if record.checksum_algo and record.checksum_expected:
            ok, actual_digest = await verify_file_checksum(
                part_path,
                record.checksum_algo,
                record.checksum_expected,
            )
            if not ok:
                raise IntegrityError(
                    f"{record.checksum_algo.upper()} checksum mismatch: "
                    f"expected {record.checksum_expected}, got {actual_digest}."
                )

        final_path = Path(record.final_path)
        if final_path.exists():
            final_path = resolve_unique_path(final_path.parent, final_path.name)
            record.filename = final_path.name
            record.final_path = str(final_path)

        part_path.replace(final_path)

        record.downloaded_bytes = actual_size
        if record.total_size is None:
            record.total_size = actual_size
        await self._set_status(record, DownloadStatus.COMPLETED)
        await self._emit_snapshot(record, segments, job)
