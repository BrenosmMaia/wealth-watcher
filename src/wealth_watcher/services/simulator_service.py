"""Business service for historical single-asset return simulation."""

from __future__ import annotations

import logging
import math
from calendar import monthrange
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import quote

import httpx

from wealth_watcher.models.domain import AssetState, ValidationError
from wealth_watcher.models.schemas import SimulatorItemPayload, SimulatorRequestPayload
from wealth_watcher.repositories import SettingsRepository

from .market_service import B3_TICKER_RE, HTTP_OK, YAHOO_HEADERS, _sanitize_yahoo_symbol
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


def _parse_purchase_date(raw: str) -> date:
    """Validate and parse an ISO ``YYYY-MM-DD`` purchase date."""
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
    """Reduce dense daily series while always preserving the first and last points."""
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
    """Count Monday-Friday business days inside a calendar month."""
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

    Returns ``(currency, rows)`` or ``None`` if unavailable.
    """
    safe_symbol = _sanitize_yahoo_symbol(symbol)
    if safe_symbol is None:
        return None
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
    try:
        resp = await client.get(
            url,
            params={"period1": period1, "period2": period2, "interval": "1d"},
            headers=YAHOO_HEADERS,
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        if resp.status_code != HTTP_OK:
            return None
        results = resp.json().get("chart", {}).get("result") or []
        if not results:
            return None
        result = results[0]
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
                math.isfinite(close_val)
                and math.isfinite(adj_val)
                and close_val > 0
                and adj_val > 0
            ):
                continue
            day_iso = datetime.fromtimestamp(int(ts), tz=UTC).date().isoformat()
            by_day[day_iso] = (close_val, adj_val)
    except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError):
        logger.debug("Yahoo Finance history unavailable for %s", safe_symbol)
        return None
    else:
        if not by_day:
            return None
        rows = [(day, vals[0], vals[1]) for day, vals in sorted(by_day.items())]
        return currency, rows


async def _fetch_bcb_series(
    client: httpx.AsyncClient,
    series_id: int,
    start: date,
    end: date,
) -> list[tuple[date, float]]:
    """Fetch a historical BCB SGS time series in chunked date windows."""
    rows: list[tuple[date, float]] = []
    window_start = start
    while window_start <= end:
        window_end = min(window_start + timedelta(days=BCB_MAX_WINDOW_DAYS), end)
        url = f"https://api.bcb.gov.br/dados/serie/bcdata.sgs.{series_id}/dados"
        try:
            resp = await client.get(
                url,
                params={
                    "formato": "json",
                    "dataInicial": window_start.strftime("%d/%m/%Y"),
                    "dataFinal": window_end.strftime("%d/%m/%Y"),
                },
                timeout=HTTP_TIMEOUT_SECONDS,
            )
            if resp.status_code != HTTP_OK:
                return []
            payload = resp.json()
            for item in payload:
                day = datetime.strptime(str(item["data"]), "%d/%m/%Y").replace(tzinfo=UTC).date()
                val = float(str(item["valor"]).replace(",", "."))
                if math.isfinite(val):
                    rows.append((day, val))
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            logger.debug("BCB SGS series %s unavailable", series_id)
            return []
        window_start = window_end + timedelta(days=1)
    rows.sort(key=lambda pair: pair[0])
    return rows


def _convert_series_to_brl(
    rows: list[tuple[str, float, float]],
    fx_rows: list[tuple[str, float, float]],
) -> list[tuple[str, float, float]]:
    """Multiply a USD-denominated series by the nearest prior USD/BRL exchange rate."""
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
    """Slice rows starting at the first trading day on or after ``purchase_iso``."""
    on_or_after = [row for row in rows if row[0] >= purchase_iso]
    if on_or_after:
        return on_or_after
    return [rows[-1]] if rows else []


def _build_market_curve(
    item: SimulatorItemPayload,
    label: str,
    rows: list[tuple[str, float, float]],
) -> dict[str, Any]:
    """Compute return curve and summary metrics from a sliced market price series."""
    effective_date, close_0, adj_0 = rows[0]
    used_custom = item.custom_initial_price is not None
    initial_price = float(item.custom_initial_price) if used_custom else close_0
    entry_ratio = close_0 / initial_price

    raw_points: list[dict[str, Any]] = []
    for day, _close_val, adj_val in rows:
        multiplier = entry_ratio * (adj_val / adj_0)
        value = item.invested_amount * multiplier
        ret_pct = (multiplier - 1.0) * 100.0
        raw_points.append(
            {
                "date": day,
                "return_pct": round(ret_pct, 2),
                "value": round(value, 2),
            }
        )

    last_close = rows[-1][1]
    final_value = raw_points[-1]["value"]
    return {
        "id": item.id,
        "label": label,
        "asset_kind": item.asset_kind,
        "requested_date": item.purchase_date,
        "effective_date": effective_date,
        "invested_amount": round(item.invested_amount, 2),
        "initial_price": round(initial_price, 4),
        "current_price": round(last_close, 4),
        "final_value": final_value,
        "profit_loss": round(final_value - item.invested_amount, 2),
        "return_pct": raw_points[-1]["return_pct"],
        "used_custom_price": used_custom,
        "points": _downsample_points(raw_points),
    }


def _build_cdi_points(
    invested: float,
    rate: float,
    start: date,
    end: date,
    cdi_daily: list[tuple[date, float]],
) -> list[dict[str, Any]]:
    """Build daily compounded points for a % CDI fixed-income instrument."""
    factor = 1.0
    cdi_in_range = [(day, val) for day, val in cdi_daily if start <= day <= end]
    if cdi_in_range:
        points = [{"date": start.isoformat(), "return_pct": 0.0, "value": round(invested, 2)}]
        for day, daily_pct in cdi_in_range:
            if day > start:
                factor *= 1.0 + (daily_pct / 100.0) * (rate / 100.0)
                points.append(
                    {
                        "date": day.isoformat(),
                        "return_pct": round((factor - 1.0) * 100.0, 2),
                        "value": round(invested * factor, 2),
                    }
                )
        return points

    daily_factor = (1.0 + (FALLBACK_CDI_ANNUAL * (rate / 100.0)) / 100.0) ** (
        1.0 / BUSINESS_DAYS_PER_YEAR
    )
    points = []
    for idx, day in enumerate(_weekdays_between(start, end)):
        if idx > 0:
            factor *= daily_factor
        points.append(
            {
                "date": day.isoformat(),
                "return_pct": round((factor - 1.0) * 100.0, 2),
                "value": round(invested * factor, 2),
            }
        )
    return points


def _build_pre_points(invested: float, rate: float, start: date, end: date) -> list[dict[str, Any]]:
    """Build daily compounded points for a prefixed annual rate instrument."""
    factor = 1.0
    daily_factor = (1.0 + rate / 100.0) ** (1.0 / BUSINESS_DAYS_PER_YEAR)
    points: list[dict[str, Any]] = []
    for idx, day in enumerate(_weekdays_between(start, end)):
        if idx > 0:
            factor *= daily_factor
        points.append(
            {
                "date": day.isoformat(),
                "return_pct": round((factor - 1.0) * 100.0, 2),
                "value": round(invested * factor, 2),
            }
        )
    return points


def _build_ipca_points(
    invested: float,
    rate: float,
    start: date,
    end: date,
    ipca_monthly: list[tuple[date, float]],
) -> list[dict[str, Any]]:
    """Build daily compounded points for an IPCA + spread fixed-income instrument."""
    factor = 1.0
    ipca_by_month = {f"{day.year:04d}-{day.month:02d}": val for day, val in ipca_monthly}
    fallback_monthly_ipca = ((1.0 + FALLBACK_IPCA_ANNUAL / 100.0) ** (1.0 / 12.0) - 1.0) * 100.0
    daily_spread = (1.0 + rate / 100.0) ** (1.0 / BUSINESS_DAYS_PER_YEAR)
    points: list[dict[str, Any]] = []
    for idx, day in enumerate(_weekdays_between(start, end)):
        if idx > 0:
            ym = f"{day.year:04d}-{day.month:02d}"
            monthly_ipca = ipca_by_month.get(ym, fallback_monthly_ipca)
            bdays = max(1, _month_business_days(day.year, day.month))
            daily_ipca = (1.0 + monthly_ipca / 100.0) ** (1.0 / bdays)
            factor *= daily_ipca * daily_spread
        points.append(
            {
                "date": day.isoformat(),
                "return_pct": round((factor - 1.0) * 100.0, 2),
                "value": round(invested * factor, 2),
            }
        )
    return points


def _build_fixed_income_curve(
    item: SimulatorItemPayload,
    start: date,
    end: date,
    cdi_daily: list[tuple[date, float]],
    ipca_monthly: list[tuple[date, float]],
) -> dict[str, Any]:
    """Compute daily compounded fixed-income curve for CDI, PRE, or IPCA+."""
    instrument = (item.fixed_instrument or "CDB").strip()
    indexer = (item.fixed_indexer or "").strip().upper()
    if instrument not in ALLOWED_FIXED_INSTRUMENTS:
        raise ValidationError("Tipo de título de Renda Fixa inválido.")
    if indexer not in ALLOWED_FIXED_INDEXERS:
        raise ValidationError("Indexador de Renda Fixa inválido (use CDI, PRE ou IPCA).")
    if item.fixed_rate is None or item.fixed_rate <= 0:
        raise ValidationError("Informe uma taxa anual ou % do CDI maior que zero.")

    rate = float(item.fixed_rate)
    default_suffix = (
        f"{rate:g}% CDI"
        if indexer == "CDI"
        else f"{rate:g}% a.a."
        if indexer == "PRE"
        else f"IPCA + {rate:g}%"
    )
    label = (item.label or "").strip() or f"{instrument} {default_suffix}"

    if indexer == "CDI":
        raw_points = _build_cdi_points(item.invested_amount, rate, start, end, cdi_daily)
    elif indexer == "PRE":
        raw_points = _build_pre_points(item.invested_amount, rate, start, end)
    else:
        raw_points = _build_ipca_points(item.invested_amount, rate, start, end, ipca_monthly)

    final_value = raw_points[-1]["value"]
    return {
        "id": item.id,
        "label": label,
        "asset_kind": item.asset_kind,
        "requested_date": item.purchase_date,
        "effective_date": raw_points[0]["date"],
        "invested_amount": round(item.invested_amount, 2),
        "initial_price": round(item.invested_amount, 2),
        "current_price": final_value,
        "final_value": final_value,
        "profit_loss": round(final_value - item.invested_amount, 2),
        "return_pct": raw_points[-1]["return_pct"],
        "used_custom_price": False,
        "points": _downsample_points(raw_points),
    }


def _build_treasury_curve(
    item: SimulatorItemPayload,
    start: date,
    end: date,
    cdi_daily: list[tuple[date, float]],
    ipca_monthly: list[tuple[date, float]],
) -> dict[str, Any]:
    """Compute daily compounded curve for Tesouro Direto (Selic, Prefixado, or IPCA+)."""
    bond = (item.treasury_bond or "").strip()
    if bond not in ALLOWED_TREASURY_BONDS:
        raise ValidationError("Título do Tesouro Direto inválido.")

    if bond == "Tesouro Selic":
        raw_points = _build_cdi_points(item.invested_amount, 100.0, start, end, cdi_daily)
        default_label = "Tesouro Selic"
    else:
        if item.fixed_rate is None or item.fixed_rate <= 0:
            raise ValidationError("Informe a taxa anual do título do Tesouro Direto.")
        rate = float(item.fixed_rate)
        if bond == "Tesouro Prefixado":
            raw_points = _build_pre_points(item.invested_amount, rate, start, end)
            default_label = f"Tesouro Prefixado {rate:g}% a.a."
        else:
            raw_points = _build_ipca_points(item.invested_amount, rate, start, end, ipca_monthly)
            default_label = f"Tesouro IPCA+ {rate:g}%"

    label = (item.label or "").strip() or default_label
    final_value = raw_points[-1]["value"]
    return {
        "id": item.id,
        "label": label,
        "asset_kind": item.asset_kind,
        "requested_date": item.purchase_date,
        "effective_date": raw_points[0]["date"],
        "invested_amount": round(item.invested_amount, 2),
        "initial_price": round(item.invested_amount, 2),
        "current_price": final_value,
        "final_value": final_value,
        "profit_loss": round(final_value - item.invested_amount, 2),
        "return_pct": raw_points[-1]["return_pct"],
        "used_custom_price": False,
        "points": _downsample_points(raw_points),
    }


def _detect_currency_code(product: str) -> str:
    """Detect an ISO currency code from a Moeda product name."""
    low = (product or "").lower()
    for keyword, code in CURRENCY_KEYWORDS:
        if keyword in low:
            return code
    return "USD"


def _build_cdi_benchmark(
    start: date,
    end: date,
    cdi_daily: list[tuple[date, float]],
) -> list[dict[str, Any]]:
    """Build a percentage return benchmark series for 100% CDI."""
    factor = 1.0
    points: list[dict[str, Any]] = []
    cdi_in_range = [(day, val) for day, val in cdi_daily if start <= day <= end]
    if cdi_in_range:
        points.append({"date": start.isoformat(), "return_pct": 0.0})
        for day, daily_pct in cdi_in_range:
            if day > start:
                factor *= 1.0 + daily_pct / 100.0
                points.append(
                    {"date": day.isoformat(), "return_pct": round((factor - 1.0) * 100.0, 2)}
                )
    else:
        daily_factor = (1.0 + FALLBACK_CDI_ANNUAL / 100.0) ** (1.0 / BUSINESS_DAYS_PER_YEAR)
        for idx, day in enumerate(_weekdays_between(start, end)):
            if idx > 0:
                factor *= daily_factor
            points.append({"date": day.isoformat(), "return_pct": round((factor - 1.0) * 100.0, 2)})
    return _downsample_points(points)


def _build_ibov_benchmark(
    rows: list[tuple[str, float, float]],
    start_iso: str,
) -> list[dict[str, Any]]:
    """Build a percentage return benchmark series for Ibovespa."""
    sliced = _slice_from_purchase_date(rows, start_iso)
    if not sliced:
        return []
    base = sliced[0][1]
    points = [
        {"date": day, "return_pct": round(((close_val / base) - 1.0) * 100.0, 2)}
        for day, close_val, _adj in sliced
    ]
    return _downsample_points(points)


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
        """Resolve a BRL-denominated Yahoo Finance series for a market or FX asset."""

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
        needs_cdi = payload.include_cdi or any(
            (item.asset_kind == "Renda Fixa" and item.fixed_indexer.strip().upper() == "CDI")
            or (
                item.asset_kind == "Tesouro Direto"
                and item.treasury_bond.strip() == "Tesouro Selic"
            )
            for item in payload.items
        )
        needs_ipca = any(
            (item.asset_kind == "Renda Fixa" and item.fixed_indexer.strip().upper() == "IPCA")
            or (
                item.asset_kind == "Tesouro Direto"
                and item.treasury_bond.strip() == "Tesouro IPCA+"
            )
            for item in payload.items
        )

        async def _run(client: httpx.AsyncClient) -> dict[str, Any]:
            cdi_daily = (
                await _fetch_bcb_series(client, 12, earliest_date, today) if needs_cdi else []
            )
            ipca_monthly = (
                await _fetch_bcb_series(
                    client, 433, date(earliest_date.year, earliest_date.month, 1), today
                )
                if needs_ipca
                else []
            )

            fx_cache: dict[date, list[tuple[str, float, float]]] = {}
            results: list[dict[str, Any]] = []
            for item, start in zip(payload.items, parsed_dates, strict=True):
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
                resolved_label, rows = await self._resolve_market_series(
                    client,
                    asset_kind=item.asset_kind,
                    symbol=item.symbol,
                    currency_code=item.currency_code,
                    start=start,
                    end=today,
                    fx_cache=fx_cache,
                )
                sliced = _slice_from_purchase_date(rows, start.isoformat())
                display_label = (item.label or "").strip() or resolved_label
                results.append(_build_market_curve(item, display_label, sliced))

            benchmarks: dict[str, list[dict[str, Any]]] = {}
            if payload.include_cdi:
                benchmarks["cdi"] = _build_cdi_benchmark(earliest_date, today, cdi_daily)
            if payload.include_ibov:
                ibov_res = await _fetch_yahoo_history(client, "^BVSP", earliest_date, today)
                benchmarks["ibov"] = (
                    _build_ibov_benchmark(ibov_res[1], earliest_date.isoformat())
                    if ibov_res is not None
                    else []
                )

            return {"items": results, "benchmarks": benchmarks}

        if http_client is not None:
            return await _run(http_client)
        async with httpx.AsyncClient() as client:
            return await _run(client)

    async def _fetch_asset_daily_prices(
        self,
        client: httpx.AsyncClient,
        *,
        product: str,
        asset_type: str,
        start: date,
        end: date,
    ) -> list[tuple[str, float, float]]:
        """Best-effort daily market price history in BRL for an owned portfolio asset."""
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
        detail = self._portfolio_service.get_asset_detail(product)
        pos = detail["position"]
        txs_asc = list(reversed(detail["transactions"]))
        settings = self._settings_repo.get_all()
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
