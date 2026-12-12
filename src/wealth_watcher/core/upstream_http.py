"""Resilient async HTTP helper with per-provider pacing, 429 backoff, and cooldown."""

from __future__ import annotations

import asyncio
import logging
import os
import secrets
import threading
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from .logging_utils import log_upstream_error

HTTP_OK = 200
RETRYABLE_STATUS_CODES = frozenset({429, 503})
MAX_RETRY_AFTER_SECONDS = 5.0
RATE_LIMIT_COOLDOWN_SECONDS = 60.0

BROWSER_YAHOO_HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json,text/plain,*/*",
    "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": "https://finance.yahoo.com/",
}

PROVIDER_MIN_INTERVAL_SECONDS: dict[str, float] = {
    "yahoo": 0.35,
    "yahoo-history": 0.35,
    "yahoo-benchmark": 0.35,
    "yahoo-search": 0.25,
    "coingecko": 1.0,
    "coinbase": 0.25,
    "bcb": 0.30,
    "awesomeapi": 0.30,
}

_state_lock = threading.RLock()
_last_call_ts: dict[str, float] = {}
_cooldown_until: dict[str, float] = {}
_pacing_enabled = True


def reset_upstream_state(*, pacing_enabled: bool = True) -> None:
    """Reset per-provider pacing timestamps, cooldowns, and pacing flag (for tests)."""
    global _pacing_enabled  # noqa: PLW0603
    with _state_lock:
        _last_call_ts.clear()
        _cooldown_until.clear()
        _pacing_enabled = pacing_enabled


def get_coingecko_headers() -> dict[str, str]:
    """Return optional CoinGecko Demo API key header when configured via environment."""
    api_key = os.environ.get("COINGECKO_DEMO_API_KEY", "").strip()
    return {"x-cg-demo-api-key": api_key} if api_key else {}


def _is_loop_running() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def _parse_retry_after(resp: httpx.Response, attempt: int, base_delay: float) -> float:
    raw_headers = getattr(resp, "headers", None)
    retry_after = raw_headers.get("retry-after") if raw_headers else None
    if retry_after:
        try:
            parsed = float(str(retry_after).strip())
            if parsed > 0:
                return min(parsed, MAX_RETRY_AFTER_SECONDS)
        except ValueError:
            pass
    jitter = secrets.randbelow(250) / 1000.0
    return min(base_delay * (2**attempt) + jitter, MAX_RETRY_AFTER_SECONDS)


async def _pace_provider(
    provider: str,
    *,
    clock: Callable[[], float],
    sleeper: Callable[[float], Awaitable[None]],
) -> None:
    min_interval = PROVIDER_MIN_INTERVAL_SECONDS.get(provider, 0.0)
    if min_interval <= 0:
        return
    with _state_lock:
        if not _pacing_enabled:
            return
        now = clock()
        prev = _last_call_ts.get(provider)
        wait_s = (prev + min_interval - now) if prev is not None else 0.0
        _last_call_ts[provider] = max(now, prev + min_interval) if prev is not None else now
    if wait_s > 0 and _is_loop_running():
        await sleeper(wait_s)


async def upstream_get(
    client: httpx.AsyncClient,
    url: str,
    *,
    provider: str,
    target: str,
    logger: logging.Logger,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    request_timeout: float = 8.0,
    max_retries: int = 2,
    base_delay: float = 0.75,
    clock: Callable[[], float] | None = None,
    sleeper: Callable[[float], Awaitable[None]] | None = None,
) -> httpx.Response | None:
    """Perform a rate-limit-aware async GET with pacing, 429/503 backoff, and cooldown.

    Returns:
        HTTP 200 ``httpx.Response`` on success, or ``None`` after logging a structured
        ``WARNING`` on failure or active rate-limit cooldown.
    """
    now_fn = clock or time.monotonic
    sleep_fn = sleeper or asyncio.sleep

    with _state_lock:
        cd_until = _cooldown_until.get(provider, 0.0)
        if cd_until > now_fn():
            log_upstream_error(
                logger,
                provider=provider,
                target=target,
                status_code=429,
                error="provider in rate-limit cooldown",
            )
            return None

    for attempt in range(max_retries + 1):
        await _pace_provider(provider, clock=now_fn, sleeper=sleep_fn)
        try:
            resp = await client.get(url, params=params, headers=headers, timeout=request_timeout)
        except httpx.HTTPError as exc:
            log_upstream_error(logger, provider=provider, target=target, error=exc)
            return None

        if resp.status_code == HTTP_OK:
            return resp

        if resp.status_code in RETRYABLE_STATUS_CODES and attempt < max_retries:
            delay = _parse_retry_after(resp, attempt, base_delay)
            if _is_loop_running():
                await sleep_fn(delay)
            continue

        if resp.status_code == 429:  # noqa: PLR2004
            with _state_lock:
                _cooldown_until[provider] = now_fn() + RATE_LIMIT_COOLDOWN_SECONDS

        log_upstream_error(
            logger,
            provider=provider,
            target=target,
            status_code=resp.status_code,
            error=getattr(resp, "text", ""),
        )
        return None

    return None  # pragma: no cover


async def upstream_get_json(
    client: httpx.AsyncClient,
    url: str,
    *,
    provider: str,
    target: str,
    logger: logging.Logger,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    request_timeout: float = 8.0,
    max_retries: int = 2,
    base_delay: float = 0.75,
    clock: Callable[[], float] | None = None,
    sleeper: Callable[[float], Awaitable[None]] | None = None,
) -> Any:  # noqa: ANN401
    """Perform ``upstream_get`` and decode JSON safely, logging a WARNING on parse failure.

    Returns:
        Decoded JSON payload on success, or ``None`` on HTTP/parse failure.
    """
    resp = await upstream_get(
        client,
        url,
        provider=provider,
        target=target,
        logger=logger,
        params=params,
        headers=headers,
        request_timeout=request_timeout,
        max_retries=max_retries,
        base_delay=base_delay,
        clock=clock,
        sleeper=sleeper,
    )
    if resp is None:
        return None
    try:
        return resp.json()
    except (ValueError, TypeError) as exc:
        log_upstream_error(logger, provider=provider, target=target, error=exc)
        return None
