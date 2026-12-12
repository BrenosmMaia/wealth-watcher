"""Encrypted PostgreSQL + Guest Sandbox repository for portfolio ledger transactions."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, insert, select, update

from wealth_watcher.core.context import (
    UserSession,
    require_guest_id,
    require_session,
    require_vault_ctx,
)
from wealth_watcher.core.crypto import compute_blind_index, encrypt_json, vault_aad
from wealth_watcher.core.database import get_conn, user_transactions_table
from wealth_watcher.core.guest_store import get_guest_sandbox
from wealth_watcher.models.domain import VaultIntegrityError
from wealth_watcher.repositories._vault import (
    decrypt_vault_json,
    update_vault_manifest,
    verify_vault_manifest,
)


def _build_payload(record: dict[str, Any], *, created_at: str | None = None) -> dict[str, Any]:
    return {
        "date": record["date"],
        "product": record["product"],
        "asset_type": record["asset_type"],
        "operation": record["operation"],
        "institution": record["institution"],
        "connection": record.get("connection", ""),
        "unit_price": float(record["unit_price"]),
        "quantity": float(record["quantity"]),
        "cost": float(record.get("cost", 0.0)),
        "exchange_rate": float(record.get("exchange_rate", 0.0)),
        "total_value": float(record["total_value"]),
        "source_order": int(record.get("source_order", 0)),
        "notes": record.get("notes", ""),
        "fingerprint": record.get("fingerprint"),
        "created_at": created_at or datetime.now(UTC).isoformat(timespec="seconds"),
    }


def _sort_chrono(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(rows, key=lambda r: (r["date"], -int(r.get("source_order", 0)), int(r["id"])))


def _sort_reverse_chrono(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows_sorted = sorted(
        rows,
        key=lambda r: (int(r.get("source_order", 0)), -int(r["id"])),
    )
    return sorted(rows_sorted, key=lambda r: r["date"], reverse=True)


def _require_row_uuid(raw_uuid: object) -> str:
    row_uuid = str(raw_uuid or "")
    if not row_uuid:
        raise VaultIntegrityError("Registro de transação sem identificador de integridade")
    return row_uuid


class TransactionRepository:
    """Data access repository for per-user encrypted transactions (or ephemeral guest sandbox)."""

    def _load_all_decrypted(self, session: UserSession) -> list[dict[str, Any]]:
        if session.is_guest:
            return [dict(r) for r in get_guest_sandbox(require_guest_id(session)).transactions]

        user_id, keys = require_vault_ctx(session)
        t = user_transactions_table
        with get_conn() as conn:
            verify_vault_manifest(conn, user_id, keys)
            rows = (
                conn.execute(
                    select(t.c.id, t.c.row_uuid, t.c.payload_enc).where(t.c.user_id == user_id)
                )
                .mappings()
                .all()
            )
        decrypted: list[dict[str, Any]] = []
        for row in rows:
            row_uuid = _require_row_uuid(row["row_uuid"])
            item = decrypt_vault_json(
                keys, bytes(row["payload_enc"]), aad=vault_aad("tx", user_id, row_uuid)
            )
            item["id"] = int(row["id"])
            decrypted.append(item)
        return decrypted

    def count(self) -> int:
        """Return total number of persisted transactions for the active session.

        Returns:
            Transaction count for the current user or guest.
        """
        session = require_session()
        if session.is_guest:
            return len(get_guest_sandbox(require_guest_id(session)).transactions)

        user_id, keys = require_vault_ctx(session)
        t = user_transactions_table
        with get_conn() as conn:
            verify_vault_manifest(conn, user_id, keys)
            cnt = conn.execute(
                select(func.count()).select_from(t).where(t.c.user_id == user_id)
            ).scalar_one()
            return int(cnt)

    def list_chronological(self) -> list[dict[str, Any]]:
        """Fetch all transactions ordered chronologically for portfolio replay.

        Returns:
            Transactions ordered by ascending date.
        """
        return _sort_chrono(self._load_all_decrypted(require_session()))

    def list_reverse_chronological(self, limit: int | None = None) -> list[dict[str, Any]]:
        """Fetch transactions ordered newest-first.

        Args:
            limit: Optional maximum number of rows to return.

        Returns:
            List of transaction dictionaries.
        """
        ordered = _sort_reverse_chrono(self._load_all_decrypted(require_session()))
        return ordered[:limit] if limit is not None else ordered

    def list_by_product(self, product: str) -> list[dict[str, Any]]:
        """Fetch all transactions for a specific product, newest-first.

        Args:
            product: Exact product identifier.

        Returns:
            List of transaction dictionaries for the product.
        """
        rows = [r for r in self._load_all_decrypted(require_session()) if r["product"] == product]
        return _sort_reverse_chrono(rows)

    def create(self, record: dict[str, Any]) -> dict[str, Any]:
        """Insert a single transaction and return the persisted row.

        Args:
            record: Normalized transaction fields dictionary.

        Returns:
            Inserted transaction row including generated ``id``.
        """
        session = require_session()
        payload = _build_payload(record)

        if session.is_guest:
            box = get_guest_sandbox(require_guest_id(session))
            row = dict(payload)
            row["id"] = box.next_tx_id
            box.next_tx_id += 1
            box.transactions.append(row)
            return dict(row)

        user_id, keys = require_vault_ctx(session)
        t = user_transactions_table
        row_uuid = uuid.uuid4().hex
        fp = payload.get("fingerprint")
        fp_mac = compute_blind_index(keys.idx, str(fp)) if fp else None
        stmt = (
            insert(t)
            .values(
                user_id=user_id,
                row_uuid=row_uuid,
                payload_enc=encrypt_json(keys.enc, payload, aad=vault_aad("tx", user_id, row_uuid)),
                fingerprint_mac=fp_mac,
            )
            .returning(t.c.id)
        )
        with get_conn() as conn:
            verify_vault_manifest(conn, user_id, keys, for_update=True)
            tx_id = int(conn.execute(stmt).scalar_one())
            update_vault_manifest(conn, user_id, keys)
        result = dict(payload)
        result["id"] = tx_id
        return result

    def update(self, tx_id: int, record: dict[str, Any]) -> dict[str, Any] | None:
        """Update an existing transaction row by primary key.

        Args:
            tx_id: Primary key of the transaction to update.
            record: Updated transaction fields.

        Returns:
            Updated transaction row, or ``None`` if the ID does not exist.
        """
        session = require_session()
        if session.is_guest:
            box = get_guest_sandbox(require_guest_id(session))
            for idx, existing in enumerate(box.transactions):
                if int(existing["id"]) == tx_id:
                    updated = _build_payload(record, created_at=existing.get("created_at"))
                    updated["fingerprint"] = existing.get("fingerprint")
                    updated["source_order"] = existing.get("source_order", 0)
                    updated["id"] = tx_id
                    box.transactions[idx] = updated
                    return dict(updated)
            return None

        user_id, keys = require_vault_ctx(session)
        t = user_transactions_table
        with get_conn() as conn:
            verify_vault_manifest(conn, user_id, keys, for_update=True)
            row = (
                conn.execute(
                    select(t.c.row_uuid, t.c.payload_enc).where(
                        t.c.id == tx_id, t.c.user_id == user_id
                    )
                )
                .mappings()
                .first()
            )
            if row is None:
                return None
            row_uuid = _require_row_uuid(row["row_uuid"])
            aad = vault_aad("tx", user_id, row_uuid)
            existing = decrypt_vault_json(keys, bytes(row["payload_enc"]), aad=aad)
            updated = _build_payload(record, created_at=existing.get("created_at"))
            updated["fingerprint"] = existing.get("fingerprint")
            updated["source_order"] = existing.get("source_order", 0)
            conn.execute(
                update(t)
                .where(t.c.id == tx_id, t.c.user_id == user_id)
                .values(payload_enc=encrypt_json(keys.enc, updated, aad=aad))
            )
            update_vault_manifest(conn, user_id, keys)
        result = dict(updated)
        result["id"] = tx_id
        return result

    def delete(self, tx_id: int) -> bool:
        """Delete a transaction by primary key.

        Args:
            tx_id: Primary key of the transaction to delete.

        Returns:
            ``True`` if a row was deleted, ``False`` otherwise.
        """
        session = require_session()
        if session.is_guest:
            box = get_guest_sandbox(require_guest_id(session))
            before = len(box.transactions)
            box.transactions = [r for r in box.transactions if int(r["id"]) != tx_id]
            return len(box.transactions) < before

        user_id, keys = require_vault_ctx(session)
        t = user_transactions_table
        with get_conn() as conn:
            verify_vault_manifest(conn, user_id, keys, for_update=True)
            res = conn.execute(delete(t).where(t.c.id == tx_id, t.c.user_id == user_id))
            if res.rowcount > 0:
                update_vault_manifest(conn, user_id, keys)
                return True
            return False

    def rename_product(self, old_product: str, new_product: str) -> int:
        """Rename all transactions belonging to ``old_product`` to ``new_product``.

        Args:
            old_product: Current product identifier.
            new_product: New product identifier.

        Returns:
            Number of updated transaction rows.
        """
        session = require_session()
        if session.is_guest:
            box = get_guest_sandbox(require_guest_id(session))
            count = 0
            for row in box.transactions:
                if row["product"] == old_product:
                    row["product"] = new_product
                    count += 1
            return count

        user_id, keys = require_vault_ctx(session)
        t = user_transactions_table
        updated = 0
        with get_conn() as conn:
            verify_vault_manifest(conn, user_id, keys, for_update=True)
            rows = (
                conn.execute(
                    select(t.c.id, t.c.row_uuid, t.c.payload_enc).where(t.c.user_id == user_id)
                )
                .mappings()
                .all()
            )
            for row in rows:
                row_uuid = _require_row_uuid(row["row_uuid"])
                aad = vault_aad("tx", user_id, row_uuid)
                item = decrypt_vault_json(keys, bytes(row["payload_enc"]), aad=aad)
                if item["product"] == old_product:
                    item["product"] = new_product
                    conn.execute(
                        update(t)
                        .where(t.c.id == row["id"], t.c.user_id == user_id)
                        .values(payload_enc=encrypt_json(keys.enc, item, aad=aad))
                    )
                    updated += 1
            if updated:
                update_vault_manifest(conn, user_id, keys)
        return updated

    def bulk_import(self, records: list[dict[str, Any]], *, mode: str = "merge") -> dict[str, int]:
        """Insert a batch of transactions with optional deduplication or full replacement.

        Args:
            records: Normalized transaction dictionaries to insert.
            mode: Either ``"merge"`` (skip matching fingerprints) or ``"replace"``.

        Returns:
            Import counts dictionary with ``inserted``, ``skipped``, and ``total_in_file``.
        """
        session = require_session()
        skipped = 0

        if session.is_guest:
            box = get_guest_sandbox(require_guest_id(session))
            if mode == "replace":
                box.transactions = []
            existing_fps = {r["fingerprint"] for r in box.transactions if r.get("fingerprint")}
            inserted = 0
            for rec in records:
                fp = rec.get("fingerprint")
                if mode == "merge" and fp and fp in existing_fps:
                    skipped += 1
                    continue
                payload = _build_payload(rec)
                payload["id"] = box.next_tx_id
                box.next_tx_id += 1
                box.transactions.append(payload)
                if fp:
                    existing_fps.add(fp)
                inserted += 1
            return {"inserted": inserted, "skipped": skipped, "total_in_file": len(records)}

        user_id, keys = require_vault_ctx(session)
        t = user_transactions_table
        to_insert: list[dict[str, Any]] = []

        with get_conn() as conn:
            verify_vault_manifest(conn, user_id, keys, for_update=True)
            if mode == "replace":
                conn.execute(delete(t).where(t.c.user_id == user_id))

            existing_macs = set(
                conn.execute(
                    select(t.c.fingerprint_mac).where(
                        t.c.user_id == user_id,
                        t.c.fingerprint_mac.is_not(None),
                    )
                ).scalars()
            )

            for rec in records:
                fp = rec.get("fingerprint")
                fp_mac = compute_blind_index(keys.idx, str(fp)) if fp else None
                if mode == "merge" and fp_mac and fp_mac in existing_macs:
                    skipped += 1
                    continue
                payload = _build_payload(rec)
                row_uuid = uuid.uuid4().hex
                to_insert.append(
                    {
                        "user_id": user_id,
                        "row_uuid": row_uuid,
                        "payload_enc": encrypt_json(
                            keys.enc, payload, aad=vault_aad("tx", user_id, row_uuid)
                        ),
                        "fingerprint_mac": fp_mac,
                    }
                )
                if fp_mac:
                    existing_macs.add(fp_mac)

            if to_insert:
                conn.execute(insert(t), to_insert)
            if to_insert or mode == "replace":
                update_vault_manifest(conn, user_id, keys)

        return {"inserted": len(to_insert), "skipped": skipped, "total_in_file": len(records)}
