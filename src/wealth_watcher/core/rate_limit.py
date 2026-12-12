"""Lightweight in-memory sliding-window rate limiter for authentication endpoints."""

from __future__ import annotations

import time
from collections import OrderedDict, deque

MAX_TRACKED_KEYS = 2000


class SlidingWindowRateLimiter:
    """Bounded per-key sliding-window rate limiter (zero external dependencies)."""

    def __init__(self, *, max_requests: int = 15, window_seconds: int = 60) -> None:
        """Initialize the rate limiter.

        Args:
            max_requests: Maximum allowed requests per key within the window.
            window_seconds: Sliding window duration in seconds.
        """
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()

    def allow(self, key: str, *, now: float | None = None) -> bool:
        """Record an attempt for ``key`` and return whether it is allowed.

        Args:
            key: Client identifier (e.g., ``"<ip>:<path>"``).
            now: Optional monotonic/epoch timestamp override for deterministic tests.

        Returns:
            ``True`` if within quota, ``False`` if rate-limited.
        """
        ts = time.monotonic() if now is None else now
        cutoff = ts - self.window_seconds
        bucket = self._hits.get(key)
        if bucket is None:
            bucket = deque()
            self._hits[key] = bucket
        else:
            self._hits.move_to_end(key)

        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

        if len(bucket) >= self.max_requests:
            return False

        bucket.append(ts)
        while len(self._hits) > MAX_TRACKED_KEYS:
            self._hits.popitem(last=False)
        return True

    def clear(self) -> None:
        """Reset all tracked client buckets."""
        self._hits.clear()


auth_rate_limiter = SlidingWindowRateLimiter(max_requests=15, window_seconds=60)
account_rate_limiter = SlidingWindowRateLimiter(max_requests=10, window_seconds=60)
