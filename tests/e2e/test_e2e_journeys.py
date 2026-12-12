"""End-to-end ASGI user journey tests across HTTP, controllers, services, and SQLite."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import AsgiClient, derive_client_vault_material, make_kinvo_xlsx_bytes
from wealth_watcher.core.config import FRONTEND_DIST
from wealth_watcher.core.crypto import b64encode
from wealth_watcher.main import create_app
from wealth_watcher.services import market_service

pytestmark = pytest.mark.e2e


class _FakeHttpResp:
    def __init__(self, status_code: int, payload: Any) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> Any:
        return self._payload


class _FakeHttpClient:
    def __init__(self, handler: Any) -> None:
        self._handler = handler

    async def __aenter__(self) -> _FakeHttpClient:
        return self

    async def __aexit__(self, *_args: object) -> None:
        return None

    async def get(self, url: str, **_kwargs: Any) -> _FakeHttpResp:
        return self._handler(url)


def test_e2e_cold_start_onboarding_and_spa_assets(
    isolated_db: str,
    inline_threadpool: None,
) -> None:
    """E2E: Fresh boot serves health, Guest Mode dummy portfolio, and built SPA."""
    _ = isolated_db
    app = create_app()
    client = AsgiClient(app, auto_cookie=False)

    lifespan_events = client.run_lifespan()
    assert any(e["type"] == "lifespan.startup.complete" for e in lifespan_events)

    health = client.request("GET", "/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    # Unauthenticated dashboard returns 401; Guest Mode opens dummy portfolio
    assert client.request("GET", "/api/dashboard").status_code == 401
    guest = client.request("POST", "/api/auth/guest")
    assert guest.status_code == 200
    assert guest.json()["is_guest"] is True

    dash = client.request("GET", "/api/dashboard")
    assert dash.status_code == 200
    body = dash.json()
    assert body["summary"]["transactions_count"] >= 8
    assert body["summary"]["total_equity"] > 50000
    assert len(body["evolution"]) >= 6

    # Compiled JS frontend SPA is served at "/" and unknown API routes return 404
    if (FRONTEND_DIST / "index.html").exists():
        index_resp = client.request("GET", "/")
        assert index_resp.status_code == 200
        assert "Wealth Watcher" in index_resp.text
        assets = list((FRONTEND_DIST / "assets").glob("*.js"))
        assert assets
        js_resp = client.request("GET", f"/assets/{assets[0].name}")
        assert js_resp.status_code == 200

    assert client.request("GET", "/api/nonexistent").status_code == 404


def test_e2e_investor_crud_quote_override_rebalance_and_csv(
    seeded_db: Path, inline_threadpool: None
) -> None:
    """E2E: Create tx -> edit quote -> inspect x-ray -> rebalance -> export CSV -> delete."""
    client = AsgiClient(create_app())

    baseline_equity = client.request("GET", "/api/dashboard").json()["summary"]["total_equity"]

    # 1) Create a new position via HTTP POST
    create_resp = client.request(
        "POST",
        "/api/transactions",
        json_body={
            "date": "2026-12-05",
            "product": "WEGE3 - WEG ON",
            "asset_type": "Ação",
            "operation": "Aplicação",
            "institution": "Nubank",
            "unit_price": 50.0,
            "quantity": 100,
            "cost": 0.0,
            "notes": "Aporte E2E",
        },
    )
    assert create_resp.status_code == 201
    tx_id = create_resp.json()["id"]

    # 2) Override quote via HTTP PUT and inspect Asset X-Ray detail
    price_resp = client.request(
        "PUT",
        "/api/prices",
        json_body={"product": "WEGE3 - WEG ON", "price": 56.0},
    )
    assert price_resp.status_code == 200

    detail_resp = client.request(
        "GET",
        "/api/positions/detail",
        params={"product": "WEGE3 - WEG ON"},
    )
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert abs(detail["position"]["unrealized_pnl"] - 600.0) < 0.01
    assert detail["position"]["price_source"] == "manual"

    # 3) Simulate rebalancing deposit via HTTP POST
    sim_resp = client.request(
        "POST",
        "/api/rebalance/simulate",
        json_body={"new_deposit": 5000.0},
    )
    assert sim_resp.status_code == 200
    sim = sim_resp.json()
    assert abs(sum(item["suggested_deposit"] for item in sim["items"]) - 5000.0) < 0.1

    # 4) Export CSV via HTTP GET and confirm transaction appears
    csv_resp = client.request("GET", "/api/transactions/export")
    assert csv_resp.status_code == 200
    assert "WEGE3 - WEG ON" in csv_resp.content.decode("utf-8-sig")

    # 5) Clean up override + transaction and confirm exact baseline equity returns
    assert (
        client.request("DELETE", "/api/prices", params={"product": "WEGE3 - WEG ON"}).status_code
        == 200
    )
    assert client.request("DELETE", f"/api/transactions/{tx_id}").status_code == 200
    final_equity = client.request("GET", "/api/dashboard").json()["summary"]["total_equity"]
    assert abs(final_equity - baseline_equity) < 0.01


def test_e2e_kinvo_upload_market_sync_and_reset(
    seeded_db: Path, monkeypatch: pytest.MonkeyPatch, inline_threadpool: None
) -> None:
    """E2E: Multipart Kinvo upload -> deduplication -> market sync -> reset baseline."""
    client = AsgiClient(create_app())

    xlsx_bytes = make_kinvo_xlsx_bytes(
        [
            [
                "05/12/2026",
                "Bitcoin",
                "Criptomoeda",
                "Aplicação",
                "BINANCE",
                "",
                350000.0,
                0.01,
                0.0,
                0.0,
                3500.0,
            ]
        ]
    )

    first_upload = client.post_multipart(
        "/api/import/kinvo",
        file_field="file",
        filename="extrato-novo.xlsx",
        file_bytes=xlsx_bytes,
        fields={"mode": "merge"},
    )
    assert first_upload.status_code == 200
    assert first_upload.json()["inserted"] == 1

    second_upload = client.post_multipart(
        "/api/import/kinvo",
        file_field="file",
        filename="extrato-novo.xlsx",
        file_bytes=xlsx_bytes,
        fields={"mode": "merge"},
    )
    assert second_upload.status_code == 200
    assert second_upload.json()["inserted"] == 0
    assert second_upload.json()["skipped"] == 1

    # Pin Bitcoin manually, then trigger live market sync
    assert (
        client.request(
            "PUT",
            "/api/prices",
            json_body={"product": "Bitcoin", "price": 400000.0},
        ).status_code
        == 200
    )

    def _mock_market(url: str) -> _FakeHttpResp:
        if "bcb.gov.br" in url:
            return _FakeHttpResp(200, [{"valor": "14.50"}])
        if "awesomeapi" in url:
            return _FakeHttpResp(200, {"USDBRL": {"bid": "5.85"}})
        if "coingecko" in url:
            return _FakeHttpResp(200, {"bitcoin": {"brl": 520000.0}, "ethereum": {"brl": 21000.0}})
        if "OBTC3.SA" in url:
            return _FakeHttpResp(
                200, {"chart": {"result": [{"meta": {"regularMarketPrice": 12.0}}]}}
            )
        return _FakeHttpResp(404, {})

    monkeypatch.setattr(market_service.httpx, "AsyncClient", lambda: _FakeHttpClient(_mock_market))

    sync_resp = client.request("POST", "/api/prices/sync")
    assert sync_resp.status_code == 200
    assert sync_resp.json()["updated_count"] >= 3

    # Manual Bitcoin override is preserved while Ethereum received live market price
    btc = client.request("GET", "/api/positions/detail", params={"product": "Bitcoin"}).json()
    eth = client.request("GET", "/api/positions/detail", params={"product": "Ethereum"}).json()
    assert btc["position"]["current_price"] == 400000.0
    assert btc["position"]["price_source"] == "manual"
    assert eth["position"]["current_price"] == 21000.0
    assert eth["position"]["price_source"] == "market"


def test_e2e_security_hardening_boundaries(seeded_db: Path, inline_threadpool: None) -> None:
    """E2E: Verify path traversal, CSRF, DNS rebinding, CSV injection, and headers."""
    _ = seeded_db
    client = AsgiClient(create_app())

    # 1) DNS rebinding blocked on foreign Host header
    assert (
        client.request("GET", "/api/dashboard", headers={"host": "attacker.invalid"}).status_code
        == 400
    )

    # 2) CSRF blocked on multipart Kinvo upload & bodyless POST endpoint
    xlsx_bytes = make_kinvo_xlsx_bytes(
        [["05/12/2026", "Bitcoin", "Criptomoeda", "Aplicação", "BINANCE", "", 1, 1, 0, 0, 1]]
    )
    csrf_upload = client.post_multipart(
        "/api/import/kinvo",
        file_field="file",
        filename="evil.xlsx",
        file_bytes=xlsx_bytes,
        fields={"mode": "replace"},
        headers={"origin": "https://evil.example.com", "sec-fetch-site": "cross-site"},
        include_csrf=False,
    )
    assert csrf_upload.status_code == 403
    assert client.request("POST", "/api/auth/logout", include_csrf=False).status_code == 403

    # 3) Path traversal never reads files outside web/dist
    assert client.request("GET", "//etc/passwd").status_code == 404
    assert client.request("GET", "/../../pyproject.toml").status_code == 404

    # 4) CSV export neutralizes spreadsheet formulas
    create_resp = client.request(
        "POST",
        "/api/transactions",
        json_body={
            "date": "2026-12-05",
            "product": "=SUM(1,1)",
            "asset_type": "Ação",
            "operation": "Aplicação",
            "institution": "Nubank",
            "unit_price": 10.0,
            "quantity": 1,
            "notes": "@HYPERLINK",
        },
    )
    assert create_resp.status_code == 201
    csv_resp = client.request("GET", "/api/transactions/export")
    assert csv_resp.status_code == 200
    assert csv_resp.headers["x-content-type-options"] == "nosniff"
    csv_text = csv_resp.content.decode("utf-8-sig")
    assert ";'=SUM(1,1);" in csv_text
    assert ";'@HYPERLINK" in csv_text
    # 5) Transaction IDs outside signed 64-bit SQLite integer bounds fail cleanly with 422
    assert client.request("DELETE", "/api/transactions/99999999999999999999999").status_code == 422


@pytest.mark.e2e
def test_e2e_simulator_journey(
    isolated_db: Path,
    inline_threadpool: None,
) -> None:
    """End-to-end journey for simulating historical single-asset returns over HTTP."""
    _ = (isolated_db, inline_threadpool)
    app = create_app()
    client = AsgiClient(app)

    assert client.request("POST", "/api/auth/guest").status_code == 200

    sim_resp = client.request(
        "POST",
        "/api/simulator/simulate",
        json_body={
            "items": [
                {
                    "id": "e2e-cdb",
                    "asset_kind": "Renda Fixa",
                    "purchase_date": "2026-01-02",
                    "invested_amount": 1000.0,
                    "fixed_instrument": "CDB",
                    "fixed_indexer": "PRE",
                    "fixed_rate": 12.0,
                }
            ],
            "include_cdi": False,
            "include_ibov": False,
        },
    )
    assert sim_resp.status_code == 200
    body = sim_resp.json()
    assert len(body["items"]) == 1
    assert body["items"][0]["label"] == "CDB 12% a.a."
    assert body["items"][0]["final_value"] > 1000.0
    assert len(body["items"][0]["points"]) >= 2

    bad_resp = client.request(
        "POST",
        "/api/simulator/simulate",
        json_body={
            "items": [
                {
                    "id": "e2e-bad",
                    "asset_kind": "Fundo",
                    "purchase_date": "2026-01-02",
                    "invested_amount": 1000.0,
                }
            ]
        },
    )
    assert bad_resp.status_code == 400

    # Asset daily return history for a seeded guest fixed-income position + 404 for unknown
    positions = client.request("GET", "/api/positions").json()["positions"]
    fixed_pos = next(p for p in positions if "Renda Fixa" in p["asset_type"])
    hist_resp = client.request(
        "GET", "/api/simulator/asset-history", params={"product": fixed_pos["product"]}
    )
    assert hist_resp.status_code == 200
    assert hist_resp.json()["source"] == "curve"
    assert len(hist_resp.json()["points"]) >= 2

    missing_hist = client.request(
        "GET", "/api/simulator/asset-history", params={"product": "DOES_NOT_EXIST"}
    )
    assert missing_hist.status_code == 404

    # Native B3 spreadsheet upload via POST /api/import/spreadsheet (template="b3")
    b3_xlsx = make_kinvo_xlsx_bytes(
        [
            [
                "Data do Negócio",
                "Tipo de Movimentação",
                "Mercado",
                "Prazo/Vencimento",
                "Instituição",
                "Código de Negociação",
                "Quantidade",
                "Preço",
                "Valor",
            ],
            [
                "15/03/2026",
                "Compra",
                "Mercado Fracionário",
                "-",
                "INTER DTVM LTDA",
                "WEGE3F",
                10,
                50.0,
                500.0,
            ],
        ],
        include_header=False,
    )
    b3_resp = client.post_multipart(
        "/api/import/spreadsheet",
        file_field="file",
        filename="negociacao-b3.xlsx",
        file_bytes=b3_xlsx,
        fields={"template": "b3", "mode": "merge"},
    )
    assert b3_resp.status_code == 200
    assert b3_resp.json()["template"] == "b3"
    assert b3_resp.json()["b3_format"] == "negociacao"
    assert b3_resp.json()["inserted"] == 1


@pytest.mark.e2e
def test_e2e_multi_user_zero_knowledge_vault_isolation_and_csv_roundtrip(
    isolated_db: Path,
    inline_threadpool: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """E2E: Two registered users have isolated encrypted vaults and can port data via CSV."""
    _ = (isolated_db, inline_threadpool)
    monkeypatch.setenv("WEALTH_WATCHER_ADMIN_EMAIL", "alice@example.com")
    app = create_app()

    alice = AsgiClient(app, auto_cookie=False)
    bob = AsgiClient(app, auto_cookie=False)

    # 1) Alice (admin) registers with client-derived v2 keys, creates invite, and imports B3
    alice_mat, alice_dek, _ = derive_client_vault_material("AlicePassword123!")
    alice_vault_hdr = {"x-vault-key": b64encode(alice_dek)}
    reg_alice = alice.request(
        "POST",
        "/api/auth/register",
        json_body={"email": "alice@example.com", "name": "Alice", **alice_mat},
        headers=alice_vault_hdr,
    )
    assert reg_alice.status_code == 200
    alice.default_headers["x-vault-key"] = b64encode(alice_dek)

    invite_resp = alice.request(
        "POST", "/api/auth/invites", json_body={"max_uses": 1, "note": "Bob"}
    )
    assert invite_resp.status_code == 200
    invite_code = invite_resp.json()["code"]

    b3_xlsx = make_kinvo_xlsx_bytes(
        [
            [
                "Entrada/Saída",
                "Data",
                "Movimentação",
                "Produto",
                "Instituição",
                "Quantidade",
                "Preço unitário",
                "Valor da Operação",
            ],
            [
                "Credito",
                "10/02/2026",
                "Transferência - Liquidação",
                "BOVA11 - ISHARES IBOVESPA FDO DE INDICE",
                "INTER DTVM LTDA",
                10,
                125.0,
                1250.0,
            ],
        ],
        include_header=False,
    )
    upload = alice.post_multipart(
        "/api/import/spreadsheet",
        file_field="file",
        filename="movimentacao.xlsx",
        file_bytes=b3_xlsx,
        fields={"template": "b3", "mode": "merge"},
        headers=alice_vault_hdr,
    )
    assert upload.status_code == 200
    assert upload.json()["inserted"] == 1

    alice_dash = alice.request("GET", "/api/dashboard").json()
    assert alice_dash["summary"]["open_assets_count"] == 1
    assert alice_dash["positions"][0]["asset_subcategory"] == "ETF BR"

    exported_csv = alice.request("GET", "/api/transactions/export")
    assert exported_csv.status_code == 200

    # 2) Bob registers with Alice's invite and sees zero of Alice's data (Zero-Knowledge isolation)
    bob_mat, bob_dek, _ = derive_client_vault_material("BobPassword123!")
    bob_vault_hdr = {"x-vault-key": b64encode(bob_dek)}
    reg_bob = bob.request(
        "POST",
        "/api/auth/register",
        json_body={
            "email": "bob@example.com",
            "name": "Bob",
            "invite_code": invite_code,
            **bob_mat,
        },
        headers=bob_vault_hdr,
    )
    assert reg_bob.status_code == 200
    bob.default_headers["x-vault-key"] = b64encode(bob_dek)
    bob_empty = bob.request("GET", "/api/dashboard").json()
    assert bob_empty["summary"]["open_assets_count"] == 0
    assert bob_empty["summary"]["transactions_count"] == 0

    # 3) Bob imports Alice's exported Wealth Watcher CSV and reproduces exact totals
    bob_import = bob.post_multipart(
        "/api/import/spreadsheet",
        file_field="file",
        filename="backup.csv",
        file_bytes=exported_csv.content,
        fields={"template": "wealth_watcher", "mode": "replace"},
        headers=bob_vault_hdr,
    )
    assert bob_import.status_code == 200
    assert bob_import.json()["inserted"] == 1
    bob_dash = bob.request("GET", "/api/dashboard").json()
    assert bob_dash["summary"]["total_cost_basis"] == pytest.approx(
        alice_dash["summary"]["total_cost_basis"]
    )


@pytest.mark.e2e
def test_e2e_performance_periods_and_custom_range_journey(
    isolated_db: Path,
    inline_threadpool: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """E2E: Guest queries performance across preset (36m/24m/12m/ytd/6m) and custom ranges."""
    _ = (isolated_db, inline_threadpool)
    monkeypatch.setattr(
        "wealth_watcher.services.performance_service._fetch_yahoo_monthly_returns",
        lambda *_a, **_kw: _async_empty_dict(),
    )
    client = AsgiClient(create_app())
    assert client.request("POST", "/api/auth/guest").status_code == 200

    for period in ("all", "36m", "24m", "12m", "ytd", "6m"):
        resp = client.request("GET", "/api/performance", params={"period": period})
        assert resp.status_code == 200
        assert resp.json()["period"] == period
        assert resp.json()["months_count"] >= 1

    custom = client.request(
        "GET",
        "/api/performance",
        params={"period": "custom", "date_from": "2025-01", "date_to": "2025-06"},
    )
    assert custom.status_code == 200
    assert custom.json()["period"] == "custom"
    assert all("2025-01" <= pt["month"] <= "2025-06" for pt in custom.json()["series"])

    bad_period = client.request("GET", "/api/performance", params={"period": "99y"})
    assert bad_period.status_code == 422


async def _async_empty_dict() -> dict[str, float]:
    return {}


@pytest.mark.e2e
def test_e2e_portfolio_simulator_simplified_and_complete_journey(
    isolated_db: Path,
    inline_threadpool: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """E2E: Guest runs simplified (%) DCA and complete (Buy/Sell) portfolio simulations."""
    _ = (isolated_db, inline_threadpool)

    async def _sample_bcb(*_args: object, **_kwargs: object) -> list[tuple[date, float]]:
        return [(date(2025, 1, 2), 0.05), (date(2025, 6, 2), 0.05)]

    monkeypatch.setattr(
        "wealth_watcher.services.simulator_service._fetch_bcb_series",
        _sample_bcb,
    )
    client = AsgiClient(create_app())
    assert client.request("POST", "/api/auth/guest").status_code == 200

    # 1. Simplified mode (%) with monthly DCA + CDI benchmark
    simp = client.request(
        "POST",
        "/api/simulator/portfolio",
        json_body={
            "mode": "simplified",
            "start_date": "2025-01-02",
            "initial_amount": 10000.0,
            "monthly_contribution": 500.0,
            "allocations": [
                {
                    "id": "a1",
                    "asset_kind": "Renda Fixa",
                    "weight_pct": 60.0,
                    "fixed_instrument": "CDB",
                    "fixed_indexer": "CDI",
                    "fixed_rate": 110.0,
                },
                {
                    "id": "a2",
                    "asset_kind": "Tesouro Direto",
                    "weight_pct": 40.0,
                    "treasury_bond": "Tesouro Prefixado",
                    "fixed_rate": 13.0,
                },
            ],
            "include_cdi": True,
            "include_ibov": False,
        },
    )
    assert simp.status_code == 200
    simp_body = simp.json()
    assert simp_body["mode"] == "simplified"
    assert simp_body["summary"]["total_invested"] > 10000.0
    assert simp_body["summary"]["final_value"] > simp_body["summary"]["total_invested"]
    assert len(simp_body["assets"]) == 2
    assert len(simp_body["benchmarks"]["cdi"]) >= 2

    # 2. Complete spreadsheet mode (Compra + Venda)
    comp = client.request(
        "POST",
        "/api/simulator/portfolio",
        json_body={
            "mode": "complete",
            "transactions": [
                {
                    "id": "t1",
                    "date": "2025-01-02",
                    "operation": "Compra",
                    "amount": 6000.0,
                    "asset_kind": "Renda Fixa",
                    "fixed_instrument": "CDB",
                    "fixed_indexer": "PRE",
                    "fixed_rate": 12.0,
                },
                {
                    "id": "t2",
                    "date": "2025-06-02",
                    "operation": "Venda",
                    "amount": 2000.0,
                    "asset_kind": "Renda Fixa",
                    "fixed_instrument": "CDB",
                    "fixed_indexer": "PRE",
                    "fixed_rate": 12.0,
                },
            ],
            "include_cdi": False,
            "include_ibov": False,
        },
    )
    assert comp.status_code == 200
    comp_body = comp.json()
    assert comp_body["mode"] == "complete"
    assert comp_body["summary"]["final_value"] > 0
    assert len(comp_body["assets"]) == 1
