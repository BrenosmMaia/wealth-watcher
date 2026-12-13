"""Unit tests for MacroService and macro_controller (BCB Focus, COPOM, FED, portfolio exposure)."""

from __future__ import annotations

import asyncio
from datetime import date
from typing import Any, cast

import pytest

from wealth_watcher.controllers import macro_controller
from wealth_watcher.core.cache import clear_all_caches
from wealth_watcher.services import macro_service as macro_mod
from wealth_watcher.services.macro_service import (
    MacroService,
    classify_macro_factor,
    compute_copom_probabilities,
    compute_fed_probabilities,
)
from wealth_watcher.services.portfolio_service import PortfolioService

pytestmark = pytest.mark.unit


class _DummyResponse:
    def __init__(self, status_code: int, payload: Any = None, *, bad_json: bool = False) -> None:
        self.status_code = status_code
        self._payload = payload
        self._bad_json = bad_json
        self.text = "error body" if status_code != 200 else "{}"

    def json(self) -> Any:
        if self._bad_json:
            raise ValueError("invalid json")
        return self._payload


class _FakePortfolioService:
    def __init__(self, positions: list[dict[str, Any]] | None = None) -> None:
        self._positions = positions if positions is not None else []

    def get_dashboard(self) -> dict[str, Any]:
        return {
            "settings": {"usd_brl": "5.85"},
            "positions": self._positions,
        }


def test_macro_math_helpers_and_classification() -> None:
    """Verify COPOM/FED probability math, ZQ symbol selection, and macro factor classification."""
    # Trend helper branches
    assert macro_mod._trend_direction(None, 4.0) == "flat"
    assert macro_mod._trend_direction(4.5, 4.0) == "up"
    assert macro_mod._trend_direction(3.5, 4.0) == "down"
    assert macro_mod._trend_direction(4.0, 4.0) == "flat"

    # Format bps helper
    assert macro_mod._format_bps_label(0) == "Manter"
    assert macro_mod._format_bps_label(25) == "+0,25 p.p."
    assert macro_mod._format_bps_label(-50) == "-0,50 p.p."

    # ZQ symbol: regular day vs last day of month (including December rollover)
    assert macro_mod._zq_symbol_for_meeting(date(2027, 1, 27)) == ("ZQF27.CBT", False)
    assert macro_mod._zq_symbol_for_meeting(date(2026, 12, 31)) == ("ZQF27.CBT", True)
    assert macro_mod._zq_symbol_for_meeting(date(2027, 1, 31)) == ("ZQG27.CBT", True)

    # Meeting sort key (valid and invalid)
    assert macro_mod._meeting_sort_key("R2/2027") == (2027, 2)
    assert macro_mod._meeting_sort_key("invalid") == (9999, 99)

    # COPOM probabilities: zero std_dev, normal spread, and zero total weight
    single = compute_copom_probabilities(
        13.75,
        {"mean": 13.50, "median": 13.50, "std_dev": 0.0, "min": 13.50, "max": 13.50},
    )
    assert len(single) == 1
    assert single[0]["delta_bps"] == -25
    assert single[0]["probability"] == 100.0

    spread = compute_copom_probabilities(
        13.75,
        {"mean": 13.48, "median": 13.50, "std_dev": 0.22, "min": 13.00, "max": 13.75},
    )
    assert len(spread) >= 2
    assert pytest.approx(sum(item["probability"] for item in spread), abs=0.5) == 100.0

    extreme = compute_copom_probabilities(
        13.75,
        {"mean": 50.0, "median": 50.0, "std_dev": 0.05, "min": 13.75, "max": 13.75},
    )
    assert extreme == []

    # FED probabilities: intra-month and next-month contract, plus exact step (< 0.5% pruned)
    implied, buckets = compute_fed_probabilities(
        effective_rate=4.14,
        target_low=4.00,
        target_high=4.25,
        zq_price=95.88,
        meeting_date=date(2027, 1, 27),
        uses_next_month=False,
    )
    assert isinstance(implied, float)
    assert len(buckets) >= 1

    implied_next, buckets_exact = compute_fed_probabilities(
        effective_rate=4.14,
        target_low=4.00,
        target_high=4.25,
        zq_price=95.86,
        meeting_date=date(2027, 1, 31),
        uses_next_month=True,
    )
    assert implied_next == 4.14
    assert len(buckets_exact) == 1
    assert buckets_exact[0]["delta_bps"] == 0

    # Portfolio macro factor classification
    assert classify_macro_factor({"asset_type": "BDR", "product": "AAPL34"}) == "Dólar & Exterior"
    assert classify_macro_factor({"asset_type": "Ação", "product": "ITUB4"}) == "Renda Variável BR"
    assert (
        classify_macro_factor({"asset_type": "Tesouro Direto", "product": "Tesouro IPCA+ 2035"})
        == "Inflação (IPCA+)"
    )
    assert (
        classify_macro_factor({"asset_type": "Renda Fixa Pré Fixada", "product": "CDB 14% a.a."})
        == "Prefixado"
    )
    assert (
        classify_macro_factor({"asset_type": "Renda Fixa Pós-Fixada", "product": "CDB 100% CDI"})
        == "Pós-fixado (CDI/Selic)"
    )

    # Empty Focus parser edge cases
    assert macro_mod._parse_focus_annual_table([], ("IPCA",), ["2026"]) == (None, {"IPCA": []}, [])
    assert macro_mod._parse_focus_annual_table([{"Indicador": "IPCA"}], ("IPCA",), ["2026"]) == (
        None,
        {"IPCA": []},
        [],
    )
    assert macro_mod._parse_focus_selic_meetings([]) == []


def test_macro_service_full_scenario_and_caching(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify full macro scenario assembly, caching, force_refresh, and portfolio sensitivity."""
    clear_all_caches()
    calls: list[str] = []

    fixtures: dict[tuple[str, str], _DummyResponse] = {
        ("bcb_focus", "annual"): _DummyResponse(
            200,
            {
                "value": [
                    {
                        "Indicador": "IPCA",
                        "Data": "2026-12-04",
                        "DataReferencia": "2026",
                        "Mediana": 4.55,
                    },
                    {
                        "Indicador": "IPCA",
                        "Data": "2026-11-27",
                        "DataReferencia": "2026",
                        "Mediana": 4.50,
                    },
                    {
                        "Indicador": "IPCA",
                        "Data": "2026-11-06",
                        "DataReferencia": "2026",
                        "Mediana": 4.40,
                    },
                    {
                        "Indicador": "Selic",
                        "Data": "2026-12-04",
                        "DataReferencia": "2026",
                        "Mediana": 13.75,
                    },
                    {
                        "Indicador": "Selic",
                        "Data": "2026-12-04",
                        "DataReferencia": "2027",
                        "Mediana": 12.25,
                    },
                ]
            },
        ),
        ("bcb_focus", "top5"): _DummyResponse(
            200,
            {
                "value": [
                    {
                        "Indicador": "IPCA",
                        "Data": "2026-12-04",
                        "DataReferencia": "2026",
                        "Mediana": 4.60,
                    }
                ]
            },
        ),
        ("bcb_focus", "selic_meetings"): _DummyResponse(
            200,
            {
                "value": [
                    {
                        "Data": "2026-12-04",
                        "Reuniao": "R2/2027",
                        "Mediana": 13.25,
                        "Media": 13.20,
                        "Minimo": 12.75,
                        "Maximo": 13.75,
                        "DesvioPadrao": 0.25,
                        "numeroRespondentes": 110,
                    },
                    {
                        "Data": "2026-12-04",
                        "Reuniao": "R1/2027",
                        "Mediana": 13.50,
                        "Media": 13.48,
                        "Minimo": 13.00,
                        "Maximo": 13.75,
                        "DesvioPadrao": 0.20,
                        "numeroRespondentes": 125,
                    },
                ]
            },
        ),
        ("bcb", "selic_432"): _DummyResponse(200, [{"data": "10/12/2026", "valor": "13.75"}]),
        ("bcb", "ipca_433_12m"): _DummyResponse(
            200, [{"data": "01/11/2026", "valor": "0.35"}] * 12
        ),
        ("nyfed", "effr"): _DummyResponse(
            200,
            {
                "refRates": [
                    {
                        "effectiveDate": "2026-12-10",
                        "percentRate": 4.14,
                        "targetRateFrom": 4.00,
                        "targetRateTo": 4.25,
                    }
                ]
            },
        ),
        ("yahoo", "^IRX"): _DummyResponse(
            200,
            {
                "chart": {
                    "result": [
                        {
                            "meta": {},
                            "indicators": {"quote": [{"close": [None, 4.12]}]},
                        }
                    ]
                }
            },
        ),
    }

    async def _fake_request(
        client: Any, url: str, *, provider: str, target: str, **kwargs: Any
    ) -> _DummyResponse | None:
        _ = client, url, kwargs
        calls.append(f"{provider}:{target}")
        if (provider, target) in fixtures:
            return fixtures[(provider, target)]
        if provider == "yahoo" and target.startswith("ZQ"):
            return _DummyResponse(
                200, {"chart": {"result": [{"meta": {"regularMarketPrice": 95.88}}]}}
            )
        if provider == "yahoo":
            return _DummyResponse(
                200, {"chart": {"result": [{"meta": {"regularMarketPrice": 4.25}}]}}
            )
        return None

    monkeypatch.setattr(macro_mod, "upstream_get", _fake_request)
    fake_portfolio = _FakePortfolioService(
        [
            {
                "asset_type": "Renda Fixa Pós-Fixada",
                "product": "CDB 100% CDI",
                "current_value": 100000.0,
            },
            {"asset_type": "Ação", "product": "ITUB4", "current_value": 50000.0},
            {"asset_type": "Ação", "product": "ZERO", "current_value": 0.0},
        ]
    )
    svc = MacroService(portfolio_service=cast(PortfolioService, fake_portfolio))

    res = asyncio.run(svc.get_macro_scenario(today=date(2026, 12, 12)))
    assert res["warnings"] == []
    assert res["kpis"]["selic_target"] == 13.75
    assert res["kpis"]["fed_funds_effective"] == 4.14
    assert res["kpis"]["rate_spread_br_us"] == 9.63
    assert res["focus"]["reference_date"] == "2026-12-04"
    assert res["copom"]["meeting_label"] == "R1/2027"
    assert len(res["copom"]["probabilities"]) >= 2
    assert len(res["fed"]["probabilities"]) >= 1
    assert len(res["fed"]["treasuries"]) == 4
    assert res["portfolio_exposure"]["total_equity"] == 150000.0
    sens = res["portfolio_exposure"]["selic_sensitivity"]
    assert sens["focus_year_2_selic"] == 12.25
    assert sens["annual_diff_focus_y2"] == -1500.0

    # Cached second call performs zero upstream fetches.
    first_count = len(calls)
    res_cached = asyncio.run(svc.get_macro_scenario(today=date(2026, 12, 12)))
    assert len(calls) == first_count
    assert res_cached["kpis"]["selic_target"] == 13.75

    # force_refresh=True bypasses both caches.
    asyncio.run(svc.get_macro_scenario(force_refresh=True, today=date(2026, 12, 12)))
    assert len(calls) > first_count


def test_macro_service_upstream_failures_and_controller(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify graceful degradation on upstream failures and macro_controller delegation."""
    clear_all_caches()

    fail_responses: dict[tuple[str, str], _DummyResponse | None] = {
        ("nyfed", "effr"): _DummyResponse(200, bad_json=True),
        ("yahoo", "^IRX"): _DummyResponse(200, {"chart": {"result": []}}),
        ("yahoo", "^FVX"): _DummyResponse(200, []),
        ("yahoo", "^TNX"): _DummyResponse(
            200, {"chart": {"result": [{"meta": {"regularMarketPrice": 4.50}}]}}
        ),
    }

    async def _failing_request(
        client: Any, url: str, *, provider: str, target: str, **kwargs: Any
    ) -> _DummyResponse | None:
        _ = client, url, kwargs
        return fail_responses.get((provider, target))

    monkeypatch.setattr(macro_mod, "upstream_get", _failing_request)
    svc = MacroService(portfolio_service=cast(PortfolioService, _FakePortfolioService([])))
    # Use a date beyond the calendar to also exercise empty upcoming meeting lists.
    res = asyncio.run(svc.get_macro_scenario(today=date(2030, 1, 1)))
    assert len(res["warnings"]) >= 3
    assert res["copom"]["probabilities"] == []
    assert res["fed"]["probabilities"] == []
    assert res["portfolio_exposure"]["selic_sensitivity"] is None

    # Exercise controller delegation directly.
    monkeypatch.setattr(macro_controller, "_macro_service", svc)
    body = asyncio.run(macro_controller.get_macro_scenario(force_refresh=True))
    assert "focus" in body
    assert "copom" in body
    assert "fed" in body
    assert "portfolio_exposure" in body

    # When BCB SGS is down (503) but Focus is up, Selic falls back to Focus reference rate.
    clear_all_caches()
    sgs_down_responses: dict[tuple[str, str], _DummyResponse | None] = {
        ("bcb_focus", "annual"): _DummyResponse(
            200,
            {
                "value": [
                    {
                        "Indicador": "Selic",
                        "Data": "2026-12-04",
                        "DataReferencia": "2026",
                        "Mediana": 13.75,
                    }
                ]
            },
        ),
        ("bcb_focus", "selic_meetings"): _DummyResponse(
            200,
            {
                "value": [
                    {
                        "Data": "2026-12-04",
                        "Reuniao": "R1/2027",
                        "Mediana": 13.75,
                        "Media": 13.74,
                        "Minimo": 13.0,
                        "Maximo": 14.0,
                        "DesvioPadrao": 0.08,
                        "numeroRespondentes": 139,
                    }
                ]
            },
        ),
    }

    async def _sgs_down(
        client: Any, url: str, *, provider: str, target: str, **kwargs: Any
    ) -> _DummyResponse | None:
        _ = client, url, kwargs
        return sgs_down_responses.get((provider, target))

    monkeypatch.setattr(macro_mod, "upstream_get", _sgs_down)
    res_fallback = asyncio.run(svc.get_macro_scenario(today=date(2026, 12, 12)))
    assert res_fallback["kpis"]["selic_target"] == 13.75
    assert len(res_fallback["copom"]["probabilities"]) >= 1
    assert any("BCB SGS" in w for w in res_fallback["warnings"])
