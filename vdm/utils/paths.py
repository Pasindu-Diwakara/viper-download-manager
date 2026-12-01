"""Cross-platform path helpers and legacy data migration for VDM."""

from __future__ import annotations

import os
import shutil
import sqlite3
import sys
from dataclasses import dataclass, field
from pathlib import Path

_MIGRATION_MARKER = ".migrated_from_viperdl"


@dataclass(slots=True)
class MigrationResult:
    """Summary of migrating user data from a legacy ViperDL directory to VDM."""

    migrated: bool = False
    source_dir: Path | None = None
    target_dir: Path | None = None
    db_migrated: bool = False
    copied_items: list[str] = field(default_factory=list)


def get_legacy_app_data_dirs() -> list[Path]:
    """Return candidate legacy ViperDL per-user data directories for this OS."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        return [base / "ViperDL"]
    if sys.platform == "darwin":
        return [Path.home() / "Library" / "Application Support" / "ViperDL"]
    base = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    return [base / "viperdl", base / "ViperDL"]


def _migrate_sqlite_db(legacy_db: Path, target_db: Path) -> bool:
    """Safely copy `viperdl.db` (folding any WAL journal) to `vdm.db`."""
    tmp_db = target_db.parent / f"._{target_db.name}.migrate_tmp"
    wal_src = Path(f"{legacy_db}-wal")
    shm_src = Path(f"{legacy_db}-shm")
    tmp_wal = Path(f"{tmp_db}-wal")
    tmp_shm = Path(f"{tmp_db}-shm")

    for p in (tmp_db, tmp_wal, tmp_shm):
        p.unlink(missing_ok=True)

    try:
        shutil.copy2(legacy_db, tmp_db)
        if wal_src.exists():
            shutil.copy2(wal_src, tmp_wal)
        if shm_src.exists():
            shutil.copy2(shm_src, tmp_shm)

        if tmp_wal.exists():
            try:
                with sqlite3.connect(str(tmp_db)) as conn:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass

        for journal_tmp, target_suffix in ((tmp_wal, "-wal"), (tmp_shm, "-shm")):
            if journal_tmp.exists():
                if journal_tmp.stat().st_size > 0:
                    shutil.copy2(journal_tmp, Path(f"{target_db}{target_suffix}"))
                journal_tmp.unlink(missing_ok=True)

        os.replace(tmp_db, target_db)
        return True
    except OSError:
        for p in (tmp_db, tmp_wal, tmp_shm):
            p.unlink(missing_ok=True)
        return False


def migrate_legacy_app_data(
    target_dir: Path | None = None,
    *,
    legacy_dirs: list[Path] | None = None,
) -> MigrationResult:
    """Non-destructively migrate user DB, settings, overrides, and logs from ViperDL to VDM."""
    dest = target_dir if target_dir is not None else _compute_app_data_dir()
    result = MigrationResult(target_dir=dest)
    marker = dest / _MIGRATION_MARKER
    target_db = dest / "vdm.db"

    if marker.exists():
        return result

    candidates = legacy_dirs if legacy_dirs is not None else get_legacy_app_data_dirs()
    source: Path | None = None
    for cand in candidates:
        if cand.resolve() == dest.resolve():
            continue
        if cand.exists() and cand.is_dir():
            if (cand / "viperdl.db").exists() or any(cand.iterdir()):
                source = cand
                break

    if source is None:
        return result

    dest.mkdir(parents=True, exist_ok=True)
    result.source_dir = source

    legacy_db = source / "viperdl.db"
    if legacy_db.exists() and not target_db.exists():
        if _migrate_sqlite_db(legacy_db, target_db):
            result.db_migrated = True
            result.copied_items.append("vdm.db")

    # Migrate yt_dlp_override directory if present.
    legacy_override = source / "yt_dlp_override"
    target_override = dest / "yt_dlp_override"
    if legacy_override.is_dir() and not target_override.exists():
        try:
            shutil.copytree(legacy_override, target_override)
            result.copied_items.append("yt_dlp_override")
        except OSError:
            pass

    # Migrate logs cleanly (renaming viperdl.log* -> vdm.log* without clobbering active logs).
    legacy_logs = source / "logs"
    if legacy_logs.is_dir():
        target_logs = dest / "logs"
        target_logs.mkdir(parents=True, exist_ok=True)
        for entry in legacy_logs.iterdir():
            if not entry.is_file():
                continue
            new_name = (
                entry.name.replace("viperdl.log", "vdm.log")
                if entry.name.startswith("viperdl.log")
                else entry.name
            )
            dst_file = target_logs / new_name
            if not dst_file.exists():
                try:
                    shutil.copy2(entry, dst_file)
                    result.copied_items.append(f"logs/{new_name}")
                except OSError:
                    pass

    # Copy any remaining files or folders not tied to old DB filenames.
    skip_names = {"viperdl.db", "viperdl.db-wal", "viperdl.db-shm", "logs", "yt_dlp_override"}
    for entry in source.iterdir():
        if entry.name in skip_names:
            continue
        dst_entry = dest / entry.name
        if dst_entry.exists():
            continue
        try:
            if entry.is_dir():
                shutil.copytree(entry, dst_entry)
            elif entry.is_file():
                shutil.copy2(entry, dst_entry)
            result.copied_items.append(entry.name)
        except OSError:
            pass

    try:
        marker.write_text(f"migrated_from={source}\n", encoding="utf-8")
    except OSError:
        pass
    result.migrated = bool(result.db_migrated or result.copied_items)
    return result


def _compute_app_data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        return base / "VDM"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "VDM"
    base = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    return base / "vdm"


def get_app_data_dir(create: bool = True) -> Path:
    """Return the per-user application data directory for VDM (migrating legacy ViperDL data)."""
    path = _compute_app_data_dir()
    if create:
        path.mkdir(parents=True, exist_ok=True)
        migrate_legacy_app_data(path)
    return path


def get_default_db_path() -> Path:
    """Return the default SQLite database file path."""
    return get_app_data_dir() / "vdm.db"


def get_default_log_dir(create: bool = True) -> Path:
    """Return the directory for log files."""
    log_dir = get_app_data_dir(create=create) / "logs"
    if create:
        log_dir.mkdir(parents=True, exist_ok=True)
    return log_dir


def get_default_downloads_dir() -> Path:
    """Return the user's default Downloads folder."""
    downloads = Path.home() / "Downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    return downloads
