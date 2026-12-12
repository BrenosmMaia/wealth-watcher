"""Unit tests for AssetValidationService, online search, and strict registration."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from fastapi import HTTPException

from tests.conftest import run_coro
from wealth_watcher.controllers import portfolio_controller
from wealth_watcher.models.domain import ValidationError
from wealth_watcher.models.schemas import AssetRegistrationPayload
from wealth_watcher.services import market_service
from wealth_watcher.services.asset_validation_service import (
    AssetValidationService,
    validate_cnpj,
)
from wealth_watcher.services.market_service import MarketService

pytestmark = pytest.mark.unit


class _FakeResp:
    def __init__(self, status_code: int, payload: Any = None) -> None:
        self.status_code = status_code
        self._payload = payload if payload is not None else {}

    def json(self) -> Any:
        return self._payload


class _FakeClient:
    def __init__(self, handler: Any) -> None:
        self._handler = handler

    async def get(self, url: str, **_kwargs: Any) -> _FakeResp:
        res = self._handler(url)
        if isinstance(res, Exception):
            raise res
        return res

    async def __aenter__(self) -> _FakeClient:
        return self

    async def __aexit__(self, *_args: Any) -> None:
        return None


def _base_payload(**overrides: Any) -> AssetRegistrationPayload:
    data: dict[str, Any] = {
        "asset_kind": "Ação",
        "date": "2026-06-01",
        "institution": "Nubank",
        "quantity": 10.0,
        "unit_price": 35.0,
    }
    data.update(overrides)
    return AssetRegistrationPayload(**data)


def test_validate_cnpj_cases() -> None:
    """Cover valid CNPJ, invalid check digits, wrong length, and repeated digits."""
    assert validate_cnpj("11.222.333/0001-81") is True
    assert validate_cnpj("11222333000181") is True
    assert validate_cnpj("11.222.333/0001-80") is False
    assert validate_cnpj("00.000.000/0000-00") is False
    assert validate_cnpj("12345") is False


def test_market_search_assets_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    """Cover MarketService.search_assets autocomplete filtering and error paths."""
    svc = MarketService()
    assert run_coro(svc.search_assets("A", "Ação")) == []

    search_payload = {
        "quotes": [
            {"symbol": ""},
            {
                "symbol": "PETR4.SA",
                "quoteType": "EQUITY",
                "shortname": "PETROBRAS PN",
                "exchDisp": "São Paulo",
            },
            {
                "symbol": "BTC-BRL",
                "quoteType": "CRYPTOCURRENCY",
                "shortname": "Bitcoin BRL",
                "exchDisp": "CCC",
            },
        ]
    }
    client_ok = cast(httpx.AsyncClient, _FakeClient(lambda _u: _FakeResp(200, search_payload)))
    eq_res = run_coro(svc.search_assets("PETR", "Ação", http_client=client_ok))
    assert len(eq_res) == 1
    assert eq_res[0]["symbol"] == "PETR4"

    crypto_res = run_coro(svc.search_assets("BTC", "Criptomoeda", http_client=client_ok))
    assert len(crypto_res) == 1
    assert crypto_res[0]["symbol"] == "BTC"

    market_service.clear_market_cache()
    client_404 = cast(httpx.AsyncClient, _FakeClient(lambda _u: _FakeResp(404)))
    assert run_coro(svc.search_assets("PETR", "Ação", http_client=client_404)) == []

    client_err = cast(httpx.AsyncClient, _FakeClient(lambda _u: httpx.ConnectError("offline")))
    assert run_coro(svc.search_assets("PETR", "Ação", http_client=client_err)) == []

    monkeypatch.setattr(
        market_service.httpx,
        "AsyncClient",
        lambda: _FakeClient(lambda _u: _FakeResp(200, search_payload)),
    )
    assert len(run_coro(svc.search_assets("PETR", ""))) == 2


def test_register_validated_asset_all_types_and_errors(
    isolated_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cover strict registration for market, fixed income, treasury, currency, fund, and routes."""
    _ = isolated_db
    routes = {
        "/PETR4.SA": _FakeResp(
            200,
            {
                "chart": {
                    "result": [
                        {
                            "meta": {
                                "symbol": "PETR4.SA",
                                "regularMarketPrice": 38.0,
                                "currency": "BRL",
                                "shortName": "PETROBRAS PN",
                            }
                        }
                    ]
                }
            },
        ),
        "/DOGE-BRL": _FakeResp(
            200,
            {
                "chart": {
                    "result": [
                        {
                            "meta": {
                                "symbol": "DOGE-BRL",
                                "regularMarketPrice": 1.2,
                                "currency": "BRL",
                                "shortName": "DOGE",
                            }
                        }
                    ]
                }
            },
        ),
    }

    def _handler(url: str) -> _FakeResp:
        for key, resp in routes.items():
            if key in url:
                return resp
        return _FakeResp(404)

    client = cast(httpx.AsyncClient, _FakeClient(_handler))
    svc = AssetValidationService()

    # Market-traded: valid B3 & crypto, empty symbol, non-existent ticker PETR10
    r_petr = run_coro(
        svc.register_validated_asset(
            _base_payload(asset_kind="Ação", symbol="PETR4"), http_client=client
        )
    )
    assert r_petr["product"] == "PETR4 - PETROBRAS PN"

    r_doge = run_coro(
        svc.register_validated_asset(
            _base_payload(asset_kind="Criptomoeda", symbol="DOGE"), http_client=client
        )
    )
    assert r_doge["product"] == "DOGE"

    with pytest.raises(ValidationError, match="Informe e valide"):
        run_coro(
            svc.register_validated_asset(
                _base_payload(asset_kind="Ação", symbol=""), http_client=client
            )
        )

    with pytest.raises(ValidationError, match="PETR10"):
        run_coro(
            svc.register_validated_asset(
                _base_payload(asset_kind="Ação", symbol="PETR10"), http_client=client
            )
        )

    # Fixed income: CDI, PRE, IPCA + validation errors
    r_cdi = run_coro(
        svc.register_validated_asset(
            _base_payload(
                asset_kind="Renda Fixa",
                fixed_instrument="CDB",
                fixed_indexer="CDI",
                fixed_rate=115.0,
                fixed_issuer="Banco Inter",
                maturity_date="2028-12-31",
            )
        )
    )
    assert r_cdi["product"] == "CDB Banco Inter (115% do CDI)"

    r_pre = run_coro(
        svc.register_validated_asset(
            _base_payload(
                asset_kind="Renda Fixa",
                fixed_instrument="LCA",
                fixed_indexer="PRE",
                fixed_rate=12.5,
                fixed_issuer="Itaú",
                maturity_date="2028-06-30",
            )
        )
    )
    assert r_pre["asset_type"] == "Renda Fixa Pré Fixada"

    r_ipca = run_coro(
        svc.register_validated_asset(
            _base_payload(
                asset_kind="Renda Fixa",
                fixed_instrument="CRI",
                fixed_indexer="IPCA",
                fixed_rate=7.0,
                fixed_issuer="XP",
                maturity_date="2030-01-15",
            )
        )
    )
    assert "IPCA+" in r_ipca["product"]

    for bad_rf in (
        {
            "fixed_instrument": "INVALIDO",
            "fixed_indexer": "CDI",
            "fixed_rate": 100.0,
            "fixed_issuer": "X",
            "maturity_date": "2028-01-01",
        },
        {
            "fixed_instrument": "CDB",
            "fixed_indexer": "BAD",
            "fixed_rate": 100.0,
            "fixed_issuer": "X",
            "maturity_date": "2028-01-01",
        },
        {
            "fixed_instrument": "CDB",
            "fixed_indexer": "CDI",
            "fixed_rate": 0.0,
            "fixed_issuer": "X",
            "maturity_date": "2028-01-01",
        },
        {
            "fixed_instrument": "CDB",
            "fixed_indexer": "CDI",
            "fixed_rate": 100.0,
            "fixed_issuer": "",
            "maturity_date": "2028-01-01",
        },
        {
            "fixed_instrument": "CDB",
            "fixed_indexer": "CDI",
            "fixed_rate": 100.0,
            "fixed_issuer": "X",
            "maturity_date": "bad-date",
        },
        {
            "fixed_instrument": "CDB",
            "fixed_indexer": "CDI",
            "fixed_rate": 5000.0,
            "fixed_issuer": "X",
            "maturity_date": "2028-01-01",
        },
        {
            "fixed_instrument": "CDB",
            "fixed_indexer": "CDI",
            "fixed_rate": 100.0,
            "fixed_issuer": "X",
            "maturity_date": "1900-01-01",
        },
    ):
        with pytest.raises(ValidationError):
            run_coro(svc.register_validated_asset(_base_payload(asset_kind="Renda Fixa", **bad_rf)))

    # Treasury: Prefixado, IPCA+, Selic + errors
    assert (
        "LTN"
        in run_coro(
            svc.register_validated_asset(
                _base_payload(
                    asset_kind="Tesouro Direto",
                    treasury_bond="Tesouro Prefixado",
                    maturity_year=2029,
                )
            )
        )["product"]
    )
    assert (
        "NTNB"
        in run_coro(
            svc.register_validated_asset(
                _base_payload(
                    asset_kind="Tesouro Direto", treasury_bond="Tesouro IPCA+", maturity_year=2035
                )
            )
        )["product"]
    )
    assert (
        "Selic"
        in run_coro(
            svc.register_validated_asset(
                _base_payload(
                    asset_kind="Tesouro Direto", treasury_bond="Tesouro Selic", maturity_year=2029
                )
            )
        )["product"]
    )
    with pytest.raises(ValidationError):
        run_coro(
            svc.register_validated_asset(
                _base_payload(
                    asset_kind="Tesouro Direto", treasury_bond="Outro", maturity_year=2029
                )
            )
        )
    with pytest.raises(ValidationError):
        run_coro(
            svc.register_validated_asset(
                _base_payload(
                    asset_kind="Tesouro Direto", treasury_bond="Tesouro Selic", maturity_year=2000
                )
            )
        )

    # Currency: valid + invalid
    assert (
        run_coro(
            svc.register_validated_asset(_base_payload(asset_kind="Moeda", currency_code="USD"))
        )["product"]
        == "Dólar"
    )
    with pytest.raises(ValidationError):
        run_coro(
            svc.register_validated_asset(_base_payload(asset_kind="Moeda", currency_code="XYZ"))
        )

    # Fund: Ações, Renda Fixa, Multimercado with CNPJ + errors
    assert (
        "Fundo de Ações"
        in run_coro(
            svc.register_validated_asset(
                _base_payload(asset_kind="Fundo", fund_category="Ações", fund_name="Alaska Black")
            )
        )["product"]
    )
    assert (
        "Fundo Renda Fixa"
        in run_coro(
            svc.register_validated_asset(
                _base_payload(
                    asset_kind="Fundo", fund_category="Renda Fixa", fund_name="Itaú Soberano"
                )
            )
        )["product"]
    )
    assert (
        run_coro(
            svc.register_validated_asset(
                _base_payload(
                    asset_kind="Fundo",
                    fund_category="Multimercado",
                    fund_name="Verde FIM",
                    fund_cnpj="11.222.333/0001-81",
                )
            )
        )["product"]
        == "Verde FIM"
    )

    for bad_fund in (
        {"fund_category": "Outro", "fund_name": "X"},
        {"fund_category": "Ações", "fund_name": ""},
        {"fund_category": "Ações", "fund_name": "X", "fund_cnpj": "11.222.333/0001-00"},
    ):
        with pytest.raises(ValidationError):
            run_coro(svc.register_validated_asset(_base_payload(asset_kind="Fundo", **bad_fund)))

    # Unsupported kind
    with pytest.raises(ValidationError, match="não suportado"):
        run_coro(svc.register_validated_asset(_base_payload(asset_kind="Imóvel")))

    # Controller endpoints: search + register (201 & 400)
    monkeypatch.setattr(portfolio_controller, "_asset_validation_service", svc)
    monkeypatch.setattr(
        market_service.httpx,
        "AsyncClient",
        lambda: _FakeClient(lambda _u: _FakeResp(200, {"quotes": []})),
    )
    assert run_coro(portfolio_controller.search_market_assets(q="PETR", asset_type="Ação")) == {
        "results": []
    }
    ctrl_ok = run_coro(
        portfolio_controller.register_validated_asset(
            _base_payload(asset_kind="Moeda", currency_code="EUR")
        )
    )
    assert ctrl_ok["product"] == "Euro"
    with pytest.raises(HTTPException) as exc_info:
        run_coro(
            portfolio_controller.register_validated_asset(
                _base_payload(asset_kind="Moeda", currency_code="BAD")
            )
        )
    assert exc_info.value.status_code == 400
