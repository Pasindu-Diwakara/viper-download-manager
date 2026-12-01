"""Command-line interface for testing the VDM segmented download engine."""

from __future__ import annotations

import argparse
import asyncio
import logging
import re
import signal
import sys
from pathlib import Path

from vdm.core.engine import DownloadEngine, DownloadRequest
from vdm.core.events import ProgressEvent, StatusChangeEvent
from vdm.db.models import DownloadStatus
from vdm.utils.filename import format_bytes, format_duration, format_speed
from vdm.utils.logging import configure_logging
from vdm.utils.paths import get_default_db_path, get_default_downloads_dir

_RATE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([kmg]?)(?:b(?:/s)?)?\s*$", re.IGNORECASE)


def parse_rate_limit(raw: str | None) -> int:
    """Parse a human rate limit like `500K`, `2M`, or raw bytes/sec."""
    if not raw:
        return 0
    match = _RATE_RE.match(raw)
    if not match:
        raise ValueError(f"Invalid speed limit format: {raw!r} (examples: 512K, 2M, 1048576)")
    value = float(match.group(1))
    suffix = match.group(2).lower()
    multiplier = {"": 1, "k": 1024, "m": 1024**2, "g": 1024**3}[suffix]
    return max(0, int(value * multiplier))


def _render_progress_bar(event: ProgressEvent, bar_width: int = 28) -> str:
    """Format a single-line terminal progress bar with speed and ETA."""
    pct = event.percent
    if pct is not None:
        filled = int(round((pct / 100.0) * bar_width))
        bar = "#" * filled + "-" * (bar_width - filled)
        pct_str = f"{pct:6.2f}%"
        size_str = f"{format_bytes(event.downloaded_bytes)}/{format_bytes(event.total_size)}"
    else:
        bar = "~" * bar_width
        pct_str = "  --.-%"
        size_str = f"{format_bytes(event.downloaded_bytes)}/?"

    speed_str = format_speed(event.speed_bps)
    eta_str = format_duration(event.eta_seconds)
    conns = event.active_connections
    name = event.filename
    if len(name) > 24:
        name = name[:21] + "..."
    return f"[{bar}] {pct_str} | {size_str} | {speed_str} | ETA {eta_str} | {conns} conn | {name}"


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="python -m vdm.cli",
        description="VDM — High-speed segmented download manager CLI",
    )
    parser.add_argument("url", nargs="?", help="Download URL (http/https)")
    parser.add_argument(
        "-o", "--output-dir",
        type=Path,
        default=None,
        help="Destination directory (default: user Downloads folder)",
    )
    parser.add_argument("-n", "--filename", help="Override output filename")
    parser.add_argument(
        "-s", "--segments",
        type=int,
        default=8,
        help="Parallel segments (1-32, default: 8)",
    )
    parser.add_argument(
        "-H", "--header",
        action="append",
        default=[],
        help="Custom HTTP header in 'Key: Value' format (repeatable)",
    )
    parser.add_argument("-c", "--cookie", help="Cookie header string")
    parser.add_argument("-A", "--user-agent", help="Custom User-Agent header")
    parser.add_argument("-e", "--referer", help="Referer URL header")
    parser.add_argument("--auth", help="HTTP Basic Auth credentials as 'user:password'")
    parser.add_argument(
        "--limit",
        default="0",
        help="Speed limit per download (e.g. 500K, 2M, 0 for unlimited)",
    )
    parser.add_argument(
        "--global-limit",
        default="0",
        help="Global speed limit (e.g. 500K, 2M, 0 for unlimited)",
    )
    parser.add_argument("--md5", help="Expected MD5 hex checksum")
    parser.add_argument("--sha256", help="Expected SHA-256 hex checksum")
    parser.add_argument("--resume", metavar="DOWNLOAD_ID", help="Resume an existing download ID")
    parser.add_argument("--list", action="store_true", help="List saved downloads in SQLite")
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="Path to SQLite database (default: per-user app data dir)",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable debug logs")
    return parser


def _parse_headers(raw_headers: list[str]) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for item in raw_headers:
        if ":" not in item:
            raise ValueError(f"Invalid header {item!r}; expected 'Key: Value'")
        key, val = item.split(":", 1)
        parsed[key.strip()] = val.strip()
    return parsed


async def _run_cli(args: argparse.Namespace) -> int:
    global_bps = parse_rate_limit(args.global_limit)
    per_dl_bps = parse_rate_limit(args.limit)
    db_path = args.db if args.db is not None else get_default_db_path()
    output_dir = args.output_dir if args.output_dir is not None else get_default_downloads_dir()

    engine = DownloadEngine(db_path=db_path, global_speed_limit_bps=global_bps)
    await engine.start()

    try:
        if args.list:
            records = await engine.list_downloads()
            if not records:
                print("No downloads recorded.")
                return 0
            for rec in records:
                total = format_bytes(rec.total_size)
                done = format_bytes(rec.downloaded_bytes)
                print(
                    f"{rec.id[:12]}  [{rec.status.value:10s}]  {done}/{total}  "
                    f"{rec.filename}  ({rec.url})"
                )
            return 0

        if not args.resume and not args.url:
            print("Error: provide a URL, --resume <id>, or --list.", file=sys.stderr)
            return 2

        last_line_len = 0

        def on_progress(event: ProgressEvent) -> None:
            nonlocal last_line_len
            line = _render_progress_bar(event)
            pad = " " * max(0, last_line_len - len(line))
            sys.stdout.write(f"\r{line}{pad}")
            sys.stdout.flush()
            last_line_len = len(line)

        def on_status(event: StatusChangeEvent) -> None:
            if event.new_status in (DownloadStatus.PROBING, DownloadStatus.PAUSED, DownloadStatus.FAILED):
                if last_line_len:
                    sys.stdout.write("\n")
                    sys.stdout.flush()
                msg = f"[{event.new_status.value.upper()}] {event.download_id[:12]}"
                if event.error_message:
                    msg += f": {event.error_message}"
                print(msg)

        engine.on_progress(on_progress)
        engine.on_status_change(on_status)

        if args.resume:
            download_id = args.resume
            # Allow partial ID prefix match for convenience.
            if len(download_id) < 32:
                matches = [r for r in await engine.list_downloads() if r.id.startswith(download_id)]
                if len(matches) == 1:
                    download_id = matches[0].id
                elif len(matches) > 1:
                    print(f"Ambiguous download ID prefix: {download_id}", file=sys.stderr)
                    return 2
            print(f"Resuming download {download_id}...")
            await engine.resume_download(download_id)
        else:
            headers = _parse_headers(args.header)
            auth_user: str | None = None
            auth_pass: str | None = None
            if args.auth:
                if ":" not in args.auth:
                    print("Error: --auth must be 'user:password'", file=sys.stderr)
                    return 2
                auth_user, auth_pass = args.auth.split(":", 1)

            checksum_algo: str | None = None
            checksum_expected: str | None = None
            if args.sha256:
                checksum_algo, checksum_expected = "sha256", args.sha256
            elif args.md5:
                checksum_algo, checksum_expected = "md5", args.md5

            request = DownloadRequest(
                url=args.url,
                dest_dir=output_dir,
                filename=args.filename,
                segments=args.segments,
                headers=headers,
                cookies=args.cookie,
                user_agent=args.user_agent,
                referer=args.referer,
                auth_user=auth_user,
                auth_pass=auth_pass,
                speed_limit_bps=per_dl_bps,
                checksum_algo=checksum_algo,
                checksum_expected=checksum_expected,
            )
            download_id = await engine.add_download(request, start_immediately=True)
            print(f"Download ID: {download_id}")

        loop = asyncio.get_running_loop()
        pause_triggered = False

        def handle_sigint() -> None:
            nonlocal pause_triggered
            if not pause_triggered:
                pause_triggered = True
                asyncio.create_task(engine.pause_download(download_id))

        try:
            loop.add_signal_handler(signal.SIGINT, handle_sigint)
        except NotImplementedError:
            # Windows ProactorEventLoop does not support add_signal_handler.
            signal.signal(signal.SIGINT, lambda _s, _f: loop.call_soon_threadsafe(handle_sigint))

        record = await engine.wait_for_download(download_id)
        sys.stdout.write("\n")
        sys.stdout.flush()

        if record.status == DownloadStatus.COMPLETED:
            print(f"Completed: {record.final_path} ({format_bytes(record.downloaded_bytes)})")
            return 0
        if record.status == DownloadStatus.PAUSED:
            print(
                f"Paused at {format_bytes(record.downloaded_bytes)} / "
                f"{format_bytes(record.total_size)}. Resume with:\n"
                f"  python -m vdm.cli --resume {record.id}"
            )
            return 0

        print(f"Failed ({record.status.value}): {record.error_message}", file=sys.stderr)
        return 1
    finally:
        await engine.close()


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(
        level=logging.DEBUG if args.verbose else logging.INFO,
        enable_console=args.verbose,
    )
    try:
        return asyncio.run(_run_cli(args))
    except KeyboardInterrupt:
        return 130
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
