"""Pure financial classification, parsing, and fixed-income/Treasury valuation math."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from typing import Any

from wealth_watcher.models.domain import AssetState, Lot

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
INTL_ETF_KEYWORDS = (
    "s&p",
    "sp500",
    "nasdaq",
    "msci",
    "world",
    "global",
    "acwi",
    "usa",
    "eua",
    "china",
    "euro",
    "japan",
    "russell",
    "dow jones",
    "treasury",
)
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
        asset_type: Original flat asset class label.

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
        or bool(re.match(r"^[A-Z]{4}(34|39)$", ticker))
        or (
            (type_low == "etf" or ticker.endswith("11"))
            and any(kw in prod_low for kw in INTL_ETF_KEYWORDS)
        )
    ):
        result = ("Renda Variável", "BDR")
    elif type_low == "etf":
        result = ("Renda Variável", "ETF BR")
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
    """Classify a raw operation description into a canonical action.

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
    """Extract a canonical market ticker symbol from a product name.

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


def accrue_lots_rate(lots: list[Lot], as_of: date, annual_rate_pct: float) -> float:
    """Accrue per-lot fixed-income balances using compound annual interest.

    Args:
        lots: Open FIFO purchase lots.
        as_of: Valuation reference date.
        annual_rate_pct: Annual percentage rate.

    Returns:
        Total estimated value in BRL across all open lots.
    """
    total = 0.0
    rate = max(-0.99, min(annual_rate_pct / 100.0, 5.0))
    for lot in lots:
        if lot.quantity <= LOT_EPSILON:
            continue
        days = min(max(0, (as_of - lot.date).days), MAX_ACCRUAL_DAYS)
        total += lot.total_cost * ((1.0 + rate) ** (days / 365.25))
    return total


def accrue_treasury_ltn(lots: list[Lot], as_of: date, maturity_year: int) -> float:
    """Estimate Tesouro Prefixado (LTN) curve value interpolating to R$ 1.000 at maturity.

    Args:
        lots: Open FIFO purchase lots.
        as_of: Valuation reference date.
        maturity_year: Four-digit bond maturity year.

    Returns:
        Total estimated value in BRL.
    """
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


def estimate_treasury_value(
    state: AssetState,
    as_of: date,
    cdi_annual: float,
    ipca_annual: float,
) -> tuple[float, float, str, str]:
    """Estimate current unit and total valuation for a Tesouro Direto bond.

    Args:
        state: Open asset state.
        as_of: Reference date.
        cdi_annual: Annual CDI/Selic percentage.
        ipca_annual: Annual IPCA percentage.

    Returns:
        Tuple ``(unit_price, total_value, source_code, source_label)``.
    """
    prod_low = state.product.lower()
    year = parse_maturity_year(state.product)
    if "prefixado" in prod_low and year:
        val = accrue_treasury_ltn(state.lots, as_of, year)
        return (val / state.quantity, val, "treasury_auto", "Curva LTN")
    if "ipca" in prod_low:
        eff_rate = ((1.0 + ipca_annual / 100.0) * IPCA_REAL_SPREAD_FACTOR - 1.0) * 100.0
        val = accrue_lots_rate(state.lots, as_of, eff_rate)
        return (val / state.quantity, val, "treasury_auto", "IPCA+ Est.")
    val = accrue_lots_rate(state.lots, as_of, cdi_annual)
    return (val / state.quantity, val, "treasury_auto", "Selic Est.")


def estimate_asset_value(
    state: AssetState,
    as_of: date,
    settings: dict[str, str],
    price_override: dict[str, Any] | None = None,
) -> tuple[float, float, str, str]:
    """Compute estimated current unit price and market value for an asset state.

    Args:
        state: Replayed asset state.
        as_of: Valuation reference date.
        settings: Global benchmark rates dictionary.
        price_override: Optional manual or market price override.

    Returns:
        Tuple ``(unit_price, total_value, source_code, source_label)``.
    """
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
        val = accrue_lots_rate(state.lots, as_of, cdi_annual * (pct / 100.0))
        result = (val / state.quantity, val, "cdi_auto", f"{pct:g}% CDI")
    elif atype == "Renda Fixa Pré Fixada":
        rate = parse_fixed_annual_rate(state.product)
        val = accrue_lots_rate(state.lots, as_of, rate)
        result = (val / state.quantity, val, "pre_auto", f"{rate:g}% a.a.")
    elif atype == "Tesouro Direto":
        result = estimate_treasury_value(state, as_of, cdi_annual, ipca_annual)
    elif atype == "Moeda" and ("dólar" in prod_low or "dolar" in prod_low):
        result = (usd_brl, state.quantity * usd_brl, "fx_ref", "Ref. USD")
    else:
        unit_p = (
            state.last_tx_price if state.last_tx_price > 0 else (state.cost_basis / state.quantity)
        )
        result = (unit_p, state.quantity * unit_p, "last_tx", "Últ. Operação")

    return result
