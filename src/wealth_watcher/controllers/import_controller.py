"""HTTP controller for Kinvo spreadsheet import and reset endpoints."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile

from wealth_watcher.models.domain import ResourceNotFoundError, ValidationError
from wealth_watcher.services import ImporterService

router = APIRouter(prefix="/api/import", tags=["Import"])
_importer_service = ImporterService()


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
        HTTPException: If the file or mode is invalid.
    """
    raw = await file.read()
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
