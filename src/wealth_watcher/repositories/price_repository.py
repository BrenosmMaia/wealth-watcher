"""SQLite repository for asset price overrides and market quote cache."""

from __future__ import annotations

from typing import Any

from wealth_watcher.core.database import get_conn


class PriceRepository:
    """Data access repository for the ``price_overrides`` table."""

    def get_all(self) -> dict[str, dict[str, Any]]:
        """Fetch all persisted price overrides keyed by product name.

        Returns:
            Mapping from product name to override record dictionary.
        """
        with get_conn() as conn:
            rows = conn.execute("SELECT * FROM price_overrides").fetchall()
            return {r["product"]: dict(r) for r in rows}

    def upsert(self, *, product: str, price: float, source: str, updated_at: str) -> None:
        """Insert or update a price override entry.

        Args:
            product: Exact product identifier.
            price: Unit price in BRL.
            source: Origin label (``"manual"`` or ``"market"``).
            updated_at: ISO UTC timestamp string.
        """
        with get_conn() as conn:
            conn.execute(
                """
                INSERT INTO price_overrides (product, price, source, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(product) DO UPDATE SET
                    price = excluded.price,
                    source = excluded.source,
                    updated_at = excluded.updated_at
                """,
                (product, price, source, updated_at),
            )

    def upsert_market_batch(self, items: list[dict[str, Any]], updated_at: str) -> None:
        """Persist synced market quotes while preserving existing manual overrides.

        Args:
            items: List of dicts containing ``product`` and ``price``.
            updated_at: ISO UTC timestamp string.
        """
        with get_conn() as conn:
            for item in items:
                existing = conn.execute(
                    "SELECT source FROM price_overrides WHERE product = ?",
                    (item["product"],),
                ).fetchone()
                if existing and existing["source"] == "manual":
                    continue
                conn.execute(
                    """
                    INSERT INTO price_overrides (product, price, source, updated_at)
                    VALUES (?, ?, 'market', ?)
                    ON CONFLICT(product) DO UPDATE SET
                        price = excluded.price,
                        source = 'market',
                        updated_at = excluded.updated_at
                    """,
                    (item["product"], item["price"], updated_at),
                )

    def delete(self, product: str) -> None:
        """Remove a single product's price override.

        Args:
            product: Exact product identifier.
        """
        with get_conn() as conn:
            conn.execute("DELETE FROM price_overrides WHERE product = ?", (product,))

    def rename_product(self, old_product: str, new_product: str) -> None:
        """Migrate an existing price override from ``old_product`` to ``new_product``.

        Args:
            old_product: Current product identifier.
            new_product: New product identifier.
        """
        with get_conn() as conn:
            existing = conn.execute(
                "SELECT price, source, updated_at FROM price_overrides WHERE product = ?",
                (old_product,),
            ).fetchone()
            if not existing:
                return
            conn.execute("DELETE FROM price_overrides WHERE product = ?", (old_product,))
            conn.execute(
                """
                INSERT INTO price_overrides (product, price, source, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(product) DO UPDATE SET
                    price = excluded.price,
                    source = excluded.source,
                    updated_at = excluded.updated_at
                """,
                (new_product, existing["price"], existing["source"], existing["updated_at"]),
            )

    def delete_all(self) -> None:
        """Clear all stored price overrides."""
        with get_conn() as conn:
            conn.execute("DELETE FROM price_overrides")
