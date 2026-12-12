"""Business service for external market quote and Brazilian benchmark sync."""

from __future__ import annotations

import logging
import math
import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx

from wealth_watcher.repositories import PriceRepository, SettingsRepository

from .portfolio_service import PortfolioService, extract_ticker

logger = logging.getLogger(__name__)

HTTP_OK = 200
MIN_SELIC_RATE = 1.0
MAX_SELIC_RATE = 40.0
MIN_IPCA_RATE = -20.0
MAX_IPCA_RATE = 100.0
MIN_SEARCH_QUERY_LEN = 2
MAX_SEARCH_QUERY_LEN = 64
MAX_SYNC_ASSETS = 200
EQUITY_ASSET_TYPES = frozenset({"Ação", "BDR", "FII", "ETF"})

COINGECKO_MAP = {
    "BTC": "bitcoin",
    "ETH": "ethereum",
    "SOL": "solana",
    "USDT": "tether",
    "USDC": "usd-coin",
}

YAHOO_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) WealthWatcher/1.0"}
B3_TICKER_RE = re.compile(r"^[A-Z]{4}\d{1,2}$")
GENERIC_TICKER_RE = re.compile(r"^([A-Z]{2,6}(?:\.[A-Z]{1,2}|-[A-Z]{3})?)$")
SAFE_YAHOO_SYMBOL_RE = re.compile(r"^[A-Z0-9^][A-Z0-9.=^-]{0,29}$")


def _sanitize_yahoo_symbol(symbol: str) -> str | None:
    """Validate and normalize a market symbol before building an upstream URL."""
    cleaned = (symbol or "").strip().upper()
    if not cleaned or ".." in cleaned or not SAFE_YAHOO_SYMBOL_RE.match(cleaned):
        return None
    return cleaned


def _extract_generic_ticker(product: str, asset_type: str = "") -> str | None:
    ticker = extract_ticker(product, asset_type)
    if ticker:
        return ticker
    head = (product or "").strip().split(" - ")[0].strip()
    match = GENERIC_TICKER_RE.match(head)
    return match.group(1) if match else None


async def _fetch_yahoo_quote(client: httpx.AsyncClient, symbol: str) -> dict[str, Any] | None:
    safe_symbol = _sanitize_yahoo_symbol(symbol)
    if safe_symbol is None:
        return None
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(safe_symbol, safe='')}"
    try:
        resp = await client.get(
            url,
            params={"interval": "1d", "range": "5d"},
            headers=YAHOO_HEADERS,
            timeout=8.0,
        )
        if resp.status_code != HTTP_OK:
            return None
        data = resp.json()
        meta = data.get("chart", {}).get("result", [{}])[0].get("meta", {})
        price = meta.get("regularMarketPrice") or meta.get("chartPreviousClose")
        if not price or not math.isfinite(float(price)) or float(price) <= 0:
            return None
        return {
            "symbol": str(meta.get("symbol") or safe_symbol),
            "price": float(price),
            "currency": str(meta.get("currency") or "BRL").upper(),
            "name": str(meta.get("shortName") or meta.get("longName") or safe_symbol),
            "exchange": str(meta.get("exchangeName") or ""),
        }
    except (httpx.HTTPError, ValueError, KeyError, IndexError):
        logger.debug("Yahoo Finance quote unavailable for %s", safe_symbol)
        return None


async def _fetch_yahoo_price(client: httpx.AsyncClient, symbol: str) -> float | None:
    quote = await _fetch_yahoo_quote(client, symbol)
    return float(quote["price"]) if quote else None


async def _fetch_coingecko_brl(client: httpx.AsyncClient, tickers: list[str]) -> dict[str, float]:
    ids = [COINGECKO_MAP[t] for t in tickers if t in COINGECKO_MAP]
    if not ids:
        return {}
    url = (
        "https://api.coingecko.com/api/v3/simple/price"
        f"?ids={','.join(sorted(set(ids)))}&vs_currencies=brl"
    )
    try:
        resp = await client.get(url, timeout=8.0)
        if resp.status_code != HTTP_OK:
            return {}
        payload = resp.json()
        return {
            ticker: float(payload[cg_id]["brl"])
            for ticker, cg_id in COINGECKO_MAP.items()
            if cg_id in payload and "brl" in payload[cg_id]
        }
    except (httpx.HTTPError, ValueError, KeyError):
        logger.debug("CoinGecko prices unavailable")
        return {}


async def _fetch_usd_brl(client: httpx.AsyncClient) -> float | None:
    try:
        resp = await client.get("https://economia.awesomeapi.com.br/json/last/USD-BRL", timeout=8.0)
        if resp.status_code == HTTP_OK:
            bid = resp.json().get("USDBRL", {}).get("bid")
            if bid and float(bid) > 0:
                return float(bid)
    except (httpx.HTTPError, ValueError, KeyError):
        logger.debug("AwesomeAPI USD-BRL unavailable, falling back to Yahoo Finance")
    return await _fetch_yahoo_price(client, "USDBRL=X")


async def _fetch_selic_cdi(client: httpx.AsyncClient) -> float | None:
    try:
        resp = await client.get(
            "https://api.bcb.gov.br/dados/serie/bcdata.sgs.432/dados/ultimos/1?formato=json",
            timeout=8.0,
        )
        if resp.status_code == HTTP_OK:
            items = resp.json()
            if items and "valor" in items[-1]:
                selic = float(str(items[-1]["valor"]).replace(",", "."))
                if MIN_SELIC_RATE < selic < MAX_SELIC_RATE:
                    return round(max(0.1, selic - 0.10), 2)
    except (httpx.HTTPError, ValueError, KeyError, IndexError):
        logger.debug("BCB Selic endpoint unavailable")
    return None


async def _fetch_ipca_12m(client: httpx.AsyncClient) -> float | None:
    try:
        resp = await client.get(
            "https://api.bcb.gov.br/dados/serie/bcdata.sgs.13522/dados/ultimos/1?formato=json",
            timeout=8.0,
        )
        if resp.status_code == HTTP_OK:
            items = resp.json()
            if items and "valor" in items[-1]:
                ipca = float(str(items[-1]["valor"]).replace(",", "."))
                if MIN_IPCA_RATE < ipca < MAX_IPCA_RATE:
                    return round(ipca, 2)
    except (httpx.HTTPError, ValueError, KeyError, IndexError):
        logger.debug("BCB IPCA endpoint unavailable")
    return None


async def _fetch_coinbase_spot(client: httpx.AsyncClient, pair: str) -> float | None:
    url = f"https://api.coinbase.com/v2/prices/{quote(pair, safe='-')}/spot"
    try:
        resp = await client.get(url, timeout=8.0)
        if resp.status_code != HTTP_OK:
            return None
        amount = resp.json().get("data", {}).get("amount")
        if amount is None:
            return None
        price = float(amount)
        return price if math.isfinite(price) and price > 0 else None
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        logger.debug("Coinbase spot quote unavailable for %s", pair)
        return None


async def _fetch_crypto_fallback_brl(
    client: httpx.AsyncClient,
    ticker: str,
    usd_brl: float | None,
) -> float | None:
    cb_brl = await _fetch_coinbase_spot(client, f"{ticker}-BRL")
    if cb_brl is not None:
        return cb_brl
    if usd_brl is not None:
        cb_usd = await _fetch_coinbase_spot(client, f"{ticker}-USD")
        if cb_usd is not None:
            return cb_usd * usd_brl
    yahoo_brl = await _fetch_yahoo_price(client, f"{ticker}-BRL")
    if yahoo_brl is not None:
        return yahoo_brl
    if usd_brl is not None:
        yahoo_usd = await _fetch_yahoo_price(client, f"{ticker}-USD")
        if yahoo_usd is not None:
            return yahoo_usd * usd_brl
    return None


async def _sync_crypto_quotes(
    client: httpx.AsyncClient,
    open_positions: list[dict[str, Any]],
    usd_brl: float | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    updated: list[dict[str, Any]] = []
    failed: list[dict[str, str]] = []
    crypto_positions = [p for p in open_positions if p["asset_type"] == "Criptomoeda"]
    tickers = [
        extract_ticker(p["product"], p["asset_type"]) or p["product"].upper()
        for p in crypto_positions
    ]
    cg_prices = await _fetch_coingecko_brl(client, tickers)

    for pos in crypto_positions:
        raw_ticker = extract_ticker(pos["product"], pos["asset_type"]) or pos["product"].upper()
        ticker = _sanitize_yahoo_symbol(raw_ticker)
        if ticker is None:
            failed.append({"product": pos["product"], "reason": "Ticker inválido"})
            continue
        price = cg_prices.get(ticker) or await _fetch_crypto_fallback_brl(client, ticker, usd_brl)
        if price is not None and math.isfinite(price) and price > 0:
            updated.append({"product": pos["product"], "ticker": ticker, "price": price})
        else:
            failed.append({"product": pos["product"], "reason": "Cotação indisponível"})
    return updated, failed


async def _sync_equity_and_fx_quotes(
    client: httpx.AsyncClient,
    open_positions: list[dict[str, Any]],
    usd_brl: float | None,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    updated: list[dict[str, Any]] = []
    failed: list[dict[str, str]] = []

    for pos in open_positions:
        if pos["asset_type"] == "Moeda" and "dólar" in pos["product"].lower():
            if usd_brl is not None:
                updated.append({"product": pos["product"], "ticker": "USD", "price": usd_brl})
            else:
                failed.append({"product": pos["product"], "reason": "Câmbio indisponível"})
            continue

        if pos["asset_type"] not in EQUITY_ASSET_TYPES:
            continue
        ticker = _extract_generic_ticker(pos["product"], pos["asset_type"])
        if not ticker:
            continue
        yahoo_sym = f"{ticker}.SA" if B3_TICKER_RE.match(ticker) else ticker
        quote = await _fetch_yahoo_quote(client, yahoo_sym)
        if quote is not None:
            price = float(quote["price"])
            if quote["currency"] == "USD" and usd_brl is not None:
                price *= usd_brl
            updated.append({"product": pos["product"], "ticker": ticker, "price": price})
        else:
            failed.append({"product": pos["product"], "reason": f"Ticker {yahoo_sym} indisponível"})
    return updated, failed


class MarketService:
    """Service coordinating live quote retrieval and repository persistence."""

    def __init__(
        self,
        portfolio_service: PortfolioService | None = None,
        price_repo: PriceRepository | None = None,
        settings_repo: SettingsRepository | None = None,
    ) -> None:
        """Initialize the market quote service.

        Args:
            portfolio_service: Portfolio service used to discover open assets.
            price_repo: Price override repository.
            settings_repo: Settings repository for benchmark persistence.
        """
        self._portfolio_service = portfolio_service or PortfolioService()
        self._price_repo = price_repo or PriceRepository()
        self._settings_repo = settings_repo or SettingsRepository()

    async def sync_market_prices(self) -> dict[str, Any]:
        """Fetch live market quotes and Brazilian benchmarks for open positions.

        Manual user price overrides are preserved untouched.

        Returns:
            Sync report with updated quotes, failures, benchmarks, and timestamp.
        """
        portfolio = self._portfolio_service.compute_portfolio()
        open_positions = [p for p in portfolio["positions"] if p["is_open"]][:MAX_SYNC_ASSETS]
        now_iso = datetime.now(tz=UTC).isoformat()
        benchmarks: dict[str, float] = {}

        async with httpx.AsyncClient() as client:
            cdi = await _fetch_selic_cdi(client)
            if cdi is not None:
                benchmarks["cdi_annual"] = cdi
                self._settings_repo.upsert_many({"cdi_annual": f"{cdi:.2f}"})

            ipca = await _fetch_ipca_12m(client)
            if ipca is not None:
                benchmarks["ipca_annual"] = ipca
                self._settings_repo.upsert_many({"ipca_annual": f"{ipca:.2f}"})

            usd_brl = await _fetch_usd_brl(client)
            if usd_brl is not None:
                benchmarks["usd_brl"] = round(usd_brl, 4)
                self._settings_repo.upsert_many({"usd_brl": f"{usd_brl:.4f}"})

            crypto_ok, crypto_fail = await _sync_crypto_quotes(client, open_positions, usd_brl)
            eq_ok, eq_fail = await _sync_equity_and_fx_quotes(client, open_positions, usd_brl)

        updated = [*crypto_ok, *eq_ok]
        failed = [*crypto_fail, *eq_fail]

        self._price_repo.upsert_market_batch(updated, now_iso)
        self._settings_repo.upsert_many({"last_quote_sync": now_iso})

        return {
            "synced_at": now_iso,
            "updated_count": len(updated),
            "failed_count": len(failed),
            "updated": updated,
            "failed": failed,
            "benchmarks": benchmarks,
        }

    async def lookup_quote(
        self,
        symbol: str,
        asset_type: str = "",
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        """Look up a live online quote for any B3, US/global, or crypto symbol.

        Args:
            symbol: Ticker symbol entered by the user (e.g., ``"PETR4"``, ``"AAPL"``, ``"ADA"``).
            asset_type: Optional asset class hint (e.g., ``"Criptomoeda"``, ``"Ação"``).
            http_client: Optional ``httpx.AsyncClient`` override for testing.

        Returns:
            Dictionary describing whether a quote was found and its BRL/native prices.
        """
        cleaned = _sanitize_yahoo_symbol((symbol or "").strip().split(" - ")[0])
        if cleaned is None:
            return {"found": False, "symbol": "", "message": "Informe um ticker ou símbolo válido"}

        settings = self._settings_repo.get_all()
        fallback_fx = float(settings.get("usd_brl", "5.80") or 5.80)

        async def _resolve(client: httpx.AsyncClient) -> dict[str, Any]:
            if asset_type == "Criptomoeda" and cleaned in COINGECKO_MAP:
                cg = await _fetch_coingecko_brl(client, [cleaned])
                if cleaned in cg:
                    return {
                        "found": True,
                        "symbol": cleaned,
                        "yahoo_symbol": f"{cleaned}-BRL",
                        "name": COINGECKO_MAP[cleaned].title(),
                        "price_brl": round(cg[cleaned], 4),
                        "native_price": round(cg[cleaned], 4),
                        "currency": "BRL",
                        "exchange": "CoinGecko",
                    }

            if asset_type == "Criptomoeda":
                candidates = [f"{cleaned}-BRL", f"{cleaned}-USD"]
            elif B3_TICKER_RE.match(cleaned):
                candidates = [f"{cleaned}.SA", cleaned]
            else:
                candidates = [cleaned, f"{cleaned}.SA", f"{cleaned}-BRL"]

            for cand in candidates:
                quote = await _fetch_yahoo_quote(client, cand)
                if quote is None:
                    continue
                native_price = float(quote["price"])
                currency = quote["currency"]
                if currency == "USD":
                    fx = await _fetch_usd_brl(client) or fallback_fx
                    price_brl = native_price * fx
                else:
                    price_brl = native_price
                return {
                    "found": True,
                    "symbol": cleaned,
                    "yahoo_symbol": quote["symbol"],
                    "name": quote["name"],
                    "price_brl": round(price_brl, 4),
                    "native_price": round(native_price, 4),
                    "currency": currency,
                    "exchange": quote["exchange"],
                }

            return {
                "found": False,
                "symbol": cleaned,
                "message": (
                    f"Cotação online não encontrada para {cleaned}. "
                    "Você ainda pode cadastrar manualmente."
                ),
            }

        if http_client is not None:
            return await _resolve(http_client)
        async with httpx.AsyncClient() as client:
            return await _resolve(client)

    async def search_assets(
        self,
        query: str,
        asset_type: str = "",
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> list[dict[str, Any]]:
        """Search online market symbols via Yahoo Finance for real-time autocomplete.

        Args:
            query: Partial ticker or company name entered by the user.
            asset_type: Optional asset class hint (e.g., ``"Criptomoeda"``, ``"Ação"``).
            http_client: Optional ``httpx.AsyncClient`` override for testing.

        Returns:
            List of matching market symbol dictionaries.
        """
        cleaned = (query or "").strip()[:MAX_SEARCH_QUERY_LEN]
        if len(cleaned) < MIN_SEARCH_QUERY_LEN:
            return []

        async def _query(client: httpx.AsyncClient) -> list[dict[str, Any]]:
            try:
                resp = await client.get(
                    "https://query2.finance.yahoo.com/v1/finance/search",
                    params={"q": cleaned, "quotesCount": 8, "newsCount": 0},
                    headers=YAHOO_HEADERS,
                    timeout=8.0,
                )
                if resp.status_code != HTTP_OK:
                    return []
                quotes = resp.json().get("quotes") or []
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                return []

            results: list[dict[str, Any]] = []
            for item in quotes:
                raw_sym = str(item.get("symbol") or "").strip().upper()
                if not raw_sym:
                    continue
                qtype = str(item.get("quoteType") or "").upper()
                if asset_type == "Criptomoeda" and qtype != "CRYPTOCURRENCY":
                    continue
                if asset_type in EQUITY_ASSET_TYPES and qtype not in {
                    "EQUITY",
                    "ETF",
                    "MUTUALFUND",
                }:
                    continue
                display_sym = raw_sym.removesuffix(".SA")
                if asset_type == "Criptomoeda" and "-" in display_sym:
                    display_sym = display_sym.split("-")[0]
                results.append(
                    {
                        "symbol": display_sym,
                        "yahoo_symbol": raw_sym,
                        "name": str(item.get("shortname") or item.get("longname") or display_sym),
                        "exchange": str(item.get("exchDisp") or item.get("exchange") or ""),
                        "quote_type": qtype,
                    }
                )
            return results[:6]

        if http_client is not None:
            return await _query(http_client)
        async with httpx.AsyncClient() as client:
            return await _query(client)
