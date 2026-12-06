"""Integration tests validating multi-layer persistence and financial consistency."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.conftest import (
    SAMPLE_CLOSED_ASSETS_COUNT,
    SAMPLE_KINVO_TX_COUNT,
    SAMPLE_OPEN_ASSETS_COUNT,
)
from wealth_watcher.models.schemas import (
    SettingsPayload,
    TargetItem,
    TargetsPayload,
    TransactionPayload,
)
from wealth_watcher.services import (
    ImporterService,
    PortfolioService,
    SettingsService,
    TransactionService,
)
from wealth_watcher.services.importer_service import find_default_spreadsheet

pytestmark = pytest.mark.integration


def test_kinvo_ingestion_idempotency_and_evolution_consistency(seeded_db: Path) -> None:
    """Verify real Kinvo import accuracy, merge deduplication, and timeline alignment."""
    importer = ImporterService()
    portfolio_svc = PortfolioService()

    spreadsheet = find_default_spreadsheet()
    assert spreadsheet is not None
    reimport = importer.import_kinvo_bytes(
        filename=spreadsheet.name,
        raw_bytes=spreadsheet.read_bytes(),
        mode="merge",
    )
    assert reimport["inserted"] == 0
    assert reimport["skipped"] == SAMPLE_KINVO_TX_COUNT

    dash = portfolio_svc.get_dashboard()
    summary = dash["summary"]
    assert summary["transactions_count"] == SAMPLE_KINVO_TX_COUNT
    assert summary["open_assets_count"] == SAMPLE_OPEN_ASSETS_COUNT
    assert summary["closed_assets_count"] == SAMPLE_CLOSED_ASSETS_COUNT

    # Last monthly evolution snapshot must reconcile with summary KPIs
    last_point = dash["evolution"][-1]
    assert abs(last_point["equity"] - summary["total_equity"]) < 0.05
    assert abs(last_point["invested"] - summary["total_cost_basis"]) < 0.05

    # Allocation class percentages must sum to 100%
    class_pct_sum = sum(c["pct"] for c in dash["allocation_by_class"])
    inst_pct_sum = sum(i["pct"] for i in dash["allocation_by_institution"])
    assert abs(class_pct_sum - 100.0) < 0.05
    assert abs(inst_pct_sum - 100.0) < 0.05

    # Verify BSOX39 split adjustment and RDB 120% CDI FIFO realized P&L
    bsox = next(p for p in dash["positions"] if p["ticker"] == "BSOX39")
    assert abs(bsox["quantity"] - 204.0) < 1e-6
    assert abs(bsox["dividends_received"] - 3.58) < 0.01

    rdb120 = next(p for p in dash["positions"] if "120% do CDI" in p["product"])
    assert abs(rdb120["quantity"] - 10.0) < 1e-6
    assert abs(rdb120["realized_pnl"] - (11598.51005653 - 10645.0)) < 0.05


def test_full_asset_lifecycle_rebalance_csv_and_reset(seeded_db: Path) -> None:
    """Verify buy -> dividend -> split -> partial sell -> rebalance -> CSV -> reset flow."""
    tx_svc = TransactionService()
    portfolio_svc = PortfolioService()
    importer_svc = ImporterService()

    # 1) Buy 50 shares at R$ 40.00 (+ R$ 2.00 brokerage) = R$ 2002.00 cost basis
    tx_svc.create_transaction(
        TransactionPayload(
            date="2026-10-01",
            product="ITUB4 - ITAU UNIBANCO PN",
            asset_type="Ação",
            operation="Aplicação",
            institution="Itaú CTVM",
            unit_price=40.0,
            quantity=50.0,
            cost=2.0,
        )
    )
    # 2) Receive dividend of R$ 25.00
    tx_svc.create_transaction(
        TransactionPayload(
            date="2026-10-15",
            product="ITUB4 - ITAU UNIBANCO PN",
            asset_type="Ação",
            operation="Dividendos",
            institution="Itaú CTVM",
            unit_price=0.5,
            quantity=50.0,
            total_value=25.0,
        )
    )
    # 3) 1-to-2 stock split -> 100 shares at avg price R$ 20.02
    tx_svc.create_transaction(
        TransactionPayload(
            date="2026-11-01",
            product="ITUB4 - ITAU UNIBANCO PN",
            asset_type="Ação",
            operation="Desdobramento 1 para 2.00",
            institution="Itaú CTVM",
            unit_price=0.0,
            quantity=0.0,
            total_value=0.0,
        )
    )
    # 4) Sell 40 shares at R$ 25.00 -> proceeds 1000, cost basis 800.80 -> realized P&L +199.20
    tx_svc.create_transaction(
        TransactionPayload(
            date="2026-11-20",
            product="ITUB4 - ITAU UNIBANCO PN",
            asset_type="Ação",
            operation="Resgate",
            institution="Itaú CTVM",
            unit_price=25.0,
            quantity=40.0,
            total_value=1000.0,
        )
    )

    detail = portfolio_svc.get_asset_detail("ITUB4 - ITAU UNIBANCO PN")
    pos = detail["position"]
    assert abs(pos["quantity"] - 60.0) < 1e-6
    assert abs(pos["avg_price"] - 20.02) < 0.01
    assert abs(pos["realized_pnl"] - 199.20) < 0.05
    assert abs(pos["dividends_received"] - 25.0) < 0.01
    assert len(detail["transactions"]) == 4

    # 5) Smart rebalancing allocates exact deposit without selling
    portfolio_svc.save_rebalance_targets(
        TargetsPayload(
            targets=[
                TargetItem(asset_type="Ação", target_pct=40.0),
                TargetItem(asset_type="Renda Fixa Pós-Fixada", target_pct=30.0),
                TargetItem(asset_type="Criptomoeda", target_pct=20.0),
                TargetItem(asset_type="Tesouro Direto", target_pct=10.0),
            ]
        )
    )
    reb = portfolio_svc.compute_rebalancing(new_deposit=10000.0)
    assert abs(sum(i["suggested_deposit"] for i in reb["items"]) - 10000.0) < 0.1
    acao_item = next(i for i in reb["items"] if i["asset_type"] == "Ação")
    assert acao_item["suggested_deposit"] > 0

    # 6) CSV export reflects newly created transactions
    csv_data = tx_svc.export_csv_bytes().decode("utf-8-sig")
    assert "ITUB4 - ITAU UNIBANCO PN" in csv_data

    # 7) Reset restores exact sample baseline
    reset = importer_svc.reset_to_default()
    assert reset["inserted"] == SAMPLE_KINVO_TX_COUNT
    assert tx_svc.list_transactions()["total"] == SAMPLE_KINVO_TX_COUNT


def test_benchmark_cdi_update_recalculates_fixed_income(seeded_db: Path) -> None:
    """Verify raising the CDI setting increases accrued post-fixed income balances."""
    settings_svc = SettingsService()
    portfolio_svc = PortfolioService()

    settings_svc.update_settings(SettingsPayload(cdi_annual=10.0))
    low_rf = next(
        c["value"]
        for c in portfolio_svc.compute_portfolio()["allocation_by_class"]
        if c["name"] == "Renda Fixa Pós-Fixada"
    )

    settings_svc.update_settings(SettingsPayload(cdi_annual=16.0))
    high_rf = next(
        c["value"]
        for c in portfolio_svc.compute_portfolio()["allocation_by_class"]
        if c["name"] == "Renda Fixa Pós-Fixada"
    )

    assert high_rf > low_rf
