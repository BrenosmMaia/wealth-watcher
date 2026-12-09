"""Encrypted PostgreSQL + Guest Sandbox repository for portfolio allocation targets."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from wealth_watcher.core.config import DEFAULT_TARGETS
from wealth_watcher.core.context import require_guest_id, require_session, require_vault_ctx
from wealth_watcher.core.crypto import decrypt_json, encrypt_json
from wealth_watcher.core.database import get_conn, user_allocation_targets_table
from wealth_watcher.core.guest_store import get_guest_sandbox


class TargetRepository:
    """Data access repository for per-user encrypted ``user_allocation_targets``."""

    def get_all(self) -> dict[str, float]:
        """Fetch all target allocation percentages keyed by asset class.

        Returns:
            Mapping from asset class name to target percentage.
        """
        session = require_session()
        if session.is_guest:
            return dict(get_guest_sandbox(require_guest_id(session)).allocation_targets)

        user_id, dek, aad = require_vault_ctx(session)
        t = user_allocation_targets_table
        with get_conn() as conn:
            row = (
                conn.execute(select(t.c.payload_enc).where(t.c.user_id == user_id))
                .mappings()
                .first()
            )
        if row is None:
            return dict(DEFAULT_TARGETS)
        raw = decrypt_json(dek, bytes(row["payload_enc"]), aad=aad)
        return {str(k): float(v) for k, v in raw.items()}

    def replace_all(self, targets: list[tuple[str, float]]) -> None:
        """Replace all saved allocation targets atomically.

        Args:
            targets: Sequence of ``(asset_type, target_pct)`` pairs.
        """
        session = require_session()
        deduped = {asset_type: float(pct) for asset_type, pct in targets}

        if session.is_guest:
            get_guest_sandbox(require_guest_id(session)).allocation_targets = deduped
            return

        user_id, dek, aad = require_vault_ctx(session)
        t = user_allocation_targets_table
        blob = encrypt_json(dek, deduped, aad=aad)
        stmt = pg_insert(t).values(user_id=user_id, payload_enc=blob)
        stmt = stmt.on_conflict_do_update(
            index_elements=["user_id"],
            set_={"payload_enc": stmt.excluded.payload_enc},
        )
        with get_conn() as conn:
            conn.execute(stmt)
