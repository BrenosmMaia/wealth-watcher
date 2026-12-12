"""Drop legacy v1 password_hash column and enforce NOT NULL on v2 vault columns.

Revision ID: 0005_drop_legacy_v1_columns
Revises: 0004_access_metadata
Create Date: 2026-12-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_drop_legacy_v1_columns"
down_revision: str | Sequence[str] | None = "0004_access_metadata"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Remove obsolete v1 password_hash and enforce NOT NULL on v2 vault metadata."""
    op.drop_column("users", "password_hash")
    op.alter_column("users", "kdf_params", existing_type=sa.Text(), nullable=False)
    op.alter_column("users", "auth_key_hash", existing_type=sa.Text(), nullable=False)
    op.alter_column("users", "key_check", existing_type=sa.Text(), nullable=False)
    op.alter_column("users", "vault_manifest_mac", existing_type=sa.Text(), nullable=False)
    op.alter_column(
        "users",
        "vault_version",
        existing_type=sa.Integer(),
        server_default=sa.text("2"),
    )
    op.alter_column("user_transactions", "row_uuid", existing_type=sa.Text(), nullable=False)


def downgrade() -> None:
    """Restore nullable v2 columns and legacy password_hash column."""
    op.alter_column("user_transactions", "row_uuid", existing_type=sa.Text(), nullable=True)
    op.alter_column(
        "users",
        "vault_version",
        existing_type=sa.Integer(),
        server_default=sa.text("1"),
    )
    op.alter_column("users", "vault_manifest_mac", existing_type=sa.Text(), nullable=True)
    op.alter_column("users", "key_check", existing_type=sa.Text(), nullable=True)
    op.alter_column("users", "auth_key_hash", existing_type=sa.Text(), nullable=True)
    op.alter_column("users", "kdf_params", existing_type=sa.Text(), nullable=True)
    op.add_column("users", sa.Column("password_hash", sa.Text(), nullable=True))
