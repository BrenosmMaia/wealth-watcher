"""Unit tests for core config, PostgreSQL setup, and repositories."""

from __future__ import annotations

import pytest

from wealth_watcher.core.config import (
    DEFAULT_DATABASE_URL,
    get_admin_email,
    get_allowed_hosts,
    get_database_url,
    get_google_oauth_config,
    get_session_secret,
    is_cookie_secure,
    is_docs_enabled,
    is_production_mode,
    is_trusted_proxy,
    normalize_database_url,
)
from wealth_watcher.core.database import dispose_engine, init_db
from wealth_watcher.repositories import (
    PriceRepository,
    SettingsRepository,
    TargetRepository,
    TransactionRepository,
)

pytestmark = pytest.mark.unit


def test_config_database_url_and_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify PostgreSQL URL normalization, env overrides, and feature flags."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("WEALTH_WATCHER_DATABASE_URL", raising=False)
    assert get_database_url() == DEFAULT_DATABASE_URL

    monkeypatch.setenv("WEALTH_WATCHER_DATABASE_URL", "postgres://u:p@host:5432/db1")
    assert get_database_url() == "postgresql+psycopg://u:p@host:5432/db1"

    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@host:5432/db2")
    assert get_database_url() == "postgresql+psycopg://u:p@host:5432/db2"

    assert (
        normalize_database_url("postgresql+psycopg://u:p@host:5432/db3")
        == "postgresql+psycopg://u:p@host:5432/db3"
    )
    with pytest.raises(ValueError, match="PostgreSQL"):
        normalize_database_url("sqlite:///local.db")

    monkeypatch.delenv("WEALTH_WATCHER_SESSION_SECRET", raising=False)
    monkeypatch.delenv("SESSION_SECRET", raising=False)
    assert len(get_session_secret()) == 32
    monkeypatch.setenv("SESSION_SECRET", "my-production-session-secret-with-32-plus-bytes")
    assert len(get_session_secret()) == 32

    monkeypatch.delenv("WEALTH_WATCHER_ADMIN_EMAIL", raising=False)
    assert get_admin_email() is None
    monkeypatch.setenv("WEALTH_WATCHER_ADMIN_EMAIL", " Admin@Example.com ")
    assert get_admin_email() == "admin@example.com"

    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET", raising=False)
    monkeypatch.delenv("GOOGLE_REDIRECT_URI", raising=False)
    assert get_google_oauth_config() is None
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "csec")
    monkeypatch.setenv("APP_BASE_URL", "https://ww.example.com/")
    assert get_google_oauth_config() == (
        "cid",
        "csec",
        "https://ww.example.com/api/auth/google/callback",
    )
    monkeypatch.setenv("GOOGLE_REDIRECT_URI", "https://custom/cb")
    assert get_google_oauth_config() == ("cid", "csec", "https://custom/cb")

    monkeypatch.delenv("WEALTH_WATCHER_COOKIE_SECURE", raising=False)
    assert is_cookie_secure() is False
    monkeypatch.setenv("WEALTH_WATCHER_COOKIE_SECURE", "true")
    assert is_cookie_secure() is True

    monkeypatch.delenv("WEALTH_WATCHER_ALLOWED_HOSTS", raising=False)
    assert get_allowed_hosts() == ["localhost", "127.0.0.1", "[::1]"]
    monkeypatch.setenv("WEALTH_WATCHER_ALLOWED_HOSTS", "app.local, 10.0.0.5 ")
    assert get_allowed_hosts() == ["app.local", "10.0.0.5"]

    monkeypatch.delenv("WEALTH_WATCHER_ENABLE_DOCS", raising=False)
    assert is_docs_enabled() is False
    monkeypatch.setenv("WEALTH_WATCHER_ENABLE_DOCS", "true")
    assert is_docs_enabled() is True


def test_production_mode_session_secret_and_proxy_flags(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify minimum SESSION_SECRET enforcement, production mode, and proxy flags."""
    monkeypatch.setenv("SESSION_SECRET", "too-short")
    with pytest.raises(ValueError, match="32 caracteres"):
        get_session_secret()
    monkeypatch.delenv("SESSION_SECRET", raising=False)

    monkeypatch.delenv("WEALTH_WATCHER_COOKIE_SECURE", raising=False)
    monkeypatch.delenv("RAILWAY_ENVIRONMENT", raising=False)
    monkeypatch.delenv("WEALTH_WATCHER_ENV", raising=False)
    monkeypatch.delenv("WEALTH_WATCHER_TRUST_PROXY", raising=False)
    assert is_production_mode() is False
    assert is_trusted_proxy() is False
    monkeypatch.setenv("WEALTH_WATCHER_ENV", "production")
    assert is_production_mode() is True
    monkeypatch.setenv("WEALTH_WATCHER_TRUST_PROXY", "true")
    assert is_trusted_proxy() is True


def test_init_db_is_idempotent(isolated_db: str) -> None:
    """Verify calling ``init_db`` repeatedly preserves existing targets and settings."""
    _ = isolated_db
    target_repo = TargetRepository()
    target_repo.replace_all([("Ação", 100.0)])
    init_db()
    assert target_repo.get_all() == {"Ação": 100.0}
    dispose_engine()
    init_db()
    assert target_repo.get_all() == {"Ação": 100.0}


def test_transaction_repository_crud_and_bulk_import(isolated_db: str) -> None:
    """Verify TransactionRepository CRUD, ordering, deduplication, and replace mode."""
    _ = isolated_db
    repo = TransactionRepository()
    assert repo.count() == 0

    row1 = repo.create(
        {
            "date": "2026-01-10",
            "product": "Bitcoin",
            "asset_type": "Criptomoeda",
            "operation": "Aplicação",
            "institution": "Binance",
            "unit_price": 300000.0,
            "quantity": 0.01,
            "total_value": 3000.0,
            "fingerprint": "fp-1",
        }
    )
    row2 = repo.create(
        {
            "date": "2026-02-10",
            "product": "Bitcoin",
            "asset_type": "Criptomoeda",
            "operation": "Aplicação",
            "institution": "Binance",
            "unit_price": 350000.0,
            "quantity": 0.01,
            "total_value": 3500.0,
            "fingerprint": "fp-2",
        }
    )

    assert repo.count() == 2
    chrono = repo.list_chronological()
    assert [r["id"] for r in chrono] == [row1["id"], row2["id"]]

    rev_all = repo.list_reverse_chronological()
    assert [r["id"] for r in rev_all] == [row2["id"], row1["id"]]
    assert len(repo.list_reverse_chronological(limit=1)) == 1
    assert len(repo.list_by_product("Bitcoin")) == 2

    updated = repo.update(
        row1["id"],
        {
            "date": "2026-01-11",
            "product": "Bitcoin",
            "asset_type": "Criptomoeda",
            "operation": "Aplicação",
            "institution": "Binance",
            "unit_price": 310000.0,
            "quantity": 0.02,
            "total_value": 6200.0,
        },
    )
    assert updated is not None
    assert updated["quantity"] == 0.02
    assert repo.update(999999, updated) is None

    # Merge skips duplicate fingerprints and inserts new ones (including rows without fingerprint)
    merge_res = repo.bulk_import(
        [
            {
                "date": "2026-01-10",
                "product": "Bitcoin",
                "asset_type": "Criptomoeda",
                "operation": "Aplicação",
                "institution": "Binance",
                "unit_price": 300000.0,
                "quantity": 0.01,
                "total_value": 3000.0,
                "fingerprint": "fp-1",
            },
            {
                "date": "2026-03-01",
                "product": "Ethereum",
                "asset_type": "Criptomoeda",
                "operation": "Aplicação",
                "institution": "Binance",
                "unit_price": 15000.0,
                "quantity": 0.1,
                "total_value": 1500.0,
                "fingerprint": None,
            },
            {
                "date": "2026-03-02",
                "product": "Ethereum",
                "asset_type": "Criptomoeda",
                "operation": "Aplicação",
                "institution": "Binance",
                "unit_price": 16000.0,
                "quantity": 0.1,
                "total_value": 1600.0,
                "fingerprint": "fp-3",
            },
        ],
        mode="merge",
    )
    assert merge_res == {"inserted": 2, "skipped": 1, "total_in_file": 3}

    # Replace clears all prior rows
    replace_res = repo.bulk_import(
        [
            {
                "date": "2026-04-01",
                "product": "SOL",
                "asset_type": "Criptomoeda",
                "operation": "Aplicação",
                "institution": "Binance",
                "unit_price": 800.0,
                "quantity": 1.0,
                "total_value": 800.0,
                "fingerprint": "fp-sol",
            }
        ],
        mode="replace",
    )
    assert replace_res == {"inserted": 1, "skipped": 0, "total_in_file": 1}
    assert repo.count() == 1

    remaining_id = repo.list_chronological()[0]["id"]
    assert repo.delete(remaining_id) is True
    assert repo.delete(remaining_id) is False


def test_price_target_and_settings_repositories(isolated_db: str) -> None:
    """Verify PriceRepository, TargetRepository, and SettingsRepository operations."""
    _ = isolated_db
    price_repo = PriceRepository()
    price_repo.upsert_market_batch([], updated_at="2026-12-05T12:00:00Z")
    price_repo.upsert(product="Bitcoin", price=400000.0, source="manual", updated_at="2026-12-05")
    price_repo.upsert_market_batch(
        [
            {"product": "Bitcoin", "price": 390000.0},
            {"product": "Ethereum", "price": 18000.0},
        ],
        updated_at="2026-12-05T12:00:00Z",
    )
    prices = price_repo.get_all()
    assert prices["Bitcoin"]["price"] == 400000.0
    assert prices["Bitcoin"]["source"] == "manual"
    assert prices["Ethereum"]["price"] == 18000.0
    assert prices["Ethereum"]["source"] == "market"

    price_repo.rename_product("MissingAsset", "StillMissing")
    price_repo.rename_product("Ethereum", "ETH Renamed")
    assert "ETH Renamed" in price_repo.get_all()
    price_repo.delete("ETH Renamed")
    assert "ETH Renamed" not in price_repo.get_all()
    price_repo.delete_all()
    assert price_repo.get_all() == {}

    target_repo = TargetRepository()
    target_repo.replace_all([])
    assert target_repo.get_all() == {}
    target_repo.replace_all([("Ação", 60.0), ("Criptomoeda", 40.0), ("Ação", 55.0)])
    assert target_repo.get_all() == {"Ação": 55.0, "Criptomoeda": 40.0}

    settings_repo = SettingsRepository()
    assert settings_repo.upsert_many({})["cdi_annual"]
    updated = settings_repo.upsert_many({"cdi_annual": "12.50", "usd_brl": "5.5000"})
    assert updated["cdi_annual"] == "12.50"
    assert updated["usd_brl"] == "5.5000"
