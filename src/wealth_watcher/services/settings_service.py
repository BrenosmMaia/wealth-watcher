"""Business service for application benchmark settings."""

from __future__ import annotations

from typing import Any

from wealth_watcher.models.schemas import SettingsPayload
from wealth_watcher.repositories import SettingsRepository

from .importer_service import find_default_spreadsheet


class SettingsService:
    """Service managing editable benchmark rates and repository spreadsheet metadata."""

    def __init__(self, settings_repo: SettingsRepository | None = None) -> None:
        """Initialize the settings service.

        Args:
            settings_repo: Settings repository instance.
        """
        self._settings_repo = settings_repo or SettingsRepository()

    def check_health(self) -> bool:
        """Verify database readiness for health-check probes.

        Returns:
            ``True`` when PostgreSQL responds cleanly, ``False`` otherwise.
        """
        return self._settings_repo.ping()

    def read_settings(self) -> dict[str, Any]:
        """Return persisted settings alongside the default spreadsheet filename.

        Returns:
            Dictionary with ``settings`` and ``default_spreadsheet``.
        """
        default_file = find_default_spreadsheet()
        return {
            "settings": self._settings_repo.get_all(),
            "default_spreadsheet": default_file.name if default_file else None,
        }

    def update_settings(self, payload: SettingsPayload) -> dict[str, Any]:
        """Persist updated financial benchmark settings.

        Args:
            payload: Optional CDI, IPCA, and USD/BRL values.

        Returns:
            Dictionary with the full updated settings mapping.
        """
        updates: dict[str, str] = {}
        if payload.cdi_annual is not None:
            updates["cdi_annual"] = f"{payload.cdi_annual:.2f}"
        if payload.ipca_annual is not None:
            updates["ipca_annual"] = f"{payload.ipca_annual:.2f}"
        if payload.usd_brl is not None:
            updates["usd_brl"] = f"{payload.usd_brl:.4f}"
        updated = (
            self._settings_repo.upsert_many(updates) if updates else self._settings_repo.get_all()
        )
        return {"settings": updated}
