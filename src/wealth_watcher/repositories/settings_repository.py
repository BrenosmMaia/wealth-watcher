"""PostgreSQL repository for application settings and financial benchmarks."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from wealth_watcher.core.config import DEFAULT_SETTINGS
from wealth_watcher.core.database import get_conn, settings_table


class SettingsRepository:
    """Data access repository for the ``settings`` key-value table."""

    def get_all(self) -> dict[str, str]:
        """Load persisted settings merged over application defaults.

        Returns:
            Dictionary mapping setting keys to string values.
        """
        s = settings_table
        with get_conn() as conn:
            rows = conn.execute(select(s.c.key, s.c.value)).mappings().all()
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
        if updates:
            s = settings_table
            stmt = pg_insert(s).values(
                [{"key": key, "value": str(value)} for key, value in updates.items()]
            )
            stmt = stmt.on_conflict_do_update(
                index_elements=["key"],
                set_={"value": stmt.excluded.value},
            )
            with get_conn() as conn:
                conn.execute(stmt)
        return self.get_all()
