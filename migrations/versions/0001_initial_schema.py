"""Initial PostgreSQL schema for Wealth Watcher.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_initial_schema"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create initial portfolio, pricing, targets, and settings tables."""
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


def downgrade() -> None:
    """Drop all initial Wealth Watcher tables."""
    op.drop_table("settings")
    op.drop_table("allocation_targets")
    op.drop_table("price_overrides")
    op.drop_index("idx_tx_fingerprint", table_name="transactions")
    op.drop_index("idx_tx_product", table_name="transactions")
    op.drop_index("idx_tx_date", table_name="transactions")
    op.drop_table("transactions")
