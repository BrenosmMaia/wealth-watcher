"""HTTP controller for spreadsheet import endpoints."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from starlette import concurrency

from wealth_watcher.models.domain import ValidationError
from wealth_watcher.services import ImporterService

router = APIRouter(prefix="/api/import", tags=["Import"])
_importer_service = ImporterService()
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
UPLOAD_CHUNK_SIZE = 64 * 1024


async def _read_upload_bytes(file: UploadFile) -> bytes:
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
    return b"".join(chunks)


@router.post("/spreadsheet")
async def import_spreadsheet_file(
    file: Annotated[UploadFile, File()],
    template: Annotated[str, Form()] = "wealth_watcher",
    mode: Annotated[str, Form()] = "merge",
) -> dict[str, Any]:
    """Import transactions from a Wealth Watcher, B3 (Área do Investidor), or Kinvo spreadsheet.

    Args:
        file: Uploaded spreadsheet file.
        template: Spreadsheet format: ``"wealth_watcher"``, ``"b3"``, or ``"kinvo"``.
        mode: Import mode, either ``"merge"`` or ``"replace"``.

    Returns:
        Import summary with inserted and skipped row counts.

    Raises:
        HTTPException: If size limits fail or validation rejects the spreadsheet.
    """
    raw = await _read_upload_bytes(file)
    try:
        return await concurrency.run_in_threadpool(
            _importer_service.import_spreadsheet_bytes,
            filename=file.filename or "",
            raw_bytes=raw,
            template=template,
            mode=mode,
        )
    except ValidationError as exc:
        if exc.errors:
            raise HTTPException(
                status_code=400,
                detail={"message": str(exc), "errors": exc.errors},
            ) from exc
        raise HTTPException(status_code=400, detail=str(exc)) from exc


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
    raw = await _read_upload_bytes(file)
    try:
        return await concurrency.run_in_threadpool(
            _importer_service.import_kinvo_bytes,
            filename=file.filename or "",
            raw_bytes=raw,
            mode=mode,
        )
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
