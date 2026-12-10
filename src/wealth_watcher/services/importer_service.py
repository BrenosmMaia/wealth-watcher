"""Business service for Kinvo spreadsheet parsing and ledger seeding."""

from __future__ import annotations

import csv
import hashlib
import io
import logging
import math
import re
import unicodedata
import zipfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import openpyxl

from wealth_watcher.core.config import BASE_DIR, INSTITUTION_MAP
from wealth_watcher.models.domain import ResourceNotFoundError, ValidationError
from wealth_watcher.repositories import PriceRepository, TransactionRepository
from wealth_watcher.services.b3_importer import parse_b3_rows

logger = logging.getLogger(__name__)

MIN_VALID_YEAR = 1970
MAX_VALID_YEAR = 2100
MAX_XLSX_BYTES = 10 * 1024 * 1024
MAX_XLSX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
MAX_XLSX_ENTRIES = 256
MAX_XLSX_ROWS = 50_000
MAX_REPORTED_ERRORS = 25

WW_REQUIRED_COLUMNS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("date", "Data", ("data",)),
    ("product", "Ativo", ("ativo", "produto", "ticker")),
    ("asset_type", "Tipo", ("tipo", "classe", "categoria")),
    ("operation", "Operação", ("operacao", "descricao")),
    ("quantity", "Quantidade", ("quantidade", "qtd", "qtde")),
    ("unit_price", "Preço Unitário", ("preco unitario", "preco", "valor unitario", "valor")),
    ("institution", "Instituição", ("instituicao", "corretora", "banco")),
)

WW_OPTIONAL_COLUMNS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("rate", "Taxa", ("taxa", "rentabilidade", "taxa contratada", "indexador")),
    ("cost", "Taxas", ("taxas", "custo", "custos", "corretagem")),
    ("total_value", "Valor Total", ("valor total", "total")),
)

WW_ASSET_TYPE_ALIASES: dict[str, str] = {
    "acao": "Ação",
    "acoes": "Ação",
    "fii": "FII",
    "fiis": "FII",
    "fundo imobiliario": "FII",
    "bdr": "BDR",
    "bdrs": "BDR",
    "etf": "ETF",
    "etfs": "ETF",
    "cripto": "Criptomoeda",
    "criptomoeda": "Criptomoeda",
    "criptomoedas": "Criptomoeda",
    "tesouro": "Tesouro Direto",
    "tesouro direto": "Tesouro Direto",
    "renda fixa pos-fixada": "Renda Fixa Pós-Fixada",
    "renda fixa pos fixada": "Renda Fixa Pós-Fixada",
    "pos-fixada": "Renda Fixa Pós-Fixada",
    "pos fixada": "Renda Fixa Pós-Fixada",
    "renda fixa pre-fixada": "Renda Fixa Pré Fixada",
    "renda fixa pre fixada": "Renda Fixa Pré Fixada",
    "pre-fixada": "Renda Fixa Pré Fixada",
    "pre fixada": "Renda Fixa Pré Fixada",
    "fundo": "Fundo",
    "fundos": "Fundo",
    "fundo multimercado": "Fundo",
    "fundo de acoes": "Fundo",
    "fundo de renda fixa": "Fundo",
    "moeda": "Moeda",
    "moedas": "Moeda",
    "outros": "Outros",
    "outro": "Outros",
}

WW_OPERATION_ALIASES: dict[str, str] = {
    "compra": "Aplicação",
    "aplicacao": "Aplicação",
    "venda": "Resgate",
    "resgate": "Resgate",
    "dividendo": "Dividendo",
    "dividendos": "Dividendo",
    "jcp": "JCP",
    "rendimento": "Rendimento",
    "rendimentos": "Rendimento",
}

WW_ALLOWED_TYPES_HINT = (
    "Use um dos tipos aceitos: Ação, FII, BDR, ETF, Criptomoeda, Tesouro Direto, "
    "Renda Fixa Pós-Fixada, Renda Fixa Pré Fixada, Fundo, Moeda ou Outros."
)
WW_ALLOWED_OPS_HINT = (
    "Use Compra, Venda, Dividendo, JCP, Rendimento ou Desdobramento (ex.: Desdobramento 1 para 2)."
)


def normalize_institution(raw: object) -> str:
    """Normalize brokerage or bank names into a consistent display label.

    Args:
        raw: Raw institution value from a spreadsheet cell or API payload.

    Returns:
        Normalized institution name.
    """
    if raw is None:
        return "Não informada"
    cleaned = re.sub(r"\s+", " ", str(raw).strip())
    return INSTITUTION_MAP.get(cleaned.upper(), cleaned or "Não informada")


def _check_date_bounds(dt: datetime) -> str:
    if not (MIN_VALID_YEAR <= dt.year <= MAX_VALID_YEAR):
        raise ValueError(f"Data fora do intervalo permitido ({MIN_VALID_YEAR}-{MAX_VALID_YEAR})")
    return dt.strftime("%Y-%m-%d")


def normalize_date(raw: object) -> str:
    """Convert supported date representations into a validated ISO ``YYYY-MM-DD`` string.

    Args:
        raw: Raw date cell value (``datetime`` or formatted string).

    Returns:
        ISO-formatted date string within the supported year range.

    Raises:
        ValueError: If the date string is invalid or outside the allowed year range.
    """
    if isinstance(raw, datetime):
        return _check_date_bounds(raw)
    text = str(raw or "").strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d", "%d/%m/%y"):
        try:
            parsed = datetime.strptime(text, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
        else:
            return _check_date_bounds(parsed)
    raise ValueError(f"Formato de data inválido: {raw!r}")


def parse_number(raw: object) -> float:
    """Parse Brazilian or US-formatted numeric strings into a finite float.

    Args:
        raw: Raw numeric value from a spreadsheet cell or payload.

    Returns:
        Parsed floating-point value, defaulting to ``0.0`` when blank.

    Raises:
        ValueError: If the parsed number is not finite (``NaN`` or ``Infinity``).
    """
    if raw is None or raw == "":
        return 0.0
    if isinstance(raw, (int, float)):
        val = float(raw)
        if not math.isfinite(val):
            raise ValueError("Valor numérico inválido")
        return val
    text = str(raw).strip().replace("R$", "").strip()
    if not text:
        return 0.0
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        text = text.replace(",", ".")
    val = float(text)
    if not math.isfinite(val):
        raise ValueError("Valor numérico inválido")
    return val


def make_fingerprint(
    *,
    date: str,
    product: str,
    operation: str,
    institution: str,
    unit_price: float,
    quantity: float,
    total_value: float,
    occurrence: int = 1,
) -> str:
    """Compute a deterministic hash fingerprint for transaction deduplication.

    Args:
        date: ISO transaction date.
        product: Asset product name.
        operation: Operation label (e.g., ``Aplicação``).
        institution: Normalized institution name.
        unit_price: Unit execution price.
        quantity: Executed quantity.
        total_value: Total transaction amount.
        occurrence: Intra-file occurrence index for identical rows.

    Returns:
        24-character hexadecimal SHA-256 prefix.
    """
    key = (
        f"{date}|{product.strip()}|{operation.strip()}|{institution.strip()}|"
        f"{unit_price:.8f}|{quantity:.8f}|{total_value:.4f}|{occurrence}"
    )
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]


def _get_cell(row: tuple[object, ...], col_idx: dict[str, int], *names: str) -> object:
    for name in names:
        idx = col_idx.get(name.lower())
        if idx is not None and idx < len(row):
            return row[idx]
    return None


def _validate_xlsx_archive(source: Path | bytes) -> None:
    """Inspect ``.xlsx`` ZIP container limits and reject DTD/ENTITY XML declarations.

    Args:
        source: Path to an ``.xlsx`` file or raw file bytes.

    Raises:
        ValidationError: If size, entry count, decompression ratio, or XML safety limits fail.
    """
    raw_size = len(source) if isinstance(source, bytes) else source.stat().st_size
    if raw_size > MAX_XLSX_BYTES:
        raise ValidationError("Arquivo excede o limite máximo permitido de 10 MB")

    archive_input: io.BytesIO | Path = io.BytesIO(source) if isinstance(source, bytes) else source
    with zipfile.ZipFile(archive_input, "r") as zf:
        infos = zf.infolist()
        if len(infos) > MAX_XLSX_ENTRIES:
            raise ValidationError("Planilha contém entradas internas em excesso")

        total_uncompressed = 0
        for info in infos:
            total_uncompressed += info.file_size
            if total_uncompressed > MAX_XLSX_UNCOMPRESSED_BYTES:
                raise ValidationError("Planilha excede o limite seguro de descompressão")

        for info in infos:
            if info.filename.lower().endswith((".xml", ".rels")):
                xml_bytes = zf.read(info).lower()
                if b"<!doctype" in xml_bytes or b"<!entity" in xml_bytes:
                    raise ValidationError(
                        "Planilha rejeitada: declarações XML DTD/ENTITY não são permitidas"
                    )


def parse_kinvo_xlsx(source: Path | bytes) -> list[dict[str, Any]]:
    """Parse a Kinvo portfolio statement ``.xlsx`` into normalized records.

    Args:
        source: Path to an ``.xlsx`` file or raw file bytes.

    Returns:
        List of normalized transaction dictionaries ready for database import.

    Raises:
        ValidationError: If archive safety checks or row limits are exceeded.
    """
    _validate_xlsx_archive(source)

    wb = (
        openpyxl.load_workbook(io.BytesIO(source), data_only=True, read_only=True)
        if isinstance(source, bytes)
        else openpyxl.load_workbook(str(source), data_only=True, read_only=True)
    )
    try:
        ws = wb["Extrato"] if "Extrato" in wb.sheetnames else wb.active
        if ws is None:
            return []
        row_iter = ws.iter_rows(values_only=True)
        raw_header = next(row_iter, None)
        if raw_header is None:
            return []

        header_row = [str(cell).strip() if cell is not None else "" for cell in raw_header]
        col_idx = {name.lower(): idx for idx, name in enumerate(header_row) if name}

        parsed: list[dict[str, Any]] = []
        seen_counts: Counter[tuple[object, ...]] = Counter()

        for row_num, row in enumerate(row_iter, start=2):
            if row_num > MAX_XLSX_ROWS + 1:
                raise ValidationError(f"Planilha excede o limite máximo de {MAX_XLSX_ROWS} linhas")
            raw_date = _get_cell(row, col_idx, "Data")
            raw_product = _get_cell(row, col_idx, "Produto")
            if not raw_date or not raw_product:
                continue

            date_iso = normalize_date(raw_date)
            product = re.sub(r"\s+", " ", str(raw_product).strip())
            asset_type = str(_get_cell(row, col_idx, "Tipo") or "Outros").strip()
            operation = str(
                _get_cell(row, col_idx, "Descrição", "Descricao", "Operação", "Operacao")
                or "Aplicação"
            ).strip()
            institution = normalize_institution(
                _get_cell(row, col_idx, "Instituição", "Instituicao")
            )
            connection = str(_get_cell(row, col_idx, "Conexão", "Conexao") or "").strip()
            unit_price = parse_number(_get_cell(row, col_idx, "Valor", "Preço", "Preco"))
            quantity = parse_number(_get_cell(row, col_idx, "Quantidade", "Qtd"))
            cost = parse_number(_get_cell(row, col_idx, "Custo", "Taxa"))
            exchange_rate = parse_number(_get_cell(row, col_idx, "Câmbio", "Cambio"))
            total_value = parse_number(_get_cell(row, col_idx, "Valor Total", "Total"))

            if (
                total_value == 0.0
                and unit_price > 0
                and quantity > 0
                and "desdobramento" not in operation.lower()
            ):
                total_value = unit_price * quantity

            base_key = (
                date_iso,
                product,
                operation,
                institution,
                round(unit_price, 8),
                round(quantity, 8),
                round(total_value, 4),
            )
            seen_counts[base_key] += 1
            fp = make_fingerprint(
                date=date_iso,
                product=product,
                operation=operation,
                institution=institution,
                unit_price=unit_price,
                quantity=quantity,
                total_value=total_value,
                occurrence=seen_counts[base_key],
            )

            parsed.append(
                {
                    "date": date_iso,
                    "product": product,
                    "asset_type": asset_type,
                    "operation": operation,
                    "institution": institution,
                    "connection": connection,
                    "unit_price": unit_price,
                    "quantity": quantity,
                    "cost": cost,
                    "exchange_rate": exchange_rate,
                    "total_value": total_value,
                    "source_order": row_num,
                    "notes": "",
                    "fingerprint": fp,
                }
            )

        return parsed
    finally:
        wb.close()


def _normalize_key(raw: object) -> str:
    text = re.sub(r"\s+", " ", str(raw or "").strip()).lower()
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _make_row_error(
    *,
    row: int | None,
    column: str,
    value: object,
    reason: str,
    hint: str,
) -> dict[str, Any]:
    return {
        "row": row,
        "column": column,
        "value": "" if value is None else str(value).strip(),
        "reason": reason,
        "hint": hint,
    }


def _read_csv_rows(raw_bytes: bytes) -> list[tuple[object, ...]]:
    if len(raw_bytes) > MAX_XLSX_BYTES:
        raise ValidationError("Arquivo excede o limite máximo permitido de 10 MB")
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw_bytes.decode("latin-1")

    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return []
    first_line = lines[0]
    delimiter = ";" if first_line.count(";") > first_line.count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    rows: list[tuple[object, ...]] = []
    for idx, row in enumerate(reader, start=1):
        if idx > MAX_XLSX_ROWS + 1:
            raise ValidationError(f"Planilha excede o limite máximo de {MAX_XLSX_ROWS} linhas")
        rows.append(tuple(row))
    return rows


def _read_xlsx_rows(raw_bytes: bytes) -> list[tuple[object, ...]]:
    _validate_xlsx_archive(raw_bytes)
    wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), data_only=True, read_only=True)
    try:
        ws = wb.active
        if ws is None:
            return []
        rows: list[tuple[object, ...]] = []
        for idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
            if idx > MAX_XLSX_ROWS + 1:
                raise ValidationError(f"Planilha excede o limite máximo de {MAX_XLSX_ROWS} linhas")
            rows.append(tuple(row))
        return rows
    finally:
        wb.close()


def _resolve_ww_columns(raw_header: tuple[object, ...]) -> dict[str, int]:
    header_map = {
        _normalize_key(cell): idx for idx, cell in enumerate(raw_header) if str(cell or "").strip()
    }
    resolved: dict[str, int] = {}
    missing_errors: list[dict[str, Any]] = []

    for field, label, aliases in WW_REQUIRED_COLUMNS:
        idx = next((header_map[a] for a in aliases if a in header_map), None)
        if idx is None:
            missing_errors.append(
                _make_row_error(
                    row=1,
                    column=label,
                    value="",
                    reason=f"Coluna obrigatória '{label}' não encontrada no cabeçalho.",
                    hint=f"Adicione a coluna '{label}' na primeira linha da planilha.",
                )
            )
        else:
            resolved[field] = idx

    if missing_errors:
        names = ", ".join(err["column"] for err in missing_errors)
        raise ValidationError(
            f"Cabeçalho inválido: faltam as colunas obrigatórias ({names}).",
            errors=missing_errors,
        )

    for field, _label, aliases in WW_OPTIONAL_COLUMNS:
        idx = next((header_map[a] for a in aliases if a in header_map), None)
        if idx is not None:
            resolved[field] = idx

    return resolved


def _parse_ww_optional_number(
    raw: object,
    *,
    row_num: int,
    column: str,
    errors: list[dict[str, Any]],
) -> float:
    if raw is None or str(raw).strip() == "":
        return 0.0
    try:
        val = parse_number(raw)
    except ValueError:
        errors.append(
            _make_row_error(
                row=row_num,
                column=column,
                value=raw,
                reason=f"Valor numérico inválido em '{column}': {raw!r}.",
                hint="Use apenas números (ex.: 15,90 ou 15.90).",
            )
        )
        return 0.0
    if val < 0:
        errors.append(
            _make_row_error(
                row=row_num,
                column=column,
                value=raw,
                reason=f"'{column}' não pode ser negativo.",
                hint="Informe um valor maior ou igual a zero.",
            )
        )
        return 0.0
    return val


def _apply_ww_rate(product: str, asset_type: str, raw_rate: object) -> str:
    rate_text = re.sub(r"\s+", " ", str(raw_rate or "").strip())
    if not rate_text or not product:
        return product
    prod_low = product.lower()
    rate_low = rate_text.lower()
    if asset_type == "Renda Fixa Pós-Fixada" and "cdi" not in prod_low:
        suffix = rate_text if "cdi" in rate_low else f"{rate_text.rstrip('%').strip()}% CDI"
        return f"{product} ({suffix})"
    if asset_type == "Renda Fixa Pré Fixada" and "a.a" not in prod_low:
        suffix = rate_text if "a.a" in rate_low else f"{rate_text.rstrip('%').strip()}% a.a."
        return f"{product} ({suffix})"
    return product


def _validate_ww_core_fields(
    row: tuple[object, ...],
    cols: dict[str, int],
    row_num: int,
    errors: list[dict[str, Any]],
) -> tuple[str, str, str, str, str]:
    def _cell(field: str) -> object:
        idx = cols.get(field)
        return row[idx] if idx is not None and idx < len(row) else None

    raw_date = _cell("date")
    date_iso = ""
    if raw_date is None or str(raw_date).strip() == "":
        errors.append(
            _make_row_error(
                row=row_num,
                column="Data",
                value=raw_date,
                reason="Data não informada.",
                hint="Use o formato DD/MM/AAAA (ex.: 15/03/2026) ou AAAA-MM-DD.",
            )
        )
    else:
        try:
            date_iso = normalize_date(raw_date)
        except ValueError:
            errors.append(
                _make_row_error(
                    row=row_num,
                    column="Data",
                    value=raw_date,
                    reason=f"Data inválida: {raw_date!r}.",
                    hint="Use o formato DD/MM/AAAA (ex.: 15/03/2026) ou AAAA-MM-DD.",
                )
            )

    raw_product = _cell("product")
    product = re.sub(r"\s+", " ", str(raw_product or "").strip())
    if not product:
        errors.append(
            _make_row_error(
                row=row_num,
                column="Ativo",
                value=raw_product,
                reason="Nome ou ticker do ativo não informado.",
                hint="Informe o ticker ou nome do ativo (ex.: PETR4, HGLG11, Tesouro IPCA+ 2029).",
            )
        )

    raw_type = _cell("asset_type")
    norm_type = _normalize_key(raw_type)
    asset_type = WW_ASSET_TYPE_ALIASES.get(norm_type, "")
    if not asset_type:
        errors.append(
            _make_row_error(
                row=row_num,
                column="Tipo",
                value=raw_type,
                reason=f"Tipo de ativo desconhecido: {raw_type!r}.",
                hint=WW_ALLOWED_TYPES_HINT,
            )
        )
    else:
        product = _apply_ww_rate(product, asset_type, _cell("rate"))

    raw_op = _cell("operation")
    op_text = re.sub(r"\s+", " ", str(raw_op or "").strip())
    norm_op = _normalize_key(op_text)
    if norm_op in WW_OPERATION_ALIASES:
        operation = WW_OPERATION_ALIASES[norm_op]
    elif norm_op.startswith(("desdobramento", "grupamento")):
        operation = op_text
    else:
        operation = ""
        errors.append(
            _make_row_error(
                row=row_num,
                column="Operação",
                value=raw_op,
                reason=f"Operação inválida: {raw_op!r}.",
                hint=WW_ALLOWED_OPS_HINT,
            )
        )

    raw_inst = _cell("institution")
    inst_text = str(raw_inst or "").strip()
    if not inst_text:
        institution = ""
        errors.append(
            _make_row_error(
                row=row_num,
                column="Instituição",
                value=raw_inst,
                reason="Instituição não informada.",
                hint="Informe a corretora ou banco (ex.: Nubank, Banco Inter, Binance).",
            )
        )
    else:
        institution = normalize_institution(inst_text)

    return date_iso, product, asset_type, operation, institution


def _validate_ww_numeric_fields(
    row: tuple[object, ...],
    cols: dict[str, int],
    row_num: int,
    operation: str,
    errors: list[dict[str, Any]],
) -> tuple[float, float, float, float]:
    def _cell(field: str) -> object:
        idx = cols.get(field)
        return row[idx] if idx is not None and idx < len(row) else None

    qty = _parse_ww_optional_number(
        _cell("quantity"), row_num=row_num, column="Quantidade", errors=errors
    )
    unit_price = _parse_ww_optional_number(
        _cell("unit_price"), row_num=row_num, column="Preço Unitário", errors=errors
    )
    cost = _parse_ww_optional_number(_cell("cost"), row_num=row_num, column="Taxas", errors=errors)
    total_value = _parse_ww_optional_number(
        _cell("total_value"), row_num=row_num, column="Valor Total", errors=errors
    )

    is_trade = operation in {"Aplicação", "Resgate"}
    if is_trade and qty <= 0:
        errors.append(
            _make_row_error(
                row=row_num,
                column="Quantidade",
                value=_cell("quantity"),
                reason="Quantidade deve ser maior que zero para Compra ou Venda.",
                hint="Informe um número positivo (ex.: 10 ou 0,005).",
            )
        )
    if is_trade and unit_price <= 0 and total_value <= 0:
        errors.append(
            _make_row_error(
                row=row_num,
                column="Preço Unitário",
                value=_cell("unit_price"),
                reason="Preço Unitário deve ser maior que zero para Compra ou Venda.",
                hint="Informe o preço unitário da operação (ex.: 38,50).",
            )
        )

    is_split = "desdobramento" in operation.lower() or "grupamento" in operation.lower()
    if total_value == 0.0 and unit_price > 0 and qty > 0 and not is_split:
        total_value = unit_price * qty
    elif unit_price == 0.0 and total_value > 0 and qty > 0 and not is_split:
        unit_price = total_value / qty

    return qty, unit_price, cost, total_value


def parse_wealth_watcher_spreadsheet(filename: str, raw_bytes: bytes) -> list[dict[str, Any]]:
    """Parse and atomically validate a Wealth Watcher ``.xlsx`` or ``.csv`` spreadsheet.

    Args:
        filename: Original uploaded filename (used to detect ``.xlsx`` vs ``.csv``).
        raw_bytes: Raw file bytes.

    Returns:
        List of normalized transaction dictionaries ready for database import.

    Raises:
        ValidationError: If headers or any row contain validation errors.
    """
    ext = Path(filename).suffix.lower()
    rows = _read_csv_rows(raw_bytes) if ext == ".csv" else _read_xlsx_rows(raw_bytes)
    if not rows:
        raise ValidationError(
            "A planilha está vazia. Preencha o cabeçalho e pelo menos uma movimentação."
        )

    cols = _resolve_ww_columns(rows[0])
    parsed: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    seen_counts: Counter[tuple[object, ...]] = Counter()

    for row_num, row in enumerate(rows[1:], start=2):
        if not any(cell is not None and str(cell).strip() != "" for cell in row):
            continue

        row_errors: list[dict[str, Any]] = []
        date_iso, product, asset_type, operation, institution = _validate_ww_core_fields(
            row, cols, row_num, row_errors
        )
        qty, unit_price, cost, total_value = _validate_ww_numeric_fields(
            row, cols, row_num, operation, row_errors
        )

        if row_errors:
            errors.extend(row_errors)
            continue

        base_key = (
            date_iso,
            product,
            operation,
            institution,
            round(unit_price, 8),
            round(qty, 8),
            round(total_value, 4),
        )
        seen_counts[base_key] += 1
        fp = make_fingerprint(
            date=date_iso,
            product=product,
            operation=operation,
            institution=institution,
            unit_price=unit_price,
            quantity=qty,
            total_value=total_value,
            occurrence=seen_counts[base_key],
        )

        parsed.append(
            {
                "date": date_iso,
                "product": product,
                "asset_type": asset_type,
                "operation": operation,
                "institution": institution,
                "connection": "Wealth Watcher",
                "unit_price": unit_price,
                "quantity": qty,
                "cost": cost,
                "exchange_rate": 0.0,
                "total_value": total_value,
                "source_order": row_num,
                "notes": "",
                "fingerprint": fp,
            }
        )

    if errors:
        total_err = len(errors)
        raise ValidationError(
            f"A planilha contém {total_err} erro(s). Nenhum dado foi importado — "
            "corrija os itens abaixo e envie novamente.",
            errors=errors[:MAX_REPORTED_ERRORS],
        )

    if not parsed:
        raise ValidationError(
            "Nenhuma movimentação encontrada na planilha. "
            "Adicione pelo menos uma linha abaixo do cabeçalho."
        )

    return parsed


def find_default_spreadsheet() -> Path | None:
    """Locate the default Kinvo ``.xlsx`` spreadsheet in the repository root.

    Returns:
        Path to the discovered spreadsheet, or ``None`` if no ``.xlsx`` exists.
    """
    xlsx_files = sorted(BASE_DIR.glob("*.xlsx"))
    for path in xlsx_files:
        if "kinvo" in path.name.lower():
            return path
    return xlsx_files[0] if xlsx_files else None


class ImporterService:
    """Service coordinating spreadsheet ingestion and database seeding."""

    def __init__(
        self,
        transaction_repo: TransactionRepository | None = None,
        price_repo: PriceRepository | None = None,
    ) -> None:
        """Initialize the importer service with repository dependencies.

        Args:
            transaction_repo: Transaction repository instance.
            price_repo: Price override repository instance.
        """
        self._tx_repo = transaction_repo or TransactionRepository()
        self._price_repo = price_repo or PriceRepository()

    def import_spreadsheet_bytes(
        self,
        *,
        filename: str,
        raw_bytes: bytes,
        template: str = "wealth_watcher",
        mode: str = "merge",
    ) -> dict[str, Any]:
        """Validate, parse, and import an uploaded Wealth Watcher or Kinvo spreadsheet.

        Args:
            filename: Original uploaded filename.
            raw_bytes: Raw spreadsheet bytes.
            template: Spreadsheet format (``"wealth_watcher"`` or ``"kinvo"``).
            mode: Import strategy (``"merge"`` or ``"replace"``).

        Returns:
            Import summary with filename, template, mode, and row counts.

        Raises:
            ValidationError: If template, mode, file type, or contents are invalid.
        """
        if template not in ("wealth_watcher", "b3", "kinvo"):
            raise ValidationError("Modelo inválido (use wealth_watcher, b3 ou kinvo)")
        if template == "kinvo":
            res = self.import_kinvo_bytes(filename=filename, raw_bytes=raw_bytes, mode=mode)
            return {**res, "template": "kinvo"}
        if template == "b3":
            return self.import_b3_bytes(filename=filename, raw_bytes=raw_bytes, mode=mode)

        ext = Path(filename or "").suffix.lower()
        if ext not in (".xlsx", ".csv"):
            raise ValidationError("Envie um arquivo .xlsx ou .csv no Modelo Wealth Watcher")
        if mode not in ("merge", "replace"):
            raise ValidationError("Modo inválido (use merge ou replace)")

        try:
            records = parse_wealth_watcher_spreadsheet(filename, raw_bytes)
        except ValidationError:
            raise
        except Exception as exc:
            logger.warning("Failed to parse Wealth Watcher spreadsheet '%s': %s", filename, exc)
            raise ValidationError("Erro ao ler planilha: arquivo inválido ou corrompido") from exc

        result = self._tx_repo.bulk_import(records, mode=mode)
        return {"filename": filename, "template": "wealth_watcher", "mode": mode, **result}

    def import_b3_bytes(
        self, *, filename: str, raw_bytes: bytes, mode: str = "merge"
    ) -> dict[str, Any]:
        """Validate, parse, and import an uploaded B3 (Área do Investidor) ``.xlsx`` file.

        Supports both official B3 *Movimentação* and *Negociação* exports.

        Args:
            filename: Original uploaded filename.
            raw_bytes: Binary workbook contents.
            mode: Import strategy (``"merge"`` or ``"replace"``).

        Returns:
            Import summary with filename, template, detected B3 format, mode, and row counts.

        Raises:
            ValidationError: If file type, mode, or workbook contents are invalid.
        """
        if not filename or not filename.lower().endswith(".xlsx"):
            raise ValidationError("Envie um arquivo .xlsx exportado da Área do Investidor da B3")
        if mode not in ("merge", "replace"):
            raise ValidationError("Modo inválido (use merge ou replace)")

        try:
            rows = _read_xlsx_rows(raw_bytes)
            records, b3_format, ignored = parse_b3_rows(rows)
        except ValidationError:
            raise
        except Exception as exc:
            logger.warning("Failed to parse B3 spreadsheet '%s': %s", filename, exc)
            raise ValidationError("Erro ao ler planilha: arquivo inválido ou corrompido") from exc

        result = self._tx_repo.bulk_import(records, mode=mode)
        return {
            "filename": filename,
            "template": "b3",
            "b3_format": b3_format,
            "ignored": ignored,
            "mode": mode,
            **result,
        }

    def import_kinvo_bytes(
        self, *, filename: str, raw_bytes: bytes, mode: str = "merge"
    ) -> dict[str, Any]:
        """Validate, parse, and import an uploaded Kinvo ``.xlsx`` payload.

        Args:
            filename: Original uploaded filename.
            raw_bytes: Binary workbook contents.
            mode: Import strategy (``"merge"`` or ``"replace"``).

        Returns:
            Import summary with filename, mode, and row counts.

        Raises:
            ValidationError: If file type, mode, or workbook contents are invalid.
        """
        if not filename or not filename.lower().endswith(".xlsx"):
            raise ValidationError("Envie um arquivo .xlsx exportado do Kinvo")
        if mode not in ("merge", "replace"):
            raise ValidationError("Modo inválido (use merge ou replace)")

        try:
            records = parse_kinvo_xlsx(raw_bytes)
        except ValidationError:
            raise
        except Exception as exc:
            logger.warning("Failed to parse Kinvo spreadsheet '%s': %s", filename, exc)
            raise ValidationError("Erro ao ler planilha: arquivo inválido ou corrompido") from exc

        if not records:
            raise ValidationError("Nenhuma transação encontrada na planilha")

        result = self._tx_repo.bulk_import(records, mode=mode)
        return {"filename": filename, "mode": mode, **result}

    def reset_to_default(self) -> dict[str, Any]:
        """Replace all transactions with the repository's default spreadsheet.

        Returns:
            Re-import summary dictionary.

        Raises:
            ResourceNotFoundError: If no default ``.xlsx`` exists in the repo root.
        """
        path = find_default_spreadsheet()
        if path is None:
            raise ResourceNotFoundError("Planilha padrão não encontrada no repositório")
        records = parse_kinvo_xlsx(path)
        result = self._tx_repo.bulk_import(records, mode="replace")
        self._price_repo.delete_all()
        return {"filename": path.name, **result}

    def seed_default_if_empty(self) -> dict[str, int] | None:
        """Import the default spreadsheet automatically when the ledger is empty.

        Returns:
            Import summary if seeded, or ``None`` if already populated.
        """
        if self._tx_repo.count() > 0:
            return None
        path = find_default_spreadsheet()
        if path is None:
            return None
        records = parse_kinvo_xlsx(path)
        return self._tx_repo.bulk_import(records, mode="merge")
