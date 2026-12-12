"""Encrypted PostgreSQL + Guest Sandbox repository for asset price overrides."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Connection, delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from wealth_watcher.core.context import require_guest_id, require_session, require_vault_ctx
from wealth_watcher.core.crypto import VaultKeys, compute_blind_index, encrypt_json, vault_aad
from wealth_watcher.core.database import get_conn, user_price_overrides_table
from wealth_watcher.core.guest_store import get_guest_sandbox
from wealth_watcher.models.domain import VaultIntegrityError
from wealth_watcher.repositories._vault import (
    decrypt_vault_json,
    update_vault_manifest,
    verify_vault_manifest,
)


def _load_overrides(conn: Connection, user_id: int, keys: VaultKeys) -> dict[str, dict[str, Any]]:
    p = user_price_overrides_table
    rows = (
        conn.execute(select(p.c.product_mac, p.c.payload_enc).where(p.c.user_id == user_id))
        .mappings()
        .all()
    )
    result: dict[str, dict[str, Any]] = {}
    for row in rows:
        product_mac = str(row["product_mac"])
        item = decrypt_vault_json(
            keys, bytes(row["payload_enc"]), aad=vault_aad("price", user_id, product_mac)
        )
        if compute_blind_index(keys.idx, str(item["product"])) != product_mac:
            raise VaultIntegrityError("Índice de produto inválido no cofre")
        result[str(item["product"])] = item
    return result


def _upsert_override_row(
    conn: Connection,
    *,
    user_id: int,
    keys: VaultKeys,
    payload: dict[str, Any],
) -> None:
    p = user_price_overrides_table
    product_mac = compute_blind_index(keys.idx, str(payload["product"]))
    stmt = pg_insert(p).values(
        user_id=user_id,
        product_mac=product_mac,
        payload_enc=encrypt_json(keys.enc, payload, aad=vault_aad("price", user_id, product_mac)),
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["user_id", "product_mac"],
        set_={"payload_enc": stmt.excluded.payload_enc},
    )
    conn.execute(stmt)


class PriceRepository:
    """Data access repository for per-user encrypted ``user_price_overrides``."""

    def get_all(self) -> dict[str, dict[str, Any]]:
        """Fetch all persisted price overrides keyed by product name.

        Returns:
            Mapping from product name to override record dictionary.
        """
        session = require_session()
        if session.is_guest:
            return {
                k: dict(v)
                for k, v in get_guest_sandbox(require_guest_id(session)).price_overrides.items()
            }

        user_id, keys = require_vault_ctx(session)
        with get_conn() as conn:
            verify_vault_manifest(conn, user_id, keys)
            return _load_overrides(conn, user_id, keys)

    def upsert(self, *, product: str, price: float, source: str, updated_at: str) -> None:
        """Insert or update a price override entry.

        Args:
            product: Exact product identifier.
            price: Unit price in BRL.
            source: Origin label (``"manual"`` or ``"market"``).
            updated_at: ISO UTC timestamp string.
        """
        session = require_session()
        payload = {
            "product": product,
            "price": float(price),
            "source": source,
            "updated_at": updated_at,
        }
        if session.is_guest:
            get_guest_sandbox(require_guest_id(session)).price_overrides[product] = payload
            return

        user_id, keys = require_vault_ctx(session)
        with get_conn() as conn:
            verify_vault_manifest(conn, user_id, keys, for_update=True)
            _upsert_override_row(conn, user_id=user_id, keys=keys, payload=payload)
            update_vault_manifest(conn, user_id, keys)

    def upsert_market_batch(self, items: list[dict[str, Any]], updated_at: str) -> None:
        """Persist synced market quotes while preserving existing manual overrides.

        Args:
            items: List of dicts containing ``product`` and ``price``.
            updated_at: ISO UTC timestamp string.
        """
        if not items:
            return
        session = require_session()

        if session.is_guest:
            box = get_guest_sandbox(require_guest_id(session))
            existing = box.price_overrides
            for item in items:
                prod = item["product"]
                if prod in existing and existing[prod].get("source") == "manual":
                    continue
                existing[prod] = {
                    "product": prod,
                    "price": float(item["price"]),
                    "source": "market",
                    "updated_at": updated_at,
                }
            return

        user_id, keys = require_vault_ctx(session)
        p = user_price_overrides_table
        with get_conn() as conn:
            verify_vault_manifest(conn, user_id, keys, for_update=True)
            existing = _load_overrides(conn, user_id, keys)
            rows_to_upsert: list[dict[str, Any]] = []
            for item in items:
                prod = item["product"]
                if prod in existing and existing[prod].get("source") == "manual":
                    continue
                payload = {
                    "product": prod,
                    "price": float(item["price"]),
                    "source": "market",
                    "updated_at": updated_at,
                }
                product_mac = compute_blind_index(keys.idx, prod)
                rows_to_upsert.append(
                    {
                        "user_id": user_id,
                        "product_mac": product_mac,
                        "payload_enc": encrypt_json(
                            keys.enc, payload, aad=vault_aad("price", user_id, product_mac)
                        ),
                    }
                )
            if not rows_to_upsert:
                return
            stmt = pg_insert(p).values(rows_to_upsert)
            stmt = stmt.on_conflict_do_update(
                index_elements=["user_id", "product_mac"],
                set_={"payload_enc": stmt.excluded.payload_enc},
            )
            conn.execute(stmt)
            update_vault_manifest(conn, user_id, keys)

    def delete(self, product: str) -> None:
        """Remove a single product's price override.

        Args:
            product: Exact product identifier.
        """
        session = require_session()
        if session.is_guest:
            get_guest_sandbox(require_guest_id(session)).price_overrides.pop(product, None)
            return

        user_id, keys = require_vault_ctx(session)
        p = user_price_overrides_table
        with get_conn() as conn:
            verify_vault_manifest(conn, user_id, keys, for_update=True)
            res = conn.execute(
                delete(p).where(
                    p.c.user_id == user_id,
                    p.c.product_mac == compute_blind_index(keys.idx, product),
                )
            )
            if res.rowcount > 0:
                update_vault_manifest(conn, user_id, keys)

    def rename_product(self, old_product: str, new_product: str) -> None:
        """Migrate an existing price override from ``old_product`` to ``new_product``.

        Args:
            old_product: Current product identifier.
            new_product: New product identifier.
        """
        session = require_session()
        if session.is_guest:
            box = get_guest_sandbox(require_guest_id(session))
            existing = box.price_overrides.pop(old_product, None)
            if existing:
                box.price_overrides[new_product] = {**existing, "product": new_product}
            return

        user_id, keys = require_vault_ctx(session)
        p = user_price_overrides_table
        with get_conn() as conn:
            verify_vault_manifest(conn, user_id, keys, for_update=True)
            existing = _load_overrides(conn, user_id, keys).get(old_product)
            if not existing:
                return
            conn.execute(
                delete(p).where(
                    p.c.user_id == user_id,
                    p.c.product_mac == compute_blind_index(keys.idx, old_product),
                )
            )
            _upsert_override_row(
                conn,
                user_id=user_id,
                keys=keys,
                payload={
                    "product": new_product,
                    "price": float(existing["price"]),
                    "source": str(existing["source"]),
                    "updated_at": str(existing["updated_at"]),
                },
            )
            update_vault_manifest(conn, user_id, keys)

    def delete_all(self) -> None:
        """Clear all stored price overrides for the active session."""
        session = require_session()
        if session.is_guest:
            get_guest_sandbox(require_guest_id(session)).price_overrides.clear()
            return

        user_id, keys = require_vault_ctx(session)
        p = user_price_overrides_table
        with get_conn() as conn:
            verify_vault_manifest(conn, user_id, keys, for_update=True)
            res = conn.execute(delete(p).where(p.c.user_id == user_id))
            if res.rowcount > 0:
                update_vault_manifest(conn, user_id, keys)
