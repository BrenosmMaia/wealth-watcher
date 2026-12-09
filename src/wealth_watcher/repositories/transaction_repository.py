"""PostgreSQL repository for portfolio ledger transactions."""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, func, insert, select, update

from wealth_watcher.core.database import get_conn, transactions_table


class TransactionRepository:
    """Data access repository for the ``transactions`` table."""

    def count(self) -> int:
        """Return total number of persisted transactions.

        Returns:
            Row count in ``transactions``.
        """
        with get_conn() as conn:
            cnt = conn.execute(select(func.count()).select_from(transactions_table)).scalar_one()
            return int(cnt)

    def list_chronological(self) -> list[dict[str, Any]]:
        """Fetch all transactions ordered chronologically for portfolio replay.

        Returns:
            Transactions ordered by ascending date.
        """
        t = transactions_table
        stmt = select(t).order_by(t.c.date.asc(), t.c.source_order.desc(), t.c.id.asc())
        with get_conn() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings().all()]

    def list_reverse_chronological(self, limit: int | None = None) -> list[dict[str, Any]]:
        """Fetch transactions ordered newest-first.

        Args:
            limit: Optional maximum number of rows to return.

        Returns:
            List of transaction dictionaries.
        """
        t = transactions_table
        stmt = select(t).order_by(t.c.date.desc(), t.c.source_order.asc(), t.c.id.desc())
        if limit is not None:
            stmt = stmt.limit(limit)
        with get_conn() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings().all()]

    def list_by_product(self, product: str) -> list[dict[str, Any]]:
        """Fetch all transactions for a specific product, newest-first.

        Args:
            product: Exact product identifier.

        Returns:
            List of transaction dictionaries for the product.
        """
        t = transactions_table
        stmt = (
            select(t)
            .where(t.c.product == product)
            .order_by(t.c.date.desc(), t.c.source_order.asc(), t.c.id.desc())
        )
        with get_conn() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings().all()]

    def create(self, record: dict[str, Any]) -> dict[str, Any]:
        """Insert a single transaction and return the persisted row.

        Args:
            record: Normalized transaction fields dictionary.

        Returns:
            Inserted transaction row including generated ``id``.
        """
        t = transactions_table
        stmt = (
            insert(t)
            .values(
                date=record["date"],
                product=record["product"],
                asset_type=record["asset_type"],
                operation=record["operation"],
                institution=record["institution"],
                connection=record.get("connection", ""),
                unit_price=record["unit_price"],
                quantity=record["quantity"],
                cost=record.get("cost", 0.0),
                exchange_rate=record.get("exchange_rate", 0.0),
                total_value=record["total_value"],
                source_order=record.get("source_order", 0),
                notes=record.get("notes", ""),
                fingerprint=record.get("fingerprint"),
            )
            .returning(t)
        )
        with get_conn() as conn:
            row = conn.execute(stmt).mappings().one()
            return dict(row)

    def update(self, tx_id: int, record: dict[str, Any]) -> dict[str, Any] | None:
        """Update an existing transaction row by primary key.

        Args:
            tx_id: Primary key of the transaction to update.
            record: Updated transaction fields.

        Returns:
            Updated transaction row, or ``None`` if the ID does not exist.
        """
        t = transactions_table
        stmt = (
            update(t)
            .where(t.c.id == tx_id)
            .values(
                date=record["date"],
                product=record["product"],
                asset_type=record["asset_type"],
                operation=record["operation"],
                institution=record["institution"],
                connection=record.get("connection", ""),
                unit_price=record["unit_price"],
                quantity=record["quantity"],
                cost=record.get("cost", 0.0),
                exchange_rate=record.get("exchange_rate", 0.0),
                total_value=record["total_value"],
                notes=record.get("notes", ""),
            )
            .returning(t)
        )
        with get_conn() as conn:
            row = conn.execute(stmt).mappings().first()
            return dict(row) if row is not None else None

    def delete(self, tx_id: int) -> bool:
        """Delete a transaction by primary key.

        Args:
            tx_id: Primary key of the transaction to delete.

        Returns:
            ``True`` if a row was deleted, ``False`` otherwise.
        """
        t = transactions_table
        with get_conn() as conn:
            res = conn.execute(delete(t).where(t.c.id == tx_id))
            return res.rowcount > 0

    def rename_product(self, old_product: str, new_product: str) -> int:
        """Rename all transactions belonging to ``old_product`` to ``new_product``.

        Args:
            old_product: Current product identifier.
            new_product: New product identifier.

        Returns:
            Number of updated transaction rows.
        """
        t = transactions_table
        with get_conn() as conn:
            res = conn.execute(
                update(t).where(t.c.product == old_product).values(product=new_product)
            )
            return int(res.rowcount)

    def bulk_import(self, records: list[dict[str, Any]], *, mode: str = "merge") -> dict[str, int]:
        """Insert a batch of transactions with optional deduplication or full replacement.

        Args:
            records: Normalized transaction dictionaries to insert.
            mode: Either ``"merge"`` (skip matching fingerprints) or ``"replace"``.

        Returns:
            Import counts dictionary with ``inserted``, ``skipped``, and ``total_in_file``.
        """
        t = transactions_table
        skipped = 0
        to_insert: list[dict[str, Any]] = []

        with get_conn() as conn:
            if mode == "replace":
                conn.execute(delete(t))

            existing_fps = set(
                conn.execute(select(t.c.fingerprint).where(t.c.fingerprint.is_not(None))).scalars()
            )

            for rec in records:
                fp = rec.get("fingerprint")
                if mode == "merge" and fp and fp in existing_fps:
                    skipped += 1
                    continue

                to_insert.append(
                    {
                        "date": rec["date"],
                        "product": rec["product"],
                        "asset_type": rec["asset_type"],
                        "operation": rec["operation"],
                        "institution": rec["institution"],
                        "connection": rec.get("connection", ""),
                        "unit_price": rec["unit_price"],
                        "quantity": rec["quantity"],
                        "cost": rec.get("cost", 0.0),
                        "exchange_rate": rec.get("exchange_rate", 0.0),
                        "total_value": rec["total_value"],
                        "source_order": rec.get("source_order", 0),
                        "notes": rec.get("notes", ""),
                        "fingerprint": fp,
                    }
                )
                if fp:
                    existing_fps.add(fp)

            if to_insert:
                conn.execute(insert(t), to_insert)

        return {"inserted": len(to_insert), "skipped": skipped, "total_in_file": len(records)}
