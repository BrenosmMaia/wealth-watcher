"""Business service for Kinvo spreadsheet parsing and ledger seeding."""

from __future__ import annotations

import hashlib
import io
import logging
import math
import re
import zipfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import openpyxl

from wealth_watcher.core.config import BASE_DIR, INSTITUTION_MAP
from wealth_watcher.models.domain import ResourceNotFoundError, ValidationError
from wealth_watcher.repositories import PriceRepository, TransactionRepository

logger = logging.getLogger(__name__)

MIN_VALID_YEAR = 1970
MAX_VALID_YEAR = 2100
MAX_XLSX_BYTES = 10 * 1024 * 1024
MAX_XLSX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
MAX_XLSX_ENTRIES = 256
MAX_XLSX_ROWS = 50_000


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
