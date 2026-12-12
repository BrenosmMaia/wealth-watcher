"""Add non-financial user access metadata and session user_agent tracking.

Revision ID: 0004_access_metadata
Revises: 0003_vault_v2_zero_knowledge
Create Date: 2026-12-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_access_metadata"
down_revision: str | Sequence[str] | None = "0003_vault_v2_zero_knowledge"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add last_login_at, last_seen_at, login_count on users and user_agent on user_sessions."""
    op.add_column("users", sa.Column("last_login_at", sa.Text(), nullable=True))
    op.add_column("users", sa.Column("last_seen_at", sa.Text(), nullable=True))
    op.add_column(
        "users",
        sa.Column("login_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "user_sessions",
        sa.Column("user_agent", sa.Text(), nullable=False, server_default=sa.text("''")),
    )


def downgrade() -> None:
    """Remove access metadata columns from users and user_sessions."""
    op.drop_column("user_sessions", "user_agent")
    op.drop_column("users", "login_count")
    op.drop_column("users", "last_seen_at")
    op.drop_column("users", "last_login_at")
