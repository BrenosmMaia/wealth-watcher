"""Structured logging helpers for external upstream API observability."""

from __future__ import annotations

import logging

MAX_ERROR_DETAIL_LEN = 200


def log_upstream_error(
    logger: logging.Logger,
    *,
    provider: str,
    target: str,
    status_code: int | None = None,
    error: object = "",
) -> None:
    """Emit a standardized single-line WARNING log for an external API failure.

    Only public provider/symbol metadata and truncated error details are logged;
    never pass user-identifying or vault data into ``target`` or ``error``.

    Args:
        logger: Calling module logger.
        provider: External API provider name (e.g., ``"yahoo"``, ``"coingecko"``, ``"bcb"``).
        target: Public symbol, pair, or series identifier being queried.
        status_code: Optional HTTP status code when the upstream returned a non-200 response.
        error: Optional exception instance or response text excerpt.
    """
    detail = " ".join(str(error or "").split())[:MAX_ERROR_DETAIL_LEN]
    if status_code is not None:
        logger.warning(
            "Upstream API error: provider=%s target=%s status=%s detail=%s",
            provider,
            target,
            status_code,
            detail or "non-200 response",
        )
        return
    logger.warning(
        "Upstream API error: provider=%s target=%s error=%s",
        provider,
        target,
        detail or "request failed",
    )
