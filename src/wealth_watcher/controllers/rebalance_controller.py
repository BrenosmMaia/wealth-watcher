"""HTTP controller for portfolio allocation targets and rebalancing endpoints."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query

from wealth_watcher.models.schemas import RebalanceSimulatePayload, TargetsPayload
from wealth_watcher.services import PortfolioService

router = APIRouter(prefix="/api/rebalance", tags=["Rebalance"])
_portfolio_service = PortfolioService()


@router.get("")
def get_rebalance(
    new_deposit: Annotated[float, Query(ge=0, le=1e12, allow_inf_nan=False)] = 0.0,
) -> dict[str, Any]:
    """Compute portfolio rebalancing and optional deposit allocation plan.

    Args:
        new_deposit: Optional new deposit amount in BRL.

    Returns:
        Rebalancing calculation result.
    """
    return _portfolio_service.compute_rebalancing(new_deposit=new_deposit)


@router.post("/simulate")
def simulate_rebalance(payload: RebalanceSimulatePayload) -> dict[str, Any]:
    """Simulate allocating a new cash deposit toward target asset weights.

    Args:
        payload: Simulation input containing ``new_deposit``.

    Returns:
        Rebalancing plan with projected allocations.
    """
    return _portfolio_service.compute_rebalancing(new_deposit=payload.new_deposit)


@router.put("/targets")
def save_rebalance_targets(payload: TargetsPayload) -> dict[str, Any]:
    """Persist target allocation percentages by asset class.

    Args:
        payload: List of asset class target percentages.

    Returns:
        Recalculated rebalancing snapshot.
    """
    return _portfolio_service.save_rebalance_targets(payload)
