"""Shared vault integrity verification, manifest MAC, and row decryption helpers."""

from __future__ import annotations

import hashlib
import hmac
from typing import Any

from sqlalchemy import Connection, select, update

from wealth_watcher.core.context import is_manifest_verified, mark_manifest_verified
from wealth_watcher.core.crypto import VaultKeys, compute_manifest_mac, decrypt_json
from wealth_watcher.core.database import (
    user_allocation_targets_table,
    user_price_overrides_table,
    user_transactions_table,
    users_table,
)
from wealth_watcher.models.domain import VaultIntegrityError


def collect_vault_manifest_entries(conn: Connection, user_id: int) -> list[tuple[str, str, bytes]]:
    """Collect ``(kind, row_key, sha256(payload_enc))`` entries for every vault row of a user.

    Args:
        conn: Active SQLAlchemy connection.
        user_id: Target user primary key.

    Returns:
        List of manifest tuples covering transactions, price overrides, and targets.
    """
    tx = user_transactions_table
    pr = user_price_overrides_table
    tg = user_allocation_targets_table

    tx_rows = conn.execute(
        select(tx.c.row_uuid, tx.c.payload_enc).where(tx.c.user_id == user_id)
    ).mappings()
    entries: list[tuple[str, str, bytes]] = [
        ("tx", str(row["row_uuid"] or ""), hashlib.sha256(bytes(row["payload_enc"])).digest())
        for row in tx_rows
    ]

    price_rows = conn.execute(
        select(pr.c.product_mac, pr.c.payload_enc).where(pr.c.user_id == user_id)
    ).mappings()
    entries.extend(
        ("price", str(row["product_mac"]), hashlib.sha256(bytes(row["payload_enc"])).digest())
        for row in price_rows
    )

    target_row = (
        conn.execute(select(tg.c.payload_enc).where(tg.c.user_id == user_id)).mappings().first()
    )
    if target_row is not None:
        entries.append(
            ("targets", "singleton", hashlib.sha256(bytes(target_row["payload_enc"])).digest())
        )
    return entries


def verify_vault_manifest(
    conn: Connection,
    user_id: int,
    keys: VaultKeys,
    *,
    for_update: bool = False,
) -> None:
    """Verify the user's vault manifest MAC to detect row deletion, duplication, or swaps.

    Takes a ``FOR SHARE`` (reads) or ``FOR UPDATE`` (writes) row lock on ``users`` so
    concurrent readers and writers observe a consistent manifest snapshot.

    Args:
        conn: Active SQLAlchemy connection.
        user_id: Owning user primary key.
        keys: Request-scoped ``VaultKeys``.
        for_update: Whether the caller will mutate vault rows in the same transaction.

    Raises:
        VaultIntegrityError: If the manifest MAC is missing or does not match current rows.
    """
    if not for_update and is_manifest_verified(user_id):
        return

    u = users_table
    stmt = select(u.c.vault_manifest_mac).where(u.c.id == user_id)
    stmt = stmt.with_for_update() if for_update else stmt.with_for_update(read=True)
    expected = conn.execute(stmt).scalar_one_or_none()
    if not expected:
        raise VaultIntegrityError("Integridade do cofre não inicializada")

    actual = compute_manifest_mac(keys.manifest, collect_vault_manifest_entries(conn, user_id))
    if not hmac.compare_digest(actual, str(expected)):
        raise VaultIntegrityError("Integridade do cofre criptografado violada")
    mark_manifest_verified(user_id)


def update_vault_manifest(conn: Connection, user_id: int, keys: VaultKeys) -> None:
    """Recompute and persist ``users.vault_manifest_mac`` after vault mutations.

    Args:
        conn: Active SQLAlchemy connection.
        user_id: Owning user primary key.
        keys: Request-scoped ``VaultKeys``.
    """
    u = users_table
    mac = compute_manifest_mac(keys.manifest, collect_vault_manifest_entries(conn, user_id))
    conn.execute(update(u).where(u.c.id == user_id).values(vault_manifest_mac=mac))
    mark_manifest_verified(user_id)


def decrypt_vault_json(keys: VaultKeys, blob: bytes, *, aad: bytes) -> dict[str, Any]:
    """Decrypt a vault JSON payload, mapping authentication failures to ``VaultIntegrityError``.

    Args:
        keys: Request-scoped ``VaultKeys``.
        blob: Encrypted binary payload.
        aad: Expected associated data binding table, owner, and row key.

    Returns:
        Decrypted JSON dictionary.

    Raises:
        VaultIntegrityError: If decryption or GCM tag verification fails.
    """
    try:
        return decrypt_json(keys.enc, blob, aad=aad)
    except ValueError as exc:
        raise VaultIntegrityError("Falha na verificação criptográfica dos dados do cofre") from exc
