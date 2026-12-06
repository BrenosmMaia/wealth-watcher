"""SQLite repository for portfolio allocation targets."""

from __future__ import annotations

from wealth_watcher.core.database import get_conn


class TargetRepository:
    """Data access repository for the ``allocation_targets`` table."""

    def get_all(self) -> dict[str, float]:
        """Fetch all target allocation percentages keyed by asset class.

        Returns:
            Mapping from asset class name to target percentage.
        """
        with get_conn() as conn:
            rows = conn.execute("SELECT asset_type, target_pct FROM allocation_targets").fetchall()
            return {r["asset_type"]: float(r["target_pct"]) for r in rows}

    def replace_all(self, targets: list[tuple[str, float]]) -> None:
        """Replace all saved allocation targets atomically.

        Args:
            targets: Sequence of ``(asset_type, target_pct)`` pairs.
        """
        with get_conn() as conn:
            conn.execute("DELETE FROM allocation_targets")
            for asset_type, target_pct in targets:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO allocation_targets (asset_type, target_pct)
                    VALUES (?, ?)
                    """,
                    (asset_type, target_pct),
                )
