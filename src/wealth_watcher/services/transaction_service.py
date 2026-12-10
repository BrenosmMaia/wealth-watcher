"""Business service for ledger transactions CRUD, filtering, and CSV export."""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime
from typing import Any

from wealth_watcher.models.domain import ResourceNotFoundError, ValidationError
from wealth_watcher.models.schemas import TransactionPayload
from wealth_watcher.repositories import TransactionRepository

from .importer_service import make_fingerprint, normalize_date, normalize_institution

CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_csv_cell(value: object) -> str:
    """Neutralize spreadsheet formula prefixes to prevent CSV formula injection.

    Args:
        value: Raw cell value destined for CSV export.

    Returns:
        String value prefixed with a single quote if it starts with a formula trigger.
    """
    text = "" if value is None else str(value)
    stripped = text.lstrip(" \t\r\n")
    if text.startswith(CSV_FORMULA_PREFIXES) or stripped.startswith(CSV_FORMULA_PREFIXES):
        return f"'{text}"
    return text


def _matches_filters(
    row: dict[str, Any],
    *,
    asset_type: str | None,
    institution: str | None,
    operation: str | None,
    product: str | None,
    search: str | None,
    date_from: str | None,
    date_to: str | None,
) -> bool:
    op_ok = True
    if operation and operation != "all":
        op_ok = (
            "desdobramento" in row["operation"].lower()
            if operation == "Desdobramento"
            else row["operation"] == operation
        )
    search_ok = True
    if search:
        haystack = " ".join(
            [row["product"], row["institution"], row["operation"], row["notes"] or ""]
        ).lower()
        search_ok = search.strip().lower() in haystack

    return all(
        (
            not asset_type or asset_type == "all" or row["asset_type"] == asset_type,
            not institution or institution == "all" or row["institution"] == institution,
            op_ok,
            not product or product == "all" or row["product"] == product,
            not date_from or row["date"] >= date_from,
            not date_to or row["date"] <= date_to,
            search_ok,
        )
    )


class TransactionService:
    """Service layer managing transaction validation, filtering, and persistence."""

    def __init__(self, transaction_repo: TransactionRepository | None = None) -> None:
        """Initialize the transaction service.

        Args:
            transaction_repo: Transaction repository instance.
        """
        self._tx_repo = transaction_repo or TransactionRepository()

    def list_transactions(
        self,
        *,
        asset_type: str | None = None,
        institution: str | None = None,
        operation: str | None = None,
        product: str | None = None,
        search: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> dict[str, Any]:
        """List ledger transactions matching optional filter parameters.

        Args:
            asset_type: Optional asset class filter.
            institution: Optional institution filter.
            operation: Optional operation type filter.
            product: Optional exact product filter.
            search: Optional free-text search query.
            date_from: Inclusive start ISO date filter.
            date_to: Inclusive end ISO date filter.

        Returns:
            Dictionary with filtered rows, count, and filter dropdown metadata.
        """
        all_rows = self._tx_repo.list_reverse_chronological()
        filters_meta = {
            "asset_types": sorted({r["asset_type"] for r in all_rows}),
            "institutions": sorted({r["institution"] for r in all_rows}),
            "products": sorted({r["product"] for r in all_rows}),
        }
        filtered = [
            row
            for row in all_rows
            if _matches_filters(
                row,
                asset_type=asset_type,
                institution=institution,
                operation=operation,
                product=product,
                search=search,
                date_from=date_from,
                date_to=date_to,
            )
        ]
        return {"transactions": filtered, "total": len(filtered), "filters": filters_meta}

    def create_transaction(self, payload: TransactionPayload) -> dict[str, Any]:
        """Normalize and persist a new manual transaction.

        Args:
            payload: Validated transaction payload.

        Returns:
            Newly created transaction record.

        Raises:
            ValidationError: If the transaction date is invalid or out of range.
        """
        try:
            date_iso = normalize_date(payload.date)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        institution = normalize_institution(payload.institution)
        product = payload.product.strip()
        total_value = (
            payload.total_value
            if payload.total_value is not None
            else payload.unit_price * payload.quantity
        )
        fp = make_fingerprint(
            date=date_iso,
            product=product,
            operation=payload.operation,
            institution=institution,
            unit_price=payload.unit_price,
            quantity=payload.quantity,
            total_value=total_value,
            occurrence=int(datetime.now(tz=UTC).timestamp()),
        )
        return self._tx_repo.create(
            {
                "date": date_iso,
                "product": product,
                "asset_type": payload.asset_type.strip(),
                "operation": payload.operation.strip(),
                "institution": institution,
                "connection": payload.connection.strip(),
                "unit_price": payload.unit_price,
                "quantity": payload.quantity,
                "cost": payload.cost,
                "exchange_rate": payload.exchange_rate,
                "total_value": total_value,
                "source_order": 0,
                "notes": payload.notes.strip(),
                "fingerprint": fp,
            }
        )

    def update_transaction(self, tx_id: int, payload: TransactionPayload) -> dict[str, Any]:
        """Normalize and update an existing transaction by ID.

        Args:
            tx_id: Transaction primary key.
            payload: Replacement transaction attributes.

        Returns:
            Updated transaction record.

        Raises:
            ValidationError: If the transaction date is invalid or out of range.
            ResourceNotFoundError: If no transaction exists with ``tx_id``.
        """
        try:
            date_iso = normalize_date(payload.date)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        institution = normalize_institution(payload.institution)
        product = payload.product.strip()
        total_value = (
            payload.total_value
            if payload.total_value is not None
            else payload.unit_price * payload.quantity
        )
        updated = self._tx_repo.update(
            tx_id,
            {
                "date": date_iso,
                "product": product,
                "asset_type": payload.asset_type.strip(),
                "operation": payload.operation.strip(),
                "institution": institution,
                "connection": payload.connection.strip(),
                "unit_price": payload.unit_price,
                "quantity": payload.quantity,
                "cost": payload.cost,
                "exchange_rate": payload.exchange_rate,
                "total_value": total_value,
                "notes": payload.notes.strip(),
            },
        )
        if updated is None:
            raise ResourceNotFoundError("Lançamento não encontrado")
        return updated

    def delete_transaction(self, tx_id: int) -> dict[str, Any]:
        """Delete a transaction by ID.

        Args:
            tx_id: Transaction primary key.

        Returns:
            Deletion confirmation dictionary.

        Raises:
            ResourceNotFoundError: If no transaction exists with ``tx_id``.
        """
        if not self._tx_repo.delete(tx_id):
            raise ResourceNotFoundError("Lançamento não encontrado")
        return {"status": "deleted", "id": tx_id}

    def export_csv_bytes(self) -> bytes:
        """Render all transactions into a Modelo Wealth Watcher UTF-8 CSV payload.

        The exported columns match the native Wealth Watcher spreadsheet template so
        the downloaded file can be re-imported directly without modification.

        Returns:
            UTF-8-SIG encoded CSV bytes ready for HTTP download.
        """
        rows = self._tx_repo.list_reverse_chronological()
        op_export_map = {"Aplicação": "Compra", "Resgate": "Venda"}
        buffer = io.StringIO()
        writer = csv.writer(buffer, delimiter=";")
        writer.writerow(
            [
                "Data",
                "Ativo",
                "Tipo",
                "Operação",
                "Quantidade",
                "Preço Unitário",
                "Instituição",
                "Taxa",
                "Taxas",
                "Valor Total",
                "Observações",
            ]
        )
        for r in rows:
            op_label = op_export_map.get(r["operation"], r["operation"])
            writer.writerow(
                [
                    sanitize_csv_cell(r["date"]),
                    sanitize_csv_cell(r["product"]),
                    sanitize_csv_cell(r["asset_type"]),
                    sanitize_csv_cell(op_label),
                    f"{r['quantity']:.8f}".rstrip("0").rstrip(".") or "0",
                    f"{r['unit_price']:.6f}".rstrip("0").rstrip(".") or "0",
                    sanitize_csv_cell(r["institution"]),
                    "",
                    f"{r['cost']:.2f}",
                    f"{r['total_value']:.2f}",
                    sanitize_csv_cell(r["notes"] or ""),
                ]
            )
        return buffer.getvalue().encode("utf-8-sig")
