"""SQLite repository for portfolio ledger transactions."""

from __future__ import annotations

from typing import Any

from wealth_watcher.core.database import get_conn


class TransactionRepository:
    """Data access repository for the ``transactions`` table."""

    def count(self) -> int:
        """Return total number of persisted transactions.

        Returns:
            Row count in ``transactions``.
        """
        with get_conn() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM transactions").fetchone()
            return int(row["cnt"])

    def list_chronological(self) -> list[dict[str, Any]]:
        """Fetch all transactions ordered chronologically for portfolio replay.

        Returns:
            Transactions ordered by ascending date.
        """
        with get_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM transactions ORDER BY date ASC, source_order DESC, id ASC"
            ).fetchall()
            return [dict(r) for r in rows]

    def list_reverse_chronological(self, limit: int | None = None) -> list[dict[str, Any]]:
        """Fetch transactions ordered newest-first.

        Args:
            limit: Optional maximum number of rows to return.

        Returns:
            List of transaction dictionaries.
        """
        with get_conn() as conn:
            if limit is not None:
                rows = conn.execute(
                    """
                    SELECT * FROM transactions
                    ORDER BY date DESC, source_order ASC, id DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM transactions ORDER BY date DESC, source_order ASC, id DESC"
                ).fetchall()
            return [dict(r) for r in rows]

    def list_by_product(self, product: str) -> list[dict[str, Any]]:
        """Fetch all transactions for a specific product, newest-first.

        Args:
            product: Exact product identifier.

        Returns:
            List of transaction dictionaries for the product.
        """
        with get_conn() as conn:
            rows = conn.execute(
                """
                SELECT * FROM transactions
                WHERE product = ?
                ORDER BY date DESC, source_order ASC, id DESC
                """,
                (product,),
            ).fetchall()
            return [dict(r) for r in rows]

    def create(self, record: dict[str, Any]) -> dict[str, Any]:
        """Insert a single transaction and return the persisted row.

        Args:
            record: Normalized transaction fields dictionary.

        Returns:
            Inserted transaction row including generated ``id``.
        """
        with get_conn() as conn:
            cur = conn.execute(
                """
                INSERT INTO transactions (
                    date, product, asset_type, operation, institution, connection,
                    unit_price, quantity, cost, exchange_rate, total_value,
                    source_order, notes, fingerprint
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["date"],
                    record["product"],
                    record["asset_type"],
                    record["operation"],
                    record["institution"],
                    record.get("connection", ""),
                    record["unit_price"],
                    record["quantity"],
                    record.get("cost", 0.0),
                    record.get("exchange_rate", 0.0),
                    record["total_value"],
                    record.get("source_order", 0),
                    record.get("notes", ""),
                    record.get("fingerprint"),
                ),
            )
            row = conn.execute(
                "SELECT * FROM transactions WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
            return dict(row)

    def update(self, tx_id: int, record: dict[str, Any]) -> dict[str, Any] | None:
        """Update an existing transaction row by primary key.

        Args:
            tx_id: Primary key of the transaction to update.
            record: Updated transaction fields.

        Returns:
            Updated transaction row, or ``None`` if the ID does not exist.
        """
        with get_conn() as conn:
            existing = conn.execute("SELECT id FROM transactions WHERE id = ?", (tx_id,)).fetchone()
            if not existing:
                return None
            conn.execute(
                """
                UPDATE transactions
                SET date = ?, product = ?, asset_type = ?, operation = ?, institution = ?,
                    connection = ?, unit_price = ?, quantity = ?, cost = ?, exchange_rate = ?,
                    total_value = ?, notes = ?
                WHERE id = ?
                """,
                (
                    record["date"],
                    record["product"],
                    record["asset_type"],
                    record["operation"],
                    record["institution"],
                    record.get("connection", ""),
                    record["unit_price"],
                    record["quantity"],
                    record.get("cost", 0.0),
                    record.get("exchange_rate", 0.0),
                    record["total_value"],
                    record.get("notes", ""),
                    tx_id,
                ),
            )
            row = conn.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone()
            return dict(row)

    def delete(self, tx_id: int) -> bool:
        """Delete a transaction by primary key.

        Args:
            tx_id: Primary key of the transaction to delete.

        Returns:
            ``True`` if a row was deleted, ``False`` otherwise.
        """
        with get_conn() as conn:
            cur = conn.execute("DELETE FROM transactions WHERE id = ?", (tx_id,))
            return cur.rowcount > 0

    def rename_product(self, old_product: str, new_product: str) -> int:
        """Rename all transactions belonging to ``old_product`` to ``new_product``.

        Args:
            old_product: Current product identifier.
            new_product: New product identifier.

        Returns:
            Number of updated transaction rows.
        """
        with get_conn() as conn:
            cur = conn.execute(
                "UPDATE transactions SET product = ? WHERE product = ?",
                (new_product, old_product),
            )
            return int(cur.rowcount)

    def bulk_import(self, records: list[dict[str, Any]], *, mode: str = "merge") -> dict[str, int]:
        """Insert a batch of transactions with optional deduplication or full replacement.

        Args:
            records: Normalized transaction dictionaries to insert.
            mode: Either ``"merge"`` (skip matching fingerprints) or ``"replace"``.

        Returns:
            Import counts dictionary with ``inserted``, ``skipped``, and ``total_in_file``.
        """
        inserted = 0
        skipped = 0

        with get_conn() as conn:
            if mode == "replace":
                conn.execute("DELETE FROM transactions")

            existing_fps = {
                row["fingerprint"]
                for row in conn.execute(
                    "SELECT fingerprint FROM transactions WHERE fingerprint IS NOT NULL"
                ).fetchall()
            }

            for rec in records:
                fp = rec.get("fingerprint")
                if mode == "merge" and fp and fp in existing_fps:
                    skipped += 1
                    continue

                conn.execute(
                    """
                    INSERT INTO transactions (
                        date, product, asset_type, operation, institution, connection,
                        unit_price, quantity, cost, exchange_rate, total_value,
                        source_order, notes, fingerprint
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rec["date"],
                        rec["product"],
                        rec["asset_type"],
                        rec["operation"],
                        rec["institution"],
                        rec.get("connection", ""),
                        rec["unit_price"],
                        rec["quantity"],
                        rec.get("cost", 0.0),
                        rec.get("exchange_rate", 0.0),
                        rec["total_value"],
                        rec.get("source_order", 0),
                        rec.get("notes", ""),
                        fp,
                    ),
                )
                if fp:
                    existing_fps.add(fp)
                inserted += 1

        return {"inserted": inserted, "skipped": skipped, "total_in_file": len(records)}
