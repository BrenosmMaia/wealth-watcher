"""Unit tests for PerformanceService and the /api/performance endpoint."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, cast

import httpx
import pytest

from tests.conftest import run_coro
from wealth_watcher.controllers import dashboard_controller
from wealth_watcher.services.performance_service import (
    PerformanceService,
    _annual_pct_to_monthly_rate,
    _compute_max_drawdown,
    _compute_monthly_portfolio_returns,
    _compute_risk_metrics,
    _fetch_yahoo_monthly_returns,
    _filter_by_period,
    clear_benchmark_cache,
)


class _FakeResponse:
    def __init__(self, status_code: int, payload: Any) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> Any:
        return self._payload


class _FakeAsyncClient:
    def __init__(
        self,
        responses: dict[str, _FakeResponse] | None = None,
        *,
        raise_error: bool = False,
    ) -> None:
        self._responses = responses or {}
        self._raise_error = raise_error

    async def get(self, url: str, **_kwargs: Any) -> _FakeResponse:
        if self._raise_error:
            msg = "network error"
            raise httpx.ConnectError(msg)
        for key, resp in self._responses.items():
            if key in url:
                return resp
        return _FakeResponse(404, {})

    async def __aenter__(self) -> _FakeAsyncClient:
        return self

    async def __aexit__(self, *_args: Any) -> None:
        return None


class _FakePortfolioService:
    def __init__(self, evolution: list[dict[str, Any]]) -> None:
        self._evolution = evolution

    def compute_portfolio(self) -> dict[str, Any]:
        return {
            "as_of": "2026-06-30",
            "settings": {"cdi_annual": "14.15", "ipca_annual": "4.80"},
            "evolution": self._evolution,
        }


@pytest.mark.unit
def test_helper_functions_and_edge_cases() -> None:
    """Cover Modified Dietz, period slicing, max drawdown, and risk metric edge cases."""
    evolution = [
        {"month": "2025-11", "label": "Nov/25", "equity": 0.0, "invested": 0.0},
        {"month": "2025-12", "label": "Dez/25", "equity": 1020.0, "invested": 1000.0},
        {"month": "2026-01", "label": "Jan/26", "equity": 1100.0, "invested": 1000.0},
        {"month": "2026-02", "label": "Fev/26", "equity": 1045.0, "invested": 1000.0},
    ]
    monthly = _compute_monthly_portfolio_returns(evolution)
    assert monthly[0]["rate"] == 0.0
    assert monthly[1]["rate"] > 0.0
    assert monthly[3]["rate"] < 0.0

    assert len(_filter_by_period(monthly, "all")) == 4
    assert len(_filter_by_period(monthly, "36m")) == 4
    assert len(_filter_by_period(monthly, "24m")) == 4
    assert len(_filter_by_period(monthly, "12m")) == 4
    assert len(_filter_by_period(monthly, "6m")) == 4
    assert [m["month"] for m in _filter_by_period(monthly, "ytd")] == ["2026-01", "2026-02"]
    assert [
        m["month"]
        for m in _filter_by_period(monthly, "custom", date_from="2025-12", date_to="2026-01")
    ] == ["2025-12", "2026-01"]
    assert len(_filter_by_period(monthly, "unknown")) == 4
    assert _filter_by_period([], "12m") == []

    assert _compute_max_drawdown([0.1, -0.2, 0.05]) == pytest.approx(-20.0)

    empty_metrics = _compute_risk_metrics([], [], [], [], [])
    assert empty_metrics["total_return_pct"] == 0.0
    assert empty_metrics["best_month"] is None

    single_metrics = _compute_risk_metrics([0.02], [0.01], [0.004], [0.01], ["Jan/26"])
    assert single_metrics["volatility_annual_pct"] == 0.0
    assert single_metrics["sharpe_ratio"] == 0.0
    assert single_metrics["beta_ibov"] == 0.0

    multi_metrics = _compute_risk_metrics(
        [0.05, -0.02, 0.03],
        [0.01, 0.01, 0.01],
        [0.004, 0.004, 0.004],
        [0.04, -0.03, 0.02],
        ["Jan/26", "Fev/26", "Mar/26"],
    )
    assert multi_metrics["volatility_annual_pct"] > 0.0
    assert multi_metrics["beta_ibov"] > 0.0
    assert multi_metrics["positive_months"] == 2
    assert multi_metrics["negative_months"] == 1
    assert multi_metrics["best_month"]["label"] == "Jan/26"
    assert multi_metrics["worst_month"]["label"] == "Fev/26"
    # Extreme negative annual rate is clamped so monthly conversion never returns complex
    clamped = _annual_pct_to_monthly_rate(-200.0)
    assert isinstance(clamped, float)
    assert clamped < 0.0


@pytest.mark.unit
def test_fetch_yahoo_monthly_returns_success_and_failures() -> None:
    """Cover live Yahoo Finance parsing, null close skipping, HTTP 404, and network errors."""
    ts1 = int(datetime(2026, 1, 1, tzinfo=UTC).timestamp())
    ts2 = int(datetime(2026, 2, 1, tzinfo=UTC).timestamp())
    ts3 = int(datetime(2026, 3, 1, tzinfo=UTC).timestamp())
    payload = {
        "chart": {
            "result": [
                {
                    "timestamp": [ts1, ts2, ts3],
                    "indicators": {"quote": [{"close": [100.0, None, 110.0]}]},
                }
            ]
        }
    }
    client = cast(
        httpx.AsyncClient,
        _FakeAsyncClient(
            {
                "%5EBVSP": _FakeResponse(200, payload),
                "%5EEMPTY": _FakeResponse(200, {"chart": {"result": []}}),
            }
        ),
    )
    clear_benchmark_cache()
    live = run_coro(_fetch_yahoo_monthly_returns(client, "^BVSP"))
    assert live == {"2026-03": pytest.approx(0.10)}
    assert run_coro(_fetch_yahoo_monthly_returns(client, "^EMPTY")) == {}

    not_found = run_coro(_fetch_yahoo_monthly_returns(client, "^GSPC"))
    assert not_found == {}

    clear_benchmark_cache()
    err_client = cast(httpx.AsyncClient, _FakeAsyncClient(raise_error=True))
    assert run_coro(_fetch_yahoo_monthly_returns(err_client, "^BVSP")) == {}


@pytest.mark.unit
def test_performance_service_live_fallback_and_controller(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover PerformanceService with live benchmarks, default client, empty history, and route."""
    evolution = [
        {"month": "2026-01", "label": "Jan/26", "equity": 1000.0, "invested": 1000.0},
        {"month": "2026-02", "label": "Fev/26", "equity": 1050.0, "invested": 1000.0},
        {"month": "2026-03", "label": "Mar/26", "equity": 1030.0, "invested": 1000.0},
    ]
    ts1 = int(datetime(2026, 1, 1, tzinfo=UTC).timestamp())
    ts2 = int(datetime(2026, 2, 1, tzinfo=UTC).timestamp())
    ts3 = int(datetime(2026, 3, 1, tzinfo=UTC).timestamp())
    yahoo_ok = _FakeResponse(
        200,
        {
            "chart": {
                "result": [
                    {
                        "timestamp": [ts1, ts2, ts3],
                        "indicators": {"quote": [{"close": [100.0, 104.0, 102.0]}]},
                    }
                ]
            }
        },
    )
    fake_client = cast(
        httpx.AsyncClient,
        _FakeAsyncClient({"%5EBVSP": yahoo_ok, "%5EGSPC": _FakeResponse(500, {})}),
    )

    clear_benchmark_cache()
    svc = PerformanceService(portfolio_service=cast(Any, _FakePortfolioService(evolution)))
    report = run_coro(svc.get_performance(period="all", http_client=fake_client))
    assert report["months_count"] == 3
    assert report["benchmark_sources"]["ibov"] == "live"
    assert report["benchmark_sources"]["sp500"] == "unavailable"
    assert report["unavailable_benchmarks"] == ["S&P 500"]
    assert len(report["series"]) == 3
    assert len(report["monthly_table"]) == 3
    assert len(report["benchmarks"]) == 4

    # Default AsyncClient branch (patched to avoid real network calls).
    monkeypatch.setattr(
        "wealth_watcher.services.performance_service.httpx.AsyncClient",
        lambda **_kw: _FakeAsyncClient(raise_error=True),
    )
    fallback_report = run_coro(svc.get_performance(period="12m"))
    assert fallback_report["benchmark_sources"]["ibov"] == "unavailable"
    assert fallback_report["unavailable_benchmarks"] == ["IBOVESPA", "S&P 500"]

    # Empty evolution branch.
    empty_svc = PerformanceService(portfolio_service=cast(Any, _FakePortfolioService([])))
    empty_report = run_coro(empty_svc.get_performance(period="all"))
    assert empty_report["months_count"] == 0
    assert empty_report["series"] == []

    # Controller delegation.
    monkeypatch.setattr(dashboard_controller, "_performance_service", svc)
    ctrl_report = run_coro(dashboard_controller.get_performance(period="ytd"))
    assert ctrl_report["period"] == "ytd"

    # In-memory TTL cache hit & clear_benchmark_cache.
    clear_benchmark_cache()
    first = run_coro(_fetch_yahoo_monthly_returns(fake_client, "^BVSP", use_cache=True))
    assert first
    error_client = cast(httpx.AsyncClient, _FakeAsyncClient(raise_error=True))
    cached = run_coro(_fetch_yahoo_monthly_returns(error_client, "^BVSP", use_cache=True))
    assert cached == first
    clear_benchmark_cache()
    after_clear = run_coro(_fetch_yahoo_monthly_returns(error_client, "^BVSP", use_cache=True))
    assert after_clear == {}
