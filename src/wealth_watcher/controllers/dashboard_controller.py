"""HTTP controller for health check, dashboard overview, and income endpoints."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query

from wealth_watcher.services import PerformanceService, PortfolioService, SettingsService

router = APIRouter(prefix="/api", tags=["Dashboard"])
_portfolio_service = PortfolioService()
_performance_service = PerformanceService()
_settings_service = SettingsService()


@router.get("/health")
def health() -> dict[str, Any]:
    """Return a readiness health-check payload verifying PostgreSQL connectivity.

    Returns:
        Service status dictionary.

    Raises:
        HTTPException: 503 if PostgreSQL is unreachable.
    """
    if not _settings_service.check_health():
        raise HTTPException(status_code=503, detail="Banco de dados indisponível")
    return {"status": "ok", "service": "wealth-watcher", "database": "ok"}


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
    period: Annotated[str, Query(pattern="^(all|36m|24m|12m|ytd|6m|custom)$")] = "all",
    date_from: Annotated[str | None, Query(max_length=16)] = None,
    date_to: Annotated[str | None, Query(max_length=16)] = None,
) -> dict[str, Any]:
    """Return portfolio performance compared against CDI, IPCA, IBOVESPA, and S&P 500.

    Args:
        period: Lookback window (``"all"``, ``"36m"``, ``"24m"``, ``"12m"``, ``"ytd"``,
            ``"6m"``, or ``"custom"``).
        date_from: Optional start month/date when ``period="custom"``.
        date_to: Optional end month/date when ``period="custom"``.

    Returns:
        Performance report dictionary with risk metrics and cumulative series.
    """
    return await _performance_service.get_performance(
        period=period, date_from=date_from, date_to=date_to
    )
