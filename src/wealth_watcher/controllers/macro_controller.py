"""HTTP controller for the macroeconomic forecast and portfolio exposure scenario."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query

from wealth_watcher.services import MacroService

router = APIRouter(prefix="/api/macro", tags=["Macro"])
_macro_service = MacroService()


@router.get("/scenario")
async def get_macro_scenario(
    force_refresh: Annotated[bool, Query()] = False,
) -> dict[str, Any]:
    """Return BCB Focus forecasts, COPOM/FED odds, US Treasuries, calendar, and portfolio exposure.

    Args:
        force_refresh: When ``True``, bypasses in-memory TTL caches and re-fetches upstream data.

    Returns:
        Consolidated macroeconomic scenario dictionary.
    """
    return await _macro_service.get_macro_scenario(force_refresh=force_refresh)
