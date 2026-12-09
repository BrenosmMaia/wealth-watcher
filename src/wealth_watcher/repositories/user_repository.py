"""PostgreSQL repository for authenticated user accounts and Zero-Knowledge vault keys."""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, insert, select, update
from sqlalchemy.exc import IntegrityError

from wealth_watcher.core.database import (
    get_conn,
    user_allocation_targets_table,
    user_price_overrides_table,
    user_transactions_table,
    users_table,
)
from wealth_watcher.models.domain import ValidationError


class UserRepository:
    """Data access repository for the ``users`` table and vault lifecycle."""

    def get_by_id(self, user_id: int) -> dict[str, Any] | None:
        """Fetch a user record by primary key.

        Args:
            user_id: User primary key.

        Returns:
            User dictionary, or ``None`` if not found.
        """
        u = users_table
        with get_conn() as conn:
            row = conn.execute(select(u).where(u.c.id == user_id)).mappings().first()
            return dict(row) if row is not None else None

    def get_by_email(self, email: str) -> dict[str, Any] | None:
        """Fetch a user record by normalized email address.

        Args:
            email: Lowercased email address.

        Returns:
            User dictionary, or ``None`` if not found.
        """
        u = users_table
        with get_conn() as conn:
            row = conn.execute(select(u).where(u.c.email == email.lower())).mappings().first()
            return dict(row) if row is not None else None

    def get_by_google_sub(self, google_sub: str) -> dict[str, Any] | None:
        """Fetch a user record by Google OpenID Connect subject identifier.

        Args:
            google_sub: Stable Google ``sub`` identifier.

        Returns:
            User dictionary, or ``None`` if not found.
        """
        u = users_table
        with get_conn() as conn:
            row = conn.execute(select(u).where(u.c.google_sub == google_sub)).mappings().first()
            return dict(row) if row is not None else None

    def create(
        self,
        *,
        email: str,
        name: str,
        auth_provider: str,
        vault_salt: bytes,
        encrypted_dek: bytes,
        is_admin: bool,
        password_hash: str | None = None,
        google_sub: str | None = None,
    ) -> dict[str, Any]:
        """Insert a new user with wrapped Zero-Knowledge vault credentials.

        Args:
            email: Lowercased email address.
            name: Display name.
            auth_provider: Either ``"email"`` or ``"google"``.
            vault_salt: 16-byte Argon2id salt.
            encrypted_dek: Wrapped 32-byte DEK blob.
            is_admin: Whether the user has admin privileges.
            password_hash: Optional Argon2id password hash for email accounts.
            google_sub: Optional Google OIDC ``sub`` for Google accounts.

        Returns:
            Inserted user dictionary.
        """
        u = users_table
        stmt = (
            insert(u)
            .values(
                email=email.lower(),
                name=name,
                auth_provider=auth_provider,
                google_sub=google_sub,
                password_hash=password_hash,
                vault_salt=vault_salt,
                encrypted_dek=encrypted_dek,
                is_admin=is_admin,
            )
            .returning(u)
        )
        try:
            with get_conn() as conn:
                row = conn.execute(stmt).mappings().one()
                return dict(row)
        except IntegrityError as exc:
            raise ValidationError("Já existe uma conta cadastrada com este e-mail") from exc

    def reset_vault(
        self,
        user_id: int,
        *,
        vault_salt: bytes,
        encrypted_dek: bytes,
        password_hash: str | None = None,
    ) -> None:
        """Wipe all encrypted portfolio data for a user and replace their wrapped vault key.

        Args:
            user_id: Target user primary key.
            vault_salt: Fresh Argon2id salt.
            encrypted_dek: Freshly wrapped DEK.
            password_hash: Optional updated password hash.
        """
        u = users_table
        values: dict[str, Any] = {
            "vault_salt": vault_salt,
            "encrypted_dek": encrypted_dek,
        }
        if password_hash is not None:
            values["password_hash"] = password_hash

        with get_conn() as conn:
            conn.execute(
                delete(user_transactions_table).where(user_transactions_table.c.user_id == user_id)
            )
            conn.execute(
                delete(user_price_overrides_table).where(
                    user_price_overrides_table.c.user_id == user_id
                )
            )
            conn.execute(
                delete(user_allocation_targets_table).where(
                    user_allocation_targets_table.c.user_id == user_id
                )
            )
            conn.execute(update(u).where(u.c.id == user_id).values(**values))
