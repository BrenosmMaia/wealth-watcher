"""HTTP controller for transaction ledger CRUD and CSV export endpoints."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Path, Query
from fastapi.responses import StreamingResponse

from wealth_watcher.models.domain import ResourceNotFoundError, ValidationError
from wealth_watcher.models.schemas import TransactionPayload
from wealth_watcher.services import TransactionService

MAX_SQLITE_INT = (1 << 63) - 1
router = APIRouter(prefix="/api/transactions", tags=["Transactions"])
_transaction_service = TransactionService()


@router.get("")
def list_transactions(
    *,
    asset_type: Annotated[str | None, Query()] = None,
    institution: Annotated[str | None, Query()] = None,
    operation: Annotated[str | None, Query()] = None,
    product: Annotated[str | None, Query()] = None,
    search: Annotated[str | None, Query()] = None,
    date_from: Annotated[str | None, Query()] = None,
    date_to: Annotated[str | None, Query()] = None,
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
        Filtered transaction rows, total count, and filter metadata.
    """
    return _transaction_service.list_transactions(
        asset_type=asset_type,
        institution=institution,
        operation=operation,
        product=product,
        search=search,
        date_from=date_from,
        date_to=date_to,
    )


@router.post("", status_code=201)
def create_transaction(payload: TransactionPayload) -> dict[str, Any]:
    """Create and persist a new manual transaction.

    Args:
        payload: Transaction attributes.

    Returns:
        Newly created transaction record.

    Raises:
        HTTPException: If the transaction payload fails domain validation.
    """
    try:
        return _transaction_service.create_transaction(payload)
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/{tx_id}")
def update_transaction(
    tx_id: Annotated[int, Path(ge=1, le=MAX_SQLITE_INT)],
    payload: TransactionPayload,
) -> dict[str, Any]:
    """Update an existing transaction by ID.

    Args:
        tx_id: Transaction primary key.
        payload: Replacement transaction attributes.

    Returns:
        Updated transaction record.

    Raises:
        HTTPException: If the transaction ID does not exist or payload is invalid.
    """
    try:
        return _transaction_service.update_transaction(tx_id, payload)
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/{tx_id}")
def delete_transaction(
    tx_id: Annotated[int, Path(ge=1, le=MAX_SQLITE_INT)],
) -> dict[str, Any]:
    """Delete a transaction by ID.

    Args:
        tx_id: Transaction primary key.

    Returns:
        Deletion confirmation payload.

    Raises:
        HTTPException: If no transaction exists with the given ID.
    """
    try:
        return _transaction_service.delete_transaction(tx_id)
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/export")
def export_transactions_csv() -> StreamingResponse:
    """Export all ledger transactions as a semicolon-delimited UTF-8 CSV file.

    Returns:
        Streaming CSV download response.
    """
    csv_bytes = _transaction_service.export_csv_bytes()
    return StreamingResponse(
        iter([csv_bytes]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=wealth-watcher-extrato.csv"},
    )
