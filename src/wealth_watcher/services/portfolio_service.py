"""Business service for portfolio valuation, analytics, and rebalancing."""

from __future__ import annotations

import calendar
import re
from collections import defaultdict
from datetime import UTC, date, datetime
from typing import Any

from wealth_watcher.core.config import (
    ASSET_CATEGORY_COLORS,
    ASSET_CLASS_COLORS,
    ASSET_SUBCATEGORY_COLORS,
    INSTITUTION_COLORS,
)
from wealth_watcher.models.domain import AssetState, Lot, ResourceNotFoundError, ValidationError
from wealth_watcher.models.schemas import PriceOverridePayload, RenameAssetPayload, TargetsPayload
from wealth_watcher.repositories import (
    PriceRepository,
    SettingsRepository,
    TargetRepository,
    TransactionRepository,
)

QTY_EPSILON = 1e-8
OPEN_EPSILON = 1e-9
LOT_EPSILON = 1e-12
LTN_FACE_VALUE = 1000.0
MONTHS_IN_YEAR = 12
SHORT_NAME_REST_LIMIT = 22
SHORT_NAME_MAX_LEN = 42
IPCA_REAL_SPREAD_FACTOR = 1.065
MIN_SPLIT_RATIO = 1e-4
MAX_SPLIT_RATIO = 10_000.0
MAX_CDI_PCT = 500.0
MIN_FIXED_ANNUAL_RATE = -50.0
MAX_FIXED_ANNUAL_RATE = 200.0
MAX_ACCRUAL_DAYS = 36525
MAX_EVOLUTION_MONTHS = 1200
BDR_TICKER_OVERRIDES = frozenset({"NASD11", "IVVB11", "SPXI11", "ACWI11", "WRLD11"})
NON_RENAMABLE_ASSET_TYPES = frozenset({"Ação", "FII", "BDR", "ETF", "Criptomoeda"})


def _classify_fixed_income(prod_low: str, type_low: str) -> tuple[str, str]:
    if "ipca" in prod_low or "infla" in type_low:
        return "Renda Fixa", "Inflação (IPCA+)"
    if "prefix" in prod_low or "pré" in prod_low or "pré" in type_low or "prefix" in type_low:
        return "Renda Fixa", "Prefixada"
    if "selic" in prod_low or "cdi" in prod_low or "pós" in type_low or "pos" in type_low:
        return "Renda Fixa", "Pós-Fixada"
    return "Renda Fixa", "Outros"


def _classify_fund(prod_low: str) -> tuple[str, str]:
    if "ações" in prod_low or "acoes" in prod_low or "fia" in prod_low:
        return "Renda Variável", "Fundos de Ações"
    if "renda fixa" in prod_low or " di " in f" {prod_low} ":
        return "Renda Fixa", "Fundos de Renda Fixa"
    return "Renda Variável", "Fundo Multimercado"


def classify_asset_hierarchy(product: str, asset_type: str = "") -> tuple[str, str]:
    """Classify a financial product into ``(category, subcategory)`` hierarchy.

    Args:
        product: Full product name from the ledger.
        asset_type: Original flat asset class label (e.g., from Kinvo).

    Returns:
        Two-tuple ``(asset_category, asset_subcategory)``.
    """
    prod_low = (product or "").strip().lower()
    type_low = (asset_type or "").strip().lower()
    ticker = (extract_ticker(product, asset_type) or "").upper()

    result: tuple[str, str] = ("Outros", asset_type.strip() or "Outros")
    if "cripto" in type_low or ticker in {"BTC", "ETH", "SOL"}:
        result = ("Renda Variável", "Criptomoedas")
    elif (
        type_low == "bdr"
        or ticker in BDR_TICKER_OVERRIDES
        or bool(re.match(r"^[A-Z]{4}(34|39)$", ticker))
    ):
        result = ("Renda Variável", "BDR")
    elif "fii" in type_low or "imobili" in prod_low:
        result = ("Renda Variável", "FIIs")
    elif type_low in {"ação", "acao", "ações", "acoes"}:
        result = ("Renda Variável", "Ações")
    elif "tesouro" in type_low or "renda fixa" in type_low or "tesouro" in prod_low:
        result = _classify_fixed_income(prod_low, type_low)
    elif "fundo" in type_low:
        result = _classify_fund(prod_low)
    elif "moeda" in type_low or ticker == "USD" or "dólar" in prod_low or "dolar" in prod_low:
        result = ("Moedas", "Moedas")
    return result


def parse_iso_date(value: str) -> date:
    """Parse an ISO ``YYYY-MM-DD`` date string into a ``date`` instance.

    Args:
        value: ISO-formatted date string.

    Returns:
        Corresponding ``datetime.date`` object.
    """
    return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=UTC).date()


def classify_operation(operation: str) -> str:
    """Classify a raw Kinvo operation description into a canonical action.

    Args:
        operation: Operation description text.

    Returns:
        One of ``"buy"``, ``"sell"``, ``"dividend"``, or ``"split"``.
    """
    op = (operation or "").strip().lower()
    if "desdobramento" in op or "grupamento" in op or "split" in op:
        return "split"
    if any(k in op for k in ("dividendo", "jcp", "juros sobre", "rendimento", "provento")):
        return "dividend"
    if any(k in op for k in ("resgate", "venda", "retirada", "saque", "vencimento")):
        return "sell"
    return "buy"


def parse_split_ratio(operation: str) -> float:
    """Extract the quantity multiplier from a split or reverse-split label.

    Args:
        operation: Operation description (e.g., ``"Desdobramento 1 para 3.00"``).

    Returns:
        Multiplier ratio ``target / source``, or ``1.0`` when not parseable or out of bounds.
    """
    op = (operation or "").strip().lower()
    match = re.search(
        r"(?<![\d.,])(\d+(?:[.,]\d+)?)\s+para\s+(\d+(?:[.,]\d+)?)(?![\d.,])",
        op,
    )
    if not match:
        return 1.0
    from_qty = float(match.group(1).replace(",", "."))
    to_qty = float(match.group(2).replace(",", "."))
    if from_qty <= 0 or to_qty <= 0:
        return 1.0
    ratio = to_qty / from_qty
    if not (MIN_SPLIT_RATIO <= ratio <= MAX_SPLIT_RATIO):
        return 1.0
    return ratio


def extract_ticker(product: str, asset_type: str = "") -> str | None:
    """Extract a canonical market ticker symbol from a Kinvo product name.

    Args:
        product: Full product name from the portfolio statement.
        asset_type: Optional asset class label for context.

    Returns:
        Ticker symbol such as ``"OBTC3"``, ``"BTC"``, or ``None``.
    """
    _ = asset_type
    prod = product.strip()
    match = re.match(r"^([A-Z]{4}\d{1,2})\b", prod.upper())
    if match:
        return match.group(1)
    low = prod.lower()
    if low == "bitcoin" or "btc" in low.split():
        return "BTC"
    if low == "ethereum" or "eth" in low.split():
        return "ETH"
    if prod.upper() == "SOL" or low == "solana":
        return "SOL"
    if "dólar" in low or "dolar" in low or prod.upper() == "USD":
        return "USD"
    return None


def make_short_name(product: str, asset_type: str = "") -> str:
    """Create a concise human-friendly label for UI tables and cards.

    Args:
        product: Full product name.
        asset_type: Optional asset class label.

    Returns:
        Short display name.
    """
    _ = asset_type
    prod = product.strip()
    upper = prod.upper()
    if "SUNO FUNDO" in upper:
        return "Suno FIA"
    if "GTI DIMONA" in upper:
        return "GTI Dimona Brasil FIA"
    if upper == "SOL":
        return "Solana (SOL)"
    match = re.match(r"^([A-Z]{4}\d{1,2})\s*-\s*(.+)$", prod)
    if match:
        ticker, rest = match.group(1), match.group(2).strip()
        clean_rest = re.sub(r"\s+", " ", rest).title()
        if len(clean_rest) > SHORT_NAME_REST_LIMIT:
            clean_rest = clean_rest[:SHORT_NAME_REST_LIMIT].rstrip() + "…"
        return f"{ticker} · {clean_rest}"
    if len(prod) > SHORT_NAME_MAX_LEN:
        return prod[:SHORT_NAME_MAX_LEN].rstrip() + "…"
    return prod


def parse_cdi_pct(product: str) -> float:
    """Parse the CDI percentage from a post-fixed income product name.

    Args:
        product: Product name (e.g., ``"RDB NUBANK (103,5% do CDI)"``).

    Returns:
        Bounded CDI percentage multiplier, defaulting to ``100.0``.
    """
    match = re.search(r"(?<![\d.,])(\d+(?:[.,]\d+)?)\s*%\s*(?:do\s+)?cdi", product, re.IGNORECASE)
    if match:
        parsed = float(match.group(1).replace(",", "."))
        return max(0.0, min(parsed, MAX_CDI_PCT))
    return 100.0


def parse_fixed_annual_rate(product: str) -> float:
    """Parse an annual percentage rate from a pre-fixed income product name.

    Args:
        product: Product name (e.g., ``"CDB Pré Banco Original (15,28% a.a.)"``).

    Returns:
        Bounded annual interest rate in percent, defaulting to ``12.0``.
    """
    match = re.search(r"(?<![\d.,])(\d+(?:[.,]\d+)?)\s*%\s*a\.?a\.?", product, re.IGNORECASE)
    if match:
        parsed = float(match.group(1).replace(",", "."))
        return max(MIN_FIXED_ANNUAL_RATE, min(parsed, MAX_FIXED_ANNUAL_RATE))
    return 12.0


def parse_maturity_year(product: str) -> int | None:
    """Extract a four-digit maturity year (20xx) from a bond product name.

    Args:
        product: Bond product name (e.g., ``"Tesouro Prefixado 2027 (LTN)"``).

    Returns:
        Four-digit year if present, otherwise ``None``.
    """
    match = re.search(r"\b(20\d{2})\b", product)
    return int(match.group(1)) if match else None


def _accrue_lots_rate(lots: list[Lot], as_of: date, annual_rate_pct: float) -> float:
    total = 0.0
    rate = max(-0.99, min(annual_rate_pct / 100.0, 5.0))
    for lot in lots:
        if lot.quantity <= LOT_EPSILON:
            continue
        days = min(max(0, (as_of - lot.date).days), MAX_ACCRUAL_DAYS)
        total += lot.total_cost * ((1.0 + rate) ** (days / 365.25))
    return total


def _accrue_treasury_ltn(lots: list[Lot], as_of: date, maturity_year: int) -> float:
    maturity = date(maturity_year, 1, 1)
    total = 0.0
    for lot in lots:
        if lot.quantity <= LOT_EPSILON:
            continue
        if as_of >= maturity:
            total += lot.quantity * LTN_FACE_VALUE
            continue
        total_days = (maturity - lot.date).days
        elapsed_days = max(0, (as_of - lot.date).days)
        if total_days > 0 and 0 < lot.unit_cost < LTN_FACE_VALUE:
            unit_val = lot.unit_cost * (
                (LTN_FACE_VALUE / lot.unit_cost) ** (elapsed_days / total_days)
            )
            total += lot.quantity * unit_val
        else:
            total += lot.total_cost
    return total


def _estimate_treasury_value(
    state: AssetState,
    as_of: date,
    cdi_annual: float,
    ipca_annual: float,
) -> tuple[float, float, str, str]:
    prod_low = state.product.lower()
    year = parse_maturity_year(state.product)
    if "prefixado" in prod_low and year:
        val = _accrue_treasury_ltn(state.lots, as_of, year)
        return (val / state.quantity, val, "treasury_auto", "Curva LTN")
    if "ipca" in prod_low:
        eff_rate = ((1.0 + ipca_annual / 100.0) * IPCA_REAL_SPREAD_FACTOR - 1.0) * 100.0
        val = _accrue_lots_rate(state.lots, as_of, eff_rate)
        return (val / state.quantity, val, "treasury_auto", "IPCA+ Est.")
    val = _accrue_lots_rate(state.lots, as_of, cdi_annual)
    return (val / state.quantity, val, "treasury_auto", "Selic Est.")


def _estimate_asset_value(
    state: AssetState,
    as_of: date,
    settings: dict[str, str],
    price_override: dict[str, Any] | None = None,
) -> tuple[float, float, str, str]:
    if state.quantity <= OPEN_EPSILON:
        return (state.last_tx_price, 0.0, "closed", "Encerrado")

    if price_override is not None:
        unit_p = float(price_override["price"])
        src = str(price_override.get("source", "manual"))
        label = "Manual" if src == "manual" else "Mercado"
        return (unit_p, state.quantity * unit_p, src, label)

    cdi_annual = float(settings.get("cdi_annual", "14.15") or 14.15)
    ipca_annual = float(settings.get("ipca_annual", "4.50") or 4.50)
    usd_brl = float(settings.get("usd_brl", "5.80") or 5.80)

    atype = state.asset_type
    prod_low = state.product.lower()

    if atype == "Renda Fixa Pós-Fixada":
        pct = parse_cdi_pct(state.product)
        val = _accrue_lots_rate(state.lots, as_of, cdi_annual * (pct / 100.0))
        result = (val / state.quantity, val, "cdi_auto", f"{pct:g}% CDI")
    elif atype == "Renda Fixa Pré Fixada":
        rate = parse_fixed_annual_rate(state.product)
        val = _accrue_lots_rate(state.lots, as_of, rate)
        result = (val / state.quantity, val, "pre_auto", f"{rate:g}% a.a.")
    elif atype == "Tesouro Direto":
        result = _estimate_treasury_value(state, as_of, cdi_annual, ipca_annual)
    elif atype == "Moeda" and ("dólar" in prod_low or "dolar" in prod_low):
        result = (usd_brl, state.quantity * usd_brl, "fx_ref", "Ref. USD")
    else:
        unit_p = (
            state.last_tx_price if state.last_tx_price > 0 else (state.cost_basis / state.quantity)
        )
        result = (unit_p, state.quantity * unit_p, "last_tx", "Últ. Operação")

    return result


def _sort_day_transactions(
    day_txs: list[dict[str, Any]],
    states: dict[str, AssetState],
) -> list[dict[str, Any]]:
    by_product: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for tx in day_txs:
        by_product[tx["product"]].append(tx)

    ordered: list[dict[str, Any]] = []
    for product, txs in by_product.items():
        st = states.get(product)
        existing_qty = st.quantity if st else 0.0
        total_sell_qty = sum(
            tx["quantity"] for tx in txs if classify_operation(tx["operation"]) == "sell"
        )
        sell_first = existing_qty > 0 and existing_qty + QTY_EPSILON >= total_sell_qty

        def priority(
            tx: dict[str, Any], *, prioritize_sell: bool = sell_first
        ) -> tuple[int, int, int]:
            kind = classify_operation(tx["operation"])
            if kind == "split":
                rank = 0
            elif kind == "sell":
                rank = 1 if prioritize_sell else 2
            elif kind == "buy":
                rank = 2 if prioritize_sell else 1
            else:
                rank = 3
            return (rank, -int(tx.get("source_order") or 0), int(tx.get("id") or 0))

        ordered.extend(sorted(txs, key=priority))
    return ordered


def _consume_fifo_lots(lots: list[Lot], sell_qty: float) -> list[Lot]:
    remaining = sell_qty
    new_lots: list[Lot] = []
    for lot in lots:
        if remaining <= LOT_EPSILON:
            new_lots.append(lot)
        elif lot.quantity <= remaining + LOT_EPSILON:
            remaining -= lot.quantity
        else:
            leftover_qty = lot.quantity - remaining
            ratio = leftover_qty / lot.quantity
            new_lots.append(
                Lot(
                    date=lot.date,
                    quantity=leftover_qty,
                    unit_cost=lot.unit_cost,
                    total_cost=lot.total_cost * ratio,
                )
            )
            remaining = 0.0
    return new_lots


def _apply_buy(
    st: AssetState,
    *,
    tx_date: date,
    qty: float,
    unit_price: float,
    total_value: float,
    cost: float,
) -> None:
    if total_value == 0.0 and qty > 0 and unit_price > 0:
        total_value = qty * unit_price
    effective_total = total_value + cost
    eff_unit = (effective_total / qty) if qty > 0 else unit_price
    st.quantity += qty
    st.cost_basis += effective_total
    st.total_bought += effective_total
    st.total_costs += cost
    if unit_price > 0:
        st.last_tx_price = unit_price
    if qty > 0:
        st.lots.append(
            Lot(date=tx_date, quantity=qty, unit_cost=eff_unit, total_cost=effective_total)
        )


def _apply_sell(
    st: AssetState,
    tx: dict[str, Any],
    *,
    qty: float,
    unit_price: float,
    total_value: float,
    cost: float,
) -> None:
    if total_value == 0.0 and qty > 0 and unit_price > 0:
        total_value = qty * unit_price
    net_proceeds = total_value - cost
    st.total_sold += net_proceeds
    st.total_costs += cost
    if unit_price > 0:
        st.last_tx_price = unit_price

    if st.quantity <= LOT_EPSILON or qty <= 0:
        return

    sell_qty = min(qty, st.quantity)
    avg_cost = st.cost_basis / st.quantity
    sold_cost_basis = avg_cost * sell_qty
    pnl = net_proceeds - sold_cost_basis
    st.realized_pnl += pnl
    st.quantity = max(0.0, st.quantity - sell_qty)
    st.cost_basis = max(0.0, st.cost_basis - sold_cost_basis)
    if st.quantity <= QTY_EPSILON:
        st.quantity = 0.0
        st.cost_basis = 0.0

    st.lots = _consume_fifo_lots(st.lots, sell_qty)
    st.realized_events.append(
        {
            "id": tx.get("id"),
            "date": tx["date"],
            "product": st.product,
            "short_name": make_short_name(st.product, st.asset_type),
            "asset_type": st.asset_type,
            "institution": st.institution,
            "quantity": sell_qty,
            "sell_price": unit_price,
            "avg_cost": avg_cost,
            "proceeds": net_proceeds,
            "cost_basis": sold_cost_basis,
            "realized_pnl": pnl,
            "realized_pnl_pct": (pnl / sold_cost_basis * 100.0) if sold_cost_basis > 0 else 0.0,
        }
    )


def _apply_transaction(states: dict[str, AssetState], tx: dict[str, Any]) -> None:
    product = tx["product"]
    tx_date = parse_iso_date(tx["date"])
    kind = classify_operation(tx["operation"])

    if product not in states:
        states[product] = AssetState(
            product=product,
            asset_type=tx["asset_type"],
            institution=tx["institution"],
            first_tx_date=tx["date"],
        )
    st = states[product]
    st.asset_type = tx["asset_type"] or st.asset_type
    st.institution = tx["institution"] or st.institution
    st.last_tx_date = max(st.last_tx_date, tx["date"]) if st.last_tx_date else tx["date"]
    st.first_tx_date = min(st.first_tx_date, tx["date"]) if st.first_tx_date else tx["date"]
    st.tx_count += 1

    qty = float(tx.get("quantity") or 0.0)
    unit_price = float(tx.get("unit_price") or 0.0)
    total_value = float(tx.get("total_value") or 0.0)
    cost = float(tx.get("cost") or 0.0)

    if kind == "buy":
        _apply_buy(
            st,
            tx_date=tx_date,
            qty=qty,
            unit_price=unit_price,
            total_value=total_value,
            cost=cost,
        )
    elif kind == "sell":
        _apply_sell(
            st,
            tx,
            qty=qty,
            unit_price=unit_price,
            total_value=total_value,
            cost=cost,
        )
    elif kind == "dividend":
        amount = total_value if total_value > 0 else (qty * unit_price)
        st.dividends_received += amount
        st.dividend_events.append(
            {
                "id": tx.get("id"),
                "date": tx["date"],
                "product": product,
                "short_name": make_short_name(product, st.asset_type),
                "asset_type": st.asset_type,
                "institution": st.institution,
                "operation": tx["operation"],
                "quantity": qty,
                "unit_value": unit_price,
                "total_value": amount,
            }
        )
    elif kind == "split":
        ratio = parse_split_ratio(tx["operation"])
        if ratio != 1.0 and ratio > 0:
            st.quantity *= ratio
            if st.last_tx_price > 0:
                st.last_tx_price /= ratio
            for lot in st.lots:
                lot.quantity *= ratio
                lot.unit_cost /= ratio


def _replay_transactions(tx_rows: list[dict[str, Any]]) -> dict[str, AssetState]:
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for tx in tx_rows:
        by_date[tx["date"]].append(tx)

    states: dict[str, AssetState] = {}
    for d_str in sorted(by_date.keys()):
        for tx in _sort_day_transactions(by_date[d_str], states):
            _apply_transaction(states, tx)
    return states


def _build_position_dict(
    st: AssetState,
    as_of: date,
    settings: dict[str, str],
    override: dict[str, Any] | None,
) -> dict[str, Any]:
    unit_price, current_value, price_source, price_source_label = _estimate_asset_value(
        st, as_of, settings, override
    )
    is_open = st.quantity > QTY_EPSILON
    avg_price = (st.cost_basis / st.quantity) if is_open else 0.0
    unrealized_pnl = (current_value - st.cost_basis) if is_open else 0.0
    unrealized_pnl_pct = (
        (unrealized_pnl / st.cost_basis * 100.0) if (is_open and st.cost_basis > 0) else 0.0
    )
    asset_category, asset_subcategory = classify_asset_hierarchy(st.product, st.asset_type)
    return {
        "product": st.product,
        "short_name": make_short_name(st.product, st.asset_type),
        "ticker": extract_ticker(st.product, st.asset_type),
        "asset_type": st.asset_type,
        "asset_category": asset_category,
        "asset_subcategory": asset_subcategory,
        "color": ASSET_SUBCATEGORY_COLORS.get(
            asset_subcategory, ASSET_CLASS_COLORS.get(st.asset_type, "#94A3B8")
        ),
        "institution": st.institution,
        "is_open": is_open,
        "quantity": st.quantity,
        "avg_price": avg_price,
        "current_price": unit_price,
        "price_source": price_source,
        "price_source_label": price_source_label,
        "price_updated_at": override["updated_at"] if override else None,
        "cost_basis": st.cost_basis if is_open else 0.0,
        "current_value": current_value if is_open else 0.0,
        "unrealized_pnl": unrealized_pnl,
        "unrealized_pnl_pct": unrealized_pnl_pct,
        "realized_pnl": st.realized_pnl,
        "dividends_received": st.dividends_received,
        "total_return": unrealized_pnl + st.realized_pnl + st.dividends_received,
        "total_bought": st.total_bought,
        "total_sold": st.total_sold,
        "total_costs": st.total_costs,
        "tx_count": st.tx_count,
        "first_tx_date": st.first_tx_date,
        "last_tx_date": st.last_tx_date,
        "weight_pct": 0.0,
    }


def _compute_allocations(
    positions: list[dict[str, Any]],
    total_equity: float,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    by_class_map: dict[str, dict[str, Any]] = {}
    by_inst_map: dict[str, dict[str, Any]] = {}

    for pos in positions:
        if not pos["is_open"]:
            continue
        cls = pos["asset_type"]
        cls_entry = by_class_map.setdefault(
            cls,
            {
                "name": cls,
                "color": ASSET_CLASS_COLORS.get(cls, "#94A3B8"),
                "value": 0.0,
                "cost_basis": 0.0,
                "unrealized_pnl": 0.0,
                "count": 0,
                "pct": 0.0,
            },
        )
        cls_entry["value"] += pos["current_value"]
        cls_entry["cost_basis"] += pos["cost_basis"]
        cls_entry["unrealized_pnl"] += pos["unrealized_pnl"]
        cls_entry["count"] += 1

        inst = pos["institution"]
        inst_entry = by_inst_map.setdefault(
            inst,
            {"name": inst, "value": 0.0, "cost_basis": 0.0, "count": 0, "pct": 0.0},
        )
        inst_entry["value"] += pos["current_value"]
        inst_entry["cost_basis"] += pos["cost_basis"]
        inst_entry["count"] += 1

    allocation_by_class = sorted(by_class_map.values(), key=lambda x: -x["value"])
    for item in allocation_by_class:
        item["pct"] = (item["value"] / total_equity * 100.0) if total_equity > 0 else 0.0
        item["pnl_pct"] = (
            (item["unrealized_pnl"] / item["cost_basis"] * 100.0) if item["cost_basis"] > 0 else 0.0
        )

    allocation_by_institution = sorted(by_inst_map.values(), key=lambda x: -x["value"])
    for idx, item in enumerate(allocation_by_institution):
        item["color"] = INSTITUTION_COLORS[idx % len(INSTITUTION_COLORS)]
        item["pct"] = (item["value"] / total_equity * 100.0) if total_equity > 0 else 0.0

    return allocation_by_class, allocation_by_institution


def _compute_hierarchical_allocation(
    positions: list[dict[str, Any]],
    total_equity: float,
) -> list[dict[str, Any]]:
    by_cat: dict[str, dict[str, Any]] = {}
    for pos in positions:
        if not pos["is_open"]:
            continue
        cat = pos["asset_category"]
        sub = pos["asset_subcategory"]
        cat_entry = by_cat.setdefault(
            cat,
            {
                "name": cat,
                "color": ASSET_CATEGORY_COLORS.get(cat, "#94A3B8"),
                "value": 0.0,
                "cost_basis": 0.0,
                "unrealized_pnl": 0.0,
                "count": 0,
                "pct": 0.0,
                "pnl_pct": 0.0,
                "_subs": {},
            },
        )
        cat_entry["value"] += pos["current_value"]
        cat_entry["cost_basis"] += pos["cost_basis"]
        cat_entry["unrealized_pnl"] += pos["unrealized_pnl"]
        cat_entry["count"] += 1

        sub_entry = cat_entry["_subs"].setdefault(
            sub,
            {
                "name": sub,
                "category": cat,
                "color": ASSET_SUBCATEGORY_COLORS.get(sub, "#94A3B8"),
                "value": 0.0,
                "cost_basis": 0.0,
                "unrealized_pnl": 0.0,
                "count": 0,
                "pct": 0.0,
                "category_pct": 0.0,
                "pnl_pct": 0.0,
            },
        )
        sub_entry["value"] += pos["current_value"]
        sub_entry["cost_basis"] += pos["cost_basis"]
        sub_entry["unrealized_pnl"] += pos["unrealized_pnl"]
        sub_entry["count"] += 1

    categories = sorted(by_cat.values(), key=lambda x: -x["value"])
    for cat_entry in categories:
        cat_val = cat_entry["value"]
        cat_cost = cat_entry["cost_basis"]
        cat_entry["pct"] = (cat_val / total_equity * 100.0) if total_equity > 0 else 0.0
        cat_entry["pnl_pct"] = (
            (cat_entry["unrealized_pnl"] / cat_cost * 100.0) if cat_cost > 0 else 0.0
        )
        subs = sorted(cat_entry.pop("_subs").values(), key=lambda x: -x["value"])
        for sub_entry in subs:
            sub_cost = sub_entry["cost_basis"]
            sub_entry["pct"] = (
                (sub_entry["value"] / total_equity * 100.0) if total_equity > 0 else 0.0
            )
            sub_entry["category_pct"] = (
                (sub_entry["value"] / cat_val * 100.0) if cat_val > 0 else 0.0
            )
            sub_entry["pnl_pct"] = (
                (sub_entry["unrealized_pnl"] / sub_cost * 100.0) if sub_cost > 0 else 0.0
            )
        cat_entry["subcategories"] = subs

    return categories


def _month_end(year: int, month: int) -> date:
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, last_day)


def _iter_months(start_dt: date, end_dt: date) -> list[tuple[int, int]]:
    months: list[tuple[int, int]] = []
    year, month = start_dt.year, start_dt.month
    while (year, month) <= (end_dt.year, end_dt.month) and len(months) < MAX_EVOLUTION_MONTHS:
        months.append((year, month))
        month += 1
        if month > MONTHS_IN_YEAR:
            month = 1
            year += 1
    return months


def _sum_month_flows(month_txs: list[dict[str, Any]]) -> tuple[float, float, float]:
    deposits = 0.0
    withdrawals = 0.0
    dividends = 0.0
    for tx in month_txs:
        kind = classify_operation(tx["operation"])
        val = float(tx.get("total_value") or 0.0)
        if kind == "buy":
            deposits += val + float(tx.get("cost") or 0.0)
        elif kind == "sell":
            withdrawals += val
        elif kind == "dividend":
            dividends += val
    return deposits, withdrawals, dividends


def _compute_monthly_evolution(
    tx_rows: list[dict[str, Any]],
    price_overrides: dict[str, dict[str, Any]],
    settings: dict[str, str],
    as_of: date,
) -> list[dict[str, Any]]:
    if not tx_rows:
        return []

    months = _iter_months(parse_iso_date(tx_rows[0]["date"]), as_of)
    txs_by_month: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for tx in tx_rows:
        txs_by_month[tx["date"][:7]].append(tx)

    states: dict[str, AssetState] = {}
    series: list[dict[str, Any]] = []

    for idx, (yr, mo) in enumerate(months):
        ym = f"{yr:04d}-{mo:02d}"
        is_last = idx == len(months) - 1
        snap_date = as_of if is_last else min(_month_end(yr, mo), as_of)
        month_txs = txs_by_month.get(ym, [])
        deposits, withdrawals, dividends = _sum_month_flows(month_txs)

        by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for tx in month_txs:
            by_day[tx["date"]].append(tx)
        for d_str in sorted(by_day.keys()):
            for tx in _sort_day_transactions(by_day[d_str], states):
                _apply_transaction(states, tx)

        invested = 0.0
        equity = 0.0
        realized = 0.0
        for product, st in states.items():
            realized += st.realized_pnl
            if st.quantity <= QTY_EPSILON:
                continue
            invested += st.cost_basis
            override = price_overrides.get(product) if is_last else None
            _, val, _, _ = _estimate_asset_value(st, snap_date, settings, override)
            equity += val

        series.append(
            {
                "month": ym,
                "label": f"{mo:02d}/{str(yr)[2:]}",
                "invested": round(invested, 2),
                "equity": round(equity, 2),
                "gain": round(equity - invested, 2),
                "deposits": round(deposits, 2),
                "withdrawals": round(withdrawals, 2),
                "net_flow": round(deposits - withdrawals, 2),
                "dividends": round(dividends, 2),
                "realized_pnl": round(realized, 2),
            }
        )

    return series


class PortfolioService:
    """Service layer encapsulating portfolio calculations and rebalancing logic."""

    def __init__(
        self,
        transaction_repo: TransactionRepository | None = None,
        price_repo: PriceRepository | None = None,
        target_repo: TargetRepository | None = None,
        settings_repo: SettingsRepository | None = None,
    ) -> None:
        """Initialize the portfolio service with repository dependencies.

        Args:
            transaction_repo: Ledger transaction repository.
            price_repo: Price override repository.
            target_repo: Target allocation repository.
            settings_repo: Financial benchmark settings repository.
        """
        self._tx_repo = transaction_repo or TransactionRepository()
        self._price_repo = price_repo or PriceRepository()
        self._target_repo = target_repo or TargetRepository()
        self._settings_repo = settings_repo or SettingsRepository()

    def compute_portfolio(self, as_of: date | None = None) -> dict[str, Any]:
        """Compute the full consolidated portfolio snapshot and analytics.

        Args:
            as_of: Optional valuation date. Defaults to ``max(today, last_tx_date)``.

        Returns:
            Dictionary containing summary KPIs, positions, allocations, monthly
            evolution series, realized P&L events, dividends, and settings.
        """
        tx_rows = self._tx_repo.list_chronological()
        price_overrides = self._price_repo.get_all()
        settings = self._settings_repo.get_all()

        if as_of is None:
            today = datetime.now(tz=UTC).date()
            as_of = max(today, parse_iso_date(tx_rows[-1]["date"])) if tx_rows else today

        states = _replay_transactions(tx_rows)
        positions = [
            _build_position_dict(st, as_of, settings, price_overrides.get(product))
            for product, st in states.items()
        ]

        total_equity = sum(p["current_value"] for p in positions if p["is_open"])
        total_cost_basis = sum(p["cost_basis"] for p in positions if p["is_open"])
        total_realized_pnl = sum(st.realized_pnl for st in states.values())
        total_dividends = sum(st.dividends_received for st in states.values())

        for pos in positions:
            if pos["is_open"] and total_equity > 0:
                pos["weight_pct"] = (pos["current_value"] / total_equity) * 100.0

        positions.sort(key=lambda p: (not p["is_open"], -p["current_value"], p["product"]))
        allocation_by_class, allocation_by_institution = _compute_allocations(
            positions, total_equity
        )
        allocation_by_category = _compute_hierarchical_allocation(positions, total_equity)

        unrealized_total = total_equity - total_cost_basis
        unrealized_pct = (
            (unrealized_total / total_cost_basis * 100.0) if total_cost_basis > 0 else 0.0
        )
        total_return_all = unrealized_total + total_realized_pnl + total_dividends
        total_return_pct = (
            (total_return_all / total_cost_basis * 100.0) if total_cost_basis > 0 else 0.0
        )

        all_realized_events = sorted(
            [ev for st in states.values() for ev in st.realized_events],
            key=lambda e: e["date"],
            reverse=True,
        )
        all_dividend_events = sorted(
            [ev for st in states.values() for ev in st.dividend_events],
            key=lambda e: e["date"],
            reverse=True,
        )

        return {
            "as_of": as_of.isoformat(),
            "summary": {
                "total_equity": total_equity,
                "total_cost_basis": total_cost_basis,
                "unrealized_pnl": unrealized_total,
                "unrealized_pnl_pct": unrealized_pct,
                "realized_pnl": total_realized_pnl,
                "total_dividends": total_dividends,
                "total_return": total_return_all,
                "total_return_pct": total_return_pct,
                "total_bought": sum(st.total_bought for st in states.values()),
                "total_sold": sum(st.total_sold for st in states.values()),
                "total_costs": sum(st.total_costs for st in states.values()),
                "open_assets_count": sum(1 for p in positions if p["is_open"]),
                "closed_assets_count": sum(1 for p in positions if not p["is_open"]),
                "institutions_count": len(allocation_by_institution),
                "transactions_count": len(tx_rows),
            },
            "positions": positions,
            "allocation_by_class": allocation_by_class,
            "allocation_by_category": allocation_by_category,
            "allocation_by_institution": allocation_by_institution,
            "evolution": _compute_monthly_evolution(tx_rows, price_overrides, settings, as_of),
            "realized_events": all_realized_events,
            "dividend_events": all_dividend_events,
            "settings": settings,
        }

    def get_dashboard(self) -> dict[str, Any]:
        """Return full dashboard metrics including the 8 most recent transactions.

        Returns:
            Consolidated dashboard dictionary.
        """
        data = self.compute_portfolio()
        data["recent_transactions"] = self._tx_repo.list_reverse_chronological(limit=8)
        return data

    def list_positions(
        self,
        *,
        include_closed: bool = False,
        asset_type: str | None = None,
        asset_category: str | None = None,
        asset_subcategory: str | None = None,
        institution: str | None = None,
        search: str | None = None,
    ) -> dict[str, Any]:
        """List portfolio positions filtered by status, class, hierarchy, institution, or search.

        Args:
            include_closed: Whether to include closed positions.
            asset_type: Optional flat asset class filter.
            asset_category: Optional macro category filter (e.g., ``"Renda Fixa"``).
            asset_subcategory: Optional subcategory filter (e.g., ``"Prefixada"``).
            institution: Optional institution filter.
            search: Optional case-insensitive text search.

        Returns:
            Dictionary with summary KPIs and matching positions.
        """
        portfolio = self.compute_portfolio()
        positions = portfolio["positions"]
        if not include_closed:
            positions = [p for p in positions if p["is_open"]]
        if asset_type and asset_type != "all":
            positions = [p for p in positions if p["asset_type"] == asset_type]
        if asset_category and asset_category != "all":
            positions = [p for p in positions if p["asset_category"] == asset_category]
        if asset_subcategory and asset_subcategory != "all":
            positions = [p for p in positions if p["asset_subcategory"] == asset_subcategory]
        if institution and institution != "all":
            positions = [p for p in positions if p["institution"] == institution]
        if search:
            q = search.strip().lower()
            positions = [
                p
                for p in positions
                if q in p["product"].lower()
                or q in p["short_name"].lower()
                or (p["ticker"] and q in p["ticker"].lower())
                or q in p["institution"].lower()
                or q in p["asset_category"].lower()
                or q in p["asset_subcategory"].lower()
            ]
        return {"summary": portfolio["summary"], "positions": positions}

    def get_asset_detail(self, product: str) -> dict[str, Any]:
        """Build a detailed x-ray report for a single asset.

        Args:
            product: Exact product identifier stored in the ledger.

        Returns:
            Dictionary with position metrics, transaction history, and average-price
            progression.

        Raises:
            ResourceNotFoundError: If no position exists for the product.
        """
        portfolio = self.compute_portfolio()
        pos = next((p for p in portfolio["positions"] if p["product"] == product), None)
        if pos is None:
            raise ResourceNotFoundError("Ativo não encontrado")

        txs = self._tx_repo.list_by_product(product)
        st_map: dict[str, AssetState] = {}
        avg_history: list[dict[str, Any]] = []
        for tx in reversed(txs):
            _apply_transaction(st_map, tx)
            st = st_map[product]
            if st.quantity > OPEN_EPSILON:
                avg_history.append(
                    {
                        "date": tx["date"],
                        "avg_price": round(st.cost_basis / st.quantity, 4),
                        "tx_price": round(float(tx["unit_price"] or 0.0), 4),
                        "quantity": round(st.quantity, 8),
                        "operation": tx["operation"],
                    }
                )

        return {"position": pos, "transactions": txs, "avg_history": avg_history}

    def set_manual_price(self, payload: PriceOverridePayload) -> dict[str, Any]:
        """Save a manual unit-price override for an asset.

        Args:
            payload: Product identifier and positive unit price.

        Returns:
            Confirmation dictionary.
        """
        self._price_repo.upsert(
            product=payload.product,
            price=payload.price,
            source="manual",
            updated_at=datetime.now(tz=UTC).isoformat(),
        )
        return {"status": "updated", "product": payload.product, "price": payload.price}

    def clear_price_override(self, product: str) -> dict[str, Any]:
        """Remove a stored price override to revert to automatic pricing.

        Args:
            product: Exact product identifier.

        Returns:
            Deletion confirmation dictionary.
        """
        self._price_repo.delete(product)
        return {"status": "deleted", "product": product}

    def get_income_summary(self) -> dict[str, Any]:
        """Return realized P&L and dividend history summaries.

        Returns:
            Income breakdown dictionary.
        """
        portfolio = self.compute_portfolio()
        return {
            "total_dividends": portfolio["summary"]["total_dividends"],
            "total_realized_pnl": portfolio["summary"]["realized_pnl"],
            "dividend_events": portfolio["dividend_events"],
            "realized_events": portfolio["realized_events"],
        }

    def compute_rebalancing(self, new_deposit: float = 0.0) -> dict[str, Any]:
        """Calculate current vs. target allocation and smart deposit suggestions.

        Args:
            new_deposit: Optional new cash deposit amount in BRL.

        Returns:
            Rebalancing plan with per-class deviations and suggested deposit amounts.
        """
        portfolio = self.compute_portfolio()
        total_equity = portfolio["summary"]["total_equity"]
        targets_map = self._target_repo.get_all()

        current_map = {item["name"]: item for item in portfolio["allocation_by_class"]}
        all_classes = sorted(set(targets_map.keys()) | set(current_map.keys()))

        projected_total = total_equity + max(0.0, new_deposit)
        items: list[dict[str, Any]] = []
        deficits: dict[str, float] = {}

        for cls in all_classes:
            cur_val = current_map[cls]["value"] if cls in current_map else 0.0
            cur_pct = (cur_val / total_equity * 100.0) if total_equity > 0 else 0.0
            target_pct = targets_map.get(cls, 0.0)
            ideal_after = projected_total * (target_pct / 100.0)
            diff_now = (total_equity * (target_pct / 100.0)) - cur_val
            deficits[cls] = max(0.0, ideal_after - cur_val)

            items.append(
                {
                    "asset_type": cls,
                    "color": ASSET_CLASS_COLORS.get(cls, "#94A3B8"),
                    "current_value": round(cur_val, 2),
                    "current_pct": round(cur_pct, 2),
                    "target_pct": round(target_pct, 2),
                    "diff_pct": round(cur_pct - target_pct, 2),
                    "rebalance_diff_value": round(diff_now, 2),
                    "suggested_deposit": 0.0,
                    "projected_value": round(cur_val, 2),
                    "projected_pct": round(cur_pct, 2),
                }
            )

        if new_deposit > 0:
            total_deficit = sum(deficits.values())
            target_sum_raw = sum(i["target_pct"] for i in items)
            for item in items:
                cls = item["asset_type"]
                if total_deficit > 0:
                    alloc = new_deposit * (deficits[cls] / total_deficit)
                else:
                    alloc = (
                        new_deposit * (item["target_pct"] / target_sum_raw)
                        if target_sum_raw > 0
                        else 0.0
                    )
                item["suggested_deposit"] = round(alloc, 2)
                proj_val = item["current_value"] + alloc
                item["projected_value"] = round(proj_val, 2)
                item["projected_pct"] = (
                    round(proj_val / projected_total * 100.0, 2) if projected_total > 0 else 0.0
                )

        items.sort(key=lambda x: (-x["target_pct"], -x["current_value"]))
        return {
            "total_equity": round(total_equity, 2),
            "new_deposit": round(max(0.0, new_deposit), 2),
            "projected_total": round(projected_total, 2),
            "target_sum": round(sum(i["target_pct"] for i in items), 2),
            "items": items,
        }

    def save_rebalance_targets(self, payload: TargetsPayload) -> dict[str, Any]:
        """Persist target allocation percentages and return refreshed rebalancing.

        Args:
            payload: List of asset class target percentages.

        Returns:
            Recalculated rebalancing plan.
        """
        pairs = [(item.asset_type, item.target_pct) for item in payload.targets]
        self._target_repo.replace_all(pairs)
        return self.compute_rebalancing(new_deposit=0.0)

    def rename_asset(self, payload: RenameAssetPayload) -> dict[str, Any]:
        """Rename a free-form (non-market-ticker) asset across all its transactions.

        Args:
            payload: Current product name and desired new name.

        Returns:
            Dictionary with ``old_product``, ``product``, and ``updated_transactions``.

        Raises:
            ResourceNotFoundError: If no transactions exist for the current product.
            ValidationError: If the asset type is market-traded or the new name is invalid.
        """
        old_name = payload.product.strip()
        new_name = re.sub(r"\s+", " ", payload.new_name.strip())
        if not new_name:
            raise ValidationError("Informe um nome válido para o ativo")
        if new_name == old_name:
            raise ValidationError("O novo nome deve ser diferente do atual")

        txs = self._tx_repo.list_by_product(old_name)
        if not txs:
            raise ResourceNotFoundError("Ativo não encontrado")

        asset_type = str(txs[0].get("asset_type") or "")
        if asset_type in NON_RENAMABLE_ASSET_TYPES:
            raise ValidationError(
                "Não é possível renomear ativos de bolsa (Ações, FIIs, BDRs, ETFs) ou criptomoedas"
            )

        updated = self._tx_repo.rename_product(old_name, new_name)
        self._price_repo.rename_product(old_name, new_name)
        return {
            "old_product": old_name,
            "product": new_name,
            "updated_transactions": updated,
        }
