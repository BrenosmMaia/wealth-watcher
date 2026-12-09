"""Encrypted PostgreSQL + Guest Sandbox repository for asset price overrides."""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from wealth_watcher.core.context import require_guest_id, require_session, require_vault_ctx
from wealth_watcher.core.crypto import compute_blind_index, decrypt_json, encrypt_json
from wealth_watcher.core.database import get_conn, user_price_overrides_table
from wealth_watcher.core.guest_store import get_guest_sandbox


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

        user_id, dek, aad = require_vault_ctx(session)
        p = user_price_overrides_table
        with get_conn() as conn:
            rows = (
                conn.execute(select(p.c.payload_enc).where(p.c.user_id == user_id)).mappings().all()
            )
        result: dict[str, dict[str, Any]] = {}
        for row in rows:
            item = decrypt_json(dek, bytes(row["payload_enc"]), aad=aad)
            result[str(item["product"])] = item
        return result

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

        user_id, dek, aad = require_vault_ctx(session)
        p = user_price_overrides_table
        stmt = pg_insert(p).values(
            user_id=user_id,
            product_mac=compute_blind_index(dek, product),
            payload_enc=encrypt_json(dek, payload, aad=aad),
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["user_id", "product_mac"],
            set_={"payload_enc": stmt.excluded.payload_enc},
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
        session = require_session()
        existing = self.get_all()

        if session.is_guest:
            box = get_guest_sandbox(require_guest_id(session))
            for item in items:
                prod = item["product"]
                if prod in existing and existing[prod].get("source") == "manual":
                    continue
                box.price_overrides[prod] = {
                    "product": prod,
                    "price": float(item["price"]),
                    "source": "market",
                    "updated_at": updated_at,
                }
            return

        user_id, dek, aad = require_vault_ctx(session)
        p = user_price_overrides_table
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
            rows_to_upsert.append(
                {
                    "user_id": user_id,
                    "product_mac": compute_blind_index(dek, prod),
                    "payload_enc": encrypt_json(dek, payload, aad=aad),
                }
            )
        if not rows_to_upsert:
            return
        stmt = pg_insert(p).values(rows_to_upsert)
        stmt = stmt.on_conflict_do_update(
            index_elements=["user_id", "product_mac"],
            set_={"payload_enc": stmt.excluded.payload_enc},
        )
        with get_conn() as conn:
            conn.execute(stmt)

    def delete(self, product: str) -> None:
        """Remove a single product's price override.

        Args:
            product: Exact product identifier.
        """
        session = require_session()
        if session.is_guest:
            get_guest_sandbox(require_guest_id(session)).price_overrides.pop(product, None)
            return

        user_id, dek, _aad = require_vault_ctx(session)
        p = user_price_overrides_table
        with get_conn() as conn:
            conn.execute(
                delete(p).where(
                    p.c.user_id == user_id,
                    p.c.product_mac == compute_blind_index(dek, product),
                )
            )

    def rename_product(self, old_product: str, new_product: str) -> None:
        """Migrate an existing price override from ``old_product`` to ``new_product``.

        Args:
            old_product: Current product identifier.
            new_product: New product identifier.
        """
        existing = self.get_all().get(old_product)
        if not existing:
            return
        self.delete(old_product)
        self.upsert(
            product=new_product,
            price=float(existing["price"]),
            source=str(existing["source"]),
            updated_at=str(existing["updated_at"]),
        )

    def delete_all(self) -> None:
        """Clear all stored price overrides for the active session."""
        session = require_session()
        if session.is_guest:
            get_guest_sandbox(require_guest_id(session)).price_overrides.clear()
            return

        user_id, _dek, _aad = require_vault_ctx(session)
        p = user_price_overrides_table
        with get_conn() as conn:
            conn.execute(delete(p).where(p.c.user_id == user_id))
