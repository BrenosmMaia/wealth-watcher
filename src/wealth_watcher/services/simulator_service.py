"""Business service for historical single-asset return simulation."""

from __future__ import annotations

import asyncio
import logging
import math
from calendar import monthrange
from collections import defaultdict
from collections.abc import Coroutine, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import quote

import anyio
import httpx

from wealth_watcher.core.cache import HISTORY_CACHE_TTL_SECONDS, DateRangeCache
from wealth_watcher.core.upstream_http import upstream_get_json
from wealth_watcher.models.domain import AssetState, ValidationError
from wealth_watcher.models.schemas import (
    PortfolioSimulationRequestPayload,
    SimulatorItemPayload,
    SimulatorRequestPayload,
)
from wealth_watcher.repositories import SettingsRepository

from .market_service import B3_TICKER_RE, YAHOO_HEADERS, _sanitize_yahoo_symbol
from .portfolio_math import OPEN_EPSILON, estimate_asset_value, extract_ticker, parse_iso_date
from .portfolio_service import PortfolioService, _apply_transaction

logger = logging.getLogger(__name__)

SIMULATOR_MARKET_KINDS = frozenset({"Ação", "BDR", "FII", "ETF", "Criptomoeda"})
SIMULATOR_ALL_KINDS = SIMULATOR_MARKET_KINDS | frozenset({"Moeda", "Renda Fixa", "Tesouro Direto"})
ALLOWED_CURRENCIES = frozenset({"USD", "EUR", "GBP", "JPY", "CHF", "CAD"})
ALLOWED_FIXED_INSTRUMENTS = frozenset({"CDB", "RDB", "LCI", "LCA", "CRI", "CRA", "Debênture"})
ALLOWED_FIXED_INDEXERS = frozenset({"CDI", "PRE", "IPCA"})
ALLOWED_TREASURY_BONDS = frozenset({"Tesouro Selic", "Tesouro Prefixado", "Tesouro IPCA+"})
CURRENCY_KEYWORDS = (
    ("dólar", "USD"),
    ("dolar", "USD"),
    ("usd", "USD"),
    ("euro", "EUR"),
    ("eur", "EUR"),
    ("libra", "GBP"),
    ("gbp", "GBP"),
)

MIN_SIMULATION_DATE = date(1995, 1, 1)
BCB_MAX_WINDOW_DAYS = 3200
MAX_CHART_POINTS = 260
BUSINESS_DAYS_PER_YEAR = 252
WEEKEND_START_WEEKDAY = 5
FALLBACK_CDI_ANNUAL = 10.5
FALLBACK_IPCA_ANNUAL = 4.5
LOOKBACK_PADDING_DAYS = 10
HTTP_TIMEOUT_SECONDS = 10.0
SIMULATOR_CACHE_TTL_SECONDS = HISTORY_CACHE_TTL_SECONDS
WEIGHT_SUM_TOLERANCE = 0.15
PORTFOLIO_MODES = frozenset({"simplified", "complete"})
PORTFOLIO_OPERATIONS = frozenset({"Compra", "Venda"})

_yahoo_history_cache: DateRangeCache[str, tuple[str, list[tuple[str, float, float]]]] = (
    DateRangeCache(ttl_seconds=HISTORY_CACHE_TTL_SECONDS, max_size=256)
)
_bcb_series_cache: DateRangeCache[int, list[tuple[date, float]]] = DateRangeCache(
    ttl_seconds=HISTORY_CACHE_TTL_SECONDS, max_size=32
)


def clear_simulator_cache() -> None:
    """Clear all in-memory Yahoo Finance and BCB SGS simulator history caches."""
    _yahoo_history_cache.clear()
    _bcb_series_cache.clear()


async def _gather_coros[T](coros: Sequence[Coroutine[Any, Any, T]]) -> list[T]:
    """Run coroutines concurrently when an asyncio loop is active, else sequentially.

    Returns:
        List of resolved coroutine results in input order.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return [await coro for coro in coros]
    return list(await asyncio.gather(*coros))


def _iter_dca_dates(start: date, end: date) -> list[date]:
    """Generate monthly DCA dates on the same day-of-month after ``start`` up to ``end``.

    Returns:
        Ordered list of monthly contribution dates.
    """
    dates: list[date] = []
    year, month = start.year, start.month
    while True:
        month += 1
        if month > 12:  # noqa: PLR2004
            month = 1
            year += 1
        day = min(start.day, monthrange(year, month)[1])
        candidate = date(year, month, day)
        if candidate > end:
            break
        dates.append(candidate)
    return dates


def _build_dca_cashflows(
    start: date, end: date, initial_amount: float, monthly_contribution: float
) -> dict[date, float]:
    """Build a date-to-amount cash-flow map for an initial deposit plus optional monthly DCA.

    Returns:
        Mapping from contribution date to BRL amount.
    """
    flows: dict[date, float] = {start: float(initial_amount)}
    if monthly_contribution > 0:
        for dca_day in _iter_dca_dates(start, end):
            flows[dca_day] = flows.get(dca_day, 0.0) + float(monthly_contribution)
    return flows


def _parse_purchase_date(raw: str) -> date:
    """Validate and parse an ISO ``YYYY-MM-DD`` purchase date.

    Returns:
        Validated ``date`` instance.

    Raises:
        ValidationError: If the date string is malformed or outside the allowed range.
    """
    try:
        parsed = date.fromisoformat((raw or "").strip())
    except ValueError as exc:
        raise ValidationError("Data da compra inválida. Use o formato AAAA-MM-DD.") from exc
    today = datetime.now(tz=UTC).date()
    if parsed < MIN_SIMULATION_DATE or parsed > today:
        raise ValidationError(
            f"Data da compra deve estar entre {MIN_SIMULATION_DATE.isoformat()} e hoje."
        )
    return parsed


def _downsample_points(
    points: list[dict[str, Any]], max_points: int = MAX_CHART_POINTS
) -> list[dict[str, Any]]:
    """Reduce dense daily series while always preserving the first and last points.

    Returns:
        Downsampled list of series points.
    """
    total = len(points)
    if total <= max_points:
        return points
    step = (total - 1) / (max_points - 1)
    indices = [round(i * step) for i in range(max_points - 1)] + [total - 1]
    seen: set[int] = set()
    sampled: list[dict[str, Any]] = []
    for idx in indices:
        if idx not in seen:
            seen.add(idx)
            sampled.append(points[idx])
    return sampled


def _weekdays_between(start: date, end: date) -> list[date]:
    """Return all Monday-Friday dates from ``start`` through ``end`` inclusive."""
    days: list[date] = []
    cursor = start
    while cursor <= end:
        if cursor.weekday() < WEEKEND_START_WEEKDAY:
            days.append(cursor)
        cursor += timedelta(days=1)
    return days or [start]


def _month_business_days(year: int, month: int) -> int:
    """Count Monday-Friday business days inside a calendar month.

    Returns:
        Number of weekdays in the specified month.
    """
    _, last_day = monthrange(year, month)
    return sum(
        1
        for day in range(1, last_day + 1)
        if date(year, month, day).weekday() < WEEKEND_START_WEEKDAY
    )


async def _fetch_yahoo_history(
    client: httpx.AsyncClient,
    symbol: str,
    start: date,
    end: date,
) -> tuple[str, list[tuple[str, float, float]]] | None:
    """Fetch daily ``(date_iso, close, adjclose)`` history from Yahoo Finance.

    Returns:
        Tuple ``(currency, rows)`` or ``None`` if unavailable.
    """
    safe_symbol = _sanitize_yahoo_symbol(symbol)
    if safe_symbol is None:
        return None
    cached = _yahoo_history_cache.get_covering(safe_symbol, start, end)
    if cached is not None:
        pad_start_iso = (start - timedelta(days=LOOKBACK_PADDING_DAYS)).isoformat()
        end_iso = end.isoformat()
        sliced = [row for row in cached[1] if pad_start_iso <= row[0] <= end_iso]
        if sliced:
            return cached[0], sliced
    period1 = int(
        datetime.combine(
            start - timedelta(days=LOOKBACK_PADDING_DAYS),
            datetime.min.time(),
            tzinfo=UTC,
        ).timestamp()
    )
    period2 = int(
        datetime.combine(end + timedelta(days=2), datetime.min.time(), tzinfo=UTC).timestamp()
    )
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(safe_symbol, safe='')}"
    data = await upstream_get_json(
        client,
        url,
        provider="yahoo-history",
        target=safe_symbol,
        logger=logger,
        params={"period1": period1, "period2": period2, "interval": "1d"},
        headers=YAHOO_HEADERS,
        request_timeout=HTTP_TIMEOUT_SECONDS,
    )
    if not isinstance(data, dict):
        return None
    results = data.get("chart", {}).get("result") or []
    result = results[0] if results else None
    if result is None:
        return None
    currency = str(result.get("meta", {}).get("currency") or "BRL").upper()
    timestamps = result.get("timestamp") or []
    quotes = (result.get("indicators", {}).get("quote") or [{}])[0]
    closes = quotes.get("close") or []
    adj_list = (result.get("indicators", {}).get("adjclose") or [{}])[0].get("adjclose") or []

    by_day: dict[str, tuple[float, float]] = {}
    for idx, ts in enumerate(timestamps):
        raw_close = closes[idx] if idx < len(closes) else None
        raw_adj = adj_list[idx] if idx < len(adj_list) else raw_close
        if raw_close is None:
            continue
        close_val = float(raw_close)
        adj_val = float(raw_adj) if raw_adj is not None else close_val
        if not (
            math.isfinite(close_val) and math.isfinite(adj_val) and close_val > 0 and adj_val > 0
        ):
            continue
        day_iso = datetime.fromtimestamp(int(ts), tz=UTC).date().isoformat()
        by_day[day_iso] = (close_val, adj_val)

    rows = [(day, vals[0], vals[1]) for day, vals in sorted(by_day.items())]
    result_tuple: tuple[str, list[tuple[str, float, float]]] | None = None
    if rows:
        result_tuple = (currency, rows)
        _yahoo_history_cache.set_range(safe_symbol, start, end, result_tuple)
    return result_tuple


async def _fetch_bcb_series(
    client: httpx.AsyncClient,
    series_id: int,
    start: date,
    end: date,
) -> list[tuple[date, float]]:
    """Fetch a historical BCB SGS time series in chunked date windows.

    Returns:
        Chronological list of ``(date, value)`` pairs.
    """
    cached = _bcb_series_cache.get_covering(series_id, start, end)
    if cached is not None:
        return [pair for pair in cached if start <= pair[0] <= end]
    rows: list[tuple[date, float]] = []
    window_start = start
    while window_start <= end:
        window_end = min(window_start + timedelta(days=BCB_MAX_WINDOW_DAYS), end)
        url = f"https://api.bcb.gov.br/dados/serie/bcdata.sgs.{series_id}/dados"
        payload = await upstream_get_json(
            client,
            url,
            provider="bcb",
            target=f"sgs.{series_id}",
            logger=logger,
            params={
                "formato": "json",
                "dataInicial": window_start.strftime("%d/%m/%Y"),
                "dataFinal": window_end.strftime("%d/%m/%Y"),
            },
            request_timeout=HTTP_TIMEOUT_SECONDS,
        )
        if not isinstance(payload, list):
            return []
        for item in payload:
            day = datetime.strptime(str(item["data"]), "%d/%m/%Y").replace(tzinfo=UTC).date()
            val = float(str(item["valor"]).replace(",", "."))
            if math.isfinite(val):
                rows.append((day, val))
        window_start = window_end + timedelta(days=1)
    rows.sort(key=lambda pair: pair[0])
    if rows:
        _bcb_series_cache.set_range(series_id, start, end, list(rows))
    return rows


def _convert_series_to_brl(
    rows: list[tuple[str, float, float]],
    fx_rows: list[tuple[str, float, float]],
) -> list[tuple[str, float, float]]:
    """Multiply a USD-denominated series by the nearest prior USD/BRL exchange rate.

    Returns:
        BRL-denominated ``(date_iso, close, adjclose)`` rows.
    """
    if not fx_rows:
        return []
    fx_idx = 0
    converted: list[tuple[str, float, float]] = []
    for day, close_val, adj_val in rows:
        while fx_idx + 1 < len(fx_rows) and fx_rows[fx_idx + 1][0] <= day:
            fx_idx += 1
        fx_rate = fx_rows[fx_idx][1]
        converted.append((day, close_val * fx_rate, adj_val * fx_rate))
    return converted


def _slice_from_purchase_date(
    rows: list[tuple[str, float, float]],
    purchase_iso: str,
) -> list[tuple[str, float, float]]:
    """Slice rows starting at the first trading day on or after ``purchase_iso``.

    Returns:
        Sliced list of ``(date_iso, close, adjclose)`` rows.
    """
    on_or_after = [row for row in rows if row[0] >= purchase_iso]
    if on_or_after:
        return on_or_after
    return [rows[-1]] if rows else []


def _replay_market_cashflows(
    rows: list[tuple[str, float, float]],
    cashflows: dict[date, float],
    *,
    use_adj: bool = True,
    custom_initial_price: float | None = None,
) -> list[dict[str, Any]]:
    """Replay dated buy (+) and sell (-) BRL cash flows against a market price series.

    Returns:
        Daily valuation points with ``date``, ``return_pct``, ``value``, and ``invested``.
    """
    if not rows or not cashflows:
        return []
    ordered_flows = sorted(cashflows.items(), key=lambda pair: pair[0])
    flow_idx = 0
    units = 0.0
    net_invested = 0.0
    first_close = rows[0][1]
    entry_ratio = (
        (first_close / float(custom_initial_price)) if custom_initial_price is not None else 1.0
    )
    points: list[dict[str, Any]] = []

    for row_idx, (day_iso, close_val, adj_val) in enumerate(rows):
        day_date = date.fromisoformat(day_iso)
        price = adj_val if use_adj else close_val
        while flow_idx < len(ordered_flows) and ordered_flows[flow_idx][0] <= day_date:
            amount = ordered_flows[flow_idx][1]
            if amount > 0:
                effective_buy = amount * entry_ratio if row_idx == 0 else amount
                units += effective_buy / price
                net_invested += amount
            elif amount < 0 and units > 0:
                current_val = units * price
                sold_val = min(current_val, -amount)
                keep_ratio = max(0.0, (current_val - sold_val) / current_val)
                units *= keep_ratio
                net_invested *= keep_ratio
            flow_idx += 1

        value = units * price
        ret_pct = ((value / net_invested) - 1.0) * 100.0 if net_invested > 0 else 0.0
        points.append(
            {
                "date": day_iso,
                "return_pct": round(ret_pct, 2),
                "value": round(value, 2),
                "invested": round(net_invested, 2),
            }
        )
    return points


def _replay_daily_factors(
    day_factors: list[tuple[date, float]],
    cashflows: dict[date, float],
) -> list[dict[str, Any]]:
    """Replay dated buy (+) and sell (-) BRL cash flows against daily growth factors.

    Returns:
        Daily valuation points with ``date``, ``return_pct``, ``value``, and ``invested``.
    """
    ordered_flows = sorted(cashflows.items(), key=lambda pair: pair[0])
    flow_idx = 0
    balance = 0.0
    net_invested = 0.0
    points: list[dict[str, Any]] = []

    for day, factor in day_factors:
        balance *= factor
        while flow_idx < len(ordered_flows) and ordered_flows[flow_idx][0] <= day:
            amount = ordered_flows[flow_idx][1]
            if amount > 0:
                balance += amount
                net_invested += amount
            elif amount < 0 and balance > 0:
                sold_val = min(balance, -amount)
                keep_ratio = max(0.0, (balance - sold_val) / balance)
                balance -= sold_val
                net_invested *= keep_ratio
            flow_idx += 1

        ret_pct = ((balance / net_invested) - 1.0) * 100.0 if net_invested > 0 else 0.0
        points.append(
            {
                "date": day.isoformat(),
                "return_pct": round(ret_pct, 2),
                "value": round(balance, 2),
                "invested": round(net_invested, 2),
            }
        )
    return points


def _cdi_day_factors(
    rate: float,
    start: date,
    end: date,
    cdi_daily: list[tuple[date, float]],
) -> list[tuple[date, float]]:
    """Build daily growth factors for a % CDI fixed-income instrument.

    Returns:
        List of ``(date, daily_factor)`` tuples.
    """
    cdi_in_range = [(day, val) for day, val in cdi_daily if start <= day <= end]
    if cdi_in_range:
        factors: list[tuple[date, float]] = [(start, 1.0)]
        for day, daily_pct in cdi_in_range:
            if day > start:
                factors.append((day, 1.0 + (daily_pct / 100.0) * (rate / 100.0)))
        return factors

    daily_factor = (1.0 + (FALLBACK_CDI_ANNUAL * (rate / 100.0)) / 100.0) ** (
        1.0 / BUSINESS_DAYS_PER_YEAR
    )
    return [
        (day, 1.0 if idx == 0 else daily_factor)
        for idx, day in enumerate(_weekdays_between(start, end))
    ]


def _pre_day_factors(rate: float, start: date, end: date) -> list[tuple[date, float]]:
    """Build daily growth factors for a prefixed annual rate instrument.

    Returns:
        List of ``(date, daily_factor)`` tuples.
    """
    daily_factor = (1.0 + rate / 100.0) ** (1.0 / BUSINESS_DAYS_PER_YEAR)
    return [
        (day, 1.0 if idx == 0 else daily_factor)
        for idx, day in enumerate(_weekdays_between(start, end))
    ]


def _ipca_day_factors(
    rate: float,
    start: date,
    end: date,
    ipca_monthly: list[tuple[date, float]],
) -> list[tuple[date, float]]:
    """Build daily growth factors for an IPCA + spread fixed-income instrument.

    Returns:
        List of ``(date, daily_factor)`` tuples.
    """
    ipca_by_month = {f"{day.year:04d}-{day.month:02d}": val for day, val in ipca_monthly}
    fallback_monthly_ipca = ((1.0 + FALLBACK_IPCA_ANNUAL / 100.0) ** (1.0 / 12.0) - 1.0) * 100.0
    daily_spread = (1.0 + rate / 100.0) ** (1.0 / BUSINESS_DAYS_PER_YEAR)
    factors: list[tuple[date, float]] = []
    for idx, day in enumerate(_weekdays_between(start, end)):
        if idx == 0:
            factors.append((day, 1.0))
        else:
            ym = f"{day.year:04d}-{day.month:02d}"
            monthly_ipca = ipca_by_month.get(ym, fallback_monthly_ipca)
            bdays = max(1, _month_business_days(day.year, day.month))
            daily_ipca = (1.0 + monthly_ipca / 100.0) ** (1.0 / bdays)
            factors.append((day, daily_ipca * daily_spread))
    return factors


def _build_market_curve(
    item: SimulatorItemPayload,
    label: str,
    rows: list[tuple[str, float, float]],
    *,
    downsample: bool = True,
) -> dict[str, Any]:
    """Compute return curve and summary metrics from a sliced market price series.

    Returns:
        Simulated asset curve and summary metrics dictionary.
    """
    effective_date, close_0, _adj_0 = rows[0]
    used_custom = item.custom_initial_price is not None
    initial_price = float(item.custom_initial_price) if used_custom else close_0
    start_dt = date.fromisoformat(effective_date)
    end_dt = date.fromisoformat(rows[-1][0])
    monthly = float(item.monthly_contribution or 0.0)
    cashflows = _build_dca_cashflows(start_dt, end_dt, item.invested_amount, monthly)
    raw_points = _replay_market_cashflows(
        rows,
        cashflows,
        use_adj=True,
        custom_initial_price=item.custom_initial_price,
    )

    last_close = rows[-1][1]
    final_value = raw_points[-1]["value"]
    total_invested = raw_points[-1]["invested"]
    return {
        "id": item.id,
        "label": label,
        "asset_kind": item.asset_kind,
        "requested_date": item.purchase_date,
        "effective_date": effective_date,
        "invested_amount": round(item.invested_amount, 2),
        "monthly_contribution": round(monthly, 2),
        "total_invested": total_invested,
        "initial_price": round(initial_price, 4),
        "current_price": round(last_close, 4),
        "final_value": final_value,
        "profit_loss": round(final_value - total_invested, 2),
        "return_pct": raw_points[-1]["return_pct"],
        "used_custom_price": used_custom,
        "points": _downsample_points(raw_points) if downsample else raw_points,
    }


def _resolve_fixed_income_spec(
    *,
    fixed_instrument: str,
    fixed_indexer: str,
    fixed_rate: float | None,
    label: str,
) -> tuple[str, float, str]:
    """Validate fixed-income parameters and return ``(indexer, rate, display_label)``.

    Returns:
        Tuple ``(indexer, rate, display_label)``.

    Raises:
        ValidationError: If instrument, indexer, or rate is invalid.
    """
    instrument = (fixed_instrument or "CDB").strip()
    indexer = (fixed_indexer or "").strip().upper()
    if instrument not in ALLOWED_FIXED_INSTRUMENTS:
        raise ValidationError("Tipo de título de Renda Fixa inválido.")
    if indexer not in ALLOWED_FIXED_INDEXERS:
        raise ValidationError("Indexador de Renda Fixa inválido (use CDI, PRE ou IPCA).")
    if fixed_rate is None or fixed_rate <= 0:
        raise ValidationError("Informe uma taxa anual ou % do CDI maior que zero.")
    rate = float(fixed_rate)
    default_suffix = (
        f"{rate:g}% CDI"
        if indexer == "CDI"
        else f"{rate:g}% a.a."
        if indexer == "PRE"
        else f"IPCA + {rate:g}%"
    )
    return indexer, rate, (label or "").strip() or f"{instrument} {default_suffix}"


def _resolve_treasury_spec(
    *,
    treasury_bond: str,
    fixed_rate: float | None,
    label: str,
) -> tuple[str, float, str]:
    """Validate Tesouro Direto parameters and return ``(indexer, rate, display_label)``.

    Returns:
        Tuple ``(indexer, rate, display_label)``.

    Raises:
        ValidationError: If bond type or rate is invalid.
    """
    bond = (treasury_bond or "").strip()
    if bond not in ALLOWED_TREASURY_BONDS:
        raise ValidationError("Título do Tesouro Direto inválido.")
    if bond == "Tesouro Selic":
        return "CDI", 100.0, (label or "").strip() or "Tesouro Selic"
    if fixed_rate is None or fixed_rate <= 0:
        raise ValidationError("Informe a taxa anual do título do Tesouro Direto.")
    rate = float(fixed_rate)
    if bond == "Tesouro Prefixado":
        return "PRE", rate, (label or "").strip() or f"Tesouro Prefixado {rate:g}% a.a."
    return "IPCA", rate, (label or "").strip() or f"Tesouro IPCA+ {rate:g}%"


def _build_fixed_factors(
    indexer: str,
    rate: float,
    start: date,
    end: date,
    *,
    cdi_daily: list[tuple[date, float]],
    ipca_monthly: list[tuple[date, float]],
) -> list[tuple[date, float]]:
    """Dispatch daily growth factor generation for CDI, PRE, or IPCA indexers.

    Returns:
        List of ``(date, daily_factor)`` tuples.
    """
    if indexer == "CDI":
        return _cdi_day_factors(rate, start, end, cdi_daily)
    if indexer == "PRE":
        return _pre_day_factors(rate, start, end)
    return _ipca_day_factors(rate, start, end, ipca_monthly)


def _build_fixed_income_curve(
    item: SimulatorItemPayload,
    start: date,
    end: date,
    cdi_daily: list[tuple[date, float]],
    ipca_monthly: list[tuple[date, float]],
    *,
    downsample: bool = True,
) -> dict[str, Any]:
    """Compute daily compounded fixed-income curve for CDI, PRE, or IPCA+ (with optional DCA).

    Returns:
        Simulated fixed-income curve and summary metrics dictionary.
    """
    indexer, rate, label = _resolve_fixed_income_spec(
        fixed_instrument=item.fixed_instrument,
        fixed_indexer=item.fixed_indexer,
        fixed_rate=item.fixed_rate,
        label=item.label,
    )
    monthly = float(item.monthly_contribution or 0.0)
    factors = _build_fixed_factors(
        indexer, rate, start, end, cdi_daily=cdi_daily, ipca_monthly=ipca_monthly
    )
    cashflows = _build_dca_cashflows(start, end, item.invested_amount, monthly)
    raw_points = _replay_daily_factors(factors, cashflows)

    final_value = raw_points[-1]["value"]
    total_invested = raw_points[-1]["invested"]
    return {
        "id": item.id,
        "label": label,
        "asset_kind": item.asset_kind,
        "requested_date": item.purchase_date,
        "effective_date": raw_points[0]["date"],
        "invested_amount": round(item.invested_amount, 2),
        "monthly_contribution": round(monthly, 2),
        "total_invested": total_invested,
        "initial_price": round(item.invested_amount, 2),
        "current_price": final_value,
        "final_value": final_value,
        "profit_loss": round(final_value - total_invested, 2),
        "return_pct": raw_points[-1]["return_pct"],
        "used_custom_price": False,
        "points": _downsample_points(raw_points) if downsample else raw_points,
    }


def _build_treasury_curve(
    item: SimulatorItemPayload,
    start: date,
    end: date,
    cdi_daily: list[tuple[date, float]],
    ipca_monthly: list[tuple[date, float]],
    *,
    downsample: bool = True,
) -> dict[str, Any]:
    """Compute daily compounded curve for Tesouro Direto (Selic, Prefixado, or IPCA+).

    Returns:
        Simulated Tesouro Direto curve and summary metrics dictionary.
    """
    indexer, rate, label = _resolve_treasury_spec(
        treasury_bond=item.treasury_bond,
        fixed_rate=item.fixed_rate,
        label=item.label,
    )
    monthly = float(item.monthly_contribution or 0.0)
    factors = _build_fixed_factors(
        indexer, rate, start, end, cdi_daily=cdi_daily, ipca_monthly=ipca_monthly
    )
    cashflows = _build_dca_cashflows(start, end, item.invested_amount, monthly)
    raw_points = _replay_daily_factors(factors, cashflows)

    final_value = raw_points[-1]["value"]
    total_invested = raw_points[-1]["invested"]
    return {
        "id": item.id,
        "label": label,
        "asset_kind": item.asset_kind,
        "requested_date": item.purchase_date,
        "effective_date": raw_points[0]["date"],
        "invested_amount": round(item.invested_amount, 2),
        "monthly_contribution": round(monthly, 2),
        "total_invested": total_invested,
        "initial_price": round(item.invested_amount, 2),
        "current_price": final_value,
        "final_value": final_value,
        "profit_loss": round(final_value - total_invested, 2),
        "return_pct": raw_points[-1]["return_pct"],
        "used_custom_price": False,
        "points": _downsample_points(raw_points) if downsample else raw_points,
    }


def _detect_currency_code(product: str) -> str:
    """Detect an ISO currency code from a Moeda product name.

    Returns:
        Three-letter ISO currency code (defaults to ``"USD"``).
    """
    low = (product or "").lower()
    for keyword, code in CURRENCY_KEYWORDS:
        if keyword in low:
            return code
    return "USD"


def _build_cdi_benchmark(
    start: date,
    end: date,
    cdi_daily: list[tuple[date, float]],
    *,
    cashflows: dict[date, float] | None = None,
) -> list[dict[str, Any]]:
    """Build a 100% CDI benchmark series (supporting lump-sum, DCA, or custom cash flows).

    Returns:
        Downsampled CDI benchmark series points.
    """
    factors = _cdi_day_factors(100.0, start, end, cdi_daily)
    flows = cashflows or {start: 1000.0}
    raw_points = _replay_daily_factors(factors, flows)
    return _downsample_points(raw_points)


def _build_ibov_benchmark(
    rows: list[tuple[str, float, float]],
    start_iso: str,
    *,
    cashflows: dict[date, float] | None = None,
) -> list[dict[str, Any]]:
    """Build an Ibovespa benchmark series (supporting lump-sum, DCA, or custom cash flows).

    Returns:
        Downsampled Ibovespa benchmark series points.
    """
    sliced = _slice_from_purchase_date(rows, start_iso)
    if not sliced:
        return []
    flows = cashflows or {date.fromisoformat(sliced[0][0]): 1000.0}
    raw_points = _replay_market_cashflows(sliced, flows, use_adj=False)
    return _downsample_points(raw_points)


def _consolidate_asset_curves(
    asset_curves: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
    """Sum per-asset daily curves into a unified portfolio curve, summary, and asset breakdown.

    Returns:
        Tuple ``(consolidated_points, summary_dict, asset_breakdown)``.
    """
    all_dates = sorted({pt["date"] for curve in asset_curves for pt in curve["points"]})
    pointers = [0] * len(asset_curves)
    latest_vals = [0.0] * len(asset_curves)
    latest_invs = [0.0] * len(asset_curves)
    consolidated: list[dict[str, Any]] = []

    for day in all_dates:
        for idx, curve in enumerate(asset_curves):
            pts = curve["points"]
            while pointers[idx] < len(pts) and pts[pointers[idx]]["date"] <= day:
                latest_vals[idx] = float(pts[pointers[idx]]["value"])
                latest_invs[idx] = float(pts[pointers[idx]]["invested"])
                pointers[idx] += 1
        total_val = sum(latest_vals)
        total_inv = sum(latest_invs)
        ret_pct = ((total_val / total_inv) - 1.0) * 100.0 if total_inv > 0 else 0.0
        consolidated.append(
            {
                "date": day,
                "value": round(total_val, 2),
                "invested": round(total_inv, 2),
                "return_pct": round(ret_pct, 2),
            }
        )

    final_val = consolidated[-1]["value"]
    total_inv = consolidated[-1]["invested"]
    profit_loss = round(final_val - total_inv, 2)
    summary = {
        "start_date": consolidated[0]["date"],
        "end_date": consolidated[-1]["date"],
        "total_invested": total_inv,
        "final_value": final_val,
        "profit_loss": profit_loss,
        "return_pct": consolidated[-1]["return_pct"],
    }

    breakdown: list[dict[str, Any]] = []
    for curve in asset_curves:
        last_pt = curve["points"][-1]
        a_val = float(last_pt["value"])
        a_inv = float(last_pt["invested"])
        a_pl = round(a_val - a_inv, 2)
        a_ret = round(((a_val / a_inv) - 1.0) * 100.0, 2) if a_inv > 0 else 0.0
        weight = round((a_val / final_val) * 100.0, 2) if final_val > 0 else 0.0
        breakdown.append(
            {
                "id": curve["id"],
                "label": curve["label"],
                "asset_kind": curve["asset_kind"],
                "invested": round(a_inv, 2),
                "final_value": round(a_val, 2),
                "profit_loss": a_pl,
                "return_pct": a_ret,
                "weight_pct": weight,
            }
        )
    breakdown.sort(key=lambda row: -row["final_value"])
    return _downsample_points(consolidated), summary, breakdown


def _group_complete_transactions(
    payload: PortfolioSimulationRequestPayload,
    today: date,
) -> tuple[list[dict[str, Any]], dict[date, float], date]:
    """Validate and group dated Buy/Sell ledger rows by canonical asset key.

    Returns:
        Tuple ``(grouped_assets, portfolio_cashflows, earliest_date)``.

    Raises:
        ValidationError: If any transaction has an unsupported asset kind or operation.
    """
    grouped: dict[str, dict[str, Any]] = {}
    portfolio_flows: dict[date, float] = defaultdict(float)
    earliest_date = today

    for tx in payload.transactions:
        if tx.asset_kind not in SIMULATOR_ALL_KINDS:
            raise ValidationError(f"Tipo de ativo não suportado no simulador: {tx.asset_kind}")
        op = (tx.operation or "Compra").strip()
        if op not in PORTFOLIO_OPERATIONS:
            raise ValidationError("Operação inválida (use 'Compra' ou 'Venda').")
        tx_date = _parse_purchase_date(tx.date)
        earliest_date = min(earliest_date, tx_date)
        signed_amount = float(tx.amount) if op == "Compra" else -float(tx.amount)
        portfolio_flows[tx_date] += signed_amount

        if tx.asset_kind == "Renda Fixa":
            indexer, rate, label = _resolve_fixed_income_spec(
                fixed_instrument=tx.fixed_instrument,
                fixed_indexer=tx.fixed_indexer,
                fixed_rate=tx.fixed_rate,
                label=tx.label,
            )
            key = f"RF|{label}"
            meta: dict[str, Any] = {
                "kind": "Renda Fixa",
                "label": label,
                "indexer": indexer,
                "rate": rate,
            }
        elif tx.asset_kind == "Tesouro Direto":
            indexer, rate, label = _resolve_treasury_spec(
                treasury_bond=tx.treasury_bond,
                fixed_rate=tx.fixed_rate,
                label=tx.label,
            )
            key = f"TD|{label}"
            meta = {
                "kind": "Tesouro Direto",
                "label": label,
                "indexer": indexer,
                "rate": rate,
            }
        elif tx.asset_kind == "Moeda":
            code = (tx.currency_code or "").strip().upper()
            key = f"FX|{code}"
            meta = {
                "kind": "Moeda",
                "label": (tx.label or "").strip() or code,
                "currency_code": code,
                "symbol": "",
            }
        else:
            clean_sym = (tx.symbol or "").strip().upper()
            key = f"MKT|{tx.asset_kind}|{clean_sym}"
            meta = {
                "kind": tx.asset_kind,
                "label": (tx.label or "").strip() or clean_sym,
                "symbol": clean_sym,
                "currency_code": "",
            }

        entry = grouped.setdefault(
            key,
            {"id": tx.id, "meta": meta, "start": tx_date, "flows": defaultdict(float)},
        )
        entry["start"] = min(entry["start"], tx_date)
        entry["flows"][tx_date] += signed_amount

    return list(grouped.values()), dict(portfolio_flows), earliest_date


def _require_bcb_data(
    *,
    asset_needs_cdi: bool,
    asset_needs_ipca: bool,
    cdi_daily: list[tuple[date, float]],
    ipca_monthly: list[tuple[date, float]],
) -> None:
    """Raise ``ValidationError`` when required official BCB series could not be fetched.

    Raises:
        ValidationError: If required CDI or IPCA series are empty.
    """
    if asset_needs_cdi and not cdi_daily:
        raise ValidationError(
            "Série oficial do CDI (Banco Central) indisponível no momento. "
            "Tente novamente em instantes."
        )
    if asset_needs_ipca and not ipca_monthly:
        raise ValidationError(
            "Série oficial do IPCA (Banco Central) indisponível no momento. "
            "Tente novamente em instantes."
        )


def _assemble_optional_benchmarks(
    *,
    start: date,
    end: date,
    include_cdi: bool,
    include_ibov: bool,
    cdi_daily: list[tuple[date, float]],
    ibov_res: tuple[str, list[tuple[str, float, float]]] | None,
    cashflows: dict[date, float],
) -> tuple[dict[str, list[dict[str, Any]]], list[str]]:
    """Build requested optional benchmarks or record clear warnings when upstream data is absent.

    Returns:
        Tuple ``(benchmarks_dict, warnings_list)``.
    """
    benchmarks: dict[str, list[dict[str, Any]]] = {}
    warnings: list[str] = []
    if include_cdi:
        if cdi_daily:
            benchmarks["cdi"] = _build_cdi_benchmark(start, end, cdi_daily, cashflows=cashflows)
        else:
            benchmarks["cdi"] = []
            warnings.append(
                "Benchmark CDI indisponível no momento (Banco Central sem resposta) — "
                "linha omitida."
            )
    if include_ibov:
        if ibov_res is not None:
            benchmarks["ibov"] = _build_ibov_benchmark(
                ibov_res[1], start.isoformat(), cashflows=cashflows
            )
        else:
            benchmarks["ibov"] = []
            warnings.append(
                "Benchmark Ibovespa indisponível no momento (Yahoo Finance sem resposta) — "
                "linha omitida."
            )
    return benchmarks, warnings


class SimulatorService:
    """Service computing historical single-asset return curves and benchmarks."""

    def __init__(
        self,
        portfolio_service: PortfolioService | None = None,
        settings_repo: SettingsRepository | None = None,
    ) -> None:
        """Initialize the simulator service.

        Args:
            portfolio_service: Optional portfolio service used for asset daily history.
            settings_repo: Optional settings repository for fixed-income fallback rates.
        """
        self._portfolio_service = portfolio_service or PortfolioService()
        self._settings_repo = settings_repo or SettingsRepository()

    async def _resolve_market_series(
        self,
        client: httpx.AsyncClient,
        *,
        asset_kind: str,
        symbol: str,
        currency_code: str,
        start: date,
        end: date,
        fx_cache: dict[date, list[tuple[str, float, float]]],
    ) -> tuple[str, list[tuple[str, float, float]]]:
        """Resolve a BRL-denominated Yahoo Finance series for a market or FX asset.

        Returns:
            Tuple ``(display_label, brl_price_rows)``.

        Raises:
            ValidationError: If the asset symbol, currency, or historical series is unavailable.
        """

        async def _get_fx() -> list[tuple[str, float, float]]:
            if start not in fx_cache:
                fx_res = await _fetch_yahoo_history(client, "USDBRL=X", start, end)
                fx_cache[start] = fx_res[1] if fx_res else []
            return fx_cache[start]

        if asset_kind == "Moeda":
            code = (currency_code or "").strip().upper()
            if code not in ALLOWED_CURRENCIES:
                raise ValidationError("Moeda inválida para simulação.")
            res = await _fetch_yahoo_history(client, f"{code}BRL=X", start, end)
            if res is None:
                raise ValidationError(f"Histórico indisponível para a moeda {code}.")
            return code, res[1]

        cleaned = _sanitize_yahoo_symbol((symbol or "").strip().split(" - ")[0])
        if cleaned is None:
            raise ValidationError("Informe um ticker válido para simular.")

        if asset_kind == "Criptomoeda":
            direct = await _fetch_yahoo_history(client, f"{cleaned}-BRL", start, end)
            if direct is not None:
                return cleaned, direct[1]
            usd_res = await _fetch_yahoo_history(client, f"{cleaned}-USD", start, end)
            if usd_res is not None:
                converted = _convert_series_to_brl(usd_res[1], await _get_fx())
                if converted:
                    return cleaned, converted
            raise ValidationError(f"Histórico de preços indisponível para {cleaned}.")

        yahoo_sym = f"{cleaned}.SA" if B3_TICKER_RE.match(cleaned) else cleaned
        res = await _fetch_yahoo_history(client, yahoo_sym, start, end)
        if res is None:
            raise ValidationError(f"Histórico de preços indisponível para {cleaned}.")
        currency, rows = res
        if currency == "USD":
            converted = _convert_series_to_brl(rows, await _get_fx())
            if not converted:
                raise ValidationError(f"Câmbio histórico USD/BRL indisponível para {cleaned}.")
            return cleaned, converted
        return cleaned, rows

    async def lookup_historical_price(
        self,
        *,
        asset_kind: str,
        purchase_date: str,
        symbol: str = "",
        currency_code: str = "",
        http_client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        """Look up the historical BRL closing price on or right after ``purchase_date``.

        Args:
            asset_kind: Asset class (``"Ação"``, ``"FII"``, ``"Criptomoeda"``, ``"Moeda"``, etc.).
            purchase_date: Target ISO date (``YYYY-MM-DD``).
            symbol: Ticker symbol for market-traded assets.
            currency_code: ISO currency code when ``asset_kind == "Moeda"``.
            http_client: Optional ``httpx.AsyncClient`` override for testing.

        Returns:
            Dictionary with ``found``, ``effective_date``, ``price_brl``, and ``symbol``.

        Raises:
            ValidationError: If inputs are invalid or historical data is unavailable.
        """
        if asset_kind not in (SIMULATOR_MARKET_KINDS | {"Moeda"}):
            raise ValidationError(
                "Consulta de preço histórico disponível apenas para ativos de mercado e moedas."
            )
        start = _parse_purchase_date(purchase_date)
        end = min(start + timedelta(days=LOOKBACK_PADDING_DAYS), datetime.now(tz=UTC).date())

        async def _run(client: httpx.AsyncClient) -> dict[str, Any]:
            label, rows = await self._resolve_market_series(
                client,
                asset_kind=asset_kind,
                symbol=symbol,
                currency_code=currency_code,
                start=start,
                end=end,
                fx_cache={},
            )
            sliced = _slice_from_purchase_date(rows, start.isoformat())
            effective_date, close_val, _adj = sliced[0]
            return {
                "found": True,
                "symbol": label,
                "requested_date": start.isoformat(),
                "effective_date": effective_date,
                "price_brl": round(close_val, 4),
            }

        if http_client is not None:
            return await _run(http_client)
        async with httpx.AsyncClient() as client:
            return await _run(client)

    async def simulate(
        self,
        payload: SimulatorRequestPayload,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        """Simulate historical returns for one or more assets plus optional benchmarks.

        Args:
            payload: Request payload with assets to simulate and benchmark flags.
            http_client: Optional ``httpx.AsyncClient`` override for testing.

        Returns:
            Dictionary containing ``items`` (curves + summary metrics) and ``benchmarks``.

        Raises:
            ValidationError: If any item has invalid inputs or unavailable market history.
        """
        today = datetime.now(tz=UTC).date()
        parsed_dates: list[date] = []
        for item in payload.items:
            if item.asset_kind not in SIMULATOR_ALL_KINDS:
                raise ValidationError(
                    f"Tipo de ativo não suportado no simulador: {item.asset_kind}"
                )
            parsed_dates.append(_parse_purchase_date(item.purchase_date))

        earliest_date = min(parsed_dates)
        asset_needs_cdi = any(
            (item.asset_kind == "Renda Fixa" and item.fixed_indexer.strip().upper() == "CDI")
            or (
                item.asset_kind == "Tesouro Direto"
                and item.treasury_bond.strip() == "Tesouro Selic"
            )
            for item in payload.items
        )
        needs_cdi = payload.include_cdi or asset_needs_cdi
        needs_ipca = any(
            (item.asset_kind == "Renda Fixa" and item.fixed_indexer.strip().upper() == "IPCA")
            or (
                item.asset_kind == "Tesouro Direto"
                and item.treasury_bond.strip() == "Tesouro IPCA+"
            )
            for item in payload.items
        )

        async def _run(client: httpx.AsyncClient) -> dict[str, Any]:
            async def _fetch_cdi() -> list[tuple[date, float]]:
                return (
                    await _fetch_bcb_series(client, 12, earliest_date, today) if needs_cdi else []
                )

            async def _fetch_ipca() -> list[tuple[date, float]]:
                if not needs_ipca:
                    return []
                return await _fetch_bcb_series(
                    client, 433, date(earliest_date.year, earliest_date.month, 1), today
                )

            async def _fetch_ibov() -> tuple[str, list[tuple[str, float, float]]] | None:
                if not payload.include_ibov:
                    return None
                return await _fetch_yahoo_history(client, "^BVSP", earliest_date, today)

            fx_cache: dict[date, list[tuple[str, float, float]]] = {}
            market_indices = [
                idx
                for idx, it in enumerate(payload.items)
                if it.asset_kind not in {"Renda Fixa", "Tesouro Direto"}
            ]

            async def _fetch_item_series(
                idx: int,
            ) -> tuple[int, str, list[tuple[str, float, float]]]:
                it = payload.items[idx]
                lbl, rows = await self._resolve_market_series(
                    client,
                    asset_kind=it.asset_kind,
                    symbol=it.symbol,
                    currency_code=it.currency_code,
                    start=parsed_dates[idx],
                    end=today,
                    fx_cache=fx_cache,
                )
                return idx, lbl, rows

            async def _fetch_benchmarks() -> tuple[
                list[tuple[date, float]],
                list[tuple[date, float]],
                tuple[str, list[tuple[str, float, float]]] | None,
            ]:
                cdi = await _fetch_cdi()
                ipca = await _fetch_ipca()
                ibov = await _fetch_ibov()
                return cdi, ipca, ibov

            market_resolved = await _gather_coros(
                [_fetch_item_series(idx) for idx in market_indices]
            )
            cdi_daily, ipca_monthly, ibov_res = await _fetch_benchmarks()
            _require_bcb_data(
                asset_needs_cdi=asset_needs_cdi,
                asset_needs_ipca=needs_ipca,
                cdi_daily=cdi_daily,
                ipca_monthly=ipca_monthly,
            )
            market_by_idx = {idx: (lbl, rows) for idx, lbl, rows in market_resolved}

            results: list[dict[str, Any]] = []
            for idx, (item, start) in enumerate(zip(payload.items, parsed_dates, strict=True)):
                if item.asset_kind == "Renda Fixa":
                    results.append(
                        _build_fixed_income_curve(item, start, today, cdi_daily, ipca_monthly)
                    )
                    continue
                if item.asset_kind == "Tesouro Direto":
                    results.append(
                        _build_treasury_curve(item, start, today, cdi_daily, ipca_monthly)
                    )
                    continue
                resolved_label, rows = market_by_idx[idx]
                sliced = _slice_from_purchase_date(rows, start.isoformat())
                display_label = (item.label or "").strip() or resolved_label
                results.append(_build_market_curve(item, display_label, sliced))

            first_item = payload.items[0]
            bench_flows = _build_dca_cashflows(
                earliest_date,
                today,
                first_item.invested_amount,
                float(first_item.monthly_contribution or 0.0),
            )
            benchmarks, warnings = _assemble_optional_benchmarks(
                start=earliest_date,
                end=today,
                include_cdi=payload.include_cdi,
                include_ibov=payload.include_ibov,
                cdi_daily=cdi_daily,
                ibov_res=ibov_res,
                cashflows=bench_flows,
            )

            return {"items": results, "benchmarks": benchmarks, "warnings": warnings}

        if http_client is not None:
            return await _run(http_client)
        async with httpx.AsyncClient() as client:
            return await _run(client)

    async def simulate_portfolio(
        self,
        payload: PortfolioSimulationRequestPayload,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        """Simulate a multi-asset portfolio in simplified (%) or complete (ledger) mode.

        Args:
            payload: Portfolio simulation configuration and optional benchmark flags.
            http_client: Optional ``httpx.AsyncClient`` override for testing.

        Returns:
            Dictionary with ``mode``, ``summary``, ``points``, ``assets``, and ``benchmarks``.

        Raises:
            ValidationError: If inputs are invalid or market history is unavailable.
        """
        mode = (payload.mode or "").strip().lower()
        if mode not in PORTFOLIO_MODES:
            raise ValidationError("Modo de simulação inválido (use 'simplified' ou 'complete').")

        if http_client is not None:
            if mode == "simplified":
                return await self._simulate_simplified_portfolio(http_client, payload)
            return await self._simulate_complete_portfolio(http_client, payload)
        async with httpx.AsyncClient() as client:
            if mode == "simplified":
                return await self._simulate_simplified_portfolio(client, payload)
            return await self._simulate_complete_portfolio(client, payload)

    async def _simulate_simplified_portfolio(
        self,
        client: httpx.AsyncClient,
        payload: PortfolioSimulationRequestPayload,
    ) -> dict[str, Any]:
        """Simulate a Buy & Hold portfolio defined by percentage weights and optional DCA.

        Returns:
            Portfolio simulation summary, curve, asset breakdown, benchmarks, and warnings.

        Raises:
            ValidationError: If allocations, start date, or total weights are invalid.
        """
        if not payload.allocations:
            raise ValidationError("Adicione pelo menos um ativo à carteira simulada.")
        if not payload.start_date:
            raise ValidationError("Informe a data inicial da simulação.")
        start = _parse_purchase_date(payload.start_date)
        today = datetime.now(tz=UTC).date()

        total_weight = sum(float(a.weight_pct) for a in payload.allocations)
        if abs(total_weight - 100.0) > WEIGHT_SUM_TOLERANCE:
            raise ValidationError(
                f"A soma dos percentuais deve ser 100% (atual: {total_weight:.1f}%)."
            )

        items: list[SimulatorItemPayload] = []
        for alloc in payload.allocations:
            if alloc.asset_kind not in SIMULATOR_ALL_KINDS:
                raise ValidationError(
                    f"Tipo de ativo não suportado no simulador: {alloc.asset_kind}"
                )
            share = float(alloc.weight_pct) / total_weight
            items.append(
                SimulatorItemPayload(
                    id=alloc.id,
                    asset_kind=alloc.asset_kind,
                    purchase_date=start.isoformat(),
                    invested_amount=max(0.01, float(payload.initial_amount) * share),
                    monthly_contribution=float(payload.monthly_contribution) * share,
                    symbol=alloc.symbol,
                    currency_code=alloc.currency_code,
                    fixed_instrument=alloc.fixed_instrument,
                    fixed_indexer=alloc.fixed_indexer,
                    fixed_rate=alloc.fixed_rate,
                    treasury_bond=alloc.treasury_bond,
                    label=alloc.label,
                )
            )

        asset_needs_cdi = any(
            (it.asset_kind == "Renda Fixa" and it.fixed_indexer.strip().upper() == "CDI")
            or (it.asset_kind == "Tesouro Direto" and it.treasury_bond.strip() == "Tesouro Selic")
            for it in items
        )
        needs_cdi = payload.include_cdi or asset_needs_cdi
        needs_ipca = any(
            (it.asset_kind == "Renda Fixa" and it.fixed_indexer.strip().upper() == "IPCA")
            or (it.asset_kind == "Tesouro Direto" and it.treasury_bond.strip() == "Tesouro IPCA+")
            for it in items
        )

        async def _fetch_cdi() -> list[tuple[date, float]]:
            return await _fetch_bcb_series(client, 12, start, today) if needs_cdi else []

        async def _fetch_ipca() -> list[tuple[date, float]]:
            if not needs_ipca:
                return []
            return await _fetch_bcb_series(client, 433, date(start.year, start.month, 1), today)

        async def _fetch_ibov() -> tuple[str, list[tuple[str, float, float]]] | None:
            if not payload.include_ibov:
                return None
            return await _fetch_yahoo_history(client, "^BVSP", start, today)

        fx_cache: dict[date, list[tuple[str, float, float]]] = {}
        market_indices = [
            idx
            for idx, it in enumerate(items)
            if it.asset_kind not in {"Renda Fixa", "Tesouro Direto"}
        ]

        async def _fetch_alloc(idx: int) -> tuple[int, str, list[tuple[str, float, float]]]:
            it = items[idx]
            lbl, rows = await self._resolve_market_series(
                client,
                asset_kind=it.asset_kind,
                symbol=it.symbol,
                currency_code=it.currency_code,
                start=start,
                end=today,
                fx_cache=fx_cache,
            )
            return idx, lbl, rows

        market_resolved = await _gather_coros([_fetch_alloc(idx) for idx in market_indices])
        cdi_daily = await _fetch_cdi()
        ipca_monthly = await _fetch_ipca()
        ibov_res = await _fetch_ibov()
        _require_bcb_data(
            asset_needs_cdi=asset_needs_cdi,
            asset_needs_ipca=needs_ipca,
            cdi_daily=cdi_daily,
            ipca_monthly=ipca_monthly,
        )
        market_by_idx = {idx: (lbl, rows) for idx, lbl, rows in market_resolved}

        asset_curves: list[dict[str, Any]] = []
        for idx, it in enumerate(items):
            if it.asset_kind == "Renda Fixa":
                asset_curves.append(
                    _build_fixed_income_curve(
                        it, start, today, cdi_daily, ipca_monthly, downsample=False
                    )
                )
            elif it.asset_kind == "Tesouro Direto":
                asset_curves.append(
                    _build_treasury_curve(
                        it, start, today, cdi_daily, ipca_monthly, downsample=False
                    )
                )
            else:
                resolved_label, rows = market_by_idx[idx]
                sliced = _slice_from_purchase_date(rows, start.isoformat())
                display_label = (it.label or "").strip() or resolved_label
                asset_curves.append(
                    _build_market_curve(it, display_label, sliced, downsample=False)
                )

        points, summary, breakdown = _consolidate_asset_curves(asset_curves)
        bench_flows = _build_dca_cashflows(
            start, today, float(payload.initial_amount), float(payload.monthly_contribution)
        )
        benchmarks, warnings = _assemble_optional_benchmarks(
            start=start,
            end=today,
            include_cdi=payload.include_cdi,
            include_ibov=payload.include_ibov,
            cdi_daily=cdi_daily,
            ibov_res=ibov_res,
            cashflows=bench_flows,
        )
        return {
            "mode": "simplified",
            "summary": summary,
            "points": points,
            "assets": breakdown,
            "benchmarks": benchmarks,
            "warnings": warnings,
        }

    async def _simulate_complete_portfolio(
        self,
        client: httpx.AsyncClient,
        payload: PortfolioSimulationRequestPayload,
    ) -> dict[str, Any]:
        """Simulate a portfolio from dated Buy/Sell transactions entered in spreadsheet mode.

        Returns:
            Portfolio simulation summary, curve, asset breakdown, benchmarks, and warnings.

        Raises:
            ValidationError: If no transactions are provided.
        """
        if not payload.transactions:
            raise ValidationError("Adicione pelo menos um lançamento na planilha simulada.")
        today = datetime.now(tz=UTC).date()
        group_list, portfolio_flows, earliest_date = _group_complete_transactions(payload, today)

        asset_needs_cdi = any(g["meta"].get("indexer") == "CDI" for g in group_list)
        needs_cdi = payload.include_cdi or asset_needs_cdi
        needs_ipca = any(g["meta"].get("indexer") == "IPCA" for g in group_list)

        async def _fetch_cdi() -> list[tuple[date, float]]:
            return await _fetch_bcb_series(client, 12, earliest_date, today) if needs_cdi else []

        async def _fetch_ipca() -> list[tuple[date, float]]:
            if not needs_ipca:
                return []
            return await _fetch_bcb_series(
                client, 433, date(earliest_date.year, earliest_date.month, 1), today
            )

        async def _fetch_ibov() -> tuple[str, list[tuple[str, float, float]]] | None:
            if not payload.include_ibov:
                return None
            return await _fetch_yahoo_history(client, "^BVSP", earliest_date, today)

        fx_cache: dict[date, list[tuple[str, float, float]]] = {}
        market_indices = [
            idx
            for idx, grp in enumerate(group_list)
            if grp["meta"]["kind"] not in {"Renda Fixa", "Tesouro Direto"}
        ]

        async def _fetch_group(idx: int) -> tuple[int, str, list[tuple[str, float, float]]]:
            grp = group_list[idx]
            meta = grp["meta"]
            lbl, rows = await self._resolve_market_series(
                client,
                asset_kind=meta["kind"],
                symbol=meta["symbol"],
                currency_code=meta["currency_code"],
                start=grp["start"],
                end=today,
                fx_cache=fx_cache,
            )
            return idx, lbl, rows

        market_resolved = await _gather_coros([_fetch_group(idx) for idx in market_indices])
        cdi_daily = await _fetch_cdi()
        ipca_monthly = await _fetch_ipca()
        ibov_res = await _fetch_ibov()
        _require_bcb_data(
            asset_needs_cdi=asset_needs_cdi,
            asset_needs_ipca=needs_ipca,
            cdi_daily=cdi_daily,
            ipca_monthly=ipca_monthly,
        )
        market_by_idx = {idx: (lbl, rows) for idx, lbl, rows in market_resolved}

        asset_curves: list[dict[str, Any]] = []
        for idx, grp in enumerate(group_list):
            meta = grp["meta"]
            flows = dict(grp["flows"])
            if meta["kind"] in {"Renda Fixa", "Tesouro Direto"}:
                factors = _build_fixed_factors(
                    meta["indexer"],
                    meta["rate"],
                    grp["start"],
                    today,
                    cdi_daily=cdi_daily,
                    ipca_monthly=ipca_monthly,
                )
                raw_points = _replay_daily_factors(factors, flows)
                display_label = meta["label"]
            else:
                resolved_label, rows = market_by_idx[idx]
                sliced = _slice_from_purchase_date(rows, grp["start"].isoformat())
                raw_points = _replay_market_cashflows(sliced, flows, use_adj=True)
                display_label = meta["label"] or resolved_label

            asset_curves.append(
                {
                    "id": grp["id"],
                    "label": display_label,
                    "asset_kind": meta["kind"],
                    "points": raw_points,
                }
            )

        points, summary, breakdown = _consolidate_asset_curves(asset_curves)
        benchmarks, warnings = _assemble_optional_benchmarks(
            start=earliest_date,
            end=today,
            include_cdi=payload.include_cdi,
            include_ibov=payload.include_ibov,
            cdi_daily=cdi_daily,
            ibov_res=ibov_res,
            cashflows=portfolio_flows,
        )
        return {
            "mode": "complete",
            "summary": summary,
            "points": points,
            "assets": breakdown,
            "benchmarks": benchmarks,
            "warnings": warnings,
        }

    async def _fetch_asset_daily_prices(
        self,
        client: httpx.AsyncClient,
        *,
        product: str,
        asset_type: str,
        start: date,
        end: date,
    ) -> list[tuple[str, float, float]]:
        """Best-effort daily market price history in BRL for an owned portfolio asset.

        Returns:
            List of ``(date_iso, close, adjclose)`` rows in BRL, or empty list if unavailable.
        """
        if asset_type == "Moeda":
            try:
                _lbl, rows = await self._resolve_market_series(
                    client,
                    asset_kind="Moeda",
                    symbol="",
                    currency_code=_detect_currency_code(product),
                    start=start,
                    end=end,
                    fx_cache={},
                )
            except ValidationError:
                return []
            else:
                return rows

        if asset_type in SIMULATOR_MARKET_KINDS:
            ticker = extract_ticker(product, asset_type) or product.strip().split(" - ")[0].strip()
            try:
                _lbl, rows = await self._resolve_market_series(
                    client,
                    asset_kind=asset_type,
                    symbol=ticker,
                    currency_code="",
                    start=start,
                    end=end,
                    fx_cache={},
                )
            except ValidationError:
                return []
            else:
                return rows
        return []

    async def get_asset_daily_history(
        self,
        product: str,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        """Compute daily return history for an existing portfolio asset.

        Uses real Yahoo Finance daily prices for market/crypto/currency assets, daily
        accrual curves for fixed income and Tesouro Direto, and ledger valuation as
        fallback for funds or offline mode.

        Args:
            product: Exact product identifier in the user's ledger.
            http_client: Optional ``httpx.AsyncClient`` override for testing.

        Returns:
            Dictionary with ``product``, ``source``, and downsampled daily ``points``.
        """
        detail = await anyio.to_thread.run_sync(self._portfolio_service.get_asset_detail, product)
        pos = detail["position"]
        txs_asc = list(reversed(detail["transactions"]))
        settings = await anyio.to_thread.run_sync(self._settings_repo.get_all)
        today = datetime.now(tz=UTC).date()
        start = min(parse_iso_date(txs_asc[0]["date"]), today)
        asset_type = str(pos["asset_type"])

        async def _load_prices(client: httpx.AsyncClient) -> list[tuple[str, float, float]]:
            return await self._fetch_asset_daily_prices(
                client, product=product, asset_type=asset_type, start=start, end=today
            )

        if http_client is not None:
            market_rows = await _load_prices(http_client)
        else:
            async with httpx.AsyncClient() as client:
                market_rows = await _load_prices(client)

        is_fixed_like = "renda fixa" in asset_type.lower() or "tesouro" in asset_type.lower()
        source = "market" if market_rows else ("curve" if is_fixed_like else "ledger")

        tx_dates = {
            parse_iso_date(tx["date"]) for tx in txs_asc if parse_iso_date(tx["date"]) <= today
        }
        timeline = sorted(set(_weekdays_between(start, today)) | tx_dates | {today})

        st_map: dict[str, AssetState] = {}
        tx_idx = 0
        mkt_idx = 0
        peak_cost = 0.0
        raw_points: list[dict[str, Any]] = []

        for day in timeline:
            day_iso = day.isoformat()
            while tx_idx < len(txs_asc) and txs_asc[tx_idx]["date"] <= day_iso:
                _apply_transaction(st_map, txs_asc[tx_idx])
                tx_idx += 1

            st = st_map.get(product)
            if st is None:
                continue
            peak_cost = max(peak_cost, st.cost_basis)

            if day == today:
                equity = float(pos["current_value"])
            elif market_rows:
                while mkt_idx + 1 < len(market_rows) and market_rows[mkt_idx + 1][0] <= day_iso:
                    mkt_idx += 1
                equity = (
                    st.quantity * market_rows[mkt_idx][1] if st.quantity > OPEN_EPSILON else 0.0
                )
            elif is_fixed_like and st.quantity > OPEN_EPSILON:
                _unit, equity, _src, _lbl = estimate_asset_value(st, day, settings)
            else:
                equity = st.quantity * st.last_tx_price if st.quantity > OPEN_EPSILON else 0.0

            total_gain = (equity - st.cost_basis) + st.realized_pnl + st.dividends_received
            base = st.cost_basis if st.cost_basis > OPEN_EPSILON else peak_cost
            ret_pct = (total_gain / base * 100.0) if base > OPEN_EPSILON else 0.0
            raw_points.append(
                {
                    "date": day_iso,
                    "return_pct": round(ret_pct, 2),
                    "equity": round(equity, 2),
                    "invested": round(st.cost_basis, 2),
                }
            )

        return {
            "product": product,
            "source": source,
            "points": _downsample_points(raw_points),
        }
