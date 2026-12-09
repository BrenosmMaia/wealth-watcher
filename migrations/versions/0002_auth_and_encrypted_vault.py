"""Add multi-user auth, invite codes, and Zero-Knowledge encrypted vault tables.

Revision ID: 0002_auth_and_encrypted_vault
Revises: 0001_initial_schema
Create Date: 2026-12-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_auth_and_encrypted_vault"
down_revision: str | Sequence[str] | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Drop legacy single-tenant tables and create encrypted multi-user vault tables."""
    op.drop_table("settings")
    op.drop_table("allocation_targets")
    op.drop_table("price_overrides")
    op.drop_index("idx_tx_fingerprint", table_name="transactions")
    op.drop_index("idx_tx_product", table_name="transactions")
    op.drop_index("idx_tx_date", table_name="transactions")
    op.drop_table("transactions")

    op.create_table(
        "users",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("email", sa.Text(), nullable=False, unique=True),
        sa.Column("name", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("auth_provider", sa.Text(), nullable=False, server_default=sa.text("'email'")),
        sa.Column("google_sub", sa.Text(), nullable=True, unique=True),
        sa.Column("password_hash", sa.Text(), nullable=True),
        sa.Column("vault_salt", sa.LargeBinary(), nullable=False),
        sa.Column("encrypted_dek", sa.LargeBinary(), nullable=False),
        sa.Column("is_admin", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "created_at",
            sa.Text(),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP::text"),
        ),
    )

    op.create_table(
        "invite_codes",
        sa.Column("code", sa.Text(), primary_key=True),
        sa.Column(
            "created_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("max_uses", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("uses_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("revoked", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("note", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column(
            "created_at",
            sa.Text(),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP::text"),
        ),
    )

    op.create_table(
        "user_transactions",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("payload_enc", sa.LargeBinary(), nullable=False),
        sa.Column("fingerprint_mac", sa.Text(), nullable=True),
    )
    op.create_index("idx_utx_user_id", "user_transactions", ["user_id"])
    op.create_index("idx_utx_user_fp", "user_transactions", ["user_id", "fingerprint_mac"])

    op.create_table(
        "user_price_overrides",
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("product_mac", sa.Text(), primary_key=True),
        sa.Column("payload_enc", sa.LargeBinary(), nullable=False),
    )

    op.create_table(
        "user_allocation_targets",
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("payload_enc", sa.LargeBinary(), nullable=False),
    )

    op.create_table(
        "global_settings",
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("value", sa.Text(), nullable=False),
    )


def downgrade() -> None:
    """Revert encrypted vault tables back to legacy single-tenant schema."""
    op.drop_table("global_settings")
    op.drop_table("user_allocation_targets")
    op.drop_table("user_price_overrides")
    op.drop_index("idx_utx_user_fp", table_name="user_transactions")
    op.drop_index("idx_utx_user_id", table_name="user_transactions")
    op.drop_table("user_transactions")
    op.drop_table("invite_codes")
    op.drop_table("users")

    op.create_table(
        "transactions",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("date", sa.Text(), nullable=False),
        sa.Column("product", sa.Text(), nullable=False),
        sa.Column("asset_type", sa.Text(), nullable=False),
        sa.Column("operation", sa.Text(), nullable=False),
        sa.Column("institution", sa.Text(), nullable=False),
        sa.Column("connection", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("unit_price", sa.Double(), nullable=False, server_default=sa.text("0.0")),
        sa.Column("quantity", sa.Double(), nullable=False, server_default=sa.text("0.0")),
        sa.Column("cost", sa.Double(), nullable=False, server_default=sa.text("0.0")),
        sa.Column("exchange_rate", sa.Double(), nullable=False, server_default=sa.text("0.0")),
        sa.Column("total_value", sa.Double(), nullable=False, server_default=sa.text("0.0")),
        sa.Column("source_order", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("notes", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("fingerprint", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.Text(),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP::text"),
        ),
    )
    op.create_index("idx_tx_date", "transactions", ["date"])
    op.create_index("idx_tx_product", "transactions", ["product"])
    op.create_index("idx_tx_fingerprint", "transactions", ["fingerprint"])

    op.create_table(
        "price_overrides",
        sa.Column("product", sa.Text(), primary_key=True),
        sa.Column("price", sa.Double(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False, server_default=sa.text("'manual'")),
        sa.Column("updated_at", sa.Text(), nullable=False),
    )
    op.create_table(
        "allocation_targets",
        sa.Column("asset_type", sa.Text(), primary_key=True),
        sa.Column("target_pct", sa.Double(), nullable=False),
    )
    op.create_table(
        "settings",
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("value", sa.Text(), nullable=False),
    )
