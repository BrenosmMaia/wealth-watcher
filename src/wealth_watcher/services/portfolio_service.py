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
from wealth_watcher.services.portfolio_math import (
    LOT_EPSILON,
    MAX_EVOLUTION_MONTHS,
    MONTHS_IN_YEAR,
    NON_RENAMABLE_ASSET_TYPES,
    OPEN_EPSILON,
    QTY_EPSILON,
    classify_asset_hierarchy,
    classify_operation,
    estimate_asset_value,
    extract_ticker,
    make_short_name,
    parse_cdi_pct,
    parse_fixed_annual_rate,
    parse_iso_date,
    parse_maturity_year,
    parse_split_ratio,
)

__all__ = [
    "PortfolioService",
    "classify_asset_hierarchy",
    "classify_operation",
    "extract_ticker",
    "make_short_name",
    "parse_cdi_pct",
    "parse_fixed_annual_rate",
    "parse_iso_date",
    "parse_maturity_year",
    "parse_split_ratio",
]

_estimate_asset_value = estimate_asset_value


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
