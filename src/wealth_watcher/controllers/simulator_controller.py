"""HTTP controller for historical single-asset return simulation endpoints."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query

from wealth_watcher.models.domain import ResourceNotFoundError, ValidationError
from wealth_watcher.models.schemas import (
    PortfolioSimulationRequestPayload,
    SimulatorRequestPayload,
)
from wealth_watcher.services import SimulatorService

router = APIRouter(prefix="/api/simulator", tags=["Simulator"])
_simulator_service = SimulatorService()


@router.get("/price")
async def lookup_simulator_price(
    asset_kind: Annotated[str, Query(min_length=1, max_length=32)],
    purchase_date: Annotated[str, Query(min_length=10, max_length=10)],
    symbol: Annotated[str, Query(max_length=32)] = "",
    currency_code: Annotated[str, Query(max_length=16)] = "",
) -> dict[str, Any]:
    """Fetch the historical BRL closing price on or right after ``purchase_date``.

    Args:
        asset_kind: Asset class (e.g., ``"Ação"``, ``"FII"``, ``"Criptomoeda"``, ``"Moeda"``).
        purchase_date: Target ISO date (``YYYY-MM-DD``).
        symbol: Ticker symbol for market-traded assets.
        currency_code: ISO currency code when ``asset_kind == "Moeda"``.

    Returns:
        Historical price lookup payload.

    Raises:
        HTTPException: 400 if inputs are invalid or historical data is unavailable.
    """
    try:
        return await _simulator_service.lookup_historical_price(
            asset_kind=asset_kind,
            purchase_date=purchase_date,
            symbol=symbol,
            currency_code=currency_code,
        )
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/simulate")
async def simulate_assets(payload: SimulatorRequestPayload) -> dict[str, Any]:
    """Simulate historical return curves for one or more assets and optional benchmarks.

    Args:
        payload: List of simulated assets and optional CDI/Ibovespa benchmark flags.

    Returns:
        Simulation response with per-asset metrics, curves, and benchmark series.

    Raises:
        HTTPException: 400 if any item is invalid or market history is unavailable.
    """
    try:
        return await _simulator_service.simulate(payload)
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/portfolio")
async def simulate_portfolio(payload: PortfolioSimulationRequestPayload) -> dict[str, Any]:
    """Simulate a consolidated multi-asset portfolio (simplified % or complete ledger).

    Args:
        payload: Portfolio simulation configuration (simplified allocations or dated transactions).

    Returns:
        Consolidated portfolio curve, summary KPIs, per-asset breakdown, and benchmarks.

    Raises:
        HTTPException: 400 if inputs are invalid or market history is unavailable.
    """
    try:
        return await _simulator_service.simulate_portfolio(payload)
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/asset-history")
async def get_asset_return_history(
    product: Annotated[str, Query(min_length=1, max_length=255)],
) -> dict[str, Any]:
    """Return daily historical return curve for an existing portfolio asset.

    Args:
        product: Exact product identifier stored in the user's ledger.

    Returns:
        Dictionary containing ``product``, ``source``, and daily ``points``.

    Raises:
        HTTPException: 404 if the asset does not exist.
    """
    try:
        return await _simulator_service.get_asset_daily_history(product)
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
