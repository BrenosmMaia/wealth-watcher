"""Macroeconomic forecast aggregation (BCB Focus, COPOM, FED, Treasuries, portfolio fit)."""

from __future__ import annotations

import asyncio
import calendar
import logging
import math
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import quote

import anyio
import httpx

from wealth_watcher.core.cache import HOT_CACHE_TTL_SECONDS, TTLCache
from wealth_watcher.core.logging_utils import log_upstream_error
from wealth_watcher.core.upstream_http import BROWSER_YAHOO_HEADERS, upstream_get
from wealth_watcher.services.portfolio_service import PortfolioService

logger = logging.getLogger(__name__)

FOCUS_CACHE_TTL_SECONDS: float = 6 * 60 * 60.0
PARTIAL_CACHE_TTL_SECONDS: float = 60.0
DECEMBER_MONTH = 12
MIN_STD_DEV_FOR_SPREAD = 0.01
MIN_FED_PROB_PCT = 0.5
MIN_YEARS_FOR_SENSITIVITY = 2
BCB_OLINDA_BASE = "https://olinda.bcb.gov.br/olinda/servico/Expectativas/versao/v1/odata"
BCB_SGS_BASE = "https://api.bcb.gov.br/dados/serie"
NYFED_EFFR_URL = "https://markets.newyorkfed.org/api/rates/unsecured/effr/last/1.json"
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=1d&range=5d"

FOCUS_INDICATORS: tuple[str, ...] = ("IPCA", "Selic", "PIB Total", "Câmbio")
TOP5_INDICATORS: tuple[str, ...] = ("IPCA", "Selic", "Câmbio")
CBOT_MONTH_CODES: dict[int, str] = {
    1: "F",
    2: "G",
    3: "H",
    4: "J",
    5: "K",
    6: "M",
    7: "N",
    8: "Q",
    9: "U",
    10: "V",
    11: "X",
    12: "Z",
}
US_TREASURY_SYMBOLS: tuple[tuple[str, str], ...] = (
    ("3M", "^IRX"),
    ("5Y", "^FVX"),
    ("10Y", "^TNX"),
    ("30Y", "^TYX"),
)

# Official BCB COPOM and Federal Reserve FOMC decision dates (2026-2027).
COPOM_MEETING_DATES: tuple[date, ...] = (
    date(2026, 1, 28),
    date(2026, 3, 18),
    date(2026, 4, 29),
    date(2026, 6, 17),
    date(2026, 8, 5),
    date(2026, 9, 16),
    date(2026, 11, 4),
    date(2026, 12, 9),
    date(2027, 1, 27),
    date(2027, 3, 17),
    date(2027, 4, 28),
    date(2027, 6, 16),
    date(2027, 8, 4),
    date(2027, 9, 15),
    date(2027, 11, 3),
    date(2027, 12, 8),
)

FOMC_MEETING_DATES: tuple[date, ...] = (
    date(2026, 1, 28),
    date(2026, 3, 18),
    date(2026, 4, 29),
    date(2026, 6, 17),
    date(2026, 7, 29),
    date(2026, 9, 16),
    date(2026, 10, 28),
    date(2026, 12, 9),
    date(2027, 1, 27),
    date(2027, 3, 17),
    date(2027, 4, 28),
    date(2027, 6, 16),
    date(2027, 7, 28),
    date(2027, 9, 15),
    date(2027, 10, 27),
    date(2027, 12, 8),
)

FACTOR_COLORS: dict[str, str] = {
    "Pós-fixado (CDI/Selic)": "#10B981",
    "Inflação (IPCA+)": "#3B82F6",
    "Prefixado": "#06B6D4",
    "Dólar & Exterior": "#F59E0B",
    "Renda Variável BR": "#8B5CF6",
}

_focus_cache: TTLCache[str, dict[str, Any]] = TTLCache(
    ttl_seconds=FOCUS_CACHE_TTL_SECONDS,
    max_size=8,
)
_market_macro_cache: TTLCache[str, dict[str, Any]] = TTLCache(
    ttl_seconds=HOT_CACHE_TTL_SECONDS,
    max_size=8,
)


def _normal_cdf(x: float, mean: float, std_dev: float) -> float:
    return 0.5 * (1.0 + math.erf((x - mean) / (std_dev * math.sqrt(2.0))))


def _trend_direction(current: float | None, previous: float | None) -> str:
    if current is None or previous is None:
        return "flat"
    diff = round(current - previous, 4)
    if diff > 0:
        return "up"
    if diff < 0:
        return "down"
    return "flat"


def _format_bps_label(delta_bps: int) -> str:
    if delta_bps == 0:
        return "Manter"
    sign = "+" if delta_bps > 0 else "-"
    pp = f"{abs(delta_bps) / 100.0:.2f}".replace(".", ",")
    return f"{sign}{pp} p.p."


def _next_meeting_dates(dates: tuple[date, ...], today: date) -> list[date]:
    return [d for d in dates if d >= today]


def _copom_meeting_label(meeting_date: date) -> str:
    same_year = [d for d in COPOM_MEETING_DATES if d.year == meeting_date.year]
    idx = same_year.index(meeting_date) + 1
    return f"R{idx}/{meeting_date.year}"


def _zq_symbol_for_meeting(meeting_date: date) -> tuple[str, bool]:
    """Return ``(yahoo_zq_symbol, uses_next_month_contract)`` for an FOMC date."""
    days_in_month = calendar.monthrange(meeting_date.year, meeting_date.month)[1]
    if meeting_date.day >= days_in_month:
        next_month = 1 if meeting_date.month == DECEMBER_MONTH else meeting_date.month + 1
        next_year = (
            meeting_date.year + 1 if meeting_date.month == DECEMBER_MONTH else meeting_date.year
        )
        return f"ZQ{CBOT_MONTH_CODES[next_month]}{next_year % 100:02d}.CBT", True
    return f"ZQ{CBOT_MONTH_CODES[meeting_date.month]}{meeting_date.year % 100:02d}.CBT", False


def compute_copom_probabilities(
    current_rate: float,
    meeting_row: dict[str, Any],
) -> list[dict[str, Any]]:
    """Estimate COPOM rate-decision probabilities from BCB Focus meeting distribution.

    Args:
        current_rate: Current Selic target rate (% p.a.).
        meeting_row: Focus ``ExpectativasMercadoSelic`` record for the next meeting.

    Returns:
        List of probability buckets sorted from largest cut to largest hike.
    """
    mean = float(meeting_row["mean"])
    median = float(meeting_row["median"])
    std_dev = float(meeting_row.get("std_dev") or 0.0)
    low_bound = min(float(meeting_row.get("min") or mean), current_rate) - 0.25
    high_bound = max(float(meeting_row.get("max") or mean), current_rate) + 0.25

    if std_dev <= MIN_STD_DEV_FOR_SPREAD:
        snapped = round(median * 4.0) / 4.0
        delta_bps = round((snapped - current_rate) * 100)
        snapped_lbl = f"{snapped:.2f}%".replace(".", ",")
        return [
            {
                "label": f"{_format_bps_label(delta_bps)} ({snapped_lbl})",
                "delta_bps": delta_bps,
                "target_rate": round(snapped, 2),
                "probability": 100.0,
            }
        ]

    min_step = max(-4, math.floor((low_bound - current_rate) / 0.25))
    max_step = min(4, math.ceil((high_bound - current_rate) / 0.25))
    raw_weights: list[tuple[int, float, float]] = []
    for step in range(min_step, max_step + 1):
        target = round(current_rate + step * 0.25, 2)
        prob = _normal_cdf(target + 0.125, mean, std_dev) - _normal_cdf(
            target - 0.125, mean, std_dev
        )
        raw_weights.append((step * 25, target, max(0.0, prob)))

    total = sum(w for _, _, w in raw_weights)
    if total <= 0:
        return []

    filtered = [
        (bps, target, (w / total) * 100.0)
        for bps, target, w in raw_weights
        if (w / total) * 100.0 >= 1.0
    ]
    norm_total = sum(p for _, _, p in filtered)
    return [
        {
            "label": f"{_format_bps_label(bps)} ({f'{target:.2f}%'.replace('.', ',')})",
            "delta_bps": bps,
            "target_rate": target,
            "probability": round((p / norm_total) * 100.0, 1),
        }
        for bps, target, p in filtered
    ]


def compute_fed_probabilities(
    *,
    effective_rate: float,
    target_low: float,
    target_high: float,
    zq_price: float,
    meeting_date: date,
    uses_next_month: bool = False,
) -> tuple[float, list[dict[str, Any]]]:
    """Compute FOMC implied rate and probabilities using the CME FedWatch ZQ formula.

    Args:
        effective_rate: Current Effective Federal Funds Rate (EFFR, %).
        target_low: Current FOMC target range lower bound (%).
        target_high: Current FOMC target range upper bound (%).
        zq_price: CBOT 30-Day Fed Funds Futures price (``100 - implied_rate``).
        meeting_date: Next FOMC decision date.
        uses_next_month: Whether ``zq_price`` comes from the following month contract.

    Returns:
        Tuple ``(implied_post_meeting_rate, probability_buckets)``.
    """
    implied_avg = 100.0 - zq_price
    if uses_next_month:
        implied_post = implied_avg
    else:
        days_in_month = calendar.monthrange(meeting_date.year, meeting_date.month)[1]
        d1 = meeting_date.day
        d2 = max(1, days_in_month - d1)
        implied_post = (implied_avg * days_in_month - effective_rate * d1) / d2

    steps = (implied_post - effective_rate) / 0.25
    lower_step = math.floor(steps)
    upper_step = lower_step + 1
    prob_upper = max(0.0, min(100.0, (steps - lower_step) * 100.0))
    prob_lower = 100.0 - prob_upper

    buckets: list[dict[str, Any]] = []
    for step, prob in ((lower_step, prob_lower), (upper_step, prob_upper)):
        if prob < MIN_FED_PROB_PCT:
            continue
        delta_bps = step * 25
        low = round(target_low + step * 0.25, 2)
        high = round(target_high + step * 0.25, 2)
        range_lbl = f"{low:.2f}%-{high:.2f}%".replace(".", ",")
        buckets.append(
            {
                "label": f"{_format_bps_label(delta_bps)} ({range_lbl})",
                "delta_bps": delta_bps,
                "target_low": low,
                "target_high": high,
                "probability": round(prob, 1),
            }
        )
    return round(implied_post, 2), buckets


def classify_macro_factor(position: dict[str, Any]) -> str:
    """Map an open portfolio position into one of five macro sensitivity factors.

    Args:
        position: Position dictionary returned by ``PortfolioService.get_dashboard()``.

    Returns:
        Macro factor label in Brazilian Portuguese.
    """
    asset_type = str(position.get("asset_type") or "")
    product_upper = str(position.get("product") or "").upper()
    if asset_type in {"BDR", "Moeda", "Criptomoeda"}:
        return "Dólar & Exterior"
    if asset_type in {"Ação", "Fundo"}:
        return "Renda Variável BR"
    if "IPCA" in product_upper or "IGPM" in product_upper or "IGP-M" in product_upper:
        return "Inflação (IPCA+)"
    if (
        asset_type == "Renda Fixa Pré Fixada"
        or "PREFIX" in product_upper
        or "PRE " in product_upper
    ):
        return "Prefixado"
    return "Pós-fixado (CDI/Selic)"


def _build_portfolio_exposure(
    positions: list[dict[str, Any]],
    *,
    current_selic: float | None,
    focus_general: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    buckets: dict[str, float] = dict.fromkeys(FACTOR_COLORS, 0.0)
    for pos in positions:
        value = max(0.0, float(pos.get("current_value") or 0.0))
        if value <= 0:
            continue
        buckets[classify_macro_factor(pos)] += value

    total_equity = sum(buckets.values())
    factors = [
        {
            "factor": factor,
            "value": round(val, 2),
            "pct": round((val / total_equity) * 100.0, 2) if total_equity > 0 else 0.0,
            "color": FACTOR_COLORS[factor],
        }
        for factor, val in buckets.items()
    ]

    selic_rows = focus_general.get("Selic") or []
    y1 = selic_rows[0] if len(selic_rows) >= 1 else None
    y2 = selic_rows[1] if len(selic_rows) >= MIN_YEARS_FOR_SENSITIVITY else None
    post_val = buckets["Pós-fixado (CDI/Selic)"]
    sensitivity: dict[str, Any] | None = None
    if current_selic is not None and y2 is not None and y2.get("median") is not None:
        y2_selic = float(y2["median"])
        annual_now = post_val * (current_selic / 100.0)
        annual_y2 = post_val * (y2_selic / 100.0)
        annual_diff = annual_y2 - annual_now
        sensitivity = {
            "post_fixed_value": round(post_val, 2),
            "current_selic": round(current_selic, 2),
            "focus_year_1_label": str(y1["year"]) if y1 else "",
            "focus_year_1_selic": y1.get("median") if y1 else None,
            "focus_year_2_label": str(y2["year"]),
            "focus_year_2_selic": round(y2_selic, 2),
            "annual_income_current": round(annual_now, 2),
            "annual_income_focus_y2": round(annual_y2, 2),
            "annual_diff_focus_y2": round(annual_diff, 2),
            "monthly_diff_focus_y2": round(annual_diff / 12.0, 2),
        }

    return {
        "total_equity": round(total_equity, 2),
        "factors": factors,
        "selic_sensitivity": sensitivity,
    }


def _parse_focus_annual_table(
    rows: list[dict[str, Any]],
    indicators: tuple[str, ...],
    years: list[str],
) -> tuple[str | None, dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    if not rows:
        return None, {ind: [] for ind in indicators}, []

    all_dates = sorted({str(r["Data"]) for r in rows if r.get("Data")}, reverse=True)
    if not all_dates:
        return None, {ind: [] for ind in indicators}, []

    latest_date = all_dates[0]
    latest_dt = date.fromisoformat(latest_date)

    def _closest_date_on_or_before(target_dt: date) -> str | None:
        target_iso = target_dt.isoformat()
        for d_str in all_dates:
            if d_str <= target_iso:
                return d_str
        return None

    week_1_date = _closest_date_on_or_before(latest_dt - timedelta(days=7))
    week_4_date = _closest_date_on_or_before(latest_dt - timedelta(days=28))

    indexed: dict[tuple[str, str, str], float] = {}
    for row in rows:
        ind = str(row.get("Indicador") or "")
        ref_year = str(row.get("DataReferencia") or "")
        d_str = str(row.get("Data") or "")
        med = row.get("Mediana")
        if ind in indicators and ref_year in years and d_str and med is not None:
            indexed[(ind, ref_year, d_str)] = round(float(med), 2)

    table: dict[str, list[dict[str, Any]]] = {}
    for ind in indicators:
        entries: list[dict[str, Any]] = []
        for yr in years:
            curr = indexed.get((ind, yr, latest_date))
            w1 = indexed.get((ind, yr, week_1_date)) if week_1_date else None
            w4 = indexed.get((ind, yr, week_4_date)) if week_4_date else None
            entries.append(
                {
                    "year": yr,
                    "median": curr,
                    "week_1": w1,
                    "week_4": w4,
                    "trend_1w": _trend_direction(curr, w1),
                    "trend_4w": _trend_direction(curr, w4),
                }
            )
        table[ind] = entries

    # Build weekly evolution for the last 8 Focus dates (current & next year IPCA/Selic).
    curr_yr = years[0]
    next_yr = years[1] if len(years) > 1 else years[0]
    history: list[dict[str, Any]] = [
        {
            "date": d_str,
            "ipca_current": indexed.get(("IPCA", curr_yr, d_str)),
            "selic_current": indexed.get(("Selic", curr_yr, d_str)),
            "ipca_next": indexed.get(("IPCA", next_yr, d_str)),
            "selic_next": indexed.get(("Selic", next_yr, d_str)),
        }
        for d_str in reversed(all_dates[:8])
    ]
    return latest_date, table, history


def _meeting_sort_key(meeting_code: str) -> tuple[int, int]:
    try:
        r_part, y_part = meeting_code.split("/", 1)
        return int(y_part), int(r_part.lstrip("Rr"))
    except ValueError:
        return (9999, 99)


def _parse_focus_selic_meetings(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not rows:
        return []
    latest_date = max(str(r.get("Data") or "") for r in rows)
    latest_rows = [r for r in rows if str(r.get("Data") or "") == latest_date and r.get("Reuniao")]
    parsed = [
        {
            "meeting": str(r["Reuniao"]),
            "median": round(float(r["Mediana"]), 2),
            "mean": round(float(r["Media"]), 2),
            "min": round(float(r["Minimo"]), 2) if r.get("Minimo") is not None else None,
            "max": round(float(r["Maximo"]), 2) if r.get("Maximo") is not None else None,
            "std_dev": round(float(r["DesvioPadrao"]), 4)
            if r.get("DesvioPadrao") is not None
            else 0.0,
            "respondents": int(r["numeroRespondentes"])
            if r.get("numeroRespondentes") is not None
            else None,
        }
        for r in latest_rows
        if r.get("Mediana") is not None and r.get("Media") is not None
    ]
    parsed.sort(key=lambda item: _meeting_sort_key(str(item["meeting"])))
    return parsed[:10]


class MacroService:
    """Aggregates public macroeconomic forecasts and cross-references them with the user vault."""

    def __init__(self, portfolio_service: PortfolioService | None = None) -> None:
        """Initialize the service with an optional ``PortfolioService`` override.

        Args:
            portfolio_service: Optional ``PortfolioService`` used to compute portfolio exposure.
        """
        self._portfolio_service = portfolio_service or PortfolioService()

    async def _fetch_json(
        self,
        client: httpx.AsyncClient,
        *,
        provider: str,
        target: str,
        url: str,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any] | list[Any] | None:
        resp = await upstream_get(
            client,
            url,
            provider=provider,
            target=target,
            logger=logger,
            headers=headers,
        )
        if resp is None:
            return None
        try:
            return resp.json()
        except ValueError as exc:
            log_upstream_error(logger, provider=provider, target=target, error=exc)
            return None

    async def _fetch_focus_data(
        self,
        client: httpx.AsyncClient,
        today: date,
        warnings: list[str],
        *,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        cache_key = f"focus:{today.year}"
        if not force_refresh:
            cached = _focus_cache.get(cache_key)
            if cached is not None:
                return cached

        years = [str(today.year + offset) for offset in range(4)]
        since_iso = (today - timedelta(days=70)).isoformat()
        ind_filter = " or ".join(f"Indicador eq '{ind}'" for ind in FOCUS_INDICATORS)
        top5_filter = " or ".join(f"Indicador eq '{ind}'" for ind in TOP5_INDICATORS)
        year_filter = " or ".join(f"DataReferencia eq '{yr}'" for yr in years)

        annual_url = (
            f"{BCB_OLINDA_BASE}/ExpectativasMercadoAnuais?"
            f"$filter=({ind_filter}) and ({year_filter})"
            f" and baseCalculo eq 0 and Data ge '{since_iso}'"
            f"&$orderby=Data desc&$top=600&$format=json"
        )
        top5_url = (
            f"{BCB_OLINDA_BASE}/ExpectativasMercadoTop5Anuais?"
            f"$filter=({top5_filter}) and ({year_filter})"
            f" and tipoCalculo eq 'M' and Data ge '{since_iso}'"
            f"&$orderby=Data desc&$top=300&$format=json"
        )
        selic_url = (
            f"{BCB_OLINDA_BASE}/ExpectativasMercadoSelic?"
            f"$filter=baseCalculo eq 0 and Data ge '{(today - timedelta(days=21)).isoformat()}'"
            f"&$orderby=Data desc&$top=120&$format=json"
        )

        annual_raw, top5_raw, selic_raw = await asyncio.gather(
            self._fetch_json(client, provider="bcb_focus", target="annual", url=annual_url),
            self._fetch_json(client, provider="bcb_focus", target="top5", url=top5_url),
            self._fetch_json(client, provider="bcb_focus", target="selic_meetings", url=selic_url),
        )

        annual_rows = annual_raw.get("value", []) if isinstance(annual_raw, dict) else []
        top5_rows = top5_raw.get("value", []) if isinstance(top5_raw, dict) else []
        selic_rows = selic_raw.get("value", []) if isinstance(selic_raw, dict) else []

        ref_date, general_table, history = _parse_focus_annual_table(
            annual_rows, FOCUS_INDICATORS, years
        )
        _top5_date, top5_table, _ = _parse_focus_annual_table(top5_rows, TOP5_INDICATORS, years)
        selic_meetings = _parse_focus_selic_meetings(selic_rows)

        if ref_date is None:
            warnings.append("Boletim Focus (BCB) temporariamente indisponível.")

        result = {
            "reference_date": ref_date,
            "years": years,
            "general": general_table,
            "top5": top5_table,
            "selic_meetings": selic_meetings,
            "history": history,
        }
        if ref_date is not None:
            _focus_cache.set(cache_key, result)
        return result

    async def _fetch_yahoo_last_price(
        self,
        client: httpx.AsyncClient,
        symbol: str,
    ) -> float | None:
        url = YAHOO_CHART_URL.format(symbol=quote(symbol, safe=""))
        payload = await self._fetch_json(
            client,
            provider="yahoo",
            target=symbol,
            url=url,
            headers=BROWSER_YAHOO_HEADERS,
        )
        if not isinstance(payload, dict):
            return None
        results = (payload.get("chart") or {}).get("result") or []
        if not results:
            return None
        meta = results[0].get("meta") or {}
        price = meta.get("regularMarketPrice")
        if price is None:
            closes = (
                (((results[0].get("indicators") or {}).get("quote") or [{}])[0]).get("close") or []
            )
            valid = [c for c in closes if c is not None]
            price = valid[-1] if valid else None
        return float(price) if price is not None else None

    async def _fetch_market_macro(
        self,
        client: httpx.AsyncClient,
        today: date,
        warnings: list[str],
        *,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        cache_key = f"market_macro:{today.isoformat()}"
        if not force_refresh:
            cached = _market_macro_cache.get(cache_key)
            if cached is not None:
                return cached

        upcoming_fomc = _next_meeting_dates(FOMC_MEETING_DATES, today)
        zq_symbol, zq_uses_next = (
            _zq_symbol_for_meeting(upcoming_fomc[0]) if upcoming_fomc else (None, False)
        )

        selic_url = f"{BCB_SGS_BASE}/bcdata.sgs.432/dados/ultimos/1?formato=json"
        ipca_url = f"{BCB_SGS_BASE}/bcdata.sgs.433/dados/ultimos/12?formato=json"

        tasks: list[Any] = [
            self._fetch_json(
                client,
                provider="bcb",
                target="selic_432",
                url=selic_url,
                headers={
                    "User-Agent": BROWSER_YAHOO_HEADERS["User-Agent"],
                    "Accept": "application/json",
                },
            ),
            self._fetch_json(
                client,
                provider="bcb",
                target="ipca_433_12m",
                url=ipca_url,
                headers={
                    "User-Agent": BROWSER_YAHOO_HEADERS["User-Agent"],
                    "Accept": "application/json",
                },
            ),
            self._fetch_json(client, provider="nyfed", target="effr", url=NYFED_EFFR_URL),
            *(self._fetch_yahoo_last_price(client, sym) for _, sym in US_TREASURY_SYMBOLS),
        ]
        if zq_symbol is not None:
            tasks.append(self._fetch_yahoo_last_price(client, zq_symbol))

        responses = await asyncio.gather(*tasks)
        selic_raw = responses[0]
        ipca_raw = responses[1]
        nyfed_raw = responses[2]
        treasury_prices = responses[3 : 3 + len(US_TREASURY_SYMBOLS)]
        zq_price = responses[-1] if zq_symbol is not None else None

        selic_target: float | None = None
        selic_date: str | None = None
        if isinstance(selic_raw, list) and selic_raw:
            selic_target = round(float(selic_raw[-1]["valor"]), 2)
            selic_date = str(selic_raw[-1].get("data") or "")

        ipca_12m: float | None = None
        if isinstance(ipca_raw, list) and ipca_raw:
            acc = 1.0
            for item in ipca_raw:
                acc *= 1.0 + float(item["valor"]) / 100.0
            ipca_12m = round((acc - 1.0) * 100.0, 2)

        effr: float | None = None
        fed_low: float | None = None
        fed_high: float | None = None
        fed_date: str | None = None
        if isinstance(nyfed_raw, dict):
            ref_rates = nyfed_raw.get("refRates") or []
            if ref_rates:
                r0 = ref_rates[0]
                effr = (
                    round(float(r0["percentRate"]), 2)
                    if r0.get("percentRate") is not None
                    else None
                )
                fed_low = (
                    round(float(r0["targetRateFrom"]), 2)
                    if r0.get("targetRateFrom") is not None
                    else None
                )
                fed_high = (
                    round(float(r0["targetRateTo"]), 2)
                    if r0.get("targetRateTo") is not None
                    else None
                )
                fed_date = str(r0.get("effectiveDate") or "")

        if effr is None:
            warnings.append("Taxa EFFR (NY Fed) temporariamente indisponível.")

        treasuries = [
            {"tenor": tenor, "symbol": sym, "yield_pct": round(val, 2)}
            for (tenor, sym), val in zip(US_TREASURY_SYMBOLS, treasury_prices, strict=True)
            if val is not None
        ]

        result = {
            "selic_target": selic_target,
            "selic_date": selic_date,
            "ipca_12m": ipca_12m,
            "fed_effective": effr,
            "fed_low": fed_low,
            "fed_high": fed_high,
            "fed_date": fed_date,
            "zq_symbol": zq_symbol,
            "zq_price": zq_price,
            "zq_uses_next": zq_uses_next,
            "treasuries": treasuries,
        }
        is_complete = selic_target is not None and effr is not None and bool(treasuries)
        if is_complete:
            _market_macro_cache.set(cache_key, result)
        elif selic_target is not None or effr is not None or treasuries:
            _market_macro_cache.set(cache_key, result, ttl_seconds=PARTIAL_CACHE_TTL_SECONDS)
        return result

    async def get_macro_scenario(
        self,
        *,
        force_refresh: bool = False,
        today: date | None = None,
    ) -> dict[str, Any]:
        """Return consolidated macro forecasts, COPOM/FED odds, calendar, and portfolio exposure.

        Args:
            force_refresh: Bypass in-memory TTL caches when ``True``.
            today: Optional reference date override for deterministic tests.

        Returns:
            Full macroeconomic scenario payload for the *Cenário Macro* tab.
        """
        ref_today = today or datetime.now(tz=UTC).date()
        warnings: list[str] = []

        async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
            focus_data, market_data, dashboard = await asyncio.gather(
                self._fetch_focus_data(client, ref_today, warnings, force_refresh=force_refresh),
                self._fetch_market_macro(client, ref_today, warnings, force_refresh=force_refresh),
                anyio.to_thread.run_sync(self._portfolio_service.get_dashboard),
            )

        settings = dashboard.get("settings") or {}
        usd_brl = round(float(settings.get("usd_brl") or 0.0), 2) or None
        selic_target = market_data["selic_target"]
        if selic_target is None:
            focus_selic_rows = (focus_data.get("general") or {}).get("Selic") or []
            focus_selic_med = focus_selic_rows[0].get("median") if focus_selic_rows else None
            if focus_selic_med is not None:
                selic_target = round(float(focus_selic_med) * 4.0) / 4.0
                warnings.append(
                    "BCB SGS temporariamente indisponível; usando Selic de referência do Focus."
                )
        fed_low = market_data["fed_low"]
        fed_high = market_data["fed_high"]
        fed_mid = (
            round((fed_low + fed_high) / 2.0, 2)
            if fed_low is not None and fed_high is not None
            else market_data["fed_effective"]
        )
        rate_spread = (
            round(selic_target - fed_mid, 2)
            if selic_target is not None and fed_mid is not None
            else None
        )

        # COPOM thermometer
        upcoming_copom = _next_meeting_dates(COPOM_MEETING_DATES, ref_today)
        next_copom = upcoming_copom[0] if upcoming_copom else None
        selic_meetings = focus_data.get("selic_meetings") or []
        expected_copom_label = _copom_meeting_label(next_copom) if next_copom else None
        next_meeting_row = next(
            (m for m in selic_meetings if m["meeting"] == expected_copom_label),
            selic_meetings[0] if selic_meetings else None,
        )
        copom_probs = (
            compute_copom_probabilities(selic_target, next_meeting_row)
            if selic_target is not None and next_meeting_row is not None
            else []
        )
        if not copom_probs:
            warnings.append("Probabilidades do COPOM indisponíveis no momento.")

        # FED thermometer (CME FedWatch ZQ formula)
        upcoming_fomc = _next_meeting_dates(FOMC_MEETING_DATES, ref_today)
        next_fomc = upcoming_fomc[0] if upcoming_fomc else None
        fed_implied: float | None = None
        fed_probs: list[dict[str, Any]] = []
        if (
            next_fomc is not None
            and market_data["fed_effective"] is not None
            and fed_low is not None
            and fed_high is not None
            and market_data["zq_price"] is not None
        ):
            fed_implied, fed_probs = compute_fed_probabilities(
                effective_rate=market_data["fed_effective"],
                target_low=fed_low,
                target_high=fed_high,
                zq_price=market_data["zq_price"],
                meeting_date=next_fomc,
                uses_next_month=market_data["zq_uses_next"],
            )
        else:
            warnings.append("Probabilidades do FOMC (futuros ZQ) indisponíveis no momento.")

        # Upcoming macro calendar
        calendar_events = [
            {
                "event": "Reunião COPOM (BCB)",
                "date": d.isoformat(),
                "days_until": (d - ref_today).days,
                "region": "BR",
            }
            for d in upcoming_copom[:4]
        ] + [
            {
                "event": "Reunião FOMC (FED)",
                "date": d.isoformat(),
                "days_until": (d - ref_today).days,
                "region": "US",
            }
            for d in upcoming_fomc[:4]
        ]
        calendar_events.sort(key=lambda ev: (ev["date"], ev["region"]))

        exposure = _build_portfolio_exposure(
            dashboard.get("positions") or [],
            current_selic=selic_target,
            focus_general=focus_data.get("general") or {},
        )

        return {
            "as_of": ref_today.isoformat(),
            "warnings": warnings,
            "kpis": {
                "selic_target": selic_target,
                "selic_date": market_data["selic_date"],
                "ipca_12m": market_data["ipca_12m"],
                "usd_brl": usd_brl,
                "fed_funds_effective": market_data["fed_effective"],
                "fed_funds_target_low": fed_low,
                "fed_funds_target_high": fed_high,
                "fed_effective_date": market_data["fed_date"],
                "rate_spread_br_us": rate_spread,
            },
            "focus": focus_data,
            "copom": {
                "next_meeting_date": next_copom.isoformat() if next_copom else None,
                "days_until_meeting": (next_copom - ref_today).days if next_copom else None,
                "current_rate": selic_target,
                "meeting_label": next_meeting_row["meeting"] if next_meeting_row else None,
                "respondents": next_meeting_row.get("respondents") if next_meeting_row else None,
                "source": "Boletim Focus (BCB) — Expectativas por Reunião",
                "probabilities": copom_probs,
            },
            "fed": {
                "next_meeting_date": next_fomc.isoformat() if next_fomc else None,
                "days_until_meeting": (next_fomc - ref_today).days if next_fomc else None,
                "current_low": fed_low,
                "current_high": fed_high,
                "effective_rate": market_data["fed_effective"],
                "contract_symbol": market_data["zq_symbol"],
                "implied_rate": fed_implied,
                "source": "Futuros Fed Funds CBOT (ZQ) + NY Fed EFFR",
                "probabilities": fed_probs,
                "treasuries": market_data["treasuries"],
            },
            "calendar": calendar_events[:6],
            "portfolio_exposure": exposure,
        }
