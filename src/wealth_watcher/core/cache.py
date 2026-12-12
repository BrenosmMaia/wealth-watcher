"""Bounded, thread-safe in-memory TTL and date-range caches for public market data."""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from datetime import date
from typing import Any

HOT_CACHE_TTL_SECONDS: float = 30 * 60.0
HISTORY_CACHE_TTL_SECONDS: float = 60 * 60.0

_registered_caches: list[Any] = []


def clear_all_caches() -> None:
    """Clear every registered in-memory cache instance (useful for test isolation)."""
    for cache in _registered_caches:
        cache.clear()


class TTLCache[K, V]:
    """Thread-safe bounded LRU cache with monotonic per-entry TTL expiration."""

    def __init__(
        self,
        *,
        ttl_seconds: float,
        max_size: int = 512,
        clock: Callable[[], float] | None = None,
        register: bool = True,
    ) -> None:
        """Initialize the TTL cache.

        Args:
            ttl_seconds: Default entry time-to-live in seconds.
            max_size: Maximum number of entries retained before LRU eviction.
            clock: Optional monotonic clock callable for deterministic tests.
            register: Whether to register with ``clear_all_caches()``.
        """
        self._ttl_seconds = float(ttl_seconds)
        self._max_size = max(1, int(max_size))
        self._clock = clock or time.monotonic
        self._lock = threading.RLock()
        self._store: OrderedDict[K, tuple[float, V]] = OrderedDict()
        if register:
            _registered_caches.append(self)

    def get(self, key: K) -> V | None:
        """Retrieve a live cached value for ``key``, or ``None`` if absent or expired.

        Args:
            key: Lookup key.

        Returns:
            Cached value if present and unexpired, else ``None``.
        """
        now = self._clock()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if expires_at <= now:
                self._store.pop(key, None)
                return None
            self._store.move_to_end(key)
            return value

    def set(self, key: K, value: V, *, ttl_seconds: float | None = None) -> None:
        """Insert or update ``key`` with a fresh expiration timestamp.

        Args:
            key: Cache key.
            value: Value to store.
            ttl_seconds: Optional TTL override for this entry.
        """
        ttl = self._ttl_seconds if ttl_seconds is None else float(ttl_seconds)
        expires_at = self._clock() + ttl
        with self._lock:
            self._store[key] = (expires_at, value)
            self._store.move_to_end(key)
            while len(self._store) > self._max_size:
                self._store.popitem(last=False)

    def clear(self) -> None:
        """Remove all entries from the cache."""
        with self._lock:
            self._store.clear()

    def __len__(self) -> int:
        """Return the current number of stored entries (including not-yet-evicted ones)."""
        with self._lock:
            return len(self._store)


class DateRangeCache[K, V]:
    """Thread-safe bounded LRU cache supporting superset date-range reuse for time series."""

    def __init__(
        self,
        *,
        ttl_seconds: float = HISTORY_CACHE_TTL_SECONDS,
        max_size: int = 256,
        clock: Callable[[], float] | None = None,
        register: bool = True,
    ) -> None:
        """Initialize the superset date-range cache.

        Args:
            ttl_seconds: Entry time-to-live in seconds.
            max_size: Maximum number of keys retained before LRU eviction.
            clock: Optional monotonic clock callable for deterministic tests.
            register: Whether to register with ``clear_all_caches()``.
        """
        self._ttl_seconds = float(ttl_seconds)
        self._max_size = max(1, int(max_size))
        self._clock = clock or time.monotonic
        self._lock = threading.RLock()
        self._store: OrderedDict[K, tuple[float, date, date, V]] = OrderedDict()
        if register:
            _registered_caches.append(self)

    def get_covering(self, key: K, start: date, end: date) -> V | None:
        """Return a live cached series if its stored window covers ``[start, end]``.

        Args:
            key: Series identifier (e.g., ticker symbol or BCB series ID).
            start: Requested inclusive start date.
            end: Requested inclusive end date.

        Returns:
            Cached payload when live and ``cached_start <= start`` and ``cached_end >= end``,
            otherwise ``None``.
        """
        now = self._clock()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            expires_at, cached_start, cached_end, value = entry
            if expires_at <= now:
                self._store.pop(key, None)
                return None
            if cached_start <= start and cached_end >= end:
                self._store.move_to_end(key)
                return value
            return None

    def set_range(self, key: K, start: date, end: date, value: V) -> None:
        """Store a fetched series window, preserving a wider live window if already cached.

        Args:
            key: Series identifier.
            start: Fetched inclusive start date.
            end: Fetched inclusive end date.
            value: Series payload to store.
        """
        now = self._clock()
        expires_at = now + self._ttl_seconds
        with self._lock:
            existing = self._store.get(key)
            if existing is not None:
                ex_exp, ex_start, ex_end, _ = existing
                if ex_exp > now and ex_start <= start and ex_end >= end:
                    self._store.move_to_end(key)
                    return
            self._store[key] = (expires_at, start, end, value)
            self._store.move_to_end(key)
            while len(self._store) > self._max_size:
                self._store.popitem(last=False)

    def clear(self) -> None:
        """Remove all entries from the cache."""
        with self._lock:
            self._store.clear()

    def __len__(self) -> int:
        """Return the current number of stored keys."""
        with self._lock:
            return len(self._store)
