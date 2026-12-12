"""Add per-session wrap_secret for Split-Key persistent browser vault unlock.

Revision ID: 0006_session_wrap_secret
Revises: 0005_drop_legacy_v1_columns
Create Date: 2026-12-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_session_wrap_secret"
down_revision: str | Sequence[str] | None = "0005_drop_legacy_v1_columns"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add nullable wrap_secret column to user_sessions."""
    op.add_column("user_sessions", sa.Column("wrap_secret", sa.Text(), nullable=True))


def downgrade() -> None:
    """Drop wrap_secret column from user_sessions."""
    op.drop_column("user_sessions", "wrap_secret")
