"""Unit tests for PortfolioService and all financial valuation branches."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from wealth_watcher.models.domain import AssetState, Lot, ResourceNotFoundError, ValidationError
from wealth_watcher.models.schemas import (
    PriceOverridePayload,
    RenameAssetPayload,
    TargetItem,
    TargetsPayload,
)
from wealth_watcher.repositories import PriceRepository, TransactionRepository
from wealth_watcher.services.portfolio_math import (
    accrue_lots_rate as _accrue_lots_rate,
)
from wealth_watcher.services.portfolio_math import (
    accrue_treasury_ltn as _accrue_treasury_ltn,
)
from wealth_watcher.services.portfolio_service import (
    MAX_EVOLUTION_MONTHS,
    PortfolioService,
    _consume_fifo_lots,
    _estimate_asset_value,
    _iter_months,
    classify_asset_hierarchy,
    classify_operation,
    extract_ticker,
    make_short_name,
    parse_cdi_pct,
    parse_fixed_annual_rate,
    parse_maturity_year,
    parse_split_ratio,
)

pytestmark = pytest.mark.unit


def test_parsers_and_display_helpers() -> None:
    """Verify operation classification, split ratios, tickers, names, and rate regexes."""
    assert classify_operation("Desdobramento 1 para 3") == "split"
    assert classify_operation("Dividendos") == "dividend"
    assert classify_operation("Resgate") == "sell"
    assert classify_operation("Aplicação") == "buy"

    assert parse_split_ratio("Desdobramento 1 para 3.00") == 3.0
    assert parse_split_ratio("Sem proporcao") == 1.0
    assert parse_split_ratio("Desdobramento 0 para 3") == 1.0
    assert parse_split_ratio("Desdobramento 1.2.3 para 2") == 1.0
    assert parse_split_ratio("Desdobramento 1 para 999999") == 1.0

    assert extract_ticker("OBTC3 - ORANJEBTC ON") == "OBTC3"
    assert extract_ticker("Bitcoin") == "BTC"
    assert extract_ticker("Ethereum") == "ETH"
    assert extract_ticker("SOL") == "SOL"
    assert extract_ticker("Dólar") == "USD"
    assert extract_ticker("RDB NUBANK (100% CDI)") is None

    assert make_short_name("SUNO FUNDO DE INVESTIMENTO FIA") == "Suno FIA"
    assert make_short_name("GTI DIMONA BRASIL FIA") == "GTI Dimona Brasil FIA"
    assert make_short_name("SOL") == "Solana (SOL)"
    assert make_short_name("PETR4 - PETROBRAS PN") == "PETR4 · Petrobras Pn"
    assert make_short_name("ABCD11 - VERY LONG FUND NAME EXCEEDING LIMIT").endswith("…")
    assert make_short_name("X" * 50).endswith("…")
    assert make_short_name("Bitcoin") == "Bitcoin"

    assert parse_cdi_pct("RDB (103,5% do CDI)") == 103.5
    assert parse_cdi_pct("RDB sem taxa") == 100.0
    assert parse_cdi_pct("RDB (9999% do CDI)") == 500.0
    assert parse_cdi_pct("RDB (1.2.3% do CDI)") == 100.0
    assert parse_fixed_annual_rate("CDB Pré (15,28% a.a.)") == 15.28
    assert parse_fixed_annual_rate("CDB Pré sem taxa") == 12.0
    assert parse_fixed_annual_rate("CDB Pré (9999% a.a.)") == 200.0
    assert parse_fixed_annual_rate("CDB Pré (1.2.3% a.a.)") == 12.0
    assert parse_maturity_year("Tesouro Prefixado 2028 (LTN)") == 2028
    assert parse_maturity_year("Tesouro Selic") is None


def test_accrual_fifo_and_estimation_edge_cases() -> None:
    """Verify fixed income accrual, LTN maturity clamping, FIFO consumption, and overrides."""
    # Zero-qty lot skipped in rate and LTN accrual
    zero_lot = Lot(date=date(2025, 1, 1), quantity=0.0, unit_cost=100.0, total_cost=0.0)
    normal_lot = Lot(date=date(2025, 1, 1), quantity=2.0, unit_cost=800.0, total_cost=1600.0)
    over_par_lot = Lot(date=date(2025, 1, 1), quantity=1.0, unit_cost=1050.0, total_cost=1050.0)

    assert _accrue_lots_rate([zero_lot, normal_lot], date(2026, 1, 1), 10.0) > 1600.0
    # Extreme negative rate and huge day span stay real and finite (no complex / OverflowError)
    extreme_val = _accrue_lots_rate([normal_lot], date(2500, 1, 1), -200.0)
    assert isinstance(extreme_val, float)
    assert extreme_val >= 0.0
    assert len(_iter_months(date(1900, 1, 1), date(2200, 1, 1))) == MAX_EVOLUTION_MONTHS
    # Matured LTN pays face value 1000 per unit
    assert _accrue_treasury_ltn([zero_lot, normal_lot], date(2026, 6, 1), 2026) == 2000.0
    # Pre-maturity LTN with unit_cost >= 1000 falls back to total_cost
    assert _accrue_treasury_ltn([over_par_lot], date(2026, 1, 1), 2028) == 1050.0

    # FIFO consumption across multiple lots: consume first fully, split second, preserve third
    lots = [
        Lot(date=date(2025, 1, 1), quantity=5.0, unit_cost=10.0, total_cost=50.0),
        Lot(date=date(2025, 2, 1), quantity=10.0, unit_cost=12.0, total_cost=120.0),
        Lot(date=date(2025, 3, 1), quantity=4.0, unit_cost=15.0, total_cost=60.0),
    ]
    remaining_lots = _consume_fifo_lots(lots, 8.0)
    assert len(remaining_lots) == 2
    assert remaining_lots[0].quantity == 7.0
    assert remaining_lots[1].quantity == 4.0

    settings = {"cdi_annual": "14.0", "ipca_annual": "4.5", "usd_brl": "5.8"}

    # Closed state
    closed = AssetState(product="X", asset_type="Ação", institution="Nubank", quantity=0.0)
    assert _estimate_asset_value(closed, date(2026, 12, 1), settings)[2] == "closed"

    # Treasury Selic branch
    selic = AssetState(
        product="Tesouro Selic 2029",
        asset_type="Tesouro Direto",
        institution="Itaú",
        quantity=1.0,
        cost_basis=1000.0,
        lots=[Lot(date=date(2026, 1, 1), quantity=1.0, unit_cost=1000.0, total_cost=1000.0)],
    )
    assert _estimate_asset_value(selic, date(2026, 12, 1), settings)[3] == "Selic Est."

    # Market override label
    open_stock = AssetState(
        product="PETR4", asset_type="Ação", institution="Nubank", quantity=10.0, cost_basis=300.0
    )
    _, val, src, lbl = _estimate_asset_value(
        open_stock,
        date(2026, 12, 1),
        settings,
        {"price": 40.0, "source": "market"},
    )
    assert val == 400.0
    assert src == "market"
    assert lbl == "Mercado"


def test_portfolio_service_empty_daytrade_splits_and_rebalance_edges(isolated_db: Path) -> None:
    """Verify empty portfolio, day-trade ordering, sell-without-position, and rebalance edges."""
    svc = PortfolioService()
    tx_repo = TransactionRepository()

    # Empty portfolio returns zeroed KPIs and empty evolution
    empty = svc.compute_portfolio()
    assert empty["summary"]["total_equity"] == 0.0
    assert empty["evolution"] == []

    # Rebalance with zero targets and zero deficits
    svc.save_rebalance_targets(TargetsPayload(targets=[]))
    reb_empty = svc.compute_rebalancing(new_deposit=1000.0)
    assert reb_empty["total_equity"] == 0.0

    # Add edge transactions:
    # 1) Sell when quantity is 0 (ignored gracefully) + zero total_value auto-computed
    tx_repo.create(
        {
            "date": "2026-01-05",
            "product": "GHOST",
            "asset_type": "Ação",
            "operation": "Resgate",
            "institution": "Nubank",
            "unit_price": 10.0,
            "quantity": 5.0,
            "total_value": 0.0,
        }
    )
    # 2) Same-day buy + sell (day-trade: no existing qty, so buy runs before sell)
    #    plus split & dividend on same day
    tx_repo.create(
        {
            "date": "2026-02-10",
            "product": "DAYT3 - DAYTRADE",
            "asset_type": "Ação",
            "operation": "Aplicação",
            "institution": "Nubank",
            "unit_price": 20.0,
            "quantity": 10.0,
            "total_value": 0.0,
        }
    )
    tx_repo.create(
        {
            "date": "2026-02-10",
            "product": "DAYT3 - DAYTRADE",
            "asset_type": "Ação",
            "operation": "Resgate",
            "institution": "Nubank",
            "unit_price": 25.0,
            "quantity": 4.0,
            "total_value": 0.0,
        }
    )
    tx_repo.create(
        {
            "date": "2026-02-10",
            "product": "DAYT3 - DAYTRADE",
            "asset_type": "Ação",
            "operation": "Dividendos",
            "institution": "Nubank",
            "unit_price": 1.0,
            "quantity": 6.0,
            "total_value": 0.0,
        }
    )
    # 3) Reverse split / no-op split (ratio=1.0) + real split (1 para 2)
    tx_repo.create(
        {
            "date": "2026-03-01",
            "product": "DAYT3 - DAYTRADE",
            "asset_type": "Ação",
            "operation": "Desdobramento invalido",
            "institution": "Nubank",
            "unit_price": 0.0,
            "quantity": 0.0,
            "total_value": 0.0,
        }
    )
    tx_repo.create(
        {
            "date": "2026-03-02",
            "product": "DAYT3 - DAYTRADE",
            "asset_type": "Ação",
            "operation": "Desdobramento 1 para 2",
            "institution": "Nubank",
            "unit_price": 0.0,
            "quantity": 0.0,
            "total_value": 0.0,
        }
    )

    port = svc.compute_portfolio(as_of=date(2026, 3, 15))
    dayt = next(p for p in port["positions"] if p["ticker"] == "DAYT3")
    assert dayt["quantity"] == 12.0
    assert dayt["realized_pnl"] == 20.0
    assert dayt["dividends_received"] == 6.0

    # List positions filters
    assert (
        len(
            svc.list_positions(asset_type="Ação", institution="Nubank", search="DAYT3")["positions"]
        )
        == 1
    )
    assert len(svc.list_positions(include_closed=True)["positions"]) == 2

    # Manual price override & clear
    svc.set_manual_price(PriceOverridePayload(product="DAYT3 - DAYTRADE", price=15.0))
    detail = svc.get_asset_detail("DAYT3 - DAYTRADE")
    assert detail["position"]["current_price"] == 15.0
    svc.clear_price_override("DAYT3 - DAYTRADE")

    with pytest.raises(ResourceNotFoundError, match="Ativo não encontrado"):
        svc.get_asset_detail("UNKNOWN")

    # Rebalance fallback when total_deficit == 0 (all classes above target)
    svc.save_rebalance_targets(
        TargetsPayload(targets=[TargetItem(asset_type="Ação", target_pct=50.0)])
    )
    reb = svc.compute_rebalancing(new_deposit=10.0)
    assert reb["items"][0]["suggested_deposit"] == 10.0


@pytest.mark.unit
def test_asset_hierarchy_classification_and_filtering(isolated_db: Path) -> None:
    """Verify category/subcategory classification and hierarchical portfolio filtering."""
    _ = isolated_db
    assert classify_asset_hierarchy("Tesouro Prefixado 2027 (LTN)", "Tesouro Direto") == (
        "Renda Fixa",
        "Prefixada",
    )
    assert classify_asset_hierarchy("Tesouro IPCA+ 2029 (NTNB Princ)", "Tesouro Direto") == (
        "Renda Fixa",
        "Inflação (IPCA+)",
    )
    assert classify_asset_hierarchy("Tesouro Selic 2029", "Tesouro Direto") == (
        "Renda Fixa",
        "Pós-Fixada",
    )
    assert classify_asset_hierarchy("Tesouro Educa+", "Tesouro Direto") == (
        "Renda Fixa",
        "Outros",
    )
    assert classify_asset_hierarchy("Bitcoin", "Criptomoeda") == (
        "Renda Variável",
        "Criptomoedas",
    )
    assert classify_asset_hierarchy("NASD11 - TREND NASDAQCI", "Ação") == (
        "Renda Variável",
        "BDR",
    )
    assert classify_asset_hierarchy("BSOX39 - BKR SEMICONDDRN", "BDR") == (
        "Renda Variável",
        "BDR",
    )
    assert classify_asset_hierarchy("OBTC3 - ORANJEBTC ON", "Ação") == (
        "Renda Variável",
        "Ações",
    )
    assert classify_asset_hierarchy("BOVA11 - ISHARES IBOVESPA", "ETF") == (
        "Renda Variável",
        "ETF BR",
    )
    assert classify_asset_hierarchy("USTK11 - ETF S&P TECH", "ETF") == (
        "Renda Variável",
        "BDR",
    )
    assert classify_asset_hierarchy("HGLG11 - FII LOG", "FII") == (
        "Renda Variável",
        "FIIs",
    )
    assert classify_asset_hierarchy("SUNO FUNDO DE AÇÕES", "Fundo") == (
        "Renda Variável",
        "Fundos de Ações",
    )
    assert classify_asset_hierarchy("FUNDO RENDA FIXA SIMPLES", "Fundo") == (
        "Renda Fixa",
        "Fundos de Renda Fixa",
    )
    assert classify_asset_hierarchy("FUNDO MULTIMERCADO ALPHA", "Fundo") == (
        "Renda Variável",
        "Fundo Multimercado",
    )
    assert classify_asset_hierarchy("Dólar", "Moeda") == ("Moedas", "Moedas")
    assert classify_asset_hierarchy("Ouro Físico", "Commodities") == ("Outros", "Commodities")

    tx_repo = TransactionRepository()
    tx_repo.create(
        {
            "date": "2026-01-10",
            "product": "Tesouro Prefixado 2027 (LTN)",
            "asset_type": "Tesouro Direto",
            "institution": "Banco Inter",
            "operation": "Aplicação",
            "quantity": 1.0,
            "unit_price": 800.0,
            "total_value": 800.0,
            "cost": 0.0,
            "source_hash": "hier-1",
        }
    )
    tx_repo.create(
        {
            "date": "2026-01-12",
            "product": "NASD11 - TREND NASDAQCI",
            "asset_type": "Ação",
            "institution": "Banco Inter",
            "operation": "Aplicação",
            "quantity": 10.0,
            "unit_price": 20.0,
            "total_value": 200.0,
            "cost": 0.0,
            "source_hash": "hier-2",
        }
    )
    svc = PortfolioService()
    portfolio = svc.compute_portfolio()
    cats = {c["name"]: c for c in portfolio["allocation_by_category"]}
    assert "Renda Fixa" in cats
    assert "Renda Variável" in cats
    assert cats["Renda Variável"]["subcategories"][0]["name"] == "BDR"

    filtered_cat = svc.list_positions(asset_category="Renda Variável")
    assert len(filtered_cat["positions"]) == 1
    assert filtered_cat["positions"][0]["asset_subcategory"] == "BDR"

    filtered_sub = svc.list_positions(asset_subcategory="Prefixada")
    assert len(filtered_sub["positions"]) == 1
    assert filtered_sub["positions"][0]["asset_category"] == "Renda Fixa"


@pytest.mark.unit
def test_rename_freeform_asset_and_restrictions(isolated_db: Path) -> None:
    """Verify renaming free-form assets (with/without price override) and blocking market assets."""
    _ = isolated_db
    tx_repo = TransactionRepository()
    price_repo = PriceRepository()
    tx_repo.create(
        {
            "date": "2026-01-10",
            "product": "CDB Inter (110% CDI)",
            "asset_type": "Renda Fixa Pós-Fixada",
            "institution": "Banco Inter",
            "operation": "Aplicação",
            "quantity": 1.0,
            "unit_price": 1000.0,
            "total_value": 1000.0,
            "cost": 0.0,
            "source_hash": "ren-1",
        }
    )
    tx_repo.create(
        {
            "date": "2026-01-11",
            "product": "PETR4",
            "asset_type": "Ação",
            "institution": "Banco Inter",
            "operation": "Aplicação",
            "quantity": 10.0,
            "unit_price": 38.0,
            "total_value": 380.0,
            "cost": 0.0,
            "source_hash": "ren-2",
        }
    )
    svc = PortfolioService()

    # Blank / identical / missing / market-traded errors
    with pytest.raises(ValidationError, match="nome válido"):
        svc.rename_asset(RenameAssetPayload(product="CDB Inter (110% CDI)", new_name="   "))
    with pytest.raises(ValidationError, match="diferente"):
        svc.rename_asset(
            RenameAssetPayload(product="CDB Inter (110% CDI)", new_name="CDB Inter (110% CDI)")
        )
    with pytest.raises(ResourceNotFoundError, match="não encontrado"):
        svc.rename_asset(RenameAssetPayload(product="Inexistente", new_name="Outro"))
    with pytest.raises(ValidationError, match="bolsa"):
        svc.rename_asset(RenameAssetPayload(product="PETR4", new_name="Petrobras"))

    # Rename without price override
    res1 = svc.rename_asset(
        RenameAssetPayload(
            product="CDB Inter (110% CDI)", new_name="CDB  Inter  Liquidez (110% CDI)"
        )
    )
    assert res1["product"] == "CDB Inter Liquidez (110% CDI)"
    assert res1["updated_transactions"] == 1

    # Rename with existing price override migrates override to new name
    price_repo.upsert(
        product="CDB Inter Liquidez (110% CDI)",
        price=1050.0,
        source="manual",
        updated_at="2026-02-01",
    )
    res2 = svc.rename_asset(
        RenameAssetPayload(
            product="CDB Inter Liquidez (110% CDI)",
            new_name="CDB Inter Reserva (110% CDI)",
        )
    )
    assert res2["product"] == "CDB Inter Reserva (110% CDI)"
    overrides = price_repo.get_all()
    assert "CDB Inter Liquidez (110% CDI)" not in overrides
    assert overrides["CDB Inter Reserva (110% CDI)"]["price"] == 1050.0
