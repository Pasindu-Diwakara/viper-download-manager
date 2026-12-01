"""Token-bucket speed limiter supporting global and per-download rate caps."""

from __future__ import annotations

import asyncio
import time


class TokenBucketLimiter:
    """Async token-bucket rate limiter in bytes per second (0 = unlimited)."""

    def __init__(self, rate_bps: int = 0) -> None:
        self._rate_bps = max(0, int(rate_bps))
        self._lock = asyncio.Lock()
        self._tokens: float = float(self._capacity())
        self._last_refill: float = time.monotonic()

    @property
    def rate_bps(self) -> int:
        """Return configured rate limit in bytes per second (0 means unlimited)."""
        return self._rate_bps

    def _capacity(self) -> int:
        if self._rate_bps <= 0:
            return 0
        # Allow a modest burst (at least 64 KB or 0.5s of rate) for smooth TCP reads.
        return max(64 * 1024, self._rate_bps // 2)

    def set_rate(self, rate_bps: int) -> None:
        """Update the rate limit in bytes per second (0 disables throttling)."""
        self._rate_bps = max(0, int(rate_bps))
        if self._rate_bps == 0:
            self._tokens = 0.0
        else:
            cap = float(self._capacity())
            self._tokens = min(cap, max(0.0, self._tokens))
        self._last_refill = time.monotonic()

    async def acquire(self, num_bytes: int) -> None:
        """Wait until `num_bytes` are permitted by the rate limit."""
        if num_bytes <= 0 or self._rate_bps <= 0:
            return

        wait_seconds = 0.0
        async with self._lock:
            if self._rate_bps <= 0:
                return
            now = time.monotonic()
            elapsed = max(0.0, now - self._last_refill)
            self._last_refill = now

            cap = float(self._capacity())
            self._tokens = min(cap, self._tokens + elapsed * self._rate_bps)

            if self._tokens >= num_bytes:
                self._tokens -= num_bytes
                return

            deficit = num_bytes - self._tokens
            self._tokens -= num_bytes
            wait_seconds = deficit / self._rate_bps

        if wait_seconds > 0:
            await asyncio.sleep(wait_seconds)


class CompositeSpeedLimiter:
    """Applies both a global limiter and an optional per-download limiter."""

    def __init__(
        self,
        global_limiter: TokenBucketLimiter,
        download_limiter: TokenBucketLimiter | None = None,
    ) -> None:
        self.global_limiter = global_limiter
        self.download_limiter = download_limiter

    async def acquire(self, num_bytes: int) -> None:
        """Acquire byte allowance from both per-download and global buckets."""
        if num_bytes <= 0:
            return
        if self.download_limiter is not None and self.download_limiter.rate_bps > 0:
            await self.download_limiter.acquire(num_bytes)
        if self.global_limiter.rate_bps > 0:
            await self.global_limiter.acquire(num_bytes)
