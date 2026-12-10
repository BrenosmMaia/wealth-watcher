"""Integration tests validating multi-layer persistence and financial consistency."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.conftest import (
    SAMPLE_CLOSED_ASSETS_COUNT,
    SAMPLE_KINVO_TX_COUNT,
    SAMPLE_OPEN_ASSETS_COUNT,
    make_kinvo_xlsx_bytes,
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


def test_b3_movimentacao_and_negociacao_import_to_portfolio_and_etf_hierarchy(
    isolated_db: Path,
) -> None:
    """Verify B3 Movimentação + Negociação merge, ETF BR vs BDR hierarchy, and idempotency."""
    _ = isolated_db
    importer = ImporterService()
    portfolio_svc = PortfolioService()

    mov_xlsx = make_kinvo_xlsx_bytes(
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
                "10/01/2026",
                "Transferência - Liquidação",
                "BOVA11 - ISHARES IBOVESPA FDO DE INDICE",
                "INTER DTVM LTDA",
                10,
                120.0,
                1200.0,
            ],
            [
                "Credito",
                "12/01/2026",
                "Transferência - Liquidação",
                "IVVB11 - ISHARES S&P 500 FDO DE INDICE",
                "NU INVEST CORRETORA DE VALORES S.A.",
                5,
                340.0,
                1700.0,
            ],
            [
                "Credito",
                "15/01/2026",
                "Rendimento",
                "HGLG11 - CSHG LOGÍSTICA - FII",
                "NU INVEST CORRETORA DE VALORES S.A.",
                10,
                1.1,
                11.0,
            ],
            [
                "Credito",
                "18/01/2026",
                "Direito de Subscrição",
                "HGLG12 - DIREITO",
                "NU INVEST CORRETORA DE VALORES S.A.",
                10,
                "-",
                "-",
            ],
        ],
        include_header=False,
    )
    mov_res = importer.import_spreadsheet_bytes(
        filename="movimentacao-2026.xlsx", raw_bytes=mov_xlsx, template="b3", mode="merge"
    )
    assert mov_res["b3_format"] == "movimentacao"
    assert mov_res["inserted"] == 3
    assert mov_res["ignored"] == 1

    # Re-importing the exact same B3 file in merge mode must be idempotent
    dup_res = importer.import_spreadsheet_bytes(
        filename="movimentacao-2026.xlsx", raw_bytes=mov_xlsx, template="b3", mode="merge"
    )
    assert dup_res["inserted"] == 0
    assert dup_res["skipped"] == 3

    neg_xlsx = make_kinvo_xlsx_bytes(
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
                "20/01/2026",
                "Compra",
                "Mercado Fracionário",
                "-",
                "XP INVESTIMENTOS CCTVM S/A",
                "PETR4F",
                25,
                38.0,
                950.0,
            ],
        ],
        include_header=False,
    )
    neg_res = importer.import_spreadsheet_bytes(
        filename="negociacao-2026.xlsx", raw_bytes=neg_xlsx, template="b3", mode="merge"
    )
    assert neg_res["b3_format"] == "negociacao"
    assert neg_res["inserted"] == 1

    positions = portfolio_svc.compute_portfolio()["positions"]
    bova = next(p for p in positions if p["ticker"] == "BOVA11")
    ivvb = next(p for p in positions if p["ticker"] == "IVVB11")
    petr = next(p for p in positions if p["product"] == "PETR4")
    assert (bova["asset_category"], bova["asset_subcategory"]) == ("Renda Variável", "ETF BR")
    assert (ivvb["asset_category"], ivvb["asset_subcategory"]) == ("Renda Variável", "BDR")
    assert petr["institution"] == "XP Investimentos"
    assert petr["quantity"] == pytest.approx(25.0)


def test_wealth_watcher_csv_export_reimport_roundtrip_preserves_portfolio_totals(
    seeded_db: Path,
) -> None:
    """Verify full-portfolio CSV export -> Modelo Wealth Watcher re-import is lossless."""
    _ = seeded_db
    tx_svc = TransactionService()
    importer_svc = ImporterService()
    portfolio_svc = PortfolioService()

    before = portfolio_svc.compute_portfolio()["summary"]
    csv_bytes = tx_svc.export_csv_bytes()

    reimport = importer_svc.import_spreadsheet_bytes(
        filename="wealth-watcher-extrato.csv",
        raw_bytes=csv_bytes,
        template="wealth_watcher",
        mode="replace",
    )
    assert reimport["inserted"] == SAMPLE_KINVO_TX_COUNT

    after = portfolio_svc.compute_portfolio()["summary"]
    assert after["open_assets_count"] == before["open_assets_count"]
    assert after["closed_assets_count"] == before["closed_assets_count"]
    assert after["total_cost_basis"] == pytest.approx(before["total_cost_basis"], abs=0.05)
    assert after["total_equity"] == pytest.approx(before["total_equity"], abs=0.05)
    assert after["realized_pnl"] == pytest.approx(before["realized_pnl"], abs=0.05)
    assert after["total_dividends"] == pytest.approx(before["total_dividends"], abs=0.05)
