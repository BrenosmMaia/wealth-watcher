"""Parser for native B3 (Área do Investidor) Movimentação and Negociação spreadsheets."""

from __future__ import annotations

import hashlib
import logging
import math
import re
import unicodedata
from collections import Counter
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx

from wealth_watcher.core.cache import HISTORY_CACHE_TTL_SECONDS, TTLCache
from wealth_watcher.core.config import INSTITUTION_MAP
from wealth_watcher.core.logging_utils import log_upstream_error
from wealth_watcher.models.domain import ValidationError

logger = logging.getLogger(__name__)

MIN_VALID_YEAR = 1970
MAX_VALID_YEAR = 2100
MAX_REPORTED_ERRORS = 25
HTTP_OK = 200
YAHOO_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) WealthWatcher/1.0"}
_TICKER_CLASS_CACHE: TTLCache[str, tuple[str, str]] = TTLCache(
    ttl_seconds=HISTORY_CACHE_TTL_SECONDS, max_size=512
)

FRACTIONAL_TICKER_RE = re.compile(r"^([A-Z]{4}\d{1,2})F$")
TICKER_PREFIX_RE = re.compile(r"^([A-Z]{4}\d{1,2})\b")
BDR_TICKER_RE = re.compile(r"^[A-Z]{4}(32|33|34|35|39)$")
ETF_NAME_KEYWORDS = ("etf", "fdo de indice", "fundo de indice", "ishares", "it now", "index")
FII_NAME_KEYWORDS = (
    "fii",
    "fiagro",
    "fdo inv imob",
    "imobili",
    "fundo de investimento imobiliario",
)
UNIT_NAME_KEYWORDS = (" unt", "unit", "s.a.", "s/a")

B3_BROKER_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("NU INVEST", "NuInvest"),
    ("NUBANK", "Nubank"),
    ("INTER DTVM", "Banco Inter"),
    ("BANCO INTER", "Banco Inter"),
    ("CLEAR CORRETORA", "Clear"),
    ("RICO INVESTIMENTOS", "Rico"),
    ("XP INVESTIMENTOS", "XP Investimentos"),
    ("BTG PACTUAL", "BTG Pactual"),
    ("ITAU", "Itaú"),
    ("BRADESCO", "Bradesco"),
    ("AGORA CTVM", "Ágora"),
    ("SANTANDER", "Santander"),
    ("GENIAL", "Genial"),
    ("TORO", "Toro"),
    ("MODAL", "Modal"),
    ("WARREN", "Warren"),
    ("AVENUE", "Avenue"),
    ("BANCO DO BRASIL", "Banco do Brasil"),
    ("CAIXA", "Caixa"),
    ("C6", "C6 Bank"),
)

# B3 Movimentação canonical mappings (key = normalized Movimentação text)
B3_MOV_BUY_TYPES = frozenset({"compra", "bonificacao em ativos", "desdobro"})
B3_MOV_SELL_TYPES = frozenset({"venda"})
B3_MOV_TRANSFER_LIQ = "transferencia - liquidacao"
B3_MOV_INCOME_MAP: dict[str, str] = {
    "dividendo": "Dividendo",
    "juros sobre capital proprio": "JCP",
    "rendimento": "Rendimento",
}

B3_MOV_REQUIRED: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("direction", ("entrada/saida", "entrada / saida")),
    ("date", ("data",)),
    ("movement", ("movimentacao",)),
    ("product", ("produto",)),
    ("institution", ("instituicao",)),
    ("quantity", ("quantidade",)),
    ("unit_price", ("preco unitario",)),
    ("total_value", ("valor da operacao",)),
)

B3_NEG_REQUIRED: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("date", ("data do negocio",)),
    ("side", ("tipo de movimentacao",)),
    ("institution", ("instituicao",)),
    ("code", ("codigo de negociacao",)),
    ("quantity", ("quantidade",)),
    ("unit_price", ("preco",)),
    ("total_value", ("valor",)),
)


def _norm(value: object) -> str:
    text = re.sub(r"\s+", " ", str(value or "").strip()).lower()
    decomposed = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def _normalize_b3_institution(raw: object) -> str:
    cleaned = re.sub(r"\s+", " ", str(raw or "").strip())
    if not cleaned:
        return "Não informada"
    upper = cleaned.upper()
    if upper in INSTITUTION_MAP:
        return INSTITUTION_MAP[upper]
    norm_upper = _norm(cleaned).upper()
    for keyword, label in B3_BROKER_KEYWORDS:
        if keyword in norm_upper:
            return label
    return cleaned


def _parse_b3_date(raw: object) -> str | None:
    if isinstance(raw, datetime):
        if MIN_VALID_YEAR <= raw.year <= MAX_VALID_YEAR:
            return raw.strftime("%Y-%m-%d")
        return None
    text = str(raw or "").strip()
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            dt = datetime.strptime(text, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
        else:
            if MIN_VALID_YEAR <= dt.year <= MAX_VALID_YEAR:
                return dt.strftime("%Y-%m-%d")
            return None
    return None


def _parse_b3_number(raw: object) -> float | None:
    if raw is None:
        return 0.0
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if math.isfinite(val) and val >= 0 else None
    text = str(raw).strip()
    if not text or text in {"-", "--", "N/A"}:
        return 0.0
    cleaned = text.replace("R$", "").replace("\xa0", "").replace(" ", "")
    if "," in cleaned and "." in cleaned:
        cleaned = (
            cleaned.replace(".", "").replace(",", ".")
            if cleaned.rfind(",") > cleaned.rfind(".")
            else cleaned.replace(",", "")
        )
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        val = float(cleaned)
    except ValueError:
        return None
    return val if math.isfinite(val) and val >= 0 else None


def _clean_b3_code(raw_code: str) -> str:
    code = re.sub(r"\s+", "", raw_code.strip().upper())
    match = FRACTIONAL_TICKER_RE.match(code)
    return match.group(1) if match else code


def clear_b3_ticker_cache() -> None:
    """Clear the in-memory cache of Yahoo Finance ticker classifications."""
    _TICKER_CLASS_CACHE.clear()


def _classify_b3_ticker_online(
    ticker: str,
    *,
    http_client: httpx.Client | None = None,
) -> tuple[str, str] | None:
    """Resolve an ambiguous B3 ``*11`` ticker into ``(asset_type, official_name)`` via Yahoo.

    Returns:
        Tuple ``(asset_type, official_name)`` if resolved, otherwise ``None``.
    """
    cached = _TICKER_CLASS_CACHE.get(ticker)
    if cached is not None:
        return cached

    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(f'{ticker}.SA', safe='')}"

    def _query(client: httpx.Client) -> tuple[str, str] | None:
        try:
            resp = client.get(
                url,
                params={"interval": "1d", "range": "5d"},
                headers=YAHOO_HEADERS,
                timeout=4.0,
            )
            if resp.status_code != HTTP_OK:
                log_upstream_error(
                    logger,
                    provider="yahoo-b3-meta",
                    target=f"{ticker}.SA",
                    status_code=resp.status_code,
                    error=getattr(resp, "text", ""),
                )
                return None
            results = resp.json().get("chart", {}).get("result") or []
            if not results:
                return None
            meta = results[0].get("meta") or {}
            inst_type = str(meta.get("instrumentType") or "").upper()
            official_name = re.sub(
                r"\s+", " ", str(meta.get("longName") or meta.get("shortName") or "").strip()
            )
            name_norm = _norm(f"{meta.get('shortName') or ''} {meta.get('longName') or ''}")
        except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError) as exc:
            log_upstream_error(logger, provider="yahoo-b3-meta", target=f"{ticker}.SA", error=exc)
            return None

        if any(kw in name_norm for kw in FII_NAME_KEYWORDS):
            resolved = "FII"
        elif inst_type == "ETF" or any(kw in name_norm for kw in ETF_NAME_KEYWORDS):
            resolved = "ETF"
        elif inst_type == "EQUITY":
            resolved = "Ação"
        else:
            return None
        pair = (resolved, official_name)
        _TICKER_CLASS_CACHE.set(ticker, pair)
        return pair

    if http_client is not None:
        return _query(http_client)
    with httpx.Client() as client:
        return _query(client)


def _infer_b3_asset_type(
    product: str,
    ticker: str,
    *,
    http_client: httpx.Client | None = None,
    resolve_online: bool = True,
) -> tuple[str, str]:
    """Infer ``(asset_type, enriched_product)`` from a B3 product description and ticker.

    Returns:
        Tuple ``(asset_type, enriched_product)``.
    """
    norm_prod = _norm(product)
    result = "Ação"
    enriched = product
    if "tesouro" in norm_prod:
        result = "Tesouro Direto"
    elif any(kw in norm_prod for kw in ("cdb", "rdb", "lci", "lca", "cri ", "cra ", "debenture")):
        is_pre = "prefix" in norm_prod or "pre-fix" in norm_prod or "pre fix" in norm_prod
        result = "Renda Fixa Pré Fixada" if is_pre else "Renda Fixa Pós-Fixada"
    elif ticker:
        if BDR_TICKER_RE.match(ticker):
            result = "BDR"
        elif any(kw in norm_prod for kw in FII_NAME_KEYWORDS):
            result = "FII"
        elif any(kw in norm_prod for kw in ETF_NAME_KEYWORDS):
            result = "ETF"
        elif any(kw in norm_prod for kw in UNIT_NAME_KEYWORDS):
            result = "Ação"
        elif ticker.endswith("11"):
            online = (
                _classify_b3_ticker_online(ticker, http_client=http_client)
                if resolve_online
                else None
            )
            if online is not None:
                result, official_name = online
                if official_name and product.strip().upper() == ticker:
                    enriched = f"{ticker} - {official_name}"
            else:
                result = "FII"
    return result, enriched


def _match_header(
    row: tuple[object, ...],
    spec: tuple[tuple[str, tuple[str, ...]], ...],
) -> dict[str, int] | None:
    cells = [_norm(c) for c in row]
    mapping: dict[str, int] = {}
    for field, aliases in spec:
        idx = next((i for i, cell in enumerate(cells) if cell in aliases), None)
        if idx is None:
            return None
        mapping[field] = idx
    return mapping


def _build_fingerprint(
    row: dict[str, Any],
    occurrence: int,
) -> str:
    base = (
        f"{row['date']}|{row['product']}|{row['asset_type']}|{row['operation']}|"
        f"{row['institution']}|{row['unit_price']:.8f}|{row['quantity']:.8f}|"
        f"{row['total_value']:.8f}|{occurrence}"
    )
    return hashlib.sha256(base.encode("utf-8")).hexdigest()[:32]


def _make_error(row: int, column: str, value: object, reason: str, hint: str) -> dict[str, Any]:
    return {
        "row": row,
        "column": column,
        "value": "" if value is None else str(value)[:80],
        "reason": reason,
        "hint": hint,
    }


def _map_mov_operation(movement_norm: str, direction_norm: str) -> str | None:
    if movement_norm == B3_MOV_TRANSFER_LIQ:
        if direction_norm == "credito":
            return "Aplicação"
        if direction_norm == "debito":
            return "Resgate"
        return None
    if movement_norm in B3_MOV_BUY_TYPES:
        return "Aplicação"
    if movement_norm in B3_MOV_SELL_TYPES:
        return "Resgate"
    return B3_MOV_INCOME_MAP.get(movement_norm)


def _parse_b3_movimentacao(
    data_rows: list[tuple[int, tuple[object, ...]]],
    cols: dict[str, int],
    *,
    http_client: httpx.Client | None = None,
    resolve_online: bool = True,
) -> tuple[list[dict[str, Any]], int]:
    parsed: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    ignored_count = 0
    seen_keys: Counter[tuple[Any, ...]] = Counter()

    for row_num, row in data_rows:
        if all(cell is None or str(cell).strip() == "" for cell in row):
            continue

        def _cell(field: str, current_row: tuple[object, ...] = row) -> object:
            idx = cols[field]
            return current_row[idx] if idx < len(current_row) else None

        direction_norm = _norm(_cell("direction"))
        movement_raw = _cell("movement")
        movement_norm = _norm(movement_raw)
        operation = _map_mov_operation(movement_norm, direction_norm)
        if operation is None:
            ignored_count += 1
            continue

        date_iso = _parse_b3_date(_cell("date"))
        if date_iso is None:
            errors.append(
                _make_error(
                    row_num, "Data", _cell("date"), "Data inválida.", "Use formato DD/MM/AAAA."
                )
            )
            continue

        product = re.sub(r"\s+", " ", str(_cell("product") or "").strip())
        if not product:
            errors.append(
                _make_error(
                    row_num,
                    "Produto",
                    _cell("product"),
                    "Produto não informado.",
                    "Informe o ativo.",
                )
            )
            continue

        qty = _parse_b3_number(_cell("quantity"))
        unit_price = _parse_b3_number(_cell("unit_price"))
        total_value = _parse_b3_number(_cell("total_value"))
        if qty is None or unit_price is None or total_value is None:
            errors.append(
                _make_error(
                    row_num,
                    "Quantidade / Preço",
                    f"{_cell('quantity')} | {_cell('unit_price')}",
                    "Valor numérico inválido.",
                    "Verifique se Quantidade, Preço unitário e Valor da Operação são numéricos.",
                )
            )
            continue

        if total_value == 0.0 and qty > 0 and unit_price > 0:
            total_value = qty * unit_price
        elif unit_price == 0.0 and qty > 0 and total_value > 0:
            unit_price = total_value / qty

        ticker_match = TICKER_PREFIX_RE.match(product.upper())
        ticker = _clean_b3_code(ticker_match.group(1)) if ticker_match else ""
        asset_type, product = _infer_b3_asset_type(
            product, ticker, http_client=http_client, resolve_online=resolve_online
        )
        institution = _normalize_b3_institution(_cell("institution"))

        rec: dict[str, Any] = {
            "date": date_iso,
            "product": product,
            "asset_type": asset_type,
            "operation": operation,
            "institution": institution,
            "connection": "B3",
            "unit_price": unit_price,
            "quantity": qty,
            "cost": 0.0,
            "exchange_rate": 0.0,
            "total_value": total_value,
            "source_order": len(parsed) + 1,
            "notes": f"Importado B3 ({str(movement_raw).strip()})",
        }
        key = (
            rec["date"],
            rec["product"],
            rec["operation"],
            rec["institution"],
            round(rec["unit_price"], 6),
            round(rec["quantity"], 8),
            round(rec["total_value"], 6),
        )
        seen_keys[key] += 1
        rec["fingerprint"] = _build_fingerprint(rec, seen_keys[key])
        parsed.append(rec)

    if errors:
        raise ValidationError(
            f"A planilha B3 contém {len(errors)} erro(s). Nenhum dado foi importado.",
            errors=errors[:MAX_REPORTED_ERRORS],
        )
    if not parsed:
        raise ValidationError("Nenhuma movimentação importável encontrada na planilha B3.")
    return parsed, ignored_count


def _parse_b3_negociacao(
    data_rows: list[tuple[int, tuple[object, ...]]],
    cols: dict[str, int],
    *,
    http_client: httpx.Client | None = None,
    resolve_online: bool = True,
) -> tuple[list[dict[str, Any]], int]:
    parsed: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    seen_keys: Counter[tuple[Any, ...]] = Counter()

    for row_num, row in data_rows:
        if all(cell is None or str(cell).strip() == "" for cell in row):
            continue

        def _cell(field: str, current_row: tuple[object, ...] = row) -> object:
            idx = cols[field]
            return current_row[idx] if idx < len(current_row) else None

        date_iso = _parse_b3_date(_cell("date"))
        if date_iso is None:
            errors.append(
                _make_error(
                    row_num,
                    "Data do Negócio",
                    _cell("date"),
                    "Data inválida.",
                    "Use formato DD/MM/AAAA.",
                )
            )
            continue

        side_norm = _norm(_cell("side"))
        if side_norm == "compra":
            operation = "Aplicação"
        elif side_norm == "venda":
            operation = "Resgate"
        else:
            errors.append(
                _make_error(
                    row_num,
                    "Tipo de Movimentação",
                    _cell("side"),
                    f"Tipo de movimentação inválido: {_cell('side')!r}.",
                    "Use Compra ou Venda.",
                )
            )
            continue

        code = _clean_b3_code(str(_cell("code") or ""))
        if not code:
            errors.append(
                _make_error(
                    row_num,
                    "Código de Negociação",
                    _cell("code"),
                    "Código de negociação não informado.",
                    "Informe o ticker (ex.: PETR4, HGLG11).",
                )
            )
            continue

        qty = _parse_b3_number(_cell("quantity"))
        unit_price = _parse_b3_number(_cell("unit_price"))
        total_value = _parse_b3_number(_cell("total_value"))
        if qty is None or unit_price is None or total_value is None or qty <= 0 or unit_price <= 0:
            errors.append(
                _make_error(
                    row_num,
                    "Quantidade / Preço",
                    f"{_cell('quantity')} | {_cell('unit_price')}",
                    "Quantidade e Preço devem ser números positivos.",
                    "Verifique os valores numéricos na planilha da B3.",
                )
            )
            continue

        if total_value == 0.0:
            total_value = qty * unit_price

        asset_type, product = _infer_b3_asset_type(
            code, code, http_client=http_client, resolve_online=resolve_online
        )
        institution = _normalize_b3_institution(_cell("institution"))

        rec: dict[str, Any] = {
            "date": date_iso,
            "product": product,
            "asset_type": asset_type,
            "operation": operation,
            "institution": institution,
            "connection": "B3",
            "unit_price": unit_price,
            "quantity": qty,
            "cost": 0.0,
            "exchange_rate": 0.0,
            "total_value": total_value,
            "source_order": len(parsed) + 1,
            "notes": "Importado B3 (Negociação)",
        }
        key = (
            rec["date"],
            rec["product"],
            rec["operation"],
            rec["institution"],
            round(rec["unit_price"], 6),
            round(rec["quantity"], 8),
            round(rec["total_value"], 6),
        )
        seen_keys[key] += 1
        rec["fingerprint"] = _build_fingerprint(rec, seen_keys[key])
        parsed.append(rec)

    if errors:
        raise ValidationError(
            f"A planilha B3 contém {len(errors)} erro(s). Nenhum dado foi importado.",
            errors=errors[:MAX_REPORTED_ERRORS],
        )
    if not parsed:
        raise ValidationError("Nenhuma negociação encontrada na planilha B3.")
    return parsed, 0


def parse_b3_rows(
    rows: list[tuple[object, ...]],
    *,
    http_client: httpx.Client | None = None,
    resolve_online: bool = True,
) -> tuple[list[dict[str, Any]], str, int]:
    """Auto-detect and parse B3 Movimentação or Negociação spreadsheet rows.

    Args:
        rows: Sheet rows read from an uploaded ``.xlsx`` workbook.
        http_client: Optional ``httpx.Client`` override for classifying bare ``*11`` tickers.
        resolve_online: Whether to query Yahoo Finance for ambiguous ``*11`` tickers.

    Returns:
        Tuple ``(records, b3_format, ignored_rows)`` where ``b3_format`` is
        ``"movimentacao"`` or ``"negociacao"``.

    Raises:
        ValidationError: If the workbook header does not match B3 formats or rows fail validation.
    """
    for idx, row in enumerate(rows[:10]):
        mov_cols = _match_header(row, B3_MOV_REQUIRED)
        if mov_cols is not None:
            data_rows = [(i + 1, r) for i, r in enumerate(rows[idx + 1 :], start=idx + 1)]
            records, ignored = _parse_b3_movimentacao(
                data_rows, mov_cols, http_client=http_client, resolve_online=resolve_online
            )
            return records, "movimentacao", ignored

        neg_cols = _match_header(row, B3_NEG_REQUIRED)
        if neg_cols is not None:
            data_rows = [(i + 1, r) for i, r in enumerate(rows[idx + 1 :], start=idx + 1)]
            records, ignored = _parse_b3_negociacao(
                data_rows, neg_cols, http_client=http_client, resolve_online=resolve_online
            )
            return records, "negociacao", ignored

    raise ValidationError(
        "Cabeçalho da B3 não reconhecido. Envie o arquivo .xlsx exportado da Área do Investidor "
        "da B3 (Extrato de Movimentação ou Negociação)."
    )
