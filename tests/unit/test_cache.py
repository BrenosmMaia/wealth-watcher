"""Unit tests for bounded, thread-safe TTLCache and DateRangeCache primitives."""

from __future__ import annotations

import asyncio
import logging
from datetime import date

import httpx
import pytest

from wealth_watcher.core.cache import (
    HISTORY_CACHE_TTL_SECONDS,
    HOT_CACHE_TTL_SECONDS,
    DateRangeCache,
    TTLCache,
    clear_all_caches,
)
from wealth_watcher.core.logging_utils import log_upstream_error
from wealth_watcher.core.upstream_http import (
    _is_loop_running,
    get_coingecko_headers,
    reset_upstream_state,
    upstream_get,
    upstream_get_json,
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


def test_log_upstream_error_formats_status_and_exception(caplog: pytest.LogCaptureFixture) -> None:
    """Verify log_upstream_error emits structured single-line WARNING logs."""
    test_logger = logging.getLogger("wealth_watcher.test_upstream")
    with caplog.at_level(logging.WARNING, logger="wealth_watcher.test_upstream"):
        log_upstream_error(
            test_logger,
            provider="coingecko",
            target="bitcoin",
            status_code=429,
            error="Too Many\nRequests",
        )
        log_upstream_error(
            test_logger,
            provider="yahoo",
            target="PETR4.SA",
            error=RuntimeError("timeout"),
        )
    assert len(caplog.records) == 2
    assert "provider=coingecko target=bitcoin status=429 detail=Too Many Requests" in (
        caplog.records[0].message
    )
    assert "provider=yahoo target=PETR4.SA error=timeout" in caplog.records[1].message


def test_upstream_http_pacing_retry_after_and_cooldown(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify upstream_get pacing, 429/503 retries with Retry-After, and rate-limit cooldown."""
    assert not _is_loop_running()

    monkeypatch.delenv("COINGECKO_DEMO_API_KEY", raising=False)
    assert get_coingecko_headers() == {}
    monkeypatch.setenv("COINGECKO_DEMO_API_KEY", "demo-key-123")
    assert get_coingecko_headers() == {"x-cg-demo-api-key": "demo-key-123"}

    test_logger = logging.getLogger("wealth_watcher.test_upstream_http")
    slept: list[float] = []
    now = [100.0]

    async def _fake_sleep(delay: float) -> None:
        slept.append(delay)
        now[0] += delay

    attempts = {"n": 0}

    def retry_handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        url = str(request.url)
        if "retry-ok" in url:
            if attempts["n"] == 1:
                return httpx.Response(429, headers={"Retry-After": "1.5"}, text="slow down")
            if attempts["n"] == 2:
                return httpx.Response(503, headers={"Retry-After": "not-a-number"}, text="busy")
            return httpx.Response(200, json={"ok": True})
        if "always-429" in url:
            return httpx.Response(429, text="rate limited")
        if "net-err" in url:
            raise httpx.ConnectError("offline")
        if "bad-json" in url:
            return httpx.Response(200, text="<html>not json</html>")
        return httpx.Response(200, json={"ok": True})

    async def _run() -> None:
        reset_upstream_state(pacing_enabled=True)
        async with httpx.AsyncClient(transport=httpx.MockTransport(retry_handler)) as client:
            # 1. Proactive pacing between two rapid calls to the same provider
            r1 = await upstream_get(
                client,
                "https://example.com/ok1",
                provider="yahoo",
                target="PETR4",
                logger=test_logger,
                clock=lambda: now[0],
                sleeper=_fake_sleep,
            )
            r2 = await upstream_get(
                client,
                "https://example.com/ok2",
                provider="yahoo",
                target="VALE3",
                logger=test_logger,
                clock=lambda: now[0],
                sleeper=_fake_sleep,
            )
            assert r1 is not None
            assert r2 is not None
            assert any(d > 0 for d in slept)

            # 2. Retry on 429 (with numeric Retry-After) and 503 (invalid Retry-After -> backoff)
            attempts["n"] = 0
            r_rec = await upstream_get(
                client,
                "https://example.com/retry-ok",
                provider="unknown-no-pace",
                target="SYM",
                logger=test_logger,
                max_retries=2,
                clock=lambda: now[0],
                sleeper=_fake_sleep,
            )
            assert r_rec is not None
            assert attempts["n"] == 3
            assert 1.5 in slept

            # 3. Exhausted 429 activates provider cooldown; next call short-circuits immediately
            attempts["n"] = 0
            r_fail = await upstream_get(
                client,
                "https://example.com/always-429",
                provider="coingecko",
                target="btc",
                logger=test_logger,
                max_retries=1,
                clock=lambda: now[0],
                sleeper=_fake_sleep,
            )
            assert r_fail is None
            calls_after_exhaust = attempts["n"]
            r_cool = await upstream_get(
                client,
                "https://example.com/always-429",
                provider="coingecko",
                target="eth",
                logger=test_logger,
                clock=lambda: now[0],
                sleeper=_fake_sleep,
            )
            assert r_cool is None
            assert attempts["n"] == calls_after_exhaust

            # 4. Network error returns None gracefully
            r_net = await upstream_get(
                client,
                "https://example.com/net-err",
                provider="bcb",
                target="sgs.12",
                logger=test_logger,
                clock=lambda: now[0],
                sleeper=_fake_sleep,
            )
            assert r_net is None

            # 5. upstream_get_json decodes JSON, returns None on HTTP error or invalid JSON
            assert await upstream_get_json(
                client,
                "https://example.com/ok1",
                provider="unknown-no-pace",
                target="ok",
                logger=test_logger,
            ) == {"ok": True}
            assert (
                await upstream_get_json(
                    client,
                    "https://example.com/net-err",
                    provider="unknown-no-pace",
                    target="err",
                    logger=test_logger,
                )
                is None
            )
            assert (
                await upstream_get_json(
                    client,
                    "https://example.com/bad-json",
                    provider="unknown-no-pace",
                    target="bad-json",
                    logger=test_logger,
                )
                is None
            )

    asyncio.run(_run())
    reset_upstream_state(pacing_enabled=False)
