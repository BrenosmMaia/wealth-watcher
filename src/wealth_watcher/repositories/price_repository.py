"""PostgreSQL repository for asset price overrides and market quote cache."""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from wealth_watcher.core.database import get_conn, price_overrides_table


class PriceRepository:
    """Data access repository for the ``price_overrides`` table."""

    def get_all(self) -> dict[str, dict[str, Any]]:
        """Fetch all persisted price overrides keyed by product name.

        Returns:
            Mapping from product name to override record dictionary.
        """
        with get_conn() as conn:
            rows = conn.execute(select(price_overrides_table)).mappings().all()
            return {r["product"]: dict(r) for r in rows}

    def upsert(self, *, product: str, price: float, source: str, updated_at: str) -> None:
        """Insert or update a price override entry.

        Args:
            product: Exact product identifier.
            price: Unit price in BRL.
            source: Origin label (``"manual"`` or ``"market"``).
            updated_at: ISO UTC timestamp string.
        """
        p = price_overrides_table
        stmt = pg_insert(p).values(
            product=product,
            price=price,
            source=source,
            updated_at=updated_at,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["product"],
            set_={
                "price": stmt.excluded.price,
                "source": stmt.excluded.source,
                "updated_at": stmt.excluded.updated_at,
            },
        )
        with get_conn() as conn:
            conn.execute(stmt)

    def upsert_market_batch(self, items: list[dict[str, Any]], updated_at: str) -> None:
        """Persist synced market quotes while preserving existing manual overrides.

        Args:
            items: List of dicts containing ``product`` and ``price``.
            updated_at: ISO UTC timestamp string.
        """
        if not items:
            return
        p = price_overrides_table
        rows = [
            {
                "product": item["product"],
                "price": item["price"],
                "source": "market",
                "updated_at": updated_at,
            }
            for item in items
        ]
        stmt = pg_insert(p).values(rows)
        stmt = stmt.on_conflict_do_update(
            index_elements=["product"],
            set_={
                "price": stmt.excluded.price,
                "source": "market",
                "updated_at": stmt.excluded.updated_at,
            },
            where=p.c.source != "manual",
        )
        with get_conn() as conn:
            conn.execute(stmt)

    def delete(self, product: str) -> None:
        """Remove a single product's price override.

        Args:
            product: Exact product identifier.
        """
        p = price_overrides_table
        with get_conn() as conn:
            conn.execute(delete(p).where(p.c.product == product))

    def rename_product(self, old_product: str, new_product: str) -> None:
        """Migrate an existing price override from ``old_product`` to ``new_product``.

        Args:
            old_product: Current product identifier.
            new_product: New product identifier.
        """
        p = price_overrides_table
        with get_conn() as conn:
            existing = (
                conn.execute(
                    select(p.c.price, p.c.source, p.c.updated_at).where(p.c.product == old_product)
                )
                .mappings()
                .first()
            )
            if not existing:
                return
            conn.execute(delete(p).where(p.c.product == old_product))
            stmt = pg_insert(p).values(
                product=new_product,
                price=existing["price"],
                source=existing["source"],
                updated_at=existing["updated_at"],
            )
            stmt = stmt.on_conflict_do_update(
                index_elements=["product"],
                set_={
                    "price": stmt.excluded.price,
                    "source": stmt.excluded.source,
                    "updated_at": stmt.excluded.updated_at,
                },
            )
            conn.execute(stmt)

    def delete_all(self) -> None:
        """Clear all stored price overrides."""
        with get_conn() as conn:
            conn.execute(delete(price_overrides_table))
