"""Async SQLite repository backed by a dedicated single-thread executor."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any, Callable, TypeVar

from vdm.db.migrations import apply_migrations
from vdm.db.models import DownloadRecord, DownloadStats, DownloadStatus, SegmentRecord, SegmentStatus
from vdm.utils.paths import get_default_db_path

T = TypeVar("T")


class Database:
    """Non-blocking SQLite data access layer for downloads, segments, and settings."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else get_default_db_path()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vdm-db")
        self._conn: sqlite3.Connection | None = None

    async def _run(self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        loop = asyncio.get_running_loop()
        bound = partial(fn, *args, **kwargs)
        return await loop.run_in_executor(self._executor, bound)

    def _init_sync(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        apply_migrations(conn)
        self._conn = conn

    def _close_sync(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def _require_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("Database is not initialized. Call initialize() first.")
        return self._conn

    async def initialize(self) -> None:
        """Open the SQLite database and apply pending migrations."""
        if self._conn is None:
            await self._run(self._init_sync)

    async def close(self) -> None:
        """Close the SQLite connection and shut down the DB worker thread."""
        await self._run(self._close_sync)
        self._executor.shutdown(wait=True)

    # ------------------------------------------------------------------
    # Downloads
    # ------------------------------------------------------------------

    def _upsert_download_sync(self, record: DownloadRecord) -> None:
        conn = self._require_conn()
        conn.execute(
            """
            INSERT INTO downloads (
                id, url, final_url, dest_dir, filename, part_path, final_path,
                total_size, downloaded_bytes, supports_ranges, num_segments,
                etag, last_modified, mime_type, category, status, error_message,
                headers_json, auth_user, auth_pass, speed_limit_bps,
                checksum_algo, checksum_expected, created_at, updated_at, completed_at,
                source_site, media_quality, thumbnail_path
            ) VALUES (
                :id, :url, :final_url, :dest_dir, :filename, :part_path, :final_path,
                :total_size, :downloaded_bytes, :supports_ranges, :num_segments,
                :etag, :last_modified, :mime_type, :category, :status, :error_message,
                :headers_json, :auth_user, :auth_pass, :speed_limit_bps,
                :checksum_algo, :checksum_expected, :created_at, :updated_at, :completed_at,
                :source_site, :media_quality, :thumbnail_path
            )
            ON CONFLICT(id) DO UPDATE SET
                url = excluded.url,
                final_url = excluded.final_url,
                dest_dir = excluded.dest_dir,
                filename = excluded.filename,
                part_path = excluded.part_path,
                final_path = excluded.final_path,
                total_size = excluded.total_size,
                downloaded_bytes = excluded.downloaded_bytes,
                supports_ranges = excluded.supports_ranges,
                num_segments = excluded.num_segments,
                etag = excluded.etag,
                last_modified = excluded.last_modified,
                mime_type = excluded.mime_type,
                category = excluded.category,
                status = excluded.status,
                error_message = excluded.error_message,
                headers_json = excluded.headers_json,
                auth_user = excluded.auth_user,
                auth_pass = excluded.auth_pass,
                speed_limit_bps = excluded.speed_limit_bps,
                checksum_algo = excluded.checksum_algo,
                checksum_expected = excluded.checksum_expected,
                updated_at = excluded.updated_at,
                completed_at = excluded.completed_at,
                source_site = excluded.source_site,
                media_quality = excluded.media_quality,
                thumbnail_path = excluded.thumbnail_path;
            """,
            {
                "id": record.id,
                "url": record.url,
                "final_url": record.final_url,
                "dest_dir": record.dest_dir,
                "filename": record.filename,
                "part_path": record.part_path,
                "final_path": record.final_path,
                "total_size": record.total_size,
                "downloaded_bytes": record.downloaded_bytes,
                "supports_ranges": int(record.supports_ranges),
                "num_segments": record.num_segments,
                "etag": record.etag,
                "last_modified": record.last_modified,
                "mime_type": record.mime_type,
                "category": record.category,
                "status": record.status.value,
                "error_message": record.error_message,
                "headers_json": record.headers_json,
                "auth_user": record.auth_user,
                "auth_pass": record.auth_pass,
                "speed_limit_bps": record.speed_limit_bps,
                "checksum_algo": record.checksum_algo,
                "checksum_expected": record.checksum_expected,
                "created_at": record.created_at,
                "updated_at": record.updated_at,
                "completed_at": record.completed_at,
                "source_site": record.source_site,
                "media_quality": record.media_quality,
                "thumbnail_path": record.thumbnail_path,
            },
        )
        conn.commit()

    async def upsert_download(self, record: DownloadRecord) -> None:
        """Insert or update a download record."""
        await self._run(self._upsert_download_sync, record)

    @staticmethod
    def _row_to_download(row: sqlite3.Row) -> DownloadRecord:
        keys = row.keys()
        return DownloadRecord(
            id=row["id"],
            url=row["url"],
            final_url=row["final_url"],
            dest_dir=row["dest_dir"],
            filename=row["filename"],
            part_path=row["part_path"],
            final_path=row["final_path"],
            total_size=row["total_size"],
            downloaded_bytes=row["downloaded_bytes"],
            supports_ranges=bool(row["supports_ranges"]),
            num_segments=row["num_segments"],
            etag=row["etag"],
            last_modified=row["last_modified"],
            mime_type=row["mime_type"],
            category=row["category"],
            status=DownloadStatus(row["status"]),
            error_message=row["error_message"],
            headers_json=row["headers_json"],
            auth_user=row["auth_user"],
            auth_pass=row["auth_pass"],
            speed_limit_bps=row["speed_limit_bps"],
            checksum_algo=row["checksum_algo"],
            checksum_expected=row["checksum_expected"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            completed_at=row["completed_at"],
            source_site=row["source_site"] if "source_site" in keys else "",
            media_quality=row["media_quality"] if "media_quality" in keys else "",
            thumbnail_path=row["thumbnail_path"] if "thumbnail_path" in keys else "",
        )

    def _get_download_sync(self, download_id: str) -> DownloadRecord | None:
        conn = self._require_conn()
        row = conn.execute("SELECT * FROM downloads WHERE id = ?;", (download_id,)).fetchone()
        return self._row_to_download(row) if row else None

    async def get_download(self, download_id: str) -> DownloadRecord | None:
        """Fetch a single download record by ID."""
        return await self._run(self._get_download_sync, download_id)

    def _list_downloads_sync(
        self,
        status: DownloadStatus | None = None,
        category: str | None = None,
    ) -> list[DownloadRecord]:
        conn = self._require_conn()
        clauses: list[str] = []
        params: list[Any] = []
        if status is not None:
            clauses.append("status = ?")
            params.append(status.value)
        if category is not None:
            clauses.append("category = ?")
            params.append(category)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(
            f"SELECT * FROM downloads {where_sql} ORDER BY created_at DESC;",
            params,
        ).fetchall()
        return [self._row_to_download(r) for r in rows]

    async def list_downloads(
        self,
        status: DownloadStatus | None = None,
        category: str | None = None,
    ) -> list[DownloadRecord]:
        """List downloads filtered optionally by status or category."""
        return await self._run(self._list_downloads_sync, status, category)

    def _delete_download_sync(self, download_id: str) -> None:
        conn = self._require_conn()
        conn.execute("DELETE FROM downloads WHERE id = ?;", (download_id,))
        conn.commit()

    async def delete_download(self, download_id: str) -> None:
        """Delete a download and cascade-delete its segments."""
        await self._run(self._delete_download_sync, download_id)

    # ------------------------------------------------------------------
    # Segments
    # ------------------------------------------------------------------

    def _replace_segments_sync(self, download_id: str, segments: list[SegmentRecord]) -> None:
        conn = self._require_conn()
        conn.execute("DELETE FROM segments WHERE download_id = ?;", (download_id,))
        conn.executemany(
            """
            INSERT INTO segments (
                download_id, segment_index, start_byte, end_byte,
                downloaded_bytes, status, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?);
            """,
            [
                (
                    s.download_id,
                    s.segment_index,
                    s.start_byte,
                    s.end_byte,
                    s.downloaded_bytes,
                    s.status.value,
                    s.updated_at,
                )
                for s in segments
            ],
        )
        conn.commit()

    async def replace_segments(self, download_id: str, segments: list[SegmentRecord]) -> None:
        """Replace all persisted segments for a download atomically."""
        await self._run(self._replace_segments_sync, download_id, segments)

    def _save_progress_sync(
        self,
        download_id: str,
        downloaded_bytes: int,
        segments: list[SegmentRecord],
        updated_at: float,
    ) -> None:
        """Persist current download and segment progress inside one transaction."""
        conn = self._require_conn()
        conn.execute(
            "UPDATE downloads SET downloaded_bytes = ?, updated_at = ? WHERE id = ?;",
            (downloaded_bytes, updated_at, download_id),
        )
        for seg in segments:
            conn.execute(
                """
                INSERT INTO segments (
                    download_id, segment_index, start_byte, end_byte,
                    downloaded_bytes, status, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(download_id, segment_index) DO UPDATE SET
                    start_byte = excluded.start_byte,
                    end_byte = excluded.end_byte,
                    downloaded_bytes = excluded.downloaded_bytes,
                    status = excluded.status,
                    updated_at = excluded.updated_at;
                """,
                (
                    download_id,
                    seg.segment_index,
                    seg.start_byte,
                    seg.end_byte,
                    seg.downloaded_bytes,
                    seg.status.value,
                    updated_at,
                ),
            )
        conn.commit()

    async def save_progress(
        self,
        download_id: str,
        downloaded_bytes: int,
        segments: list[SegmentRecord],
    ) -> None:
        """Atomically persist download byte total and all segments."""
        await self._run(
            self._save_progress_sync,
            download_id,
            downloaded_bytes,
            segments,
            time.time(),
        )

    def _get_segments_sync(self, download_id: str) -> list[SegmentRecord]:
        conn = self._require_conn()
        rows = conn.execute(
            "SELECT * FROM segments WHERE download_id = ? ORDER BY segment_index ASC;",
            (download_id,),
        ).fetchall()
        return [
            SegmentRecord(
                id=row["id"],
                download_id=row["download_id"],
                segment_index=row["segment_index"],
                start_byte=row["start_byte"],
                end_byte=row["end_byte"],
                downloaded_bytes=row["downloaded_bytes"],
                status=SegmentStatus(row["status"]),
                updated_at=row["updated_at"],
            )
            for row in rows
        ]

    async def get_segments(self, download_id: str) -> list[SegmentRecord]:
        """Fetch all segments for a download ordered by index."""
        return await self._run(self._get_segments_sync, download_id)

    # ------------------------------------------------------------------
    # Settings
    # ------------------------------------------------------------------

    def _get_setting_sync(self, key: str, default: str | None) -> str | None:
        conn = self._require_conn()
        row = conn.execute("SELECT value FROM settings WHERE key = ?;", (key,)).fetchone()
        return str(row["value"]) if row else default

    async def get_setting(self, key: str, default: str | None = None) -> str | None:
        """Get a configuration setting value."""
        return await self._run(self._get_setting_sync, key, default)

    def _set_setting_sync(self, key: str, value: str) -> None:
        conn = self._require_conn()
        conn.execute(
            """
            INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at;
            """,
            (key, value, time.time()),
        )
        conn.commit()

    async def set_setting(self, key: str, value: str) -> None:
        """Persist a configuration setting value."""
        await self._run(self._set_setting_sync, key, value)

    # ------------------------------------------------------------------
    # Download Stats & Theme Unlocks
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_active_days(raw: str | None) -> list[str]:
        if not raw:
            return []
        try:
            loaded = json.loads(raw)
            if isinstance(loaded, list):
                return sorted({str(d) for d in loaded if d})
        except json.JSONDecodeError:
            pass
        return []

    def _get_download_stats_sync(self) -> DownloadStats:
        conn = self._require_conn()
        row = conn.execute("SELECT * FROM download_stats WHERE id = 1;").fetchone()
        if row is None:
            return DownloadStats()
        days = self._parse_active_days(row["active_days_json"])
        return DownloadStats(
            total_bytes=int(row["total_bytes"]),
            completed_count=int(row["completed_count"]),
            video_count=int(row["video_count"]),
            media_completed_count=int(row["media_completed_count"]),
            resume_count=int(row["resume_count"]),
            active_days=tuple(days),
        )

    async def get_download_stats(self) -> DownloadStats:
        """Fetch persistent cumulative download statistics."""
        return await self._run(self._get_download_stats_sync)

    def _record_download_completed_sync(
        self,
        download_id: str,
        bytes_count: int,
        is_video: bool,
        is_media: bool,
        day_str: str,
    ) -> tuple[DownloadStats, bool]:
        conn = self._require_conn()
        now = time.time()
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO counted_download_events (download_id, event_kind, counted_at)
            VALUES (?, 'completed', ?);
            """,
            (download_id, now),
        )
        if cur.rowcount == 0:
            return self._get_download_stats_sync(), False

        current = self._get_download_stats_sync()
        days = sorted({*current.active_days, day_str})
        conn.execute(
            """
            UPDATE download_stats SET
                total_bytes = total_bytes + ?,
                completed_count = completed_count + 1,
                video_count = video_count + ?,
                media_completed_count = media_completed_count + ?,
                active_days_json = ?,
                updated_at = ?
            WHERE id = 1;
            """,
            (
                max(0, int(bytes_count)),
                1 if is_video else 0,
                1 if is_media else 0,
                json.dumps(days),
                now,
            ),
        )
        conn.commit()
        return self._get_download_stats_sync(), True

    async def record_download_completed(
        self,
        download_id: str,
        bytes_count: int,
        is_video: bool = False,
        is_media: bool = False,
        day_str: str | None = None,
    ) -> tuple[DownloadStats, bool]:
        """Atomically record a completed download once per download_id."""
        day = day_str or datetime.now().strftime("%Y-%m-%d")
        return await self._run(
            self._record_download_completed_sync,
            download_id,
            bytes_count,
            is_video,
            is_media,
            day,
        )

    def _record_download_resumed_sync(
        self,
        download_id: str,
        day_str: str,
    ) -> tuple[DownloadStats, bool]:
        conn = self._require_conn()
        now = time.time()
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO counted_download_events (download_id, event_kind, counted_at)
            VALUES (?, 'resumed', ?);
            """,
            (download_id, now),
        )
        if cur.rowcount == 0:
            return self._get_download_stats_sync(), False

        current = self._get_download_stats_sync()
        days = sorted({*current.active_days, day_str})
        conn.execute(
            """
            UPDATE download_stats SET
                resume_count = resume_count + 1,
                active_days_json = ?,
                updated_at = ?
            WHERE id = 1;
            """,
            (json.dumps(days), now),
        )
        conn.commit()
        return self._get_download_stats_sync(), True

    async def record_download_resumed(
        self,
        download_id: str,
        day_str: str | None = None,
    ) -> tuple[DownloadStats, bool]:
        """Atomically record a resumed download once per download_id."""
        day = day_str or datetime.now().strftime("%Y-%m-%d")
        return await self._run(self._record_download_resumed_sync, download_id, day)

    def _list_unlocked_themes_sync(self) -> dict[str, bool]:
        conn = self._require_conn()
        rows = conn.execute("SELECT theme_id, notified FROM unlocked_themes;").fetchall()
        return {str(row["theme_id"]): bool(row["notified"]) for row in rows}

    async def list_unlocked_themes(self) -> dict[str, bool]:
        """Return `{theme_id: notified}` for all unlocked themes persisted in SQLite."""
        return await self._run(self._list_unlocked_themes_sync)

    def _unlock_theme_sync(self, theme_id: str, notified: bool) -> bool:
        conn = self._require_conn()
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO unlocked_themes (theme_id, unlocked_at, notified)
            VALUES (?, ?, ?);
            """,
            (theme_id, time.time(), 1 if notified else 0),
        )
        conn.commit()
        return cur.rowcount > 0

    async def unlock_theme(self, theme_id: str, notified: bool = False) -> bool:
        """Persist a newly unlocked theme; return True if newly unlocked."""
        return await self._run(self._unlock_theme_sync, theme_id, notified)

    def _mark_theme_notified_sync(self, theme_id: str) -> None:
        conn = self._require_conn()
        conn.execute(
            """
            INSERT INTO unlocked_themes (theme_id, unlocked_at, notified)
            VALUES (?, ?, 1)
            ON CONFLICT(theme_id) DO UPDATE SET notified = 1;
            """,
            (theme_id, time.time()),
        )
        conn.commit()

    async def mark_theme_notified(self, theme_id: str) -> None:
        """Mark an unlocked theme's notification as shown so it will not repeat after restart."""
        await self._run(self._mark_theme_notified_sync, theme_id)
