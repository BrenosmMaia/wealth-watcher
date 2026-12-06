"""Unit tests for core config, database setup, and SQLite repositories."""

from __future__ import annotations

from pathlib import Path

import pytest

from wealth_watcher.core.config import (
    DEFAULT_DB_PATH,
    get_allowed_hosts,
    get_api_token,
    get_db_path,
    is_docs_enabled,
)
from wealth_watcher.core.database import init_db
from wealth_watcher.repositories import (
    PriceRepository,
    SettingsRepository,
    TargetRepository,
    TransactionRepository,
)

pytestmark = pytest.mark.unit


def test_config_get_db_path_default_and_custom(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify default and environment-overridden database path resolution."""
    monkeypatch.delenv("WEALTH_WATCHER_DB_PATH", raising=False)
    assert get_db_path() == DEFAULT_DB_PATH

    custom = tmp_path / "nested" / "custom.db"
    monkeypatch.setenv("WEALTH_WATCHER_DB_PATH", str(custom))
    assert get_db_path() == custom
    assert custom.parent.exists()

    monkeypatch.delenv("WEALTH_WATCHER_ALLOWED_HOSTS", raising=False)
    assert get_allowed_hosts() == ["localhost", "127.0.0.1", "[::1]"]
    monkeypatch.setenv("WEALTH_WATCHER_ALLOWED_HOSTS", "app.local, 10.0.0.5 ")
    assert get_allowed_hosts() == ["app.local", "10.0.0.5"]

    monkeypatch.delenv("WEALTH_WATCHER_API_TOKEN", raising=False)
    assert get_api_token() is None
    monkeypatch.setenv("WEALTH_WATCHER_API_TOKEN", "  s3cr3t  ")
    assert get_api_token() == "s3cr3t"

    monkeypatch.delenv("WEALTH_WATCHER_ENABLE_DOCS", raising=False)
    assert is_docs_enabled() is False
    monkeypatch.setenv("WEALTH_WATCHER_ENABLE_DOCS", "true")
    assert is_docs_enabled() is True


def test_init_db_is_idempotent(isolated_db: Path) -> None:
    """Verify calling ``init_db`` repeatedly preserves existing targets and settings."""
    target_repo = TargetRepository()
    target_repo.replace_all([("Ação", 100.0)])
    init_db()
    assert target_repo.get_all() == {"Ação": 100.0}


def test_transaction_repository_crud_and_bulk_import(isolated_db: Path) -> None:
    """Verify TransactionRepository CRUD, ordering, deduplication, and replace mode."""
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


def test_price_target_and_settings_repositories(isolated_db: Path) -> None:
    """Verify PriceRepository, TargetRepository, and SettingsRepository operations."""
    price_repo = PriceRepository()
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

    price_repo.delete("Ethereum")
    assert "Ethereum" not in price_repo.get_all()
    price_repo.delete_all()
    assert price_repo.get_all() == {}

    target_repo = TargetRepository()
    target_repo.replace_all([("Ação", 60.0), ("Criptomoeda", 40.0), ("Ação", 55.0)])
    assert target_repo.get_all() == {"Ação": 55.0, "Criptomoeda": 40.0}

    settings_repo = SettingsRepository()
    updated = settings_repo.upsert_many({"cdi_annual": "12.50", "usd_brl": "5.5000"})
    assert updated["cdi_annual"] == "12.50"
    assert updated["usd_brl"] == "5.5000"
