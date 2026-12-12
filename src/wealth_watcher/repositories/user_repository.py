"""PostgreSQL repository for authenticated user accounts and Zero-Knowledge vault keys."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import delete, insert, select, update
from sqlalchemy.exc import IntegrityError

from wealth_watcher.core.crypto import (
    VAULT_VERSION_CURRENT,
    VAULT_VERSION_LEGACY,
    compute_blind_index,
    compute_manifest_mac,
    decrypt_json,
    derive_vault_keys,
    encrypt_json,
    vault_aad,
)
from wealth_watcher.core.database import (
    get_conn,
    user_allocation_targets_table,
    user_price_overrides_table,
    user_sessions_table,
    user_transactions_table,
    users_table,
)
from wealth_watcher.models.domain import ValidationError, VaultIntegrityError
from wealth_watcher.repositories._vault import collect_vault_manifest_entries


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
        vault_version: int = VAULT_VERSION_CURRENT,
        kdf_params: str | None = None,
        auth_key_hash: str | None = None,
        key_check: str | None = None,
        vault_manifest_mac: str | None = None,
        password_hash: str | None = None,
        google_sub: str | None = None,
    ) -> dict[str, Any]:
        """Insert a new user with Zero-Knowledge vault credentials.

        Args:
            email: Lowercased email address.
            name: Display name.
            auth_provider: Either ``"email"`` or ``"google"``.
            vault_salt: 16-byte Argon2id salt.
            encrypted_dek: Wrapped 32-byte DEK blob.
            is_admin: Whether the user has admin privileges.
            vault_version: Vault protocol version (``2`` for client-derived, ``1`` legacy).
            kdf_params: Serialized JSON KDF parameters.
            auth_key_hash: SHA-256 hex digest of client-derived ``auth_key``.
            key_check: Hex-encoded DEK verifier.
            vault_manifest_mac: Initial vault manifest MAC.
            password_hash: Optional legacy v1 Argon2id password hash.
            google_sub: Optional Google OIDC ``sub`` for Google accounts.

        Returns:
            Inserted user dictionary.

        Raises:
            ValidationError: If an account with ``email`` already exists.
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
                vault_version=vault_version,
                kdf_params=kdf_params,
                auth_key_hash=auth_key_hash,
                key_check=key_check,
                vault_manifest_mac=vault_manifest_mac,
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

    def set_legacy_key_check(self, user_id: int, key_check: str) -> None:
        """Record ``key_check`` on a v1 user row prior to ``upgrade_vault_v1_to_v2``.

        Args:
            user_id: Target user primary key.
            key_check: Hex-encoded DEK verifier computed from the unwrapped v1 DEK.
        """
        u = users_table
        with get_conn() as conn:
            conn.execute(update(u).where(u.c.id == user_id).values(key_check=key_check))

    def upgrade_vault_v1_to_v2(
        self,
        *,
        user_id: int,
        dek: bytes,
        vault_salt: bytes,
        kdf_params: str,
        encrypted_dek: bytes,
        auth_key_hash: str,
        key_check: str,
    ) -> dict[str, Any]:
        """Atomically re-encrypt a legacy v1 vault into v2 subkeys, AAD, and manifest MAC.

        Args:
            user_id: Target user primary key.
            dek: Unwrapped 32-byte DEK preserved across the upgrade.
            vault_salt: New 16-byte client Argon2id salt.
            kdf_params: Serialized v2 Argon2id parameters JSON.
            encrypted_dek: DEK wrapped client-side under the v2 KEK.
            auth_key_hash: SHA-256 hex digest of the v2 ``auth_key``.
            key_check: Hex-encoded DEK verifier.

        Returns:
            Updated user dictionary.

        Raises:
            ValidationError: If the user is missing or not at ``vault_version == 1``.
            VaultIntegrityError: If any legacy v1 ciphertext fails decryption.
        """
        u = users_table
        tx = user_transactions_table
        pr = user_price_overrides_table
        tg = user_allocation_targets_table
        keys = derive_vault_keys(dek)
        legacy_aad = f"user:{user_id}".encode()

        with get_conn() as conn:
            user_row = (
                conn.execute(select(u).where(u.c.id == user_id).with_for_update())
                .mappings()
                .first()
            )
            if user_row is None or int(user_row["vault_version"]) != VAULT_VERSION_LEGACY:
                raise ValidationError("Cofre já está na versão atual")

            try:
                tx_rows = (
                    conn.execute(select(tx.c.id, tx.c.payload_enc).where(tx.c.user_id == user_id))
                    .mappings()
                    .all()
                )
                for row in tx_rows:
                    item = decrypt_json(dek, bytes(row["payload_enc"]), aad=legacy_aad)
                    row_uuid = uuid.uuid4().hex
                    fp = item.get("fingerprint")
                    fp_mac = compute_blind_index(keys.idx, str(fp)) if fp else None
                    new_blob = encrypt_json(keys.enc, item, aad=vault_aad("tx", user_id, row_uuid))
                    conn.execute(
                        update(tx)
                        .where(tx.c.id == row["id"], tx.c.user_id == user_id)
                        .values(
                            row_uuid=row_uuid,
                            payload_enc=new_blob,
                            fingerprint_mac=fp_mac,
                        )
                    )

                price_rows = (
                    conn.execute(select(pr.c.payload_enc).where(pr.c.user_id == user_id))
                    .mappings()
                    .all()
                )
                new_prices: list[dict[str, Any]] = []
                for row in price_rows:
                    item = decrypt_json(dek, bytes(row["payload_enc"]), aad=legacy_aad)
                    product_mac = compute_blind_index(keys.idx, str(item["product"]))
                    new_prices.append(
                        {
                            "user_id": user_id,
                            "product_mac": product_mac,
                            "payload_enc": encrypt_json(
                                keys.enc, item, aad=vault_aad("price", user_id, product_mac)
                            ),
                        }
                    )
                if price_rows:
                    conn.execute(delete(pr).where(pr.c.user_id == user_id))
                    conn.execute(insert(pr), new_prices)

                target_row = (
                    conn.execute(select(tg.c.payload_enc).where(tg.c.user_id == user_id))
                    .mappings()
                    .first()
                )
                if target_row is not None:
                    targets = decrypt_json(dek, bytes(target_row["payload_enc"]), aad=legacy_aad)
                    conn.execute(
                        update(tg)
                        .where(tg.c.user_id == user_id)
                        .values(
                            payload_enc=encrypt_json(
                                keys.enc, targets, aad=vault_aad("targets", user_id)
                            )
                        )
                    )
            except ValueError as exc:
                raise VaultIntegrityError(
                    "Falha ao migrar registros criptografados do cofre antigo"
                ) from exc

            entries = collect_vault_manifest_entries(conn, user_id)
            manifest_mac = compute_manifest_mac(keys.manifest, entries)
            updated = (
                conn.execute(
                    update(u)
                    .where(u.c.id == user_id)
                    .values(
                        vault_version=VAULT_VERSION_CURRENT,
                        password_hash=None,
                        vault_salt=vault_salt,
                        kdf_params=kdf_params,
                        encrypted_dek=encrypted_dek,
                        auth_key_hash=auth_key_hash,
                        key_check=key_check,
                        vault_manifest_mac=manifest_mac,
                    )
                    .returning(u)
                )
                .mappings()
                .one()
            )
            return dict(updated)

    def reset_vault(
        self,
        user_id: int,
        *,
        vault_salt: bytes,
        kdf_params: str,
        encrypted_dek: bytes,
        auth_key_hash: str,
        key_check: str,
        vault_manifest_mac: str,
        keep_session_hash: str | None = None,
    ) -> dict[str, Any]:
        """Wipe all encrypted portfolio data, revoke other sessions, and store a new v2 vault.

        Args:
            user_id: Target user primary key.
            vault_salt: Fresh 16-byte client Argon2id salt.
            kdf_params: Serialized v2 Argon2id parameters JSON.
            encrypted_dek: Freshly wrapped v2 DEK blob.
            auth_key_hash: SHA-256 hex digest of the new ``auth_key``.
            key_check: Hex-encoded DEK verifier for the new DEK.
            vault_manifest_mac: Empty vault manifest MAC under the new DEK.
            keep_session_hash: Optional active session token hash to preserve.

        Returns:
            Updated user dictionary.
        """
        u = users_table
        s = user_sessions_table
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
            sess_stmt = delete(s).where(s.c.user_id == user_id)
            if keep_session_hash is not None:
                sess_stmt = sess_stmt.where(s.c.token_hash != keep_session_hash)
            conn.execute(sess_stmt)
            row = (
                conn.execute(
                    update(u)
                    .where(u.c.id == user_id)
                    .values(
                        vault_version=VAULT_VERSION_CURRENT,
                        password_hash=None,
                        vault_salt=vault_salt,
                        kdf_params=kdf_params,
                        encrypted_dek=encrypted_dek,
                        auth_key_hash=auth_key_hash,
                        key_check=key_check,
                        vault_manifest_mac=vault_manifest_mac,
                    )
                    .returning(u)
                )
                .mappings()
                .one()
            )
            return dict(row)


def empty_vault_manifest(dek: bytes) -> str:
    """Compute the initial manifest MAC for an empty v2 vault.

    Args:
        dek: 32-byte DEK.

    Returns:
        Hex-encoded manifest MAC over zero rows.
    """
    return compute_manifest_mac(derive_vault_keys(dek).manifest, [])
