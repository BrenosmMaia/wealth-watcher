"""Unit tests for HTTP controllers, FastAPI app factory, lifespan, and SPA fallback."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException, UploadFile

from tests.conftest import (
    SAMPLE_KINVO_TX_COUNT,
    SAMPLE_OPEN_ASSETS_COUNT,
    AsgiClient,
    make_kinvo_xlsx_bytes,
    run_coro,
)
from wealth_watcher import main as main_module
from wealth_watcher.controllers import (
    dashboard_controller,
    import_controller,
    portfolio_controller,
    rebalance_controller,
    settings_controller,
    transaction_controller,
)
from wealth_watcher.models.schemas import (
    PriceOverridePayload,
    RebalanceSimulatePayload,
    RenameAssetPayload,
    SettingsPayload,
    TargetItem,
    TargetsPayload,
    TransactionPayload,
)
from wealth_watcher.services import importer_service

pytestmark = pytest.mark.unit


def test_all_controller_endpoints_and_http_errors(
    seeded_db: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    inline_threadpool: None,
) -> None:
    """Verify all 6 controllers handle happy paths and HTTP 400/404 translations."""
    assert dashboard_controller.health()["status"] == "ok"
    assert (
        dashboard_controller.get_dashboard()["summary"]["transactions_count"]
        == SAMPLE_KINVO_TX_COUNT
    )
    assert dashboard_controller.get_income_summary()["total_dividends"] > 0

    assert (
        len(portfolio_controller.get_positions(include_closed=False)["positions"])
        == SAMPLE_OPEN_ASSETS_COUNT
    )
    assert (
        portfolio_controller.get_position_detail(product="Bitcoin")["position"]["ticker"] == "BTC"
    )
    with pytest.raises(HTTPException) as exc_pos:
        portfolio_controller.get_position_detail(product="MISSING")
    assert exc_pos.value.status_code == 404

    assert (
        portfolio_controller.set_price_override(
            PriceOverridePayload(product="Bitcoin", price=450000.0)
        )["status"]
        == "updated"
    )
    assert portfolio_controller.delete_price_override(product="Bitcoin")["status"] == "deleted"

    async def _fake_sync() -> dict[str, Any]:
        return {"updated_count": 2, "failed_count": 0}

    monkeypatch.setattr(portfolio_controller._market_service, "sync_market_prices", _fake_sync)
    assert run_coro(portfolio_controller.trigger_price_sync())["updated_count"] == 2

    # Transactions controller CRUD + 404 + CSV export
    tx_created = transaction_controller.create_transaction(
        TransactionPayload(
            date="2026-12-05",
            product="VALE3 - VALE ON",
            asset_type="Ação",
            operation="Aplicação",
            institution="Nubank",
            unit_price=60.0,
            quantity=10,
        )
    )
    tx_id = int(tx_created["id"])
    assert transaction_controller.list_transactions(search="VALE3")["total"] == 1

    tx_updated = transaction_controller.update_transaction(
        tx_id,
        TransactionPayload(
            date="2026-12-05",
            product="VALE3 - VALE ON",
            asset_type="Ação",
            operation="Aplicação",
            institution="Nubank",
            unit_price=62.0,
            quantity=10,
        ),
    )
    assert tx_updated["unit_price"] == 62.0

    with pytest.raises(HTTPException) as exc_upd:
        transaction_controller.update_transaction(
            999999,
            TransactionPayload(
                date="2026-12-05",
                product="VALE3",
                asset_type="Ação",
                operation="Aplicação",
                institution="Nubank",
            ),
        )
    assert exc_upd.value.status_code == 404

    csv_resp = transaction_controller.export_transactions_csv()
    assert csv_resp.media_type == "text/csv; charset=utf-8"

    assert transaction_controller.delete_transaction(tx_id)["status"] == "deleted"
    with pytest.raises(HTTPException) as exc_del:
        transaction_controller.delete_transaction(tx_id)
    assert exc_del.value.status_code == 404

    # Rebalance & Settings controllers
    assert rebalance_controller.get_rebalance(new_deposit=1000.0)["new_deposit"] == 1000.0
    assert (
        rebalance_controller.simulate_rebalance(RebalanceSimulatePayload(new_deposit=2000.0))[
            "new_deposit"
        ]
        == 2000.0
    )
    assert (
        rebalance_controller.save_rebalance_targets(
            TargetsPayload(targets=[TargetItem(asset_type="Criptomoeda", target_pct=100.0)])
        )["target_sum"]
        == 100.0
    )
    assert settings_controller.read_settings()["settings"]["cdi_annual"] == "14.15"
    assert (
        settings_controller.write_settings(SettingsPayload(cdi_annual=13.5))["settings"][
            "cdi_annual"
        ]
        == "13.50"
    )

    # Import controller valid & error cases
    good_xlsx = make_kinvo_xlsx_bytes(
        [
            [
                "04/12/2026",
                "Bitcoin",
                "Criptomoeda",
                "Aplicação",
                "BINANCE",
                "",
                310000,
                0.001,
                0,
                0,
                310,
            ]
        ]
    )
    upload_ok = UploadFile(filename="novo.xlsx", file=io.BytesIO(good_xlsx))
    assert run_coro(import_controller.import_kinvo_file(upload_ok, mode="merge"))["inserted"] == 1

    upload_bad = UploadFile(filename="bad.txt", file=io.BytesIO(b"nope"))
    with pytest.raises(HTTPException) as exc_imp:
        run_coro(import_controller.import_kinvo_file(upload_bad, mode="merge"))
    assert exc_imp.value.status_code == 400

    assert import_controller.reset_to_default_spreadsheet()["inserted"] == SAMPLE_KINVO_TX_COUNT

    monkeypatch.setattr(importer_service, "BASE_DIR", tmp_path)
    with pytest.raises(HTTPException) as exc_reset:
        import_controller.reset_to_default_spreadsheet()
    assert exc_reset.value.status_code == 404


def test_import_spreadsheet_controller_endpoints(seeded_db: Path, inline_threadpool: None) -> None:
    """Verify unified /api/import/spreadsheet controller success and structured errors."""
    _ = (seeded_db, inline_threadpool)
    ww_csv = (
        b"Data,Ativo,Tipo,Operacao,Quantidade,Preco Unitario,Instituicao\n"
        b"15/03/2026,VALE3,Acao,Compra,10,60.0,Banco Inter\n"
    )
    upload_ww_ok = UploadFile(filename="ww.csv", file=io.BytesIO(ww_csv))
    res_ww = run_coro(
        import_controller.import_spreadsheet_file(
            upload_ww_ok, template="wealth_watcher", mode="merge"
        )
    )
    assert res_ww["inserted"] == 1

    upload_ww_err = UploadFile(
        filename="ww_bad.csv", file=io.BytesIO(b"Data,Ativo\n15/03/2026,X\n")
    )
    with pytest.raises(HTTPException) as exc_ww_struct:
        run_coro(
            import_controller.import_spreadsheet_file(
                upload_ww_err, template="wealth_watcher", mode="merge"
            )
        )
    assert exc_ww_struct.value.status_code == 400
    assert isinstance(exc_ww_struct.value.detail, dict)
    assert "errors" in exc_ww_struct.value.detail

    upload_ww_plain = UploadFile(filename="ww.txt", file=io.BytesIO(b"nope"))
    with pytest.raises(HTTPException) as exc_ww_plain:
        run_coro(
            import_controller.import_spreadsheet_file(
                upload_ww_plain, template="wealth_watcher", mode="merge"
            )
        )
    assert exc_ww_plain.value.status_code == 400
    assert isinstance(exc_ww_plain.value.detail, str)


def test_rename_position_controller_endpoints(seeded_db: Path) -> None:
    """Verify PUT /api/positions/rename success, 404, and 400 responses."""
    _ = seeded_db
    with pytest.raises(HTTPException) as exc_nf:
        portfolio_controller.rename_position(
            RenameAssetPayload(product="Nao Existe", new_name="Novo Nome")
        )
    assert exc_nf.value.status_code == 404

    with pytest.raises(HTTPException) as exc_blk:
        portfolio_controller.rename_position(
            RenameAssetPayload(product="Bitcoin", new_name="Meu BTC")
        )
    assert exc_blk.value.status_code == 400

    res = portfolio_controller.rename_position(
        RenameAssetPayload(
            product="RDB NUBANK (120% do CDI)",
            new_name="Caixinha Nubank (120% do CDI)",
        )
    )
    assert res["product"] == "Caixinha Nubank (120% do CDI)"
    assert res["updated_transactions"] >= 1


def test_controller_input_validation_and_upload_limit(
    seeded_db: Path,
    monkeypatch: pytest.MonkeyPatch,
    inline_threadpool: None,
) -> None:
    """Verify HTTP 400 invalid date translation and HTTP 413 upload size enforcement."""
    _ = seeded_db, inline_threadpool
    with pytest.raises(HTTPException) as exc_create_bad:
        transaction_controller.create_transaction(
            TransactionPayload(
                date="9999-99-99",
                product="VALE3",
                asset_type="Ação",
                operation="Aplicação",
                institution="Nubank",
            )
        )
    assert exc_create_bad.value.status_code == 400

    with pytest.raises(HTTPException) as exc_upd_bad:
        transaction_controller.update_transaction(
            1,
            TransactionPayload(
                date="2025-02-31",
                product="VALE3",
                asset_type="Ação",
                operation="Aplicação",
                institution="Nubank",
            ),
        )
    assert exc_upd_bad.value.status_code == 400

    monkeypatch.setattr(import_controller, "MAX_UPLOAD_BYTES", 16)
    upload_big = UploadFile(filename="big.xlsx", file=io.BytesIO(b"x" * 64))
    with pytest.raises(HTTPException) as exc_big:
        run_coro(import_controller.import_kinvo_file(upload_big, mode="merge"))
    assert exc_big.value.status_code == 413


def test_create_app_lifespan_and_spa_serving(
    isolated_db: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    inline_threadpool: None,
) -> None:
    """Verify lifespan auto-seeding and SPA serving with and without compiled frontend."""
    _ = isolated_db
    # 1) With fake dist folder containing assets + index.html + robots.txt
    fake_dist = tmp_path / "dist"
    (fake_dist / "assets").mkdir(parents=True)
    (fake_dist / "index.html").write_text(
        "<html><body>Wealth Watcher</body></html>", encoding="utf-8"
    )
    (fake_dist / "robots.txt").write_text("User-agent: *", encoding="utf-8")
    monkeypatch.setattr(main_module, "FRONTEND_DIST", fake_dist)

    app_with_dist = main_module.create_app()
    client = AsgiClient(app_with_dist)
    events = client.run_lifespan()
    assert any(e["type"] == "lifespan.startup.complete" for e in events)
    assert any(e["type"] == "lifespan.shutdown.complete" for e in events)

    # Also verify lifespan when auto-seeding is disabled
    monkeypatch.setenv("WEALTH_WATCHER_AUTO_SEED", "false")
    events_no_seed = client.run_lifespan()
    assert any(e["type"] == "lifespan.startup.complete" for e in events_no_seed)
    monkeypatch.delenv("WEALTH_WATCHER_AUTO_SEED", raising=False)

    assert client.request("GET", "/").status_code == 200
    assert "Wealth Watcher" in client.request("GET", "/positions").text
    assert client.request("GET", "/robots.txt").text == "User-agent: *"
    assert client.request("GET", "/api/does-not-exist").status_code == 404

    # 2) Without compiled frontend dist -> JSON status fallback
    monkeypatch.setattr(main_module, "FRONTEND_DIST", tmp_path / "missing_dist")
    app_no_dist = main_module.create_app()
    no_dist_client = AsgiClient(app_no_dist)
    fallback = no_dist_client.request("GET", "/")
    assert fallback.status_code == 200
    assert "Wealth Watcher API rodando" in fallback.json()["message"]


def test_create_app_rejects_cross_origin_browser_access(
    isolated_db: Path, inline_threadpool: None
) -> None:
    """Verify the API never grants CORS access to foreign origins (no wildcard CORS)."""
    _ = isolated_db
    client = AsgiClient(main_module.create_app())
    evil_origin = {"origin": "https://evil.example.com"}

    simple = client.request("GET", "/api/health", headers=evil_origin)
    assert simple.status_code == 200
    assert "access-control-allow-origin" not in simple.headers
    assert "access-control-allow-credentials" not in simple.headers

    preflight = client.request(
        "OPTIONS",
        "/api/transactions",
        headers={
            **evil_origin,
            "access-control-request-method": "DELETE",
            "access-control-request-headers": "content-type",
        },
    )
    assert preflight.status_code == 405
    assert "access-control-allow-origin" not in preflight.headers
    assert "access-control-allow-methods" not in preflight.headers


def test_security_path_traversal_csrf_host_auth_and_headers(
    seeded_db: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    inline_threadpool: None,
) -> None:
    """Verify path traversal blocking, CSRF checks, Host validation, bearer auth, and headers."""
    _ = seeded_db
    secret_file = tmp_path / "secret.txt"
    secret_file.write_text("TOP_SECRET", encoding="utf-8")

    fake_dist = tmp_path / "dist"
    fake_dist.mkdir()
    (fake_dist / "index.html").write_text("<html><body>App</body></html>", encoding="utf-8")
    monkeypatch.setattr(main_module, "FRONTEND_DIST", fake_dist)

    # 1) Path traversal vectors blocked by _resolve_dist_file and HTTP route
    assert main_module._resolve_dist_file(fake_dist, "bad\x00file") == (None, True)
    assert main_module._resolve_dist_file(fake_dist, "/etc/passwd") == (None, True)
    assert main_module._resolve_dist_file(fake_dist, "../secret.txt") == (None, True)
    assert main_module._resolve_dist_file(fake_dist, "C:/Windows/win.ini") == (None, True)

    # Symlink / resolved-outside-root guard (platform-independent simulation)
    orig_resolve = Path.resolve

    def _fake_resolve(self: Path, strict: bool = False) -> Path:
        if self.name == "escape.txt":
            return secret_file.resolve()
        return orig_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", _fake_resolve)
    assert main_module._resolve_dist_file(fake_dist, "escape.txt") == (None, True)
    monkeypatch.setattr(Path, "resolve", orig_resolve)

    # OS-level path errors (e.g. ENAMETOOLONG on Linux) return (None, False) cleanly
    orig_is_file = Path.is_file

    def _raising_is_file(self: Path) -> bool:
        if self.name == "too_long_name":
            raise OSError("File name too long")
        return orig_is_file(self)

    monkeypatch.setattr(Path, "is_file", _raising_is_file)
    assert main_module._resolve_dist_file(fake_dist, "too_long_name") == (None, False)
    monkeypatch.setattr(Path, "is_file", orig_is_file)

    client = AsgiClient(main_module.create_app())

    # HTTP path traversal attempts return 404 and never leak external files
    for bad_path in ("//secret.txt", "/../secret.txt", "/%2e%2e/secret.txt", "//api/health"):
        resp = client.request("GET", bad_path)
        assert resp.status_code == 404
        assert "TOP_SECRET" not in resp.text

    # 2) Security headers present & OpenAPI docs disabled by default
    health = client.request("GET", "/api/health")
    assert health.status_code == 200
    assert health.headers["x-content-type-options"] == "nosniff"
    assert health.headers["x-frame-options"] == "DENY"
    assert health.headers["referrer-policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in health.headers["content-security-policy"]
    assert "camera=()" in health.headers["permissions-policy"]
    # OpenAPI JSON is not served when docs are disabled
    assert client.request("GET", "/openapi.json").text.startswith("<html>")

    # 3) DNS rebinding blocked via TrustedHostMiddleware
    bad_host = client.request("GET", "/api/health", headers={"host": "evil.example.com"})
    assert bad_host.status_code == 400

    # 4) CSRF protection blocks cross-site and headerless mutating POSTs (multipart & bodyless)
    cross_site_reset = client.request(
        "POST",
        "/api/import/reset-default",
        headers={"sec-fetch-site": "cross-site", "origin": "https://evil.example.com"},
    )
    assert cross_site_reset.status_code == 403

    bad_origin_post = client.request(
        "POST",
        "/api/import/reset-default",
        headers={"origin": "https://evil.example.com"},
    )
    assert bad_origin_post.status_code == 403

    headerless_post = client.request(
        "POST",
        "/api/import/reset-default",
        include_csrf=False,
    )
    assert headerless_post.status_code == 403

    same_origin_post = client.request(
        "POST",
        "/api/import/reset-default",
        headers={
            "sec-fetch-site": "same-origin",
            "origin": "http://127.0.0.1:8000",
        },
    )
    assert same_origin_post.status_code == 200


def test_security_optional_bearer_token_auth(
    seeded_db: Path,
    monkeypatch: pytest.MonkeyPatch,
    inline_threadpool: None,
) -> None:
    """Verify WEALTH_WATCHER_API_TOKEN protects API routes while leaving /api/health open."""
    _ = seeded_db, inline_threadpool
    monkeypatch.setenv("WEALTH_WATCHER_API_TOKEN", "test-secret-token")
    authed_client = AsgiClient(main_module.create_app())
    assert authed_client.request("GET", "/api/health").status_code == 200

    no_tok = authed_client.request("GET", "/api/dashboard")
    assert no_tok.status_code == 401
    assert no_tok.headers["www-authenticate"] == "Bearer"

    bad_tok = authed_client.request(
        "GET", "/api/dashboard", headers={"authorization": "Bearer wrong"}
    )
    assert bad_tok.status_code == 401

    ok_tok = authed_client.request(
        "GET", "/api/dashboard", headers={"authorization": "Bearer test-secret-token"}
    )
    assert ok_tok.status_code == 200
