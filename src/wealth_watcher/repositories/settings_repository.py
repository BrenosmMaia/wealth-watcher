"""SQLite repository for application settings and financial benchmarks."""

from __future__ import annotations

from wealth_watcher.core.config import DEFAULT_SETTINGS
from wealth_watcher.core.database import get_conn


class SettingsRepository:
    """Data access repository for the ``settings`` key-value table."""

    def get_all(self) -> dict[str, str]:
        """Load persisted settings merged over application defaults.

        Returns:
            Dictionary mapping setting keys to string values.
        """
        with get_conn() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            data = dict(DEFAULT_SETTINGS)
            for row in rows:
                data[row["key"]] = row["value"]
            return data

    def upsert_many(self, updates: dict[str, str]) -> dict[str, str]:
        """Insert or update one or more setting entries.

        Args:
            updates: Mapping of setting keys to new values.

        Returns:
            Full updated settings dictionary.
        """
        with get_conn() as conn:
            for key, value in updates.items():
                conn.execute(
                    """
                    INSERT INTO settings (key, value) VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (key, str(value)),
                )
        return self.get_all()
