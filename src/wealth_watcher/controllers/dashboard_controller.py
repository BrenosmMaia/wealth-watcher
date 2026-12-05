"""HTTP controller for health check, dashboard overview, and income endpoints."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query

from wealth_watcher.services import PerformanceService, PortfolioService

router = APIRouter(prefix="/api", tags=["Dashboard"])
_portfolio_service = PortfolioService()
_performance_service = PerformanceService()


@router.get("/health")
def health() -> dict[str, Any]:
    """Return a lightweight health-check payload.

    Returns:
        Service status dictionary.
    """
    return {"status": "ok", "service": "wealth-watcher"}


@router.get("/dashboard")
def get_dashboard() -> dict[str, Any]:
    """Return consolidated portfolio metrics, charts, and recent transactions.

    Returns:
        Full dashboard payload.
    """
    return _portfolio_service.get_dashboard()


@router.get("/income")
def get_income_summary() -> dict[str, Any]:
    """Return realized P&L and dividend history summaries.

    Returns:
        Income report dictionary.
    """
    return _portfolio_service.get_income_summary()


@router.get("/performance")
async def get_performance(
    period: Annotated[str, Query(pattern="^(all|12m|ytd|6m)$")] = "all",
) -> dict[str, Any]:
    """Return portfolio performance compared against CDI, IPCA, IBOVESPA, and S&P 500.

    Args:
        period: Lookback window (``"all"``, ``"12m"``, ``"ytd"``, or ``"6m"``).

    Returns:
        Performance report dictionary with risk metrics and cumulative series.
    """
    return await _performance_service.get_performance(period=period)
