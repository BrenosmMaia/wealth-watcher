"""Unit tests for the historical single-asset return simulator service and controller."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime
from typing import Any, cast

import httpx
import pytest
from fastapi import HTTPException

from wealth_watcher.controllers import simulator_controller
from wealth_watcher.models.domain import ResourceNotFoundError, ValidationError
from wealth_watcher.models.schemas import (
    PortfolioAllocationPayload,
    PortfolioSimulationRequestPayload,
    PortfolioTransactionPayload,
    SimulatorItemPayload,
    SimulatorRequestPayload,
)
from wealth_watcher.services.simulator_service import (
    SimulatorService,
    _build_cdi_benchmark,
    _build_fixed_income_curve,
    _build_ibov_benchmark,
    _build_treasury_curve,
    _convert_series_to_brl,
    _detect_currency_code,
    _downsample_points,
    _fetch_bcb_series,
    _fetch_yahoo_history,
    _gather_coros,
    _iter_dca_dates,
    _parse_purchase_date,
    _replay_daily_factors,
    _replay_market_cashflows,
    _slice_from_purchase_date,
    _weekdays_between,
    clear_simulator_cache,
)


def _yahoo_payload(
    dates: list[str],
    closes: list[float | None],
    adjcloses: list[float | None] | None = None,
    currency: str = "BRL",
) -> dict[str, Any]:
    timestamps = [
        int(datetime.combine(date.fromisoformat(d), datetime.min.time(), tzinfo=UTC).timestamp())
        for d in dates
    ]
    adj = adjcloses if adjcloses is not None else closes
    return {
        "chart": {
            "result": [
                {
                    "meta": {"currency": currency},
                    "timestamp": timestamps,
                    "indicators": {
                        "quote": [{"close": closes}],
                        "adjclose": [{"adjclose": adj}],
                    },
                }
            ]
        }
    }


def _mock_client(handler: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.mark.unit
def test_simulator_pure_helpers() -> None:
    """Pure date, downsampling, FX conversion, and slicing helpers handle all branches."""
    assert _parse_purchase_date("2025-01-15") == date(2025, 1, 15)
    with pytest.raises(ValidationError, match="Data da compra inválida"):
        _parse_purchase_date("not-a-date")
    with pytest.raises(ValidationError, match="Data da compra deve estar entre"):
        _parse_purchase_date("1990-01-01")
    with pytest.raises(ValidationError, match="Data da compra deve estar entre"):
        _parse_purchase_date("2099-01-01")

    small = [{"date": f"2025-01-0{i}", "return_pct": float(i)} for i in range(1, 5)]
    assert _downsample_points(small, max_points=10) == small
    large = [{"date": f"d-{i}", "return_pct": float(i)} for i in range(20)]
    sampled = _downsample_points(large, max_points=5)
    assert len(sampled) == 5
    assert sampled[0]["date"] == "d-0"
    assert sampled[-1]["date"] == "d-19"
    # Duplicate index guard when max_points=2 on a 2-element list vs 3-element list
    assert len(_downsample_points(large[:3], max_points=2)) == 2
    assert len(_downsample_points([{"date": "a"}, {"date": "b"}, {"date": "c"}], max_points=2)) == 2

    assert _weekdays_between(date(2025, 1, 4), date(2025, 1, 5)) == [date(2025, 1, 4)]
    assert len(_weekdays_between(date(2025, 1, 6), date(2025, 1, 10))) == 5

    assert _convert_series_to_brl([("2025-01-02", 10.0, 10.0)], []) == []
    converted = _convert_series_to_brl(
        [("2025-01-02", 10.0, 10.0), ("2025-01-05", 12.0, 12.0)],
        [("2025-01-01", 5.0, 5.0), ("2025-01-04", 6.0, 6.0)],
    )
    assert converted == [("2025-01-02", 50.0, 50.0), ("2025-01-05", 72.0, 72.0)]

    assert _slice_from_purchase_date([], "2025-01-01") == []
    assert _slice_from_purchase_date([("2024-12-30", 10.0, 10.0)], "2025-01-01") == [
        ("2024-12-30", 10.0, 10.0)
    ]

    assert _build_ibov_benchmark([], "2025-01-01") == []
    ibov = _build_ibov_benchmark(
        [("2025-01-02", 100.0, 100.0), ("2025-01-03", 110.0, 110.0)], "2025-01-02"
    )
    assert ibov[-1]["return_pct"] == 10.0

    cdi_real = _build_cdi_benchmark(
        date(2025, 1, 2),
        date(2025, 1, 6),
        [(date(2025, 1, 2), 0.04), (date(2025, 1, 3), 0.05), (date(2025, 1, 6), 0.05)],
    )
    assert cdi_real[0]["return_pct"] == 0.0
    assert cdi_real[-1]["return_pct"] > 0.0

    cdi_fallback = _build_cdi_benchmark(date(2025, 1, 2), date(2025, 1, 6), [])
    assert cdi_fallback[0]["return_pct"] == 0.0
    assert cdi_fallback[-1]["return_pct"] > 0.0


@pytest.mark.unit
def test_fetch_yahoo_and_bcb_edge_cases() -> None:
    """Yahoo and BCB fetchers handle invalid inputs, non-200s, empty payloads, and errors."""

    async def _run() -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            url = str(request.url)
            if "NOTFOUND" in url:
                return httpx.Response(404)
            if "EMPTYRES" in url:
                return httpx.Response(200, json={"chart": {"result": []}})
            if "BADVALS" in url:
                return httpx.Response(
                    200,
                    json=_yahoo_payload(
                        ["2025-01-02", "2025-01-03"],
                        [None, -5.0],
                        [None, -5.0],
                    ),
                )
            if "NETERR" in url:
                raise httpx.ConnectError("boom", request=request)
            if "bcdata.sgs.999" in url:
                return httpx.Response(500)
            if "bcdata.sgs.888" in url:
                raise httpx.ConnectError("bcb down", request=request)
            if "bcdata.sgs.12" in url:
                return httpx.Response(
                    200,
                    json=[{"data": "02/01/2025", "valor": "0.04"}],
                )
            return httpx.Response(
                200,
                json=_yahoo_payload(
                    ["2025-01-02", "2025-01-03"],
                    [10.0, 11.0],
                    [None, 11.5],
                ),
            )

        async with _mock_client(handler) as client:
            assert (
                await _fetch_yahoo_history(
                    client, "bad symbol!", date(2025, 1, 1), date(2025, 1, 5)
                )
                is None
            )
            assert (
                await _fetch_yahoo_history(client, "NOTFOUND", date(2025, 1, 1), date(2025, 1, 5))
                is None
            )
            assert (
                await _fetch_yahoo_history(client, "EMPTYRES", date(2025, 1, 1), date(2025, 1, 5))
                is None
            )
            assert (
                await _fetch_yahoo_history(client, "BADVALS", date(2025, 1, 1), date(2025, 1, 5))
                is None
            )
            assert (
                await _fetch_yahoo_history(client, "NETERR", date(2025, 1, 1), date(2025, 1, 5))
                is None
            )
            valid = await _fetch_yahoo_history(client, "OKSYM", date(2025, 1, 1), date(2025, 1, 5))
            assert valid is not None
            assert valid[0] == "BRL"
            assert valid[1][0] == ("2025-01-02", 10.0, 10.0)

            assert await _fetch_bcb_series(client, 999, date(2025, 1, 1), date(2025, 1, 5)) == []
            assert await _fetch_bcb_series(client, 888, date(2025, 1, 1), date(2025, 1, 5)) == []
            # Multi-window (> 3200 days) BCB query
            chunked = await _fetch_bcb_series(client, 12, date(2015, 1, 1), date(2025, 1, 5))
            assert len(chunked) >= 2

    asyncio.run(_run())


@pytest.mark.unit
def test_fixed_income_curve_validation_and_branches() -> None:
    """Fixed-income simulation validates inputs and handles CDI, PRE, and IPCA+ curves."""
    base = SimulatorItemPayload(
        id="rf1",
        asset_kind="Renda Fixa",
        purchase_date="2025-01-02",
        invested_amount=1000.0,
        fixed_instrument="INVALID",
        fixed_indexer="CDI",
        fixed_rate=110.0,
    )
    with pytest.raises(ValidationError, match="Tipo de título"):
        _build_fixed_income_curve(base, date(2025, 1, 2), date(2025, 1, 10), [], [])

    bad_idx = base.model_copy(update={"fixed_instrument": "CDB", "fixed_indexer": "IGPM"})
    with pytest.raises(ValidationError, match="Indexador"):
        _build_fixed_income_curve(bad_idx, date(2025, 1, 2), date(2025, 1, 10), [], [])

    bad_rate = base.model_copy(update={"fixed_instrument": "CDB", "fixed_rate": 0.0})
    with pytest.raises(ValidationError, match="taxa"):
        _build_fixed_income_curve(bad_rate, date(2025, 1, 2), date(2025, 1, 10), [], [])

    cdi_item = base.model_copy(update={"fixed_instrument": "CDB", "fixed_rate": 110.0})
    cdi_real = _build_fixed_income_curve(
        cdi_item,
        date(2025, 1, 2),
        date(2025, 1, 6),
        [(date(2025, 1, 2), 0.04), (date(2025, 1, 3), 0.05), (date(2025, 1, 6), 0.05)],
        [],
    )
    assert cdi_real["label"] == "CDB 110% CDI"
    assert cdi_real["final_value"] > 1000.0

    cdi_fb = _build_fixed_income_curve(cdi_item, date(2025, 1, 2), date(2025, 1, 6), [], [])
    assert cdi_fb["final_value"] > 1000.0

    pre_item = base.model_copy(
        update={"fixed_instrument": "LCI", "fixed_indexer": "PRE", "fixed_rate": 12.0}
    )
    pre_res = _build_fixed_income_curve(pre_item, date(2025, 1, 2), date(2025, 1, 10), [], [])
    assert pre_res["label"] == "LCI 12% a.a."
    assert pre_res["final_value"] > 1000.0

    ipca_item = base.model_copy(
        update={"fixed_instrument": "CRA", "fixed_indexer": "IPCA", "fixed_rate": 6.5}
    )
    ipca_res = _build_fixed_income_curve(
        ipca_item,
        date(2025, 1, 2),
        date(2025, 1, 10),
        [],
        [(date(2025, 1, 1), 0.5)],
    )
    assert ipca_res["label"] == "CRA IPCA + 6.5%"
    assert ipca_res["final_value"] > 1000.0

    # Tesouro Direto validation & curves
    td_base = SimulatorItemPayload(
        id="td1",
        asset_kind="Tesouro Direto",
        purchase_date="2025-01-02",
        invested_amount=1000.0,
        treasury_bond="Invalido",
    )
    with pytest.raises(ValidationError, match="Título do Tesouro Direto inválido"):
        _build_treasury_curve(td_base, date(2025, 1, 2), date(2025, 1, 10), [], [])

    td_missing_rate = td_base.model_copy(update={"treasury_bond": "Tesouro Prefixado"})
    with pytest.raises(ValidationError, match="taxa anual"):
        _build_treasury_curve(td_missing_rate, date(2025, 1, 2), date(2025, 1, 10), [], [])

    td_selic = _build_treasury_curve(
        td_base.model_copy(update={"treasury_bond": "Tesouro Selic"}),
        date(2025, 1, 2),
        date(2025, 1, 10),
        [],
        [],
    )
    assert td_selic["label"] == "Tesouro Selic"
    assert td_selic["final_value"] > 1000.0

    td_pre = _build_treasury_curve(
        td_base.model_copy(update={"treasury_bond": "Tesouro Prefixado", "fixed_rate": 13.0}),
        date(2025, 1, 2),
        date(2025, 1, 10),
        [],
        [],
    )
    assert td_pre["label"] == "Tesouro Prefixado 13% a.a."

    td_ipca = _build_treasury_curve(
        td_base.model_copy(update={"treasury_bond": "Tesouro IPCA+", "fixed_rate": 6.5}),
        date(2025, 1, 2),
        date(2025, 1, 10),
        [],
        [(date(2025, 1, 1), 0.4)],
    )
    assert td_ipca["label"] == "Tesouro IPCA+ 6.5%"

    assert _detect_currency_code("Dólar Americano") == "USD"
    assert _detect_currency_code("Euro em Conta") == "EUR"
    assert _detect_currency_code("Moeda Desconhecida") == "USD"


@pytest.mark.unit
def test_simulator_service_lookup_and_simulate(monkeypatch: pytest.MonkeyPatch) -> None:
    """SimulatorService resolves market, crypto, FX, fixed income, and benchmarks end-to-end."""
    service = SimulatorService()

    routes: dict[str, dict[str, Any] | list[dict[str, Any]]] = {
        "PETR4.SA": _yahoo_payload(
            ["2025-01-02", "2025-01-03"], [38.0, 40.0], [35.0, 38.5], currency="BRL"
        ),
        "AAPL": _yahoo_payload(
            ["2025-01-02", "2025-01-03"], [200.0, 210.0], [200.0, 210.0], currency="USD"
        ),
        "BTC-BRL": _yahoo_payload(["2025-01-02", "2025-01-03"], [500000.0, 550000.0]),
        "SOL-USD": _yahoo_payload(["2025-01-02", "2025-01-03"], [100.0, 120.0], currency="USD"),
        "USDBRL": _yahoo_payload(["2025-01-02", "2025-01-03"], [5.0, 5.1]),
        "BVSP": _yahoo_payload(["2025-01-02", "2025-01-03"], [120000.0, 126000.0]),
        "bcdata.sgs.12": [
            {"data": "02/01/2025", "valor": "0.04"},
            {"data": "03/01/2025", "valor": "0.04"},
        ],
        "bcdata.sgs.433": [{"data": "01/01/2025", "valor": "0.45"}],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        for token, payload in routes.items():
            if token in url:
                return httpx.Response(200, json=payload)
        return httpx.Response(404)

    async def _run() -> None:
        async with _mock_client(handler) as client:
            # Lookup price happy paths & errors
            with pytest.raises(ValidationError, match="apenas para ativos de mercado"):
                await service.lookup_historical_price(
                    asset_kind="Renda Fixa", purchase_date="2025-01-02", http_client=client
                )
            with pytest.raises(ValidationError, match="Moeda inválida"):
                await service.lookup_historical_price(
                    asset_kind="Moeda",
                    purchase_date="2025-01-02",
                    currency_code="XYZ",
                    http_client=client,
                )
            with pytest.raises(ValidationError, match="Histórico indisponível para a moeda"):
                await service.lookup_historical_price(
                    asset_kind="Moeda",
                    purchase_date="2025-01-02",
                    currency_code="EUR",
                    http_client=client,
                )
            with pytest.raises(ValidationError, match="ticker válido"):
                await service.lookup_historical_price(
                    asset_kind="Ação",
                    purchase_date="2025-01-02",
                    symbol="bad symbol!",
                    http_client=client,
                )
            with pytest.raises(ValidationError, match="Histórico de preços indisponível"):
                await service.lookup_historical_price(
                    asset_kind="Criptomoeda",
                    purchase_date="2025-01-02",
                    symbol="DOGE",
                    http_client=client,
                )
            with pytest.raises(ValidationError, match="Histórico de preços indisponível"):
                await service.lookup_historical_price(
                    asset_kind="Ação",
                    purchase_date="2025-01-02",
                    symbol="MISSING4",
                    http_client=client,
                )

            price_res = await service.lookup_historical_price(
                asset_kind="Ação",
                purchase_date="2025-01-02",
                symbol="PETR4",
                http_client=client,
            )
            assert price_res["found"] is True
            assert price_res["price_brl"] == 38.0

            # Full multi-asset simulation
            payload = SimulatorRequestPayload(
                items=[
                    SimulatorItemPayload(
                        id="1",
                        asset_kind="Ação",
                        purchase_date="2025-01-02",
                        invested_amount=1000.0,
                        symbol="PETR4",
                        custom_initial_price=36.0,
                    ),
                    SimulatorItemPayload(
                        id="2",
                        asset_kind="Ação",
                        purchase_date="2025-01-02",
                        invested_amount=1000.0,
                        symbol="AAPL",
                    ),
                    SimulatorItemPayload(
                        id="3",
                        asset_kind="Criptomoeda",
                        purchase_date="2025-01-02",
                        invested_amount=1000.0,
                        symbol="BTC",
                    ),
                    SimulatorItemPayload(
                        id="4",
                        asset_kind="Criptomoeda",
                        purchase_date="2025-01-02",
                        invested_amount=1000.0,
                        symbol="SOL",
                    ),
                    SimulatorItemPayload(
                        id="5",
                        asset_kind="Moeda",
                        purchase_date="2025-01-02",
                        invested_amount=1000.0,
                        currency_code="USD",
                    ),
                    SimulatorItemPayload(
                        id="6",
                        asset_kind="Renda Fixa",
                        purchase_date="2025-01-02",
                        invested_amount=1000.0,
                        fixed_instrument="CDB",
                        fixed_indexer="CDI",
                        fixed_rate=110.0,
                    ),
                    SimulatorItemPayload(
                        id="7",
                        asset_kind="Renda Fixa",
                        purchase_date="2025-01-02",
                        invested_amount=1000.0,
                        fixed_instrument="CRA",
                        fixed_indexer="IPCA",
                        fixed_rate=6.0,
                    ),
                    SimulatorItemPayload(
                        id="8",
                        asset_kind="Tesouro Direto",
                        purchase_date="2025-01-02",
                        invested_amount=1000.0,
                        treasury_bond="Tesouro Selic",
                    ),
                ],
                include_cdi=True,
                include_ibov=True,
            )
            sim = await service.simulate(payload, http_client=client)
            assert len(sim["items"]) == 8
            assert sim["items"][0]["used_custom_price"] is True
            assert sim["items"][0]["initial_price"] == 36.0
            assert len(sim["benchmarks"]["cdi"]) >= 2
            assert sim["benchmarks"]["ibov"][-1]["return_pct"] == 5.0

            # Unsupported asset kind
            bad_kind = SimulatorRequestPayload(
                items=[
                    SimulatorItemPayload(
                        id="bad",
                        asset_kind="Fundo",
                        purchase_date="2025-01-02",
                        invested_amount=1000.0,
                    )
                ]
            )
            with pytest.raises(ValidationError, match="Tipo de ativo não suportado"):
                await service.simulate(bad_kind, http_client=client)

        # USD stock when FX fails
        clear_simulator_cache()

        def no_fx_handler(request: httpx.Request) -> httpx.Response:
            if "AAPL" in str(request.url):
                return httpx.Response(
                    200,
                    json=_yahoo_payload(["2025-01-02"], [200.0], currency="USD"),
                )
            return httpx.Response(404)

        async with _mock_client(no_fx_handler) as no_fx_client:
            with pytest.raises(ValidationError, match="Câmbio histórico"):
                await service.lookup_historical_price(
                    asset_kind="Ação",
                    purchase_date="2025-01-02",
                    symbol="AAPL",
                    http_client=no_fx_client,
                )

        # Default AsyncClient context manager branch
        real_async_client = httpx.AsyncClient
        monkeypatch.setattr(
            httpx,
            "AsyncClient",
            lambda: real_async_client(transport=httpx.MockTransport(handler)),
        )
        direct_price = await service.lookup_historical_price(
            asset_kind="Ação", purchase_date="2025-01-02", symbol="PETR4"
        )
        assert direct_price["symbol"] == "PETR4"
        direct_sim = await service.simulate(
            SimulatorRequestPayload(
                items=[
                    SimulatorItemPayload(
                        id="d1",
                        asset_kind="Renda Fixa",
                        purchase_date="2025-01-02",
                        invested_amount=500.0,
                        fixed_instrument="CDB",
                        fixed_indexer="PRE",
                        fixed_rate=10.0,
                    )
                ]
            )
        )
        assert direct_sim["items"][0]["invested_amount"] == 500.0

    asyncio.run(_run())


@pytest.mark.unit
def test_simulator_controller_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Simulator HTTP controller delegates to SimulatorService and maps ValidationError to 400."""

    async def _ok_price(**_kwargs: Any) -> dict[str, Any]:
        return {"found": True, "symbol": "PETR4", "price_brl": 38.5}

    async def _bad_price(**_kwargs: Any) -> dict[str, Any]:
        raise ValidationError("bad price")

    async def _ok_sim(_payload: SimulatorRequestPayload) -> dict[str, Any]:
        return {"items": [], "benchmarks": {}}

    async def _bad_sim(_payload: SimulatorRequestPayload) -> dict[str, Any]:
        raise ValidationError("bad sim")

    sample_payload = SimulatorRequestPayload(
        items=[
            SimulatorItemPayload(
                id="c1",
                asset_kind="Renda Fixa",
                purchase_date="2025-01-02",
                invested_amount=1000.0,
                fixed_instrument="CDB",
                fixed_indexer="PRE",
                fixed_rate=12.0,
            )
        ]
    )

    async def _run() -> None:
        monkeypatch.setattr(
            simulator_controller._simulator_service, "lookup_historical_price", _ok_price
        )
        res = await simulator_controller.lookup_simulator_price(
            asset_kind="Ação", purchase_date="2025-01-02", symbol="PETR4"
        )
        assert res["symbol"] == "PETR4"

        monkeypatch.setattr(
            simulator_controller._simulator_service, "lookup_historical_price", _bad_price
        )
        with pytest.raises(HTTPException) as exc_info:
            await simulator_controller.lookup_simulator_price(
                asset_kind="Ação", purchase_date="2025-01-02", symbol="PETR4"
            )
        assert exc_info.value.status_code == 400

        monkeypatch.setattr(simulator_controller._simulator_service, "simulate", _ok_sim)
        sim_res = await simulator_controller.simulate_assets(sample_payload)
        assert sim_res == {"items": [], "benchmarks": {}}

        monkeypatch.setattr(simulator_controller._simulator_service, "simulate", _bad_sim)
        with pytest.raises(HTTPException) as exc_info2:
            await simulator_controller.simulate_assets(sample_payload)
        assert exc_info2.value.status_code == 400

        async def _ok_hist(product: str) -> dict[str, Any]:
            return {"product": product, "source": "market", "points": []}

        async def _missing_hist(_product: str) -> dict[str, Any]:
            raise ResourceNotFoundError("Ativo não encontrado")

        monkeypatch.setattr(
            simulator_controller._simulator_service, "get_asset_daily_history", _ok_hist
        )
        hist = await simulator_controller.get_asset_return_history(product="PETR4")
        assert hist["product"] == "PETR4"

        monkeypatch.setattr(
            simulator_controller._simulator_service, "get_asset_daily_history", _missing_hist
        )
        with pytest.raises(HTTPException) as exc_info3:
            await simulator_controller.get_asset_return_history(product="MISSING")
        assert exc_info3.value.status_code == 404

        port_payload = PortfolioSimulationRequestPayload(
            mode="simplified",
            start_date="2025-01-02",
            initial_amount=1000.0,
            allocations=[
                PortfolioAllocationPayload(
                    id="a1",
                    asset_kind="Renda Fixa",
                    weight_pct=100.0,
                    fixed_instrument="CDB",
                    fixed_indexer="PRE",
                    fixed_rate=12.0,
                )
            ],
        )

        async def _ok_port(_p: PortfolioSimulationRequestPayload) -> dict[str, Any]:
            return {"mode": "simplified", "summary": {}, "points": [], "assets": []}

        async def _bad_port(_p: PortfolioSimulationRequestPayload) -> dict[str, Any]:
            raise ValidationError("bad portfolio")

        monkeypatch.setattr(simulator_controller._simulator_service, "simulate_portfolio", _ok_port)
        port_res = await simulator_controller.simulate_portfolio(port_payload)
        assert port_res["mode"] == "simplified"

        monkeypatch.setattr(
            simulator_controller._simulator_service, "simulate_portfolio", _bad_port
        )
        with pytest.raises(HTTPException) as exc_info4:
            await simulator_controller.simulate_portfolio(port_payload)
        assert exc_info4.value.status_code == 400

    asyncio.run(_run())


@pytest.mark.unit
def test_asset_daily_history_all_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    """Asset daily history supports market, currency, fixed-income curve, and ledger fallback."""

    class _FakePortfolioService:
        def __init__(self, details: dict[str, dict[str, Any]]) -> None:
            self._details = details

        def get_asset_detail(self, product: str) -> dict[str, Any]:
            return self._details[product]

    class _FakeSettingsRepo:
        def get_all(self) -> dict[str, str]:
            return {"cdi_annual": "14.15", "ipca_annual": "4.50", "usd_brl": "5.50"}

    def _make_detail(
        product: str, asset_type: str, unit_price: float, current_val: float
    ) -> dict[str, Any]:
        return {
            "position": {
                "product": product,
                "asset_type": asset_type,
                "current_value": current_val,
            },
            "transactions": [
                {
                    "date": "2026-12-04",
                    "product": product,
                    "asset_type": asset_type,
                    "operation": "Aplicação",
                    "institution": "Nubank",
                    "unit_price": unit_price,
                    "quantity": 10.0,
                    "cost": 0.0,
                    "total_value": unit_price * 10.0,
                }
            ],
        }

    details = {
        "PETR4": _make_detail("PETR4", "Ação", 38.0, 420.0),
        "MISS4": _make_detail("MISS4", "Ação", 10.0, 100.0),
        "Dólar Americano": _make_detail("Dólar Americano", "Moeda", 5.0, 55.0),
        "Euro em Conta": _make_detail("Euro em Conta", "Moeda", 6.0, 60.0),
        "CDB 110% CDI": _make_detail("CDB 110% CDI", "Renda Fixa Pós-Fixada", 100.0, 1010.0),
        "Fundo Multimercado": _make_detail("Fundo Multimercado", "Fundo", 10.0, 105.0),
        "FUTURE": {
            "position": {
                "product": "FUTURE",
                "asset_type": "Fundo",
                "current_value": 100.0,
            },
            "transactions": [
                {
                    "date": "2099-01-01",
                    "product": "FUTURE",
                    "asset_type": "Fundo",
                    "operation": "Aplicação",
                    "institution": "Nubank",
                    "unit_price": 10.0,
                    "quantity": 10.0,
                    "cost": 0.0,
                    "total_value": 100.0,
                }
            ],
        },
    }

    service = SimulatorService(
        portfolio_service=cast("Any", _FakePortfolioService(details)),
        settings_repo=cast("Any", _FakeSettingsRepo()),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "PETR4.SA" in url:
            return httpx.Response(
                200,
                json=_yahoo_payload(["2026-12-04", "2026-12-07"], [38.0, 40.0]),
            )
        if "USDBRL" in url:
            return httpx.Response(
                200,
                json=_yahoo_payload(["2026-12-04", "2026-12-07"], [5.0, 5.2]),
            )
        return httpx.Response(404)

    async def _run() -> None:
        async with _mock_client(handler) as client:
            petr = await service.get_asset_daily_history("PETR4", http_client=client)
            assert petr["source"] == "market"
            assert petr["points"][-1]["equity"] == 420.0

            miss = await service.get_asset_daily_history("MISS4", http_client=client)
            assert miss["source"] == "ledger"

            usd = await service.get_asset_daily_history("Dólar Americano", http_client=client)
            assert usd["source"] == "market"

            eur = await service.get_asset_daily_history("Euro em Conta", http_client=client)
            assert eur["source"] == "ledger"

            cdb = await service.get_asset_daily_history("CDB 110% CDI", http_client=client)
            assert cdb["source"] == "curve"
            assert len(cdb["points"]) >= 2

            fund = await service.get_asset_daily_history("Fundo Multimercado", http_client=client)
            assert fund["source"] == "ledger"

            fut = await service.get_asset_daily_history("FUTURE", http_client=client)
            assert fut["points"] == []

        # Default AsyncClient context manager branch
        real_async_client = httpx.AsyncClient
        monkeypatch.setattr(
            httpx,
            "AsyncClient",
            lambda: real_async_client(transport=httpx.MockTransport(handler)),
        )
        default_res = await service.get_asset_daily_history("Fundo Multimercado")
        assert default_res["source"] == "ledger"

    asyncio.run(_run())


@pytest.mark.unit
def test_simulator_cache_and_dca_cashflows() -> None:
    """Verify simulator TTL cache hits, DCA date iteration, and Buy/Sell cashflow replay."""
    clear_simulator_cache()

    # Verify _gather_coros fallback when no asyncio event loop is running
    async def _const(v: int) -> int:
        return v

    coro = _gather_coros([_const(1), _const(2)])
    with pytest.raises(StopIteration) as stop_info:
        coro.send(None)
    assert stop_info.value.value == [1, 2]
    dca = _iter_dca_dates(date(2024, 11, 30), date(2025, 3, 31))
    assert dca == [date(2024, 12, 30), date(2025, 1, 30), date(2025, 2, 28), date(2025, 3, 30)]

    # Empty guard + Buy/Sell replay on market series
    assert _replay_market_cashflows([], {date(2025, 1, 2): 1000.0}) == []
    mkt_rows = [
        ("2025-01-02", 10.0, 10.0),
        ("2025-02-03", 12.0, 12.0),
        ("2025-03-03", 15.0, 15.0),
    ]
    mkt_pts = _replay_market_cashflows(
        mkt_rows,
        {date(2025, 1, 2): 1000.0, date(2025, 2, 3): -600.0, date(2025, 3, 3): 500.0},
    )
    assert len(mkt_pts) == 3
    assert mkt_pts[1]["value"] == pytest.approx(600.0, abs=0.05)
    assert mkt_pts[2]["invested"] == pytest.approx(1000.0, abs=0.05)

    # Buy/Sell replay on daily factors
    factors = [(date(2025, 1, 2), 1.0), (date(2025, 1, 3), 1.1), (date(2025, 1, 6), 1.1)]
    fi_pts = _replay_daily_factors(
        factors,
        {date(2025, 1, 2): 1000.0, date(2025, 1, 3): -550.0},
    )
    assert fi_pts[1]["value"] == pytest.approx(550.0, abs=0.05)
    assert fi_pts[1]["invested"] == pytest.approx(500.0, abs=0.05)

    calls = {"yahoo": 0, "bcb": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "query1.finance.yahoo.com" in url:
            calls["yahoo"] += 1
            return httpx.Response(200, json=_yahoo_payload(["2025-01-02", "2025-02-03"], [10, 12]))
        calls["bcb"] += 1
        return httpx.Response(200, json=[{"data": "02/01/2025", "valor": "0.05"}])

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            r1 = await _fetch_yahoo_history(client, "PETR4.SA", date(2025, 1, 2), date(2025, 2, 3))
            # Exact hit and narrower superset-range hit both avoid extra HTTP calls
            r2 = await _fetch_yahoo_history(client, "PETR4.SA", date(2025, 1, 2), date(2025, 2, 3))
            r3 = await _fetch_yahoo_history(client, "PETR4.SA", date(2025, 1, 15), date(2025, 2, 3))
            assert r1 == r2
            assert r3 is not None
            assert calls["yahoo"] == 1

            b1 = await _fetch_bcb_series(client, 12, date(2025, 1, 2), date(2025, 1, 10))
            b2 = await _fetch_bcb_series(client, 12, date(2025, 1, 2), date(2025, 1, 5))
            assert b1 == b2
            assert calls["bcb"] == 1

            # Single-asset simulation with monthly DCA
            service = SimulatorService()
            dca_res = await service.simulate(
                SimulatorRequestPayload(
                    items=[
                        SimulatorItemPayload(
                            id="dca1",
                            asset_kind="Ação",
                            purchase_date="2025-01-02",
                            invested_amount=1000.0,
                            monthly_contribution=500.0,
                            symbol="PETR4",
                        )
                    ],
                    include_cdi=True,
                    include_ibov=True,
                ),
                http_client=client,
            )
            assert dca_res["items"][0]["monthly_contribution"] == 500.0
            assert dca_res["items"][0]["total_invested"] > 1000.0

    asyncio.run(_run())
    clear_simulator_cache()


@pytest.mark.unit
def test_simulator_bcb_unavailable_errors_and_warnings() -> None:
    """Verify BCB failures raise ValidationError for CDI/IPCA assets and warn on benchmarks."""
    service = SimulatorService()

    async def _run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _r: httpx.Response(429, text="rate limited"))
        ) as fail_client:
            clear_simulator_cache()
            with pytest.raises(ValidationError, match="CDI"):
                await service.simulate(
                    SimulatorRequestPayload(
                        items=[
                            SimulatorItemPayload(
                                id="f1",
                                asset_kind="Renda Fixa",
                                purchase_date="2025-01-02",
                                invested_amount=1000.0,
                                fixed_instrument="CDB",
                                fixed_indexer="CDI",
                                fixed_rate=100.0,
                            )
                        ]
                    ),
                    http_client=fail_client,
                )
            with pytest.raises(ValidationError, match="IPCA"):
                await service.simulate(
                    SimulatorRequestPayload(
                        items=[
                            SimulatorItemPayload(
                                id="f2",
                                asset_kind="Renda Fixa",
                                purchase_date="2025-01-02",
                                invested_amount=1000.0,
                                fixed_instrument="CDB",
                                fixed_indexer="IPCA",
                                fixed_rate=6.0,
                            )
                        ]
                    ),
                    http_client=fail_client,
                )
            warn_res = await service.simulate(
                SimulatorRequestPayload(
                    items=[
                        SimulatorItemPayload(
                            id="f3",
                            asset_kind="Renda Fixa",
                            purchase_date="2025-01-02",
                            invested_amount=1000.0,
                            fixed_instrument="CDB",
                            fixed_indexer="PRE",
                            fixed_rate=12.0,
                        )
                    ],
                    include_cdi=True,
                    include_ibov=True,
                ),
                http_client=fail_client,
            )
            assert warn_res["benchmarks"]["cdi"] == []
            assert warn_res["benchmarks"]["ibov"] == []
            assert len(warn_res["warnings"]) == 2

    asyncio.run(_run())
    clear_simulator_cache()


@pytest.mark.unit
def test_simulator_portfolio_simplified_and_validations() -> None:
    """Cover simplified (%) portfolio simulation and portfolio validation errors."""
    clear_simulator_cache()

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "bcdata.sgs.12" in url:
            return httpx.Response(
                200,
                json=[
                    {"data": "02/01/2025", "valor": "0.05"},
                    {"data": "03/01/2025", "valor": "0.05"},
                    {"data": "03/02/2025", "valor": "0.05"},
                ],
            )
        if "bcdata.sgs.433" in url:
            return httpx.Response(200, json=[{"data": "01/01/2025", "valor": "0.50"}])
        if "PETR4.SA" in url:
            return httpx.Response(
                200,
                json=_yahoo_payload(
                    ["2025-01-02", "2025-01-15", "2025-02-03"],
                    [30.0, 33.0, 36.0],
                ),
            )
        if "USDBRL" in url:
            return httpx.Response(
                200,
                json=_yahoo_payload(
                    ["2025-01-02", "2025-01-15", "2025-02-03"],
                    [5.0, 5.2, 5.5],
                ),
            )
        if "%5EBVSP" in url or "^BVSP" in url:
            return httpx.Response(
                200,
                json=_yahoo_payload(
                    ["2025-01-02", "2025-01-15", "2025-02-03"],
                    [120000.0, 123000.0, 126000.0],
                ),
            )
        return httpx.Response(404)

    service = SimulatorService()

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            # Validation errors
            with pytest.raises(ValidationError, match="Modo de simulação inválido"):
                await service.simulate_portfolio(
                    PortfolioSimulationRequestPayload(mode="invalid"), http_client=client
                )
            with pytest.raises(ValidationError, match="pelo menos um ativo"):
                await service.simulate_portfolio(
                    PortfolioSimulationRequestPayload(mode="simplified", start_date="2025-01-02"),
                    http_client=client,
                )
            with pytest.raises(ValidationError, match="data inicial"):
                await service.simulate_portfolio(
                    PortfolioSimulationRequestPayload(
                        mode="simplified",
                        allocations=[
                            PortfolioAllocationPayload(
                                id="a1",
                                asset_kind="Ação",
                                weight_pct=100.0,
                                symbol="PETR4",
                            )
                        ],
                    ),
                    http_client=client,
                )
            with pytest.raises(ValidationError, match="soma dos percentuais"):
                await service.simulate_portfolio(
                    PortfolioSimulationRequestPayload(
                        mode="simplified",
                        start_date="2025-01-02",
                        allocations=[
                            PortfolioAllocationPayload(
                                id="a1", asset_kind="Ação", weight_pct=60.0, symbol="PETR4"
                            )
                        ],
                    ),
                    http_client=client,
                )
            with pytest.raises(ValidationError, match="Tipo de ativo não suportado"):
                await service.simulate_portfolio(
                    PortfolioSimulationRequestPayload(
                        mode="simplified",
                        start_date="2025-01-02",
                        allocations=[
                            PortfolioAllocationPayload(
                                id="a1", asset_kind="Imóvel", weight_pct=100.0
                            )
                        ],
                    ),
                    http_client=client,
                )
            with pytest.raises(ValidationError, match="pelo menos um lançamento"):
                await service.simulate_portfolio(
                    PortfolioSimulationRequestPayload(mode="complete"), http_client=client
                )
            with pytest.raises(ValidationError, match="Tipo de ativo não suportado"):
                await service.simulate_portfolio(
                    PortfolioSimulationRequestPayload(
                        mode="complete",
                        transactions=[
                            PortfolioTransactionPayload(
                                id="t1",
                                date="2025-01-02",
                                operation="Compra",
                                amount=1000.0,
                                asset_kind="Imóvel",
                            )
                        ],
                    ),
                    http_client=client,
                )
            with pytest.raises(ValidationError, match="Operação inválida"):
                await service.simulate_portfolio(
                    PortfolioSimulationRequestPayload(
                        mode="complete",
                        transactions=[
                            PortfolioTransactionPayload(
                                id="t1",
                                date="2025-01-02",
                                operation="Troca",
                                amount=1000.0,
                                asset_kind="Ação",
                                symbol="PETR4",
                            )
                        ],
                    ),
                    http_client=client,
                )

            # Simplified portfolio with DCA + all asset types + CDI & Ibovespa benchmarks
            simp_payload = PortfolioSimulationRequestPayload(
                mode="simplified",
                start_date="2025-01-02",
                initial_amount=10000.0,
                monthly_contribution=1000.0,
                allocations=[
                    PortfolioAllocationPayload(
                        id="s1", asset_kind="Ação", weight_pct=40.0, symbol="PETR4"
                    ),
                    PortfolioAllocationPayload(
                        id="s2",
                        asset_kind="Renda Fixa",
                        weight_pct=30.0,
                        fixed_instrument="CDB",
                        fixed_indexer="CDI",
                        fixed_rate=110.0,
                    ),
                    PortfolioAllocationPayload(
                        id="s3",
                        asset_kind="Tesouro Direto",
                        weight_pct=20.0,
                        treasury_bond="Tesouro IPCA+",
                        fixed_rate=6.0,
                    ),
                    PortfolioAllocationPayload(
                        id="s4", asset_kind="Moeda", weight_pct=10.0, currency_code="USD"
                    ),
                ],
                include_cdi=True,
                include_ibov=True,
            )
            simp_res = await service.simulate_portfolio(simp_payload, http_client=client)
            assert simp_res["mode"] == "simplified"
            assert len(simp_res["assets"]) == 4
            assert simp_res["summary"]["total_invested"] > 10000.0
            assert len(simp_res["benchmarks"]["cdi"]) >= 2
            assert len(simp_res["benchmarks"]["ibov"]) >= 2

            # Simplified portfolio without CDI/IPCA/Ibov (covers false branches)
            simp_min = await service.simulate_portfolio(
                PortfolioSimulationRequestPayload(
                    mode="simplified",
                    start_date="2025-01-02",
                    initial_amount=1000.0,
                    allocations=[
                        PortfolioAllocationPayload(
                            id="m1", asset_kind="Ação", weight_pct=100.0, symbol="PETR4"
                        )
                    ],
                ),
                http_client=client,
            )
            assert simp_min["benchmarks"] == {}

    asyncio.run(_run())
    clear_simulator_cache()


@pytest.mark.unit
def test_simulator_portfolio_complete_and_default_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """Cover complete (spreadsheet) portfolio simulation and default AsyncClient branches."""
    clear_simulator_cache()

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "bcdata.sgs.12" in url:
            return httpx.Response(
                200,
                json=[
                    {"data": "02/01/2025", "valor": "0.05"},
                    {"data": "03/01/2025", "valor": "0.05"},
                    {"data": "03/02/2025", "valor": "0.05"},
                ],
            )
        if "bcdata.sgs.433" in url:
            return httpx.Response(200, json=[{"data": "01/01/2025", "valor": "0.50"}])
        if "PETR4.SA" in url:
            return httpx.Response(
                200,
                json=_yahoo_payload(
                    ["2025-01-02", "2025-01-15", "2025-02-03"],
                    [30.0, 33.0, 36.0],
                ),
            )
        if "USDBRL" in url:
            return httpx.Response(
                200,
                json=_yahoo_payload(
                    ["2025-01-02", "2025-01-15", "2025-02-03"],
                    [5.0, 5.2, 5.5],
                ),
            )
        if "%5EBVSP" in url or "^BVSP" in url:
            return httpx.Response(
                200,
                json=_yahoo_payload(
                    ["2025-01-02", "2025-01-15", "2025-02-03"],
                    [120000.0, 123000.0, 126000.0],
                ),
            )
        return httpx.Response(404)

    service = SimulatorService()

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            # Complete portfolio with Compra & Venda across Ação, Renda Fixa, Tesouro, Moeda
            comp_payload = PortfolioSimulationRequestPayload(
                mode="complete",
                transactions=[
                    PortfolioTransactionPayload(
                        id="c1",
                        date="2025-01-02",
                        operation="Compra",
                        amount=3000.0,
                        asset_kind="Ação",
                        symbol="PETR4",
                    ),
                    PortfolioTransactionPayload(
                        id="c2",
                        date="2025-01-15",
                        operation="Venda",
                        amount=1000.0,
                        asset_kind="Ação",
                        symbol="PETR4",
                    ),
                    PortfolioTransactionPayload(
                        id="c3",
                        date="2025-01-02",
                        operation="Compra",
                        amount=2000.0,
                        asset_kind="Renda Fixa",
                        fixed_instrument="CDB",
                        fixed_indexer="CDI",
                        fixed_rate=100.0,
                    ),
                    PortfolioTransactionPayload(
                        id="c4",
                        date="2025-01-02",
                        operation="Compra",
                        amount=2000.0,
                        asset_kind="Tesouro Direto",
                        treasury_bond="Tesouro IPCA+",
                        fixed_rate=6.0,
                    ),
                    PortfolioTransactionPayload(
                        id="c5",
                        date="2025-01-02",
                        operation="Compra",
                        amount=1000.0,
                        asset_kind="Moeda",
                        currency_code="USD",
                    ),
                ],
                include_cdi=True,
                include_ibov=True,
            )
            comp_res = await service.simulate_portfolio(comp_payload, http_client=client)
            assert comp_res["mode"] == "complete"
            assert len(comp_res["assets"]) == 4
            assert comp_res["summary"]["final_value"] > 0
            assert len(comp_res["benchmarks"]["cdi"]) >= 2
            assert len(comp_res["benchmarks"]["ibov"]) >= 2

            # Complete portfolio without CDI/IPCA/Ibov (covers false branches)
            comp_min = await service.simulate_portfolio(
                PortfolioSimulationRequestPayload(
                    mode="complete",
                    transactions=[
                        PortfolioTransactionPayload(
                            id="cm1",
                            date="2025-01-02",
                            operation="Compra",
                            amount=1000.0,
                            asset_kind="Ação",
                            symbol="PETR4",
                        )
                    ],
                ),
                http_client=client,
            )
            assert comp_min["benchmarks"] == {}

        # Default AsyncClient context manager branches for both simplified & complete
        real_async_client = httpx.AsyncClient
        monkeypatch.setattr(
            httpx,
            "AsyncClient",
            lambda: real_async_client(transport=httpx.MockTransport(handler)),
        )
        res_default_simp = await service.simulate_portfolio(
            simp_min_payload := PortfolioSimulationRequestPayload(
                mode="simplified",
                start_date="2025-01-02",
                initial_amount=1000.0,
                allocations=[
                    PortfolioAllocationPayload(
                        id="dm1", asset_kind="Ação", weight_pct=100.0, symbol="PETR4"
                    )
                ],
            )
        )
        assert res_default_simp["mode"] == "simplified"
        _ = simp_min_payload

        res_default_comp = await service.simulate_portfolio(
            PortfolioSimulationRequestPayload(
                mode="complete",
                transactions=[
                    PortfolioTransactionPayload(
                        id="dc1",
                        date="2025-01-02",
                        operation="Compra",
                        amount=1000.0,
                        asset_kind="Ação",
                        symbol="PETR4",
                    )
                ],
            )
        )
        assert res_default_comp["mode"] == "complete"

    asyncio.run(_run())
    clear_simulator_cache()
