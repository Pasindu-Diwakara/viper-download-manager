"""Unit tests for filename sanitization, Content-Disposition parsing, and categories."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from vdm.utils.categories import classify_filename, classify_source_site, normalize_source_site
from vdm.utils.filename import (
    filename_from_url,
    parse_content_disposition,
    resolve_unique_path,
    sanitize_filename,
)
from vdm.utils.paths import migrate_legacy_app_data


class TestUtils(unittest.TestCase):
    """Tests for filename and category helpers."""

    def test_parse_content_disposition(self) -> None:
        self.assertEqual(
            parse_content_disposition('attachment; filename="archive.tar.gz"'),
            "archive.tar.gz",
        )
        self.assertEqual(
            parse_content_disposition("attachment; filename*=UTF-8''my%20report%20v2.pdf"),
            "my report v2.pdf",
        )
        # Path traversal attempts are reduced to basename.
        self.assertEqual(
            parse_content_disposition('attachment; filename="../../etc/passwd"'),
            "passwd",
        )

    def test_sanitize_filename_reserved_names_and_chars(self) -> None:
        self.assertEqual(sanitize_filename('bad<name>:here?.zip'), "bad_name__here_.zip")
        self.assertEqual(sanitize_filename("CON.txt"), "_CON.txt")
        self.assertEqual(sanitize_filename(".."), "download")

    def test_filename_from_url(self) -> None:
        self.assertEqual(
            filename_from_url("https://example.com/releases/vdm%20app.zip?token=123"),
            "vdm app.zip",
        )
        self.assertEqual(filename_from_url("https://example.com/"), "download")

    def test_resolve_unique_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "file.zip").write_bytes(b"a")
            (root / "file (1).zip.part").write_bytes(b"b")
            unique = resolve_unique_path(root, "file.zip")
            self.assertEqual(unique.name, "file (2).zip")

    def test_classify_filename(self) -> None:
        self.assertEqual(classify_filename("setup.exe"), "Programs")
        self.assertEqual(classify_filename("archive.7z"), "Compressed")
        self.assertEqual(classify_filename("movie.mkv"), "Video")
        self.assertEqual(classify_filename("unknown.xyz"), "Other")

    def test_classify_source_site(self) -> None:
        self.assertEqual(classify_source_site("https://www.youtube.com/watch?v=abc"), "YouTube")
        self.assertEqual(classify_source_site("https://youtu.be/abc"), "YouTube")
        self.assertEqual(classify_source_site("https://music.youtube.com/watch?v=abc"), "YouTube")
        self.assertEqual(classify_source_site("https://www.facebook.com/watch/?v=123"), "Facebook")
        self.assertEqual(classify_source_site("https://fb.watch/xyz/"), "Facebook")
        self.assertEqual(classify_source_site("https://vm.tiktok.com/ZM123/"), "TikTok")
        self.assertEqual(classify_source_site("https://www.instagram.com/reel/abc/"), "Instagram")
        self.assertEqual(classify_source_site("https://twitter.com/user/status/1"), "Twitter/X")
        self.assertEqual(classify_source_site("https://x.com/user/status/2"), "Twitter/X")
        self.assertEqual(classify_source_site("https://vimeo.com/12345"), "Other Sites")
        self.assertEqual(normalize_source_site("Twitter / X"), "Twitter/X")

    def test_migrate_legacy_viperdl_data_preserves_wal_db_settings_and_logs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            legacy_dir = root / "ViperDL"
            new_dir = root / "VDM"
            (legacy_dir / "logs").mkdir(parents=True)
            (legacy_dir / "yt_dlp_override").mkdir(parents=True)
            (legacy_dir / "yt_dlp_override" / "yt_dlp.whl").write_bytes(b"wheel-bytes")
            (legacy_dir / "logs" / "viperdl.log").write_text("old-log-entry\n", encoding="utf-8")

            legacy_db = legacy_dir / "viperdl.db"
            conn = sqlite3.connect(str(legacy_db))
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("CREATE TABLE downloads (id TEXT PRIMARY KEY, filename TEXT)")
            conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
            conn.execute("INSERT INTO downloads VALUES ('dl-1', 'archive.zip')")
            conn.execute("INSERT INTO settings VALUES ('app_settings_v1', '{\"theme\": \"light\"}')")
            conn.commit()
            conn.close()

            res = migrate_legacy_app_data(new_dir, legacy_dirs=[legacy_dir])
            self.assertTrue(res.migrated)
            self.assertTrue(res.db_migrated)
            self.assertTrue((new_dir / "vdm.db").exists())
            self.assertTrue((new_dir / "logs" / "vdm.log").exists())
            self.assertEqual((new_dir / "yt_dlp_override" / "yt_dlp.whl").read_bytes(), b"wheel-bytes")

            check_conn = sqlite3.connect(str(new_dir / "vdm.db"))
            row = check_conn.execute("SELECT filename FROM downloads WHERE id='dl-1'").fetchone()
            setting = check_conn.execute("SELECT value FROM settings WHERE key='app_settings_v1'").fetchone()
            check_conn.close()
            self.assertEqual(row, ("archive.zip",))
            self.assertEqual(setting, ('{"theme": "light"}',))

            # Second run is a safe no-op and does not clobber existing VDM data.
            second = migrate_legacy_app_data(new_dir, legacy_dirs=[legacy_dir])
            self.assertFalse(second.migrated)


if __name__ == "__main__":
    unittest.main()
