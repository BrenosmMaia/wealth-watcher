"""Unit tests for bounded, thread-safe TTLCache and DateRangeCache primitives."""

from __future__ import annotations

from datetime import date

import pytest

from wealth_watcher.core.cache import (
    HISTORY_CACHE_TTL_SECONDS,
    HOT_CACHE_TTL_SECONDS,
    DateRangeCache,
    TTLCache,
    clear_all_caches,
)

pytestmark = pytest.mark.unit


def test_ttl_cache_hit_expiry_lru_and_clear() -> None:
    """Verify TTLCache hit/miss, deterministic TTL expiration, LRU eviction, and clear."""
    now = [100.0]
    cache: TTLCache[str, int] = TTLCache(
        ttl_seconds=60.0,
        max_size=2,
        clock=lambda: now[0],
        register=False,
    )
    assert cache.get("missing") is None
    assert len(cache) == 0

    cache.set("a", 1)
    cache.set("b", 2)
    assert len(cache) == 2
    # Touch 'a' so 'b' becomes LRU
    assert cache.get("a") == 1
    cache.set("c", 3, ttl_seconds=10.0)
    assert cache.get("b") is None
    assert cache.get("a") == 1
    assert cache.get("c") == 3

    # Advance past 'c' TTL (10s) while 'a' (60s) stays live
    now[0] = 115.0
    assert cache.get("c") is None
    assert cache.get("a") == 1

    cache.clear()
    assert len(cache) == 0
    assert HOT_CACHE_TTL_SECONDS == 1800.0
    assert HISTORY_CACHE_TTL_SECONDS == 3600.0


def test_date_range_cache_superset_preservation_and_eviction() -> None:
    """Verify DateRangeCache superset reuse, preservation, expiry, LRU eviction, and clear."""
    now = [500.0]
    cache: DateRangeCache[str, list[str]] = DateRangeCache(
        ttl_seconds=3600.0,
        max_size=2,
        clock=lambda: now[0],
        register=False,
    )
    assert cache.get_covering("PETR4", date(2025, 1, 1), date(2025, 6, 1)) is None

    cache.set_range("PETR4", date(2024, 1, 1), date(2025, 12, 31), ["full"])
    assert len(cache) == 1
    # Narrower range is served from superset
    assert cache.get_covering("PETR4", date(2025, 1, 1), date(2025, 6, 1)) == ["full"]
    # Wider range misses
    assert cache.get_covering("PETR4", date(2023, 1, 1), date(2025, 6, 1)) is None

    # Writing a narrower range while superset is live preserves the wider superset
    cache.set_range("PETR4", date(2025, 1, 1), date(2025, 6, 1), ["narrow"])
    assert cache.get_covering("PETR4", date(2024, 2, 1), date(2025, 11, 1)) == ["full"]

    # Writing an even wider range replaces the entry
    cache.set_range("PETR4", date(2022, 1, 1), date(2025, 12, 31), ["wider"])
    assert cache.get_covering("PETR4", date(2022, 6, 1), date(2025, 12, 31)) == ["wider"]

    # LRU eviction at max_size=2
    cache.set_range("VALE3", date(2025, 1, 1), date(2025, 6, 1), ["v"])
    cache.set_range("ITUB4", date(2025, 1, 1), date(2025, 6, 1), ["i"])
    assert len(cache) == 2
    assert cache.get_covering("PETR4", date(2025, 1, 1), date(2025, 6, 1)) is None

    # Expiry eviction
    now[0] = 5000.0
    assert cache.get_covering("ITUB4", date(2025, 1, 1), date(2025, 6, 1)) is None

    # Registered cache cleared by clear_all_caches()
    reg_cache: TTLCache[str, str] = TTLCache(ttl_seconds=60.0)
    reg_cache.set("k", "v")
    clear_all_caches()
    assert reg_cache.get("k") is None
    cache.clear()
    assert len(cache) == 0
