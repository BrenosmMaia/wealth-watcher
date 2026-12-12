"""Unit tests for MarketService external quote fetchers and synchronization."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import httpx
import pytest

from tests.conftest import run_coro
from wealth_watcher.controllers import portfolio_controller
from wealth_watcher.repositories import PriceRepository, TransactionRepository
from wealth_watcher.services import market_service
from wealth_watcher.services.market_service import (
    MarketService,
    _fetch_coinbase_spot,
    _fetch_coingecko_brl,
    _fetch_crypto_fallback_brl,
    _fetch_ipca_12m,
    _fetch_selic_cdi,
    _fetch_usd_brl,
    _fetch_yahoo_price,
    clear_market_cache,
)

pytestmark = pytest.mark.unit


class _FakeResponse:
    def __init__(self, status_code: int, payload: Any = None) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> Any:
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class _FakeAsyncClient:
    def __init__(self, handler: Any) -> None:
        self._handler = handler

    async def __aenter__(self) -> _FakeAsyncClient:
        return self

    async def __aexit__(self, *_args: object) -> None:
        return None

    async def get(self, url: str, **_kwargs: Any) -> _FakeResponse:
        res = self._handler(url)
        if isinstance(res, Exception):
            raise res
        return res


def test_individual_fetchers_success_and_error_branches() -> None:
    """Verify Yahoo, CoinGecko, AwesomeAPI, and BCB fetchers on all success/error paths."""
    # Yahoo: 200 ok, non-200, and HTTP error
    client_ok = cast(
        httpx.AsyncClient,
        _FakeAsyncClient(
            lambda _url: _FakeResponse(
                200, {"chart": {"result": [{"meta": {"regularMarketPrice": 42.5}}]}}
            )
        ),
    )
    assert run_coro(_fetch_yahoo_price(client_ok, "PETR4.SA")) == 42.5

    client_404 = cast(httpx.AsyncClient, _FakeAsyncClient(lambda _url: _FakeResponse(404)))
    assert run_coro(_fetch_yahoo_price(client_404, "BAD.SA")) is None

    client_err = cast(
        httpx.AsyncClient, _FakeAsyncClient(lambda _url: httpx.ConnectError("offline"))
    )
    assert run_coro(_fetch_yahoo_price(client_err, "ERR.SA")) is None

    # CoinGecko: empty tickers, 200 ok, non-200, and HTTP error
    assert run_coro(_fetch_coingecko_brl(client_ok, ["UNKNOWN"])) == {}
    client_cg = cast(
        httpx.AsyncClient,
        _FakeAsyncClient(lambda _url: _FakeResponse(200, {"bitcoin": {"brl": 500000.0}})),
    )
    assert run_coro(_fetch_coingecko_brl(client_cg, ["BTC"])) == {"BTC": 500000.0}
    assert run_coro(_fetch_coingecko_brl(client_404, ["BTC"])) == {}
    assert run_coro(_fetch_coingecko_brl(client_err, ["BTC"])) == {}

    # USD/BRL: AwesomeAPI 200 ok, fallback to Yahoo on error
    client_fx = cast(
        httpx.AsyncClient,
        _FakeAsyncClient(lambda _url: _FakeResponse(200, {"USDBRL": {"bid": "5.72"}})),
    )
    assert run_coro(_fetch_usd_brl(client_fx)) == 5.72
    clear_market_cache()
    client_fx_yahoo_fallback = cast(
        httpx.AsyncClient,
        _FakeAsyncClient(
            lambda url: (
                _FakeResponse(200, {"chart": {"result": [{"meta": {"regularMarketPrice": 5.85}}]}})
                if "USDBRL" in url
                else _FakeResponse(404)
            )
        ),
    )
    assert run_coro(_fetch_usd_brl(client_fx_yahoo_fallback)) == 5.85
    clear_market_cache()
    assert run_coro(_fetch_usd_brl(client_404)) is None
    assert run_coro(_fetch_usd_brl(client_err)) is None

    # Selic/CDI: 200 ok, out-of-range ignored, non-200, and HTTP error
    client_selic = cast(
        httpx.AsyncClient, _FakeAsyncClient(lambda _url: _FakeResponse(200, [{"valor": "14.25"}]))
    )
    assert run_coro(_fetch_selic_cdi(client_selic)) == 14.15
    clear_market_cache()
    assert run_coro(_fetch_selic_cdi(client_404)) is None
    client_selic_bad = cast(
        httpx.AsyncClient, _FakeAsyncClient(lambda _url: _FakeResponse(200, [{"valor": "99.0"}]))
    )
    assert run_coro(_fetch_selic_cdi(client_selic_bad)) is None
    assert run_coro(_fetch_selic_cdi(client_err)) is None

    # IPCA 12m: 200 ok, out-of-range ignored, non-200, and HTTP error
    client_ipca = cast(
        httpx.AsyncClient, _FakeAsyncClient(lambda _url: _FakeResponse(200, [{"valor": "4.83"}]))
    )
    assert run_coro(_fetch_ipca_12m(client_ipca)) == 4.83
    clear_market_cache()
    client_ipca_bad = cast(
        httpx.AsyncClient, _FakeAsyncClient(lambda _url: _FakeResponse(200, [{"valor": "250.0"}]))
    )
    assert run_coro(_fetch_ipca_12m(client_ipca_bad)) is None
    assert run_coro(_fetch_ipca_12m(client_404)) is None
    assert run_coro(_fetch_ipca_12m(client_err)) is None


def test_market_service_sync_online_and_offline(
    isolated_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify full MarketService sync with mixed successes, failures, and manual overrides."""
    tx_repo = TransactionRepository()
    for prod, atype, price in (
        ("Bitcoin", "Criptomoeda", 300000.0),
        ("Ethereum", "Criptomoeda", 15000.0),
        ("Dólar", "Moeda", 5.60),
        ("OBTC3 - ORANJEBTC ON", "Ação", 8.0),
        ("SemTickerAcao", "Ação", 10.0),
        ("RDB NUBANK (100% CDI)", "Renda Fixa Pós-Fixada", 1000.0),
    ):
        tx_repo.create(
            {
                "date": "2026-10-01",
                "product": prod,
                "asset_type": atype,
                "operation": "Aplicação",
                "institution": "Nubank",
                "unit_price": price,
                "quantity": 1.0,
                "total_value": price,
            }
        )

    # Set a manual override on Bitcoin that must be preserved during market sync
    PriceRepository().upsert(
        product="Bitcoin", price=420000.0, source="manual", updated_at="2026-11-01"
    )

    routes: tuple[tuple[str, Any], ...] = (
        ("sgs.13522", [{"valor": "4.83"}]),
        ("bcb.gov.br", [{"valor": "13.75"}]),
        ("awesomeapi", {"USDBRL": {"bid": "5.90"}}),
        ("coingecko", {"bitcoin": {"brl": 510000.0}}),
        ("ETH-BRL", {"chart": {"result": [{"meta": {"regularMarketPrice": 19000.0}}]}}),
        ("OBTC3.SA", {"chart": {"result": [{"meta": {"regularMarketPrice": 11.25}}]}}),
    )

    def _online_handler(url: str) -> _FakeResponse:
        for needle, payload in routes:
            if needle in url:
                return _FakeResponse(200, payload)
        return _FakeResponse(404)

    monkeypatch.setattr(
        market_service.httpx,
        "AsyncClient",
        lambda: _FakeAsyncClient(_online_handler),
    )

    svc = MarketService()
    report = run_coro(svc.sync_market_prices())
    assert report["updated_count"] == 4
    assert report["failed_count"] == 0
    assert report["benchmarks"]["cdi_annual"] == 13.65
    assert report["benchmarks"]["ipca_annual"] == 4.83
    assert report["benchmarks"]["usd_brl"] == 5.9

    prices = PriceRepository().get_all()
    assert prices["Bitcoin"]["price"] == 420000.0
    assert prices["Bitcoin"]["source"] == "manual"
    assert prices["Ethereum"]["price"] == 19000.0
    assert prices["OBTC3 - ORANJEBTC ON"]["price"] == 11.25

    # Offline fallback scenario: all external calls fail gracefully
    clear_market_cache()
    monkeypatch.setattr(
        market_service.httpx,
        "AsyncClient",
        lambda: _FakeAsyncClient(lambda _url: httpx.ConnectError("network down")),
    )
    offline_report = run_coro(svc.sync_market_prices())
    assert offline_report["updated_count"] == 0
    assert offline_report["failed_count"] == 4


def test_lookup_quote_and_international_equity_sync(
    isolated_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cover generic online quote lookup (B3, US/USD, CoinGecko, crypto Yahoo, empty, miss)."""
    _ = isolated_db
    tx_repo = TransactionRepository()
    tx_repo.create(
        {
            "date": "2026-10-01",
            "product": "AAPL - Apple Inc.",
            "asset_type": "Ação",
            "operation": "Aplicação",
            "institution": "Avenue",
            "unit_price": 1000.0,
            "quantity": 1.0,
            "total_value": 1000.0,
        }
    )

    routes: dict[str, _FakeResponse] = {
        "awesomeapi": _FakeResponse(200, {"USDBRL": {"bid": "5.00"}}),
        "coingecko": _FakeResponse(200, {"bitcoin": {"brl": 500000.0}}),
        "/AAPL": _FakeResponse(
            200,
            {
                "chart": {
                    "result": [
                        {
                            "meta": {
                                "symbol": "AAPL",
                                "regularMarketPrice": 200.0,
                                "currency": "USD",
                                "shortName": "Apple Inc.",
                                "exchangeName": "NMS",
                            }
                        }
                    ]
                }
            },
        ),
        "/PETR4.SA": _FakeResponse(
            200,
            {
                "chart": {
                    "result": [
                        {
                            "meta": {
                                "symbol": "PETR4.SA",
                                "regularMarketPrice": 38.5,
                                "currency": "BRL",
                                "shortName": "PETROBRAS PN",
                                "exchangeName": "SAO",
                            }
                        }
                    ]
                }
            },
        ),
        "/ADA-BRL": _FakeResponse(
            200,
            {
                "chart": {
                    "result": [
                        {
                            "meta": {
                                "symbol": "ADA-BRL",
                                "regularMarketPrice": 4.25,
                                "currency": "BRL",
                                "shortName": "Cardano BRL",
                                "exchangeName": "CCC",
                            }
                        }
                    ]
                }
            },
        ),
        "/ZERO": _FakeResponse(200, {"chart": {"result": [{"meta": {"regularMarketPrice": 0}}]}}),
    }

    def _handler(url: str) -> _FakeResponse:
        for key, resp in routes.items():
            if key in url:
                return resp
        return _FakeResponse(404)

    fake_client = cast(httpx.AsyncClient, _FakeAsyncClient(_handler))
    svc = MarketService()

    # Empty symbol
    assert run_coro(svc.lookup_quote("   ", http_client=fake_client))["found"] is False

    # CoinGecko crypto hit
    btc = run_coro(svc.lookup_quote("BTC", "Criptomoeda", http_client=fake_client))
    assert btc["found"] is True
    assert btc["price_brl"] == 500000.0

    # Unmapped crypto via Yahoo (-BRL)
    ada = run_coro(svc.lookup_quote("ADA", "Criptomoeda", http_client=fake_client))
    assert ada["found"] is True
    assert ada["price_brl"] == 4.25

    # B3 ticker (.SA)
    petr = run_coro(svc.lookup_quote("PETR4", "Ação", http_client=fake_client))
    assert petr["found"] is True
    assert petr["price_brl"] == 38.5

    # US ticker with USD -> BRL conversion
    aapl = run_coro(svc.lookup_quote("AAPL", "Ação", http_client=fake_client))
    assert aapl["found"] is True
    assert aapl["currency"] == "USD"
    assert aapl["price_brl"] == 1000.0

    # Not found & zero-price response
    miss = run_coro(svc.lookup_quote("ZZZ999", "Ação", http_client=fake_client))
    assert miss["found"] is False
    assert run_coro(svc.lookup_quote("ZERO", "Ação", http_client=fake_client))["found"] is False

    # Default AsyncClient branch + USD equity sync + controller delegation
    monkeypatch.setattr(
        market_service.httpx,
        "AsyncClient",
        lambda: _FakeAsyncClient(_handler),
    )
    sync_report = run_coro(svc.sync_market_prices())
    assert sync_report["updated_count"] == 1
    assert sync_report["updated"][0]["price"] == 1000.0

    monkeypatch.setattr(portfolio_controller, "_market_service", svc)
    ctrl_res = run_coro(portfolio_controller.lookup_market_quote(symbol="PETR4", asset_type="Ação"))
    assert ctrl_res["found"] is True


def test_market_service_blocks_url_path_and_query_injection(
    isolated_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify invalid/traversal symbols never trigger upstream Yahoo Finance HTTP calls."""
    _ = isolated_db
    called_urls: list[str] = []

    def _recording_handler(url: str) -> _FakeResponse:
        called_urls.append(url)
        return _FakeResponse(404)

    recording_client = cast(httpx.AsyncClient, _FakeAsyncClient(_recording_handler))
    svc = MarketService()

    # Direct fetcher and lookup reject path traversal, query injection, and fragment injection
    for malicious in ("../../v1/search?q=x#", "PETR4?range=max", "BTC/ETH", "A..B"):
        assert run_coro(_fetch_yahoo_price(recording_client, malicious)) is None
        res = run_coro(svc.lookup_quote(malicious, "Ação", http_client=recording_client))
        assert res["found"] is False
    assert called_urls == []

    # Crypto sync rejects untrusted stored product names containing URL metacharacters
    TransactionRepository().create(
        {
            "date": "2026-10-01",
            "product": "../../evil?x=1",
            "asset_type": "Criptomoeda",
            "operation": "Aplicação",
            "institution": "Binance",
            "unit_price": 100.0,
            "quantity": 1.0,
            "total_value": 100.0,
        }
    )
    monkeypatch.setattr(
        market_service.httpx,
        "AsyncClient",
        lambda: _FakeAsyncClient(_recording_handler),
    )
    report = run_coro(svc.sync_market_prices())
    assert report["failed"] == [{"product": "../../evil?x=1", "reason": "Ticker inválido"}]
    assert not any("evil" in url for url in called_urls)


def test_crypto_coinbase_and_yahoo_usd_fallbacks() -> None:
    """Verify Coinbase BRL/USD and Yahoo BRL/USD fallback cascade when CoinGecko is rate-limited."""

    def handler(url: str) -> _FakeResponse:
        if "prices/BTC-BRL/spot" in url:
            return _FakeResponse(200, {"data": {"amount": "410000.50"}})
        if "prices/ETH-USD/spot" in url:
            return _FakeResponse(200, {"data": {"amount": "3000.0"}})
        if "prices/BAD-BRL/spot" in url:
            return _FakeResponse(200, {"data": {}})
        if "prices/ERR-BRL/spot" in url:
            raise httpx.ConnectError("boom")
        if "SOL-BRL" in url and "yahoo" in url:
            return _FakeResponse(
                200, {"chart": {"result": [{"meta": {"regularMarketPrice": 900}}]}}
            )
        if "ADA-USD" in url and "yahoo" in url:
            return _FakeResponse(
                200, {"chart": {"result": [{"meta": {"regularMarketPrice": 0.5}}]}}
            )
        return _FakeResponse(404)

    client = cast("httpx.AsyncClient", _FakeAsyncClient(handler))

    assert run_coro(_fetch_coinbase_spot(client, "BAD-BRL")) is None
    assert run_coro(_fetch_coinbase_spot(client, "ERR-BRL")) is None
    assert run_coro(_fetch_crypto_fallback_brl(client, "BTC", 5.5)) == pytest.approx(410000.5)
    assert run_coro(_fetch_crypto_fallback_brl(client, "ETH", 5.5)) == pytest.approx(16500.0)
    assert run_coro(_fetch_crypto_fallback_brl(client, "SOL", 5.5)) == pytest.approx(900.0)
    assert run_coro(_fetch_crypto_fallback_brl(client, "ADA", 5.5)) == pytest.approx(2.75)
    assert run_coro(_fetch_crypto_fallback_brl(client, "MISSING", 5.5)) is None
    assert run_coro(_fetch_crypto_fallback_brl(client, "MISSING", None)) is None


def test_market_service_hot_cache_reuses_quotes_macro_crypto_and_search(
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify 30m hot caches serve repeated quote, macro, crypto, and search calls from RAM."""
    _ = isolated_db
    clear_market_cache()
    calls = {"count": 0}

    routes: dict[str, _FakeResponse] = {
        "USD-BRL": _FakeResponse(200, {"USDBRL": {"bid": "5.60"}}),
        "bcdata.sgs.432": _FakeResponse(200, [{"valor": "14.25"}]),
        "bcdata.sgs.13522": _FakeResponse(200, [{"valor": "4.50"}]),
        "coingecko": _FakeResponse(200, {"bitcoin": {"brl": 420000.0}}),
        "finance/search": _FakeResponse(
            200,
            {
                "quotes": [
                    {
                        "symbol": "PETR4.SA",
                        "shortname": "PETROBRAS PN",
                        "quoteType": "EQUITY",
                        "exchDisp": "SAO",
                    }
                ]
            },
        ),
        "PETR4.SA": _FakeResponse(
            200, {"chart": {"result": [{"meta": {"regularMarketPrice": 39.0}}]}}
        ),
    }

    def handler(url: str) -> _FakeResponse:
        calls["count"] += 1
        for needle, resp in routes.items():
            if needle in url:
                return resp
        return _FakeResponse(404)

    fake_client = cast("httpx.AsyncClient", _FakeAsyncClient(handler))
    svc = MarketService()
    TransactionRepository().create(
        {
            "date": "2026-01-10",
            "product": "PETR4",
            "asset_type": "Ação",
            "operation": "Aplicação",
            "institution": "Nubank",
            "unit_price": 35.0,
            "quantity": 10.0,
            "total_value": 350.0,
        }
    )
    TransactionRepository().create(
        {
            "date": "2026-01-10",
            "product": "Bitcoin",
            "asset_type": "Criptomoeda",
            "operation": "Aplicação",
            "institution": "Binance",
            "unit_price": 400000.0,
            "quantity": 0.1,
            "total_value": 40000.0,
        }
    )
    monkeypatch.setattr(market_service.httpx, "AsyncClient", lambda: _FakeAsyncClient(handler))

    # First sync + search populates caches
    rep1 = run_coro(svc.sync_market_prices())
    assert rep1["updated_count"] == 2
    s1 = run_coro(svc.search_assets("PETR", "Ação", http_client=fake_client))
    assert len(s1) == 1
    first_calls = calls["count"]
    assert first_calls > 0

    # Second sync + search hits RAM caches with zero new HTTP requests
    rep2 = run_coro(svc.sync_market_prices())
    assert rep2["updated_count"] == 2
    s2 = run_coro(svc.search_assets("PETR", "Ação", http_client=fake_client))
    assert s2 == s1
    assert calls["count"] == first_calls

    clear_market_cache()
