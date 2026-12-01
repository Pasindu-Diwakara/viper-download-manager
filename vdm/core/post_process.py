"""Optional post-download hook runner (e.g. local antivirus scanner)."""

from __future__ import annotations

import asyncio
import shlex
import sys
from dataclasses import dataclass
from pathlib import Path

from vdm.utils.logging import get_logger

logger = get_logger("vdm.core.post_process")


@dataclass(slots=True)
class HookResult:
    """Outcome of executing a post-download command hook."""

    ok: bool
    exit_code: int
    output: str
    command: list[str]


def build_hook_argv(command_template: str, file_path: Path) -> list[str]:
    """Parse `command_template` into argv without shell invocation.

    Replaces `{file}` inside parsed arguments (or appends `str(file_path)` if
    `{file}` was not explicitly placed in the template).
    """
    raw = command_template.strip()
    if not raw:
        raise ValueError("Post-download hook command is empty.")

    tokens = shlex.split(raw, posix=(sys.platform != "win32"))
    # Strip outer quotes preserved by Windows-mode shlex.split.
    cleaned_tokens = [
        tok[1:-1] if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ('"', "'") else tok
        for tok in tokens
    ]
    replaced_any = False
    argv: list[str] = []
    file_str = str(file_path)
    for tok in cleaned_tokens:
        if "{file}" in tok:
            argv.append(tok.replace("{file}", file_str))
            replaced_any = True
        else:
            argv.append(tok)

    if not replaced_any:
        argv.append(file_str)
    return argv


async def run_post_download_hook(
    command_template: str,
    file_path: Path,
    timeout_seconds: float = 120.0,
) -> HookResult:
    """Execute the configured post-download command asynchronously (no shell=True)."""
    argv = build_hook_argv(command_template, file_path)
    logger.info("Running post-download hook: %s", argv[0])

    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        stdout_bytes, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout_seconds)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return HookResult(
            ok=False,
            exit_code=-1,
            output=f"Hook timed out after {timeout_seconds:.0f}s.",
            command=argv,
        )

    output = stdout_bytes.decode("utf-8", errors="replace").strip()
    code = int(proc.returncode or 0)
    return HookResult(
        ok=(code == 0),
        exit_code=code,
        output=output,
        command=argv,
    )
