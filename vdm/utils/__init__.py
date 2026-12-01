"""Shared utilities: logging, file naming, category detection, and paths."""

from vdm.utils.categories import (
    SOCIAL_MEDIA_SITES,
    classify_filename,
    classify_source_site,
    normalize_source_site,
)
from vdm.utils.filename import (
    filename_from_url,
    format_bytes,
    format_duration,
    format_speed,
    parse_content_disposition,
    resolve_unique_path,
    sanitize_filename,
)
from vdm.utils.logging import configure_logging, get_logger
from vdm.utils.paths import (
    get_app_data_dir,
    get_default_db_path,
    get_default_downloads_dir,
    get_default_log_dir,
)

__all__ = [
    "SOCIAL_MEDIA_SITES",
    "classify_filename",
    "classify_source_site",
    "configure_logging",
    "filename_from_url",
    "format_bytes",
    "format_duration",
    "format_speed",
    "get_app_data_dir",
    "get_default_db_path",
    "get_default_downloads_dir",
    "get_default_log_dir",
    "get_logger",
    "normalize_source_site",
    "parse_content_disposition",
    "resolve_unique_path",
    "sanitize_filename",
]
