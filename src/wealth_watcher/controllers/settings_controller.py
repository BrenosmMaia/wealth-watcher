"""HTTP controller for editable financial benchmark settings."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from wealth_watcher.models.schemas import SettingsPayload
from wealth_watcher.services import SettingsService

router = APIRouter(prefix="/api/settings", tags=["Settings"])
_settings_service = SettingsService()


@router.get("")
def read_settings() -> dict[str, Any]:
    """Read current benchmark settings and default spreadsheet metadata.

    Returns:
        Settings dictionary and default spreadsheet filename.
    """
    return _settings_service.read_settings()


@router.put("")
def write_settings(payload: SettingsPayload) -> dict[str, Any]:
    """Update editable financial benchmark settings.

    Args:
        payload: Optional CDI, IPCA, and USD/BRL values.

    Returns:
        Updated settings dictionary.
    """
    return _settings_service.update_settings(payload)
