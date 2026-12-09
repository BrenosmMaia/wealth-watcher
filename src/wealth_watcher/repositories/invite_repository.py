"""PostgreSQL repository for XXX-XXX registration invite codes."""

from __future__ import annotations

from typing import Any

from sqlalchemy import insert, select, update

from wealth_watcher.core.database import get_conn, invite_codes_table


class InviteRepository:
    """Data access repository for the ``invite_codes`` table."""

    def list_all(self) -> list[dict[str, Any]]:
        """List all invite codes ordered newest-first.

        Returns:
            List of invite code dictionaries.
        """
        ic = invite_codes_table
        stmt = select(ic).order_by(ic.c.created_at.desc(), ic.c.code.asc())
        with get_conn() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings().all()]

    def create(
        self,
        *,
        code: str,
        created_by: int | None,
        max_uses: int = 1,
        note: str = "",
    ) -> dict[str, Any]:
        """Persist a newly generated invite code.

        Args:
            code: Normalized ``XXX-XXX`` invite code.
            created_by: Admin user ID, or ``None`` when created via CLI.
            max_uses: Maximum number of allowed registrations.
            note: Optional label for the invitee.

        Returns:
            Inserted invite code record.
        """
        ic = invite_codes_table
        stmt = (
            insert(ic)
            .values(
                code=code,
                created_by=created_by,
                max_uses=max_uses,
                note=note,
            )
            .returning(ic)
        )
        with get_conn() as conn:
            return dict(conn.execute(stmt).mappings().one())

    def consume(self, code: str) -> bool:
        """Atomically consume one use of an active, non-revoked invite code.

        Args:
            code: Normalized ``XXX-XXX`` invite code.

        Returns:
            ``True`` if the code was valid and consumed, ``False`` otherwise.
        """
        ic = invite_codes_table
        stmt = (
            update(ic)
            .where(
                ic.c.code == code,
                ic.c.revoked.is_(False),
                ic.c.uses_count < ic.c.max_uses,
            )
            .values(uses_count=ic.c.uses_count + 1)
        )
        with get_conn() as conn:
            res = conn.execute(stmt)
            return res.rowcount > 0

    def revoke(self, code: str) -> bool:
        """Mark an invite code as revoked.

        Args:
            code: Normalized ``XXX-XXX`` invite code.

        Returns:
            ``True`` if a matching code was updated, ``False`` otherwise.
        """
        ic = invite_codes_table
        with get_conn() as conn:
            res = conn.execute(update(ic).where(ic.c.code == code).values(revoked=True))
            return res.rowcount > 0
