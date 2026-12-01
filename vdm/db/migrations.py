"""SQLite schema migrations for VDM."""

from __future__ import annotations

import sqlite3
import time

MIGRATIONS: list[tuple[int, str]] = [
    (
        1,
        """
        CREATE TABLE IF NOT EXISTS downloads (
            id TEXT PRIMARY KEY,
            url TEXT NOT NULL,
            final_url TEXT,
            dest_dir TEXT NOT NULL,
            filename TEXT NOT NULL,
            part_path TEXT NOT NULL,
            final_path TEXT NOT NULL,
            total_size INTEGER,
            downloaded_bytes INTEGER NOT NULL DEFAULT 0,
            supports_ranges INTEGER NOT NULL DEFAULT 0,
            num_segments INTEGER NOT NULL DEFAULT 8,
            etag TEXT,
            last_modified TEXT,
            mime_type TEXT,
            category TEXT NOT NULL DEFAULT 'Other',
            status TEXT NOT NULL DEFAULT 'queued',
            error_message TEXT,
            headers_json TEXT NOT NULL DEFAULT '{}',
            auth_user TEXT,
            auth_pass TEXT,
            speed_limit_bps INTEGER NOT NULL DEFAULT 0,
            checksum_algo TEXT,
            checksum_expected TEXT,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            completed_at REAL
        );

        CREATE INDEX IF NOT EXISTS idx_downloads_status ON downloads(status);
        CREATE INDEX IF NOT EXISTS idx_downloads_category ON downloads(category);
        CREATE INDEX IF NOT EXISTS idx_downloads_created_at ON downloads(created_at DESC);

        CREATE TABLE IF NOT EXISTS segments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            download_id TEXT NOT NULL,
            segment_index INTEGER NOT NULL,
            start_byte INTEGER NOT NULL,
            end_byte INTEGER NOT NULL,
            downloaded_bytes INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'pending',
            updated_at REAL NOT NULL,
            UNIQUE(download_id, segment_index),
            FOREIGN KEY(download_id) REFERENCES downloads(id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_segments_download_id ON segments(download_id);

        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at REAL NOT NULL
        );
        """,
    ),
    (
        2,
        """
        ALTER TABLE downloads ADD COLUMN source_site TEXT NOT NULL DEFAULT '';
        CREATE INDEX IF NOT EXISTS idx_downloads_source_site ON downloads(source_site);
        """,
    ),
    (
        3,
        """
        CREATE TABLE IF NOT EXISTS download_stats (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            total_bytes INTEGER NOT NULL DEFAULT 0,
            completed_count INTEGER NOT NULL DEFAULT 0,
            video_count INTEGER NOT NULL DEFAULT 0,
            media_completed_count INTEGER NOT NULL DEFAULT 0,
            resume_count INTEGER NOT NULL DEFAULT 0,
            active_days_json TEXT NOT NULL DEFAULT '[]',
            updated_at REAL NOT NULL DEFAULT 0
        );
        INSERT OR IGNORE INTO download_stats (id, updated_at) VALUES (1, 0);

        CREATE TABLE IF NOT EXISTS counted_download_events (
            download_id TEXT NOT NULL,
            event_kind TEXT NOT NULL,
            counted_at REAL NOT NULL,
            PRIMARY KEY (download_id, event_kind)
        );

        CREATE TABLE IF NOT EXISTS unlocked_themes (
            theme_id TEXT PRIMARY KEY,
            unlocked_at REAL NOT NULL,
            notified INTEGER NOT NULL DEFAULT 0
        );
        """,
    ),
    (
        4,
        """
        ALTER TABLE downloads ADD COLUMN media_quality TEXT NOT NULL DEFAULT '';
        ALTER TABLE downloads ADD COLUMN thumbnail_path TEXT NOT NULL DEFAULT '';
        """,
    ),
]


def apply_migrations(conn: sqlite3.Connection) -> None:
    """Apply all pending SQLite schema migrations synchronously on the DB thread."""
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA synchronous=NORMAL;")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            applied_at REAL NOT NULL
        );
        """
    )
    applied = {
        row[0] for row in conn.execute("SELECT version FROM schema_migrations;").fetchall()
    }

    now = time.time()
    for version, sql in MIGRATIONS:
        if version in applied:
            continue
        conn.executescript(sql)
        conn.execute(
            "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?);",
            (version, now),
        )
    conn.commit()
