"""HTTP controller for Kinvo spreadsheet import and reset endpoints."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile

from wealth_watcher.models.domain import ResourceNotFoundError, ValidationError
from wealth_watcher.services import ImporterService

router = APIRouter(prefix="/api/import", tags=["Import"])
_importer_service = ImporterService()
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
UPLOAD_CHUNK_SIZE = 64 * 1024


@router.post("/kinvo")
async def import_kinvo_file(
    file: Annotated[UploadFile, File()],
    mode: Annotated[str, Form()] = "merge",
) -> dict[str, Any]:
    """Import transactions from an uploaded Kinvo ``.xlsx`` spreadsheet.

    Args:
        file: Uploaded Excel spreadsheet file.
        mode: Import mode, either ``"merge"`` or ``"replace"``.

    Returns:
        Import summary with inserted and skipped row counts.

    Raises:
        HTTPException: If the file exceeds size limits or the workbook/mode is invalid.
    """
    chunks: list[bytes] = []
    total_bytes = 0
    while chunk := await file.read(UPLOAD_CHUNK_SIZE):
        total_bytes += len(chunk)
        if total_bytes > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail="Arquivo excede o limite máximo permitido de 10 MB",
            )
        chunks.append(chunk)
    raw = b"".join(chunks)
    try:
        return _importer_service.import_kinvo_bytes(
            filename=file.filename or "",
            raw_bytes=raw,
            mode=mode,
        )
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/reset-default")
def reset_to_default_spreadsheet() -> dict[str, Any]:
    """Reset the database to the default Kinvo spreadsheet in the repository root.

    Returns:
        Re-import summary dictionary.

    Raises:
        HTTPException: If no default spreadsheet exists.
    """
    try:
        return _importer_service.reset_to_default()
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
