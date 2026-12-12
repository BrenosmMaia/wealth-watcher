"""Upgrade to client-derived v2 Zero-Knowledge vaults, server sessions, and row binding.

Revision ID: 0003_vault_v2_zero_knowledge
Revises: 0002_auth_and_encrypted_vault
Create Date: 2026-12-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_vault_v2_zero_knowledge"
down_revision: str | Sequence[str] | None = "0002_auth_and_encrypted_vault"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add v2 vault columns, user_sessions table, and per-row UUID binding."""
    op.add_column(
        "users",
        sa.Column("vault_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
    )
    op.add_column("users", sa.Column("kdf_params", sa.Text(), nullable=True))
    op.add_column("users", sa.Column("auth_key_hash", sa.Text(), nullable=True))
    op.add_column("users", sa.Column("key_check", sa.Text(), nullable=True))
    op.add_column("users", sa.Column("vault_manifest_mac", sa.Text(), nullable=True))

    op.add_column("user_transactions", sa.Column("row_uuid", sa.Text(), nullable=True))
    op.create_index(
        "idx_utx_user_uuid",
        "user_transactions",
        ["user_id", "row_uuid"],
        unique=True,
    )

    op.create_table(
        "user_sessions",
        sa.Column("token_hash", sa.Text(), primary_key=True),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("auth_time", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
        sa.Column("expires_at", sa.BigInteger(), nullable=False),
    )
    op.create_index("idx_usess_user_id", "user_sessions", ["user_id"])
    op.create_index("idx_usess_expires", "user_sessions", ["expires_at"])


def downgrade() -> None:
    """Revert v2 vault columns, user_sessions table, and row UUID index."""
    op.drop_index("idx_usess_expires", table_name="user_sessions")
    op.drop_index("idx_usess_user_id", table_name="user_sessions")
    op.drop_table("user_sessions")

    op.drop_index("idx_utx_user_uuid", table_name="user_transactions")
    op.drop_column("user_transactions", "row_uuid")

    op.drop_column("users", "vault_manifest_mac")
    op.drop_column("users", "key_check")
    op.drop_column("users", "auth_key_hash")
    op.drop_column("users", "kdf_params")
    op.drop_column("users", "vault_version")
