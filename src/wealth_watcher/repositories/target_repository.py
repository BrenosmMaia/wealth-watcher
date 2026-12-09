"""PostgreSQL repository for portfolio allocation targets."""

from __future__ import annotations

from sqlalchemy import delete, insert, select

from wealth_watcher.core.database import allocation_targets_table, get_conn


class TargetRepository:
    """Data access repository for the ``allocation_targets`` table."""

    def get_all(self) -> dict[str, float]:
        """Fetch all target allocation percentages keyed by asset class.

        Returns:
            Mapping from asset class name to target percentage.
        """
        t = allocation_targets_table
        with get_conn() as conn:
            rows = conn.execute(select(t.c.asset_type, t.c.target_pct)).mappings().all()
            return {r["asset_type"]: float(r["target_pct"]) for r in rows}

    def replace_all(self, targets: list[tuple[str, float]]) -> None:
        """Replace all saved allocation targets atomically.

        Args:
            targets: Sequence of ``(asset_type, target_pct)`` pairs.
        """
        t = allocation_targets_table
        deduped = dict(targets)
        with get_conn() as conn:
            conn.execute(delete(t))
            if deduped:
                conn.execute(
                    insert(t),
                    [
                        {"asset_type": asset_type, "target_pct": pct}
                        for asset_type, pct in deduped.items()
                    ],
                )
