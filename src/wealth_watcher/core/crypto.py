"""Zero-Knowledge vault cryptography, Argon2id hashing, session sealing, and invite codes."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from argon2.low_level import Type, hash_secret_raw
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import INVITE_CODE_ALPHABET, SESSION_TTL_SECONDS

AES_NONCE_BYTES = 12
DEK_BYTES = 32
VAULT_SALT_BYTES = 16
INVITE_CODE_RAW_LEN = 6
ARGON2_TIME_COST = 2
ARGON2_MEMORY_COST = 19456
ARGON2_PARALLELISM = 1

_PASSWORD_HASHER = PasswordHasher(
    time_cost=ARGON2_TIME_COST,
    memory_cost=ARGON2_MEMORY_COST,
    parallelism=ARGON2_PARALLELISM,
)


def hash_password(password: str) -> str:
    """Hash a user password with Argon2id for authentication verification.

    Args:
        password: Plaintext user password.

    Returns:
        Encoded Argon2id hash string.
    """
    return _PASSWORD_HASHER.hash(password)


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2id hash.

    Args:
        password: Candidate plaintext password.
        stored_hash: Stored Argon2id hash string.

    Returns:
        ``True`` if the password matches, ``False`` otherwise.
    """
    try:
        return bool(_PASSWORD_HASHER.verify(stored_hash, password))
    except (VerifyMismatchError, InvalidHashError):
        return False


def derive_kek(secret: str, salt: bytes) -> bytes:
    """Derive a 256-bit Key Encryption Key (KEK) from a password or vault PIN via Argon2id.

    Args:
        secret: User password or vault PIN.
        salt: Random 16-byte per-user salt.

    Returns:
        32-byte symmetric KEK.
    """
    return hash_secret_raw(
        secret=secret.encode("utf-8"),
        salt=salt,
        time_cost=ARGON2_TIME_COST,
        memory_cost=ARGON2_MEMORY_COST,
        parallelism=ARGON2_PARALLELISM,
        hash_len=DEK_BYTES,
        type=Type.ID,
    )


def generate_dek() -> bytes:
    """Generate a random 256-bit per-user Data Encryption Key (DEK).

    Returns:
        32 random bytes.
    """
    return secrets.token_bytes(DEK_BYTES)


def encrypt_bytes(key: bytes, plaintext: bytes, aad: bytes = b"") -> bytes:
    """Encrypt bytes with AES-256-GCM prepending a random 12-byte nonce.

    Args:
        key: 32-byte AES-256 key.
        plaintext: Raw bytes to encrypt.
        aad: Optional authenticated associated data.

    Returns:
        Nonce concatenated with ciphertext and GCM authentication tag.
    """
    nonce = secrets.token_bytes(AES_NONCE_BYTES)
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, aad or None)
    return nonce + ciphertext


def decrypt_bytes(key: bytes, blob: bytes, aad: bytes = b"") -> bytes:
    """Decrypt an AES-256-GCM blob produced by ``encrypt_bytes``.

    Args:
        key: 32-byte AES-256 key.
        blob: Nonce + ciphertext + GCM tag bytes.
        aad: Optional authenticated associated data matching encryption.

    Returns:
        Decrypted plaintext bytes.

    Raises:
        ValueError: If the blob is malformed or authentication fails.
    """
    if len(blob) <= AES_NONCE_BYTES:
        raise ValueError("Dados criptografados inválidos")
    nonce = blob[:AES_NONCE_BYTES]
    ciphertext = blob[AES_NONCE_BYTES:]
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, aad or None)
    except InvalidTag as exc:
        raise ValueError("Chave inválida ou dados corrompidos") from exc


def wrap_dek(dek: bytes, secret: str) -> tuple[bytes, bytes]:
    """Wrap a user's DEK using a fresh Argon2id KEK derived from their password or PIN.

    Args:
        dek: 32-byte plaintext DEK.
        secret: User password or vault PIN.

    Returns:
        Tuple ``(vault_salt, encrypted_dek)`` safe to persist in PostgreSQL.
    """
    salt = secrets.token_bytes(VAULT_SALT_BYTES)
    kek = derive_kek(secret, salt)
    return salt, encrypt_bytes(kek, dek, aad=b"wealth-watcher-dek-v1")


def unwrap_dek(encrypted_dek: bytes, salt: bytes, secret: str) -> bytes:
    """Unwrap a user's DEK using their password or vault PIN.

    Args:
        encrypted_dek: Wrapped DEK blob from PostgreSQL.
        salt: Per-user Argon2id salt from PostgreSQL.
        secret: User password or vault PIN.

    Returns:
        32-byte plaintext DEK.

    Raises:
        ValueError: If the password or PIN is incorrect.
    """
    kek = derive_kek(secret, salt)
    return decrypt_bytes(kek, encrypted_dek, aad=b"wealth-watcher-dek-v1")


def encrypt_json(key: bytes, payload: dict[str, Any], aad: bytes = b"") -> bytes:
    """Serialize a dictionary as compact UTF-8 JSON and encrypt with AES-256-GCM.

    Args:
        key: 32-byte AES-256 key.
        payload: JSON-serializable dictionary.
        aad: Optional associated data (e.g. ``b"user:42"``).

    Returns:
        Encrypted binary blob.
    """
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return encrypt_bytes(key, raw, aad=aad)


def decrypt_json(key: bytes, blob: bytes, aad: bytes = b"") -> dict[str, Any]:
    """Decrypt and parse a JSON dictionary produced by ``encrypt_json``.

    Args:
        key: 32-byte AES-256 key.
        blob: Encrypted binary blob.
        aad: Optional associated data matching encryption.

    Returns:
        Decrypted dictionary.
    """
    raw = decrypt_bytes(key, blob, aad=aad)
    return dict(json.loads(raw.decode("utf-8")))


def compute_blind_index(dek: bytes, value: str) -> str:
    """Compute a per-user HMAC-SHA256 blind index for exact-match lookups without plaintext.

    Args:
        dek: User's 32-byte DEK.
        value: Plaintext string to index (e.g. product name or fingerprint).

    Returns:
        Hex-encoded HMAC-SHA256 digest.
    """
    return hmac.new(dek, value.encode("utf-8"), hashlib.sha256).hexdigest()


def seal_session(
    data: dict[str, Any],
    secret_key: bytes,
    *,
    ttl_seconds: int = SESSION_TTL_SECONDS,
) -> str:
    """Encrypt and authenticate a session payload for storage in an ``HttpOnly`` cookie.

    Args:
        data: JSON-serializable session claims.
        secret_key: 32-byte server session key.
        ttl_seconds: Lifetime in seconds from now.

    Returns:
        URL-safe base64 token string.
    """
    envelope = dict(data)
    envelope["exp"] = int(time.time()) + ttl_seconds
    blob = encrypt_json(secret_key, envelope, aad=b"ww-session-v1")
    return base64.urlsafe_b64encode(blob).decode("ascii")


def unseal_session(token: str, secret_key: bytes) -> dict[str, Any] | None:
    """Decrypt and validate a sealed session cookie token.

    Args:
        token: Cookie value produced by ``seal_session``.
        secret_key: 32-byte server session key.

    Returns:
        Decoded claims dictionary, or ``None`` if invalid or expired.
    """
    if not token:
        return None
    try:
        blob = base64.urlsafe_b64decode(token.encode("ascii"))
        envelope = decrypt_json(secret_key, blob, aad=b"ww-session-v1")
    except (ValueError, UnicodeEncodeError):
        return None
    if int(envelope.get("exp", 0)) < int(time.time()):
        return None
    return envelope


def generate_invite_code() -> str:
    """Generate a human-friendly 6-character invite code formatted ``XXX-XXX``.

    Uses an unambiguous uppercase alphanumeric alphabet (no ``0``, ``O``, ``1``, ``I``, ``L``).

    Returns:
        Formatted invite code string, e.g. ``"K7P-4M9"``.
    """
    chars = "".join(secrets.choice(INVITE_CODE_ALPHABET) for _ in range(INVITE_CODE_RAW_LEN))
    return f"{chars[:3]}-{chars[3:]}"


def normalize_invite_code(raw: str) -> str:
    """Normalize a user-entered invite code to uppercase ``XXX-XXX`` format.

    Args:
        raw: Raw code input (with or without hyphen/spaces).

    Returns:
        Normalized ``XXX-XXX`` string, or empty string if invalid length.
    """
    cleaned = "".join(ch for ch in raw.upper().strip() if ch.isalnum())
    if len(cleaned) != INVITE_CODE_RAW_LEN:
        return ""
    return f"{cleaned[:3]}-{cleaned[3:]}"
