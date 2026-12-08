"""HTTP controller for portfolio positions and asset pricing endpoints."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query

from wealth_watcher.models.domain import ResourceNotFoundError, ValidationError
from wealth_watcher.models.schemas import (
    AssetRegistrationPayload,
    PriceOverridePayload,
    RenameAssetPayload,
)
from wealth_watcher.services import AssetValidationService, MarketService, PortfolioService

router = APIRouter(prefix="/api", tags=["Portfolio"])
_portfolio_service = PortfolioService()
_market_service = MarketService(portfolio_service=_portfolio_service)
_asset_validation_service = AssetValidationService(market_service=_market_service)


@router.get("/positions")
def get_positions(
    *,
    include_closed: Annotated[bool, Query()] = False,
    asset_type: Annotated[str | None, Query()] = None,
    asset_category: Annotated[str | None, Query()] = None,
    asset_subcategory: Annotated[str | None, Query()] = None,
    institution: Annotated[str | None, Query()] = None,
    search: Annotated[str | None, Query()] = None,
) -> dict[str, Any]:
    """List portfolio positions with optional filtering.

    Args:
        include_closed: Whether to include fully redeemed positions.
        asset_type: Optional flat asset class filter.
        asset_category: Optional macro category filter.
        asset_subcategory: Optional subcategory filter.
        institution: Optional institution filter.
        search: Optional case-insensitive search term.

    Returns:
        Dictionary with portfolio summary and filtered position list.
    """
    return _portfolio_service.list_positions(
        include_closed=include_closed,
        asset_type=asset_type,
        asset_category=asset_category,
        asset_subcategory=asset_subcategory,
        institution=institution,
        search=search,
    )


@router.get("/positions/detail")
def get_position_detail(product: Annotated[str, Query()]) -> dict[str, Any]:
    """Return full x-ray metrics and history for a single product.

    Args:
        product: Exact product identifier.

    Returns:
        Detailed asset report dictionary.

    Raises:
        HTTPException: If the requested asset does not exist.
    """
    try:
        return _portfolio_service.get_asset_detail(product)
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.put("/positions/rename")
def rename_position(payload: RenameAssetPayload) -> dict[str, Any]:
    """Rename a free-form (non-market) asset across all its transactions.

    Args:
        payload: Current product name and desired new name.

    Returns:
        Rename summary dictionary.

    Raises:
        HTTPException: 404 if asset is missing, 400 if renaming is not allowed.
    """
    try:
        return _portfolio_service.rename_asset(payload)
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/prices")
def set_price_override(payload: PriceOverridePayload) -> dict[str, Any]:
    """Save a manual unit-price override for a product.

    Args:
        payload: Product name and positive unit price.

    Returns:
        Confirmation dictionary.
    """
    return _portfolio_service.set_manual_price(payload)


@router.delete("/prices")
def delete_price_override(product: Annotated[str, Query()]) -> dict[str, Any]:
    """Delete a saved price override and revert to automatic valuation.

    Args:
        product: Product name whose override should be removed.

    Returns:
        Deletion confirmation dictionary.
    """
    return _portfolio_service.clear_price_override(product)


@router.post("/prices/sync")
async def trigger_price_sync() -> dict[str, Any]:
    """Synchronize live market quotes and Brazilian benchmarks.

    Returns:
        Detailed sync report.
    """
    return await _market_service.sync_market_prices()


@router.get("/prices/lookup")
async def lookup_market_quote(
    symbol: Annotated[str, Query()],
    asset_type: Annotated[str, Query()] = "",
) -> dict[str, Any]:
    """Look up an online quote for any B3, international, or crypto ticker.

    Args:
        symbol: Ticker or market symbol to query.
        asset_type: Optional asset class hint.

    Returns:
        Lookup result containing live price in BRL when found.
    """
    return await _market_service.lookup_quote(symbol, asset_type)


@router.get("/prices/search")
async def search_market_assets(
    q: Annotated[str, Query()] = "",
    asset_type: Annotated[str, Query()] = "",
) -> dict[str, Any]:
    """Search market symbols online for real-time autocomplete.

    Args:
        q: Search query (ticker or company name).
        asset_type: Optional asset class filter.

    Returns:
        Dictionary containing matching market symbol suggestions.
    """
    results = await _market_service.search_assets(q, asset_type)
    return {"results": results}


@router.post("/assets/register", status_code=201)
async def register_validated_asset(payload: AssetRegistrationPayload) -> dict[str, Any]:
    """Strictly validate an asset by type and register its transaction.

    Args:
        payload: Structured, type-adaptive asset registration payload.

    Returns:
        Created transaction summary with resolved canonical product name.

    Raises:
        HTTPException: If validation fails or the market ticker cannot be verified online.
    """
    try:
        return await _asset_validation_service.register_validated_asset(payload)
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
