"""Business service for portfolio performance, benchmark comparison, and risk metrics."""

from __future__ import annotations

import logging
import math
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx

from wealth_watcher.core.cache import HISTORY_CACHE_TTL_SECONDS, TTLCache
from wealth_watcher.core.logging_utils import log_upstream_error
from wealth_watcher.core.upstream_http import BROWSER_YAHOO_HEADERS, upstream_get
from wealth_watcher.services.portfolio_service import PortfolioService

logger = logging.getLogger(__name__)

MONTHS_IN_YEAR = 12
YAHOO_HEADERS = BROWSER_YAHOO_HEADERS
YAHOO_BENCHMARK_SYMBOLS: dict[str, str] = {
    "ibov": "^BVSP",
    "sp500": "^GSPC",
}
MIN_SAMPLES_FOR_STD = 2
EPSILON = 1e-12
BENCHMARK_CACHE_TTL_SECONDS = HISTORY_CACHE_TTL_SECONDS
_BENCHMARK_CACHE: TTLCache[str, dict[str, float]] = TTLCache(
    ttl_seconds=BENCHMARK_CACHE_TTL_SECONDS, max_size=32
)


def clear_benchmark_cache() -> None:
    """Clear the in-memory TTL cache for public Yahoo Finance benchmark series."""
    _BENCHMARK_CACHE.clear()


def _annual_pct_to_monthly_rate(annual_pct: float) -> float:
    """Convert an annualized percentage rate into an equivalent monthly decimal rate.

    Args:
        annual_pct: Annualized percentage rate (e.g., ``14.15`` for 14.15% a.a.).

    Returns:
        Monthly decimal return rate.
    """
    base = max(0.01, 1.0 + annual_pct / 100.0)
    return base ** (1.0 / MONTHS_IN_YEAR) - 1.0


def _compute_monthly_portfolio_returns(evolution: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Derive Modified-Dietz monthly return rates from monthly portfolio snapshots.

    Args:
        evolution: Chronological list of monthly ``equity`` and ``invested`` points.

    Returns:
        List of monthly dictionaries containing ``month``, ``label``, and ``rate``.
    """
    results: list[dict[str, Any]] = []
    prev_equity = 0.0
    prev_invested = 0.0

    for point in evolution:
        equity = float(point["equity"])
        invested = float(point["invested"])
        net_flow = invested - prev_invested
        denominator = prev_equity + 0.5 * net_flow
        rate = (equity - prev_equity - net_flow) / denominator if denominator > EPSILON else 0.0
        results.append(
            {
                "month": point["month"],
                "label": point["label"],
                "rate": rate,
            }
        )
        prev_equity = equity
        prev_invested = invested

    return results


LOOKBACK_MONTHS: dict[str, int] = {"36m": 36, "24m": 24, "12m": 12, "6m": 6}


def _filter_by_period(
    monthly_returns: list[dict[str, Any]],
    period: str,
    date_from: str | None = None,
    date_to: str | None = None,
) -> list[dict[str, Any]]:
    """Slice monthly return entries according to the requested lookback period.

    Args:
        monthly_returns: Full chronological monthly return series.
        period: One of ``"all"``, ``"36m"``, ``"24m"``, ``"12m"``, ``"6m"``, ``"ytd"``, or
            ``"custom"``.
        date_from: Optional inclusive start month/date (``YYYY-MM`` or ``YYYY-MM-DD``).
        date_to: Optional inclusive end month/date (``YYYY-MM`` or ``YYYY-MM-DD``).

    Returns:
        Filtered slice of monthly return entries.
    """
    if not monthly_returns or period == "all":
        return monthly_returns
    if period in LOOKBACK_MONTHS:
        return monthly_returns[-LOOKBACK_MONTHS[period] :]
    if period == "ytd":
        latest_year = monthly_returns[-1]["month"][:4]
        return [m for m in monthly_returns if m["month"].startswith(latest_year)]
    if period == "custom":
        from_ym = (date_from or "").strip()[:7]
        to_ym = (date_to or "").strip()[:7]
        return [
            m
            for m in monthly_returns
            if (not from_ym or m["month"] >= from_ym) and (not to_ym or m["month"] <= to_ym)
        ]
    return monthly_returns


async def _fetch_yahoo_monthly_returns(
    client: httpx.AsyncClient,
    symbol: str,
    *,
    use_cache: bool = True,
) -> dict[str, float]:
    """Fetch monthly percentage returns from Yahoo Finance for a market index.

    Args:
        client: Active ``httpx.AsyncClient`` instance.
        symbol: Yahoo Finance index ticker (e.g., ``"^BVSP"``, ``"^GSPC"``).
        use_cache: Whether to read/write the 10-minute in-memory public benchmark cache.

    Returns:
        Mapping of ``"YYYY-MM"`` month keys to monthly decimal return rates.
    """
    if use_cache:
        cached = _BENCHMARK_CACHE.get(symbol)
        if cached is not None:
            return dict(cached)

    resp = await upstream_get(
        client,
        f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(symbol, safe='')}",
        provider="yahoo-benchmark",
        target=symbol,
        logger=logger,
        params={"range": "5y", "interval": "1mo"},
        headers=YAHOO_HEADERS,
        request_timeout=8.0,
    )
    if resp is None:
        return {}
    try:
        data = resp.json()
        result = data["chart"]["result"][0]
        timestamps = result.get("timestamp") or []
        closes = result.get("indicators", {}).get("quote", [{}])[0].get("close") or []
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        log_upstream_error(logger, provider="yahoo-benchmark", target=symbol, error=exc)
        return {}

    month_closes: dict[str, float] = {}
    for ts, close in zip(timestamps, closes, strict=False):
        if close is None or not math.isfinite(float(close)) or float(close) <= 0:
            continue
        dt = datetime.fromtimestamp(int(ts), tz=UTC)
        month_closes[dt.strftime("%Y-%m")] = float(close)

    ordered_months = sorted(month_closes.keys())
    returns: dict[str, float] = {}
    for idx in range(1, len(ordered_months)):
        prev_m = ordered_months[idx - 1]
        curr_m = ordered_months[idx]
        prev_c = month_closes[prev_m]
        curr_c = month_closes[curr_m]
        returns[curr_m] = (curr_c / prev_c) - 1.0
    if use_cache and returns:
        _BENCHMARK_CACHE.set(symbol, dict(returns))
    return returns


def _compound_cumulative(rates: list[float]) -> list[float]:
    """Compute cumulative return percentages from a list of monthly decimal rates.

    Args:
        rates: Chronological monthly decimal return rates.

    Returns:
        Cumulative percentage returns at each point.
    """
    acc = 1.0
    out: list[float] = []
    for rate in rates:
        acc *= 1.0 + rate
        out.append((acc - 1.0) * 100.0)
    return out


def _compute_max_drawdown(rates: list[float]) -> float:
    """Compute the maximum peak-to-trough drawdown percentage for a return series.

    Args:
        rates: Chronological monthly decimal return rates.

    Returns:
        Maximum drawdown as a negative or zero percentage (e.g., ``-8.4``).
    """
    wealth = 1.0
    peak = 1.0
    max_dd = 0.0
    for rate in rates:
        wealth *= 1.0 + rate
        peak = max(peak, wealth)
        drawdown = (wealth - peak) / peak
        max_dd = min(max_dd, drawdown)
    return max_dd * 100.0


def _compute_risk_metrics(
    port_rates: list[float],
    cdi_rates: list[float],
    ipca_rates: list[float],
    ibov_rates: list[float],
    labels: list[str],
) -> dict[str, Any]:
    """Compute traditional return and risk statistics from monthly return series.

    Args:
        port_rates: Portfolio monthly decimal returns.
        cdi_rates: CDI monthly decimal returns.
        ipca_rates: IPCA monthly decimal returns.
        ibov_rates: Ibovespa monthly decimal returns.
        labels: Human-readable month labels matching ``port_rates``.

    Returns:
        Dictionary with CAGR, volatility, Sharpe, Sortino, drawdown, beta, and
        monthly win/loss statistics.
    """
    n = len(port_rates)
    if n == 0:
        return {
            "total_return_pct": 0.0,
            "annualized_return_pct": 0.0,
            "pct_of_cdi": 0.0,
            "real_return_pct": 0.0,
            "volatility_annual_pct": 0.0,
            "sharpe_ratio": 0.0,
            "sortino_ratio": 0.0,
            "max_drawdown_pct": 0.0,
            "beta_ibov": 0.0,
            "positive_months": 0,
            "negative_months": 0,
            "best_month": None,
            "worst_month": None,
        }

    port_cum = math.prod(1.0 + r for r in port_rates) - 1.0
    cdi_cum = math.prod(1.0 + r for r in cdi_rates) - 1.0
    ipca_cum = math.prod(1.0 + r for r in ipca_rates) - 1.0

    ann_port = ((1.0 + port_cum) ** (MONTHS_IN_YEAR / n) - 1.0) if (1.0 + port_cum) > 0 else -1.0
    ann_cdi = (1.0 + cdi_cum) ** (MONTHS_IN_YEAR / n) - 1.0
    pct_of_cdi = (port_cum / cdi_cum * 100.0) if abs(cdi_cum) > EPSILON else 0.0
    real_return = ((1.0 + port_cum) / (1.0 + ipca_cum) - 1.0) if (1.0 + ipca_cum) > 0 else 0.0

    mean_p = sum(port_rates) / n
    if n >= MIN_SAMPLES_FOR_STD:
        variance = sum((r - mean_p) ** 2 for r in port_rates) / (n - 1)
        vol_monthly = math.sqrt(variance)
    else:
        vol_monthly = 0.0
    vol_annual = vol_monthly * math.sqrt(MONTHS_IN_YEAR)

    sharpe = (ann_port - ann_cdi) / vol_annual if vol_annual > EPSILON else 0.0

    downside_diffs = [min(0.0, p - c) for p, c in zip(port_rates, cdi_rates, strict=True)]
    downside_sq = sum(d * d for d in downside_diffs) / n
    downside_annual = math.sqrt(downside_sq) * math.sqrt(MONTHS_IN_YEAR)
    sortino = (ann_port - ann_cdi) / downside_annual if downside_annual > EPSILON else 0.0

    mean_b = sum(ibov_rates) / n
    var_b = sum((b - mean_b) ** 2 for b in ibov_rates)
    if var_b > EPSILON:
        cov_pb = sum(
            (p - mean_p) * (b - mean_b) for p, b in zip(port_rates, ibov_rates, strict=True)
        )
        beta_ibov = cov_pb / var_b
    else:
        beta_ibov = 0.0

    best_idx = max(range(n), key=lambda i: port_rates[i])
    worst_idx = min(range(n), key=lambda i: port_rates[i])

    return {
        "total_return_pct": port_cum * 100.0,
        "annualized_return_pct": ann_port * 100.0,
        "pct_of_cdi": pct_of_cdi,
        "real_return_pct": real_return * 100.0,
        "volatility_annual_pct": vol_annual * 100.0,
        "sharpe_ratio": sharpe,
        "sortino_ratio": sortino,
        "max_drawdown_pct": _compute_max_drawdown(port_rates),
        "beta_ibov": beta_ibov,
        "positive_months": sum(1 for r in port_rates if r > 0),
        "negative_months": sum(1 for r in port_rates if r < 0),
        "best_month": {"label": labels[best_idx], "return_pct": port_rates[best_idx] * 100.0},
        "worst_month": {"label": labels[worst_idx], "return_pct": port_rates[worst_idx] * 100.0},
    }


class PerformanceService:
    """Service computing portfolio return series, benchmark comparisons, and risk metrics."""

    def __init__(self, portfolio_service: PortfolioService | None = None) -> None:
        """Initialize the service with a portfolio service dependency.

        Args:
            portfolio_service: Optional ``PortfolioService`` override for testing.
        """
        self._portfolio_service = portfolio_service or PortfolioService()

    async def get_performance(
        self,
        period: str = "all",
        *,
        date_from: str | None = None,
        date_to: str | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        """Compute cumulative benchmark comparison and quantitative risk metrics.

        Args:
            period: Lookback filter (``"all"``, ``"36m"``, ``"24m"``, ``"12m"``, ``"ytd"``,
                ``"6m"``, or ``"custom"``).
            date_from: Optional start month/date for ``"custom"`` period.
            date_to: Optional end month/date for ``"custom"`` period.
            http_client: Optional ``httpx.AsyncClient`` for benchmark fetching.

        Returns:
            Performance report dictionary with ``metrics``, ``series``,
            ``benchmarks``, ``monthly_table``, and ``benchmark_sources``.
        """
        portfolio = self._portfolio_service.compute_portfolio()
        settings = portfolio["settings"]
        evolution = portfolio["evolution"]

        cdi_annual = float(settings.get("cdi_annual", 14.15))
        ipca_annual = float(settings.get("ipca_annual", 4.8))
        cdi_monthly = _annual_pct_to_monthly_rate(cdi_annual)
        ipca_monthly = _annual_pct_to_monthly_rate(ipca_annual)

        full_monthly = _compute_monthly_portfolio_returns(evolution)
        filtered = _filter_by_period(full_monthly, period, date_from=date_from, date_to=date_to)

        live_ibov: dict[str, float] = {}
        live_sp500: dict[str, float] = {}
        if filtered:
            if http_client is None:
                async with httpx.AsyncClient(timeout=8.0) as client:
                    live_ibov = await _fetch_yahoo_monthly_returns(
                        client, YAHOO_BENCHMARK_SYMBOLS["ibov"]
                    )
                    live_sp500 = await _fetch_yahoo_monthly_returns(
                        client, YAHOO_BENCHMARK_SYMBOLS["sp500"]
                    )
            else:
                live_ibov = await _fetch_yahoo_monthly_returns(
                    http_client, YAHOO_BENCHMARK_SYMBOLS["ibov"], use_cache=False
                )
                live_sp500 = await _fetch_yahoo_monthly_returns(
                    http_client, YAHOO_BENCHMARK_SYMBOLS["sp500"], use_cache=False
                )

        months = [m["month"] for m in filtered]
        labels = [m["label"] for m in filtered]
        port_rates = [m["rate"] for m in filtered]
        cdi_rates = [cdi_monthly for _ in filtered]
        ipca_rates = [ipca_monthly for _ in filtered]

        ibov_available = any(m in live_ibov for m in months)
        sp500_available = any(m in live_sp500 for m in months)
        ibov_rates = [live_ibov.get(m, 0.0) for m in months] if ibov_available else []
        sp500_rates = [live_sp500.get(m, 0.0) for m in months] if sp500_available else []

        port_cum_series = _compound_cumulative(port_rates)
        cdi_cum_series = _compound_cumulative(cdi_rates)
        ipca_cum_series = _compound_cumulative(ipca_rates)
        ibov_cum_series = _compound_cumulative(ibov_rates) if ibov_available else []
        sp500_cum_series = _compound_cumulative(sp500_rates) if sp500_available else []

        series = [
            {
                "month": months[i],
                "label": labels[i],
                "portfolio": round(port_cum_series[i], 2),
                "cdi": round(cdi_cum_series[i], 2),
                "ipca": round(ipca_cum_series[i], 2),
                "ibov": round(ibov_cum_series[i], 2) if ibov_available else None,
                "sp500": round(sp500_cum_series[i], 2) if sp500_available else None,
            }
            for i in range(len(filtered))
        ]

        monthly_table = [
            {
                "month": months[i],
                "label": labels[i],
                "portfolio_pct": round(port_rates[i] * 100.0, 2),
                "cdi_pct": round(cdi_rates[i] * 100.0, 2),
                "ipca_pct": round(ipca_rates[i] * 100.0, 2),
                "ibov_pct": round(ibov_rates[i] * 100.0, 2) if ibov_available else None,
                "sp500_pct": round(sp500_rates[i] * 100.0, 2) if sp500_available else None,
                "excess_cdi_pct": round((port_rates[i] - cdi_rates[i]) * 100.0, 2),
            }
            for i in range(len(filtered) - 1, -1, -1)
        ]

        metrics = _compute_risk_metrics(
            port_rates,
            cdi_rates,
            ipca_rates,
            ibov_rates if ibov_available else [0.0 for _ in filtered],
            labels,
        )
        n = len(filtered)
        port_total = metrics["total_return_pct"]

        def _bench_summary(
            key: str, name: str, rates: list[float], source: str, *, available: bool = True
        ) -> dict[str, Any]:
            if not available:
                return {
                    "key": key,
                    "name": name,
                    "total_return_pct": None,
                    "annualized_return_pct": None,
                    "alpha_pct": None,
                    "source": "unavailable",
                }
            cum = (math.prod(1.0 + r for r in rates) - 1.0) * 100.0 if n > 0 else 0.0
            ann = (((1.0 + cum / 100.0) ** (MONTHS_IN_YEAR / n) - 1.0) * 100.0) if n > 0 else 0.0
            return {
                "key": key,
                "name": name,
                "total_return_pct": cum,
                "annualized_return_pct": ann,
                "alpha_pct": port_total - cum,
                "source": source,
            }

        ibov_src = "live" if ibov_available else "unavailable"
        sp500_src = "live" if sp500_available else "unavailable"
        unavailable_benchmarks = [
            name
            for name, ok in (("IBOVESPA", ibov_available), ("S&P 500", sp500_available))
            if filtered and not ok
        ]

        benchmarks = [
            _bench_summary("cdi", f"CDI ({cdi_annual:.2f}% a.a.)", cdi_rates, "configured"),
            _bench_summary("ipca", f"IPCA ({ipca_annual:.2f}% a.a.)", ipca_rates, "configured"),
            _bench_summary("ibov", "IBOVESPA", ibov_rates, ibov_src, available=ibov_available),
            _bench_summary("sp500", "S&P 500", sp500_rates, sp500_src, available=sp500_available),
        ]

        return {
            "as_of": portfolio["as_of"],
            "period": period,
            "months_count": n,
            "metrics": metrics,
            "benchmarks": benchmarks,
            "unavailable_benchmarks": unavailable_benchmarks,
            "series": series,
            "monthly_table": monthly_table,
            "benchmark_sources": {
                "cdi": "configured",
                "ipca": "configured",
                "ibov": ibov_src,
                "sp500": sp500_src,
            },
        }
