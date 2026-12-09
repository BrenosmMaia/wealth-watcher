"""End-to-end ASGI user journey tests across HTTP, controllers, services, and SQLite."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.conftest import SAMPLE_KINVO_TX_COUNT, AsgiClient, make_kinvo_xlsx_bytes
from wealth_watcher.core.config import FRONTEND_DIST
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

    # Reset restores sample transactions and clears overrides
    reset_resp = client.request("POST", "/api/import/reset-default")
    assert reset_resp.status_code == 200
    assert reset_resp.json()["inserted"] == SAMPLE_KINVO_TX_COUNT
    assert client.request("GET", "/api/transactions").json()["total"] == SAMPLE_KINVO_TX_COUNT


def test_e2e_security_hardening_boundaries(seeded_db: Path, inline_threadpool: None) -> None:
    """E2E: Verify path traversal, CSRF, DNS rebinding, CSV injection, and headers."""
    _ = seeded_db
    client = AsgiClient(create_app())

    # 1) DNS rebinding blocked on foreign Host header
    assert (
        client.request("GET", "/api/dashboard", headers={"host": "attacker.invalid"}).status_code
        == 400
    )

    # 2) CSRF blocked on multipart Kinvo upload & bodyless reset-default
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
    assert (
        client.request("POST", "/api/import/reset-default", include_csrf=False).status_code == 403
    )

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
