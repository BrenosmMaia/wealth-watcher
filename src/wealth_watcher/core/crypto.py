"""Vault cryptography: v2 client-derived keys, data subkeys, padding, sessions, and invites.

Vault v2 protocol (keys derived in the browser):

* ``master = Argon2id(secret, kdf_salt, kdf_params)`` is computed **client-side only**.
* ``auth_key = HKDF(master, "ww:v2:auth")`` proves knowledge of the secret; the server only
  stores ``sha256(auth_key)``.
* ``kek = HKDF(master, "ww:v2:kek")`` wraps the random DEK client-side; the server only stores
  the wrapped blob and never sees ``kek``.
* The DEK is sent per request in the ``X-Vault-Key`` header and is verified against
  ``key_check = HKDF(dek, "ww:v2:check")``. Data is encrypted with domain-separated subkeys
  (``enc`` / ``idx`` / ``manifest``) derived from the DEK.

Legacy v1 helpers (server-side Argon2id of the password) are kept only to unwrap a v1 vault once
during the one-time upgrade to v2.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from argon2.low_level import Type, hash_secret_raw
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .config import INVITE_CODE_ALPHABET, SESSION_TTL_SECONDS

AES_NONCE_BYTES = 12
AES_TAG_BYTES = 16
DEK_BYTES = 32
VAULT_SALT_BYTES = 16
INVITE_CODE_RAW_LEN = 6
SESSION_TOKEN_BYTES = 32
PAYLOAD_PAD_BLOCK = 256

VAULT_VERSION_LEGACY = 1
VAULT_VERSION_CURRENT = 2

LEGACY_ARGON2_TIME_COST = 2
LEGACY_ARGON2_MEMORY_COST = 19456
LEGACY_ARGON2_PARALLELISM = 1
LEGACY_DEK_AAD = b"wealth-watcher-dek-v1"

KDF_ALGORITHM = "argon2id"
DEFAULT_KDF_PARAMS: dict[str, Any] = {"alg": KDF_ALGORITHM, "m": 65536, "t": 3, "p": 1}
KDF_MEMORY_RANGE = (19456, 1048576)
KDF_TIME_RANGE = (2, 10)
KDF_PARALLELISM_RANGE = (1, 4)

INFO_ENC = b"ww:v2:enc"
INFO_IDX = b"ww:v2:idx"
INFO_MANIFEST = b"ww:v2:manifest"
INFO_CHECK = b"ww:v2:check"
INFO_FAKE_SALT = b"ww:v2:prelogin-salt"

_LEGACY_PASSWORD_HASHER = PasswordHasher(
    time_cost=LEGACY_ARGON2_TIME_COST,
    memory_cost=LEGACY_ARGON2_MEMORY_COST,
    parallelism=LEGACY_ARGON2_PARALLELISM,
)


@dataclass(frozen=True, slots=True)
class VaultKeys:
    """Domain-separated subkeys derived from a user's DEK for a single request."""

    enc: bytes
    idx: bytes
    manifest: bytes


def hkdf_sha256(ikm: bytes, info: bytes, length: int = 32) -> bytes:
    """Derive key material with HKDF-SHA256 using an empty salt.

    Args:
        ikm: Input keying material.
        info: Context/purpose label for domain separation.
        length: Output length in bytes.

    Returns:
        Derived key bytes.
    """
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=None, info=info).derive(ikm)


def derive_vault_keys(dek: bytes) -> VaultKeys:
    """Derive the encryption, blind-index, and manifest subkeys from a DEK.

    Args:
        dek: 32-byte Data Encryption Key.

    Returns:
        ``VaultKeys`` bundle.
    """
    return VaultKeys(
        enc=hkdf_sha256(dek, INFO_ENC),
        idx=hkdf_sha256(dek, INFO_IDX),
        manifest=hkdf_sha256(dek, INFO_MANIFEST),
    )


def compute_key_check(dek: bytes) -> str:
    """Compute the public verifier that lets the server recognize the right DEK.

    Args:
        dek: 32-byte Data Encryption Key.

    Returns:
        Hex-encoded ``HKDF(dek, "ww:v2:check")``.
    """
    return hkdf_sha256(dek, INFO_CHECK).hex()


def verify_key_check(dek: bytes, expected: str | None) -> bool:
    """Check in constant time that ``dek`` matches a stored ``key_check``.

    Args:
        dek: Candidate DEK.
        expected: Stored hex verifier.

    Returns:
        ``True`` if the DEK is correct.
    """
    if not expected or len(dek) != DEK_BYTES:
        return False
    return hmac.compare_digest(compute_key_check(dek), expected)


def hash_auth_key(auth_key: bytes) -> str:
    """Hash a client-derived ``auth_key`` for storage.

    ``auth_key`` already carries Argon2id cost and 256 bits of entropy, so a fast hash suffices.

    Args:
        auth_key: 32-byte client-derived authentication key.

    Returns:
        Hex-encoded SHA-256 digest.
    """
    return hashlib.sha256(auth_key).hexdigest()


def verify_auth_key(auth_key: bytes, stored_hash: str | None) -> bool:
    """Verify a client-derived ``auth_key`` in constant time.

    Args:
        auth_key: Candidate authentication key.
        stored_hash: Stored ``hash_auth_key`` value.

    Returns:
        ``True`` if it matches.
    """
    if not stored_hash:
        return False
    return hmac.compare_digest(hash_auth_key(auth_key), stored_hash)


def validate_kdf_params(params: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize client-supplied Argon2id parameters.

    Args:
        params: Raw parameter mapping (``alg``, ``m``, ``t``, ``p``).

    Returns:
        Normalized parameter dictionary.

    Raises:
        ValueError: If the algorithm or any cost is outside the accepted range.
    """
    try:
        alg = str(params["alg"])
        memory, time_cost, parallelism = int(params["m"]), int(params["t"]), int(params["p"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Parâmetros de derivação de chave inválidos") from exc
    within = (
        alg == KDF_ALGORITHM
        and KDF_MEMORY_RANGE[0] <= memory <= KDF_MEMORY_RANGE[1]
        and KDF_TIME_RANGE[0] <= time_cost <= KDF_TIME_RANGE[1]
        and KDF_PARALLELISM_RANGE[0] <= parallelism <= KDF_PARALLELISM_RANGE[1]
    )
    if not within:
        raise ValueError("Parâmetros de derivação de chave fora dos limites aceitos")
    return {"alg": alg, "m": memory, "t": time_cost, "p": parallelism}


def b64decode_exact(value: str, length: int | None = None) -> bytes:
    """Decode strict standard base64, optionally enforcing a byte length.

    Args:
        value: Base64 string.
        length: Required decoded length, if any.

    Returns:
        Decoded bytes.

    Raises:
        ValueError: If decoding fails or the length does not match.
    """
    try:
        raw = base64.b64decode(value.encode("ascii"), validate=True)
    except (binascii.Error, UnicodeEncodeError) as exc:
        raise ValueError("Base64 inválido") from exc
    if length is not None and len(raw) != length:
        raise ValueError("Tamanho de chave inválido")
    return raw


def b64encode(raw: bytes) -> str:
    """Encode bytes as standard base64 text.

    Args:
        raw: Bytes to encode.

    Returns:
        ASCII base64 string.
    """
    return base64.b64encode(raw).decode("ascii")


def fake_prelogin_salt(server_secret: bytes, email: str) -> bytes:
    """Return a stable fake salt for unknown emails to prevent account enumeration.

    Args:
        server_secret: Server-side secret key.
        email: Normalized email address.

    Returns:
        16 deterministic pseudo-random bytes.
    """
    mac = hmac.new(server_secret, INFO_FAKE_SALT + b":" + email.encode("utf-8"), hashlib.sha256)
    return mac.digest()[:VAULT_SALT_BYTES]


def generate_dek() -> bytes:
    """Generate a random 256-bit Data Encryption Key (used by tests and tooling).

    Returns:
        32 random bytes.
    """
    return secrets.token_bytes(DEK_BYTES)


def generate_session_token() -> tuple[str, str]:
    """Generate an opaque session token and its storage hash.

    Returns:
        Tuple ``(token_for_cookie, sha256_hex_for_database)``.
    """
    token = secrets.token_urlsafe(SESSION_TOKEN_BYTES)
    return token, hash_session_token(token)


def hash_session_token(token: str) -> str:
    """Hash an opaque session token for database lookup.

    Args:
        token: Raw cookie token.

    Returns:
        Hex-encoded SHA-256 digest.
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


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
    return nonce + AESGCM(key).encrypt(nonce, plaintext, aad or None)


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
    try:
        return AESGCM(key).decrypt(blob[:AES_NONCE_BYTES], blob[AES_NONCE_BYTES:], aad or None)
    except InvalidTag as exc:
        raise ValueError("Chave inválida ou dados corrompidos") from exc


def vault_aad(purpose: str, user_id: int, key: str = "") -> bytes:
    """Build v2 associated data binding a ciphertext to its table, owner, and row.

    Args:
        purpose: Record kind (``"tx"``, ``"price"``, ``"targets"``, ``"profile"``).
        user_id: Owning user primary key.
        key: Row identity (transaction id, product MAC, or empty for singletons).

    Returns:
        AAD bytes.
    """
    return f"ww:v2:{purpose}:{user_id}:{key}".encode()


def encrypt_json(key: bytes, payload: dict[str, Any], aad: bytes = b"") -> bytes:
    """Serialize a dict as JSON, pad it to a 256-byte bucket, and encrypt with AES-256-GCM.

    Padding uses trailing JSON whitespace so ciphertext length only reveals a coarse size class.

    Args:
        key: 32-byte AES-256 key.
        payload: JSON-serializable dictionary.
        aad: Associated data.

    Returns:
        Encrypted binary blob.
    """
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    padded = raw + b" " * (-len(raw) % PAYLOAD_PAD_BLOCK)
    return encrypt_bytes(key, padded, aad=aad)


def decrypt_json(key: bytes, blob: bytes, aad: bytes = b"") -> dict[str, Any]:
    """Decrypt and parse a JSON dictionary produced by ``encrypt_json``.

    Args:
        key: 32-byte AES-256 key.
        blob: Encrypted binary blob.
        aad: Associated data matching encryption.

    Returns:
        Decrypted dictionary.
    """
    return dict(json.loads(decrypt_bytes(key, blob, aad=aad).decode("utf-8")))


def compute_blind_index(idx_key: bytes, value: str) -> str:
    """Compute a per-user HMAC-SHA256 blind index for exact-match lookups without plaintext.

    Args:
        idx_key: Blind-index subkey derived from the DEK.
        value: Plaintext string to index (e.g. product name or fingerprint).

    Returns:
        Hex-encoded HMAC-SHA256 digest.
    """
    return hmac.new(idx_key, value.encode("utf-8"), hashlib.sha256).hexdigest()


def compute_manifest_mac(manifest_key: bytes, entries: list[tuple[str, str, bytes]]) -> str:
    """Compute an order-independent MAC over every encrypted record a user owns.

    Detects deleted, duplicated, injected, or rolled-back rows (short of rolling back the
    whole database, including the ``users`` row).

    Args:
        manifest_key: Manifest subkey derived from the DEK.
        entries: ``(kind, row_key, sha256(payload_enc))`` tuples.

    Returns:
        Hex-encoded HMAC-SHA256 digest.
    """
    lines = sorted(f"{kind}|{row_key}|{digest.hex()}" for kind, row_key, digest in entries)
    body = ("\n".join(lines)).encode("utf-8")
    return hmac.new(manifest_key, b"ww:v2:manifest\n" + body, hashlib.sha256).hexdigest()


def legacy_verify_password(password: str, stored_hash: str | None) -> bool:
    """Verify a plaintext secret against a legacy v1 Argon2id hash.

    Args:
        password: Candidate plaintext password.
        stored_hash: Stored v1 Argon2id hash string.

    Returns:
        ``True`` if the password matches.
    """
    if not stored_hash:
        return False
    try:
        return bool(_LEGACY_PASSWORD_HASHER.verify(stored_hash, password))
    except (VerifyMismatchError, InvalidHashError):
        return False


def legacy_hash_password(password: str) -> str:
    """Hash a secret with legacy v1 Argon2id settings (test fixtures only).

    Args:
        password: Plaintext password.

    Returns:
        Encoded Argon2id hash string.
    """
    return _LEGACY_PASSWORD_HASHER.hash(password)


def _legacy_kek(secret: str, salt: bytes) -> bytes:
    return hash_secret_raw(
        secret=secret.encode("utf-8"),
        salt=salt,
        time_cost=LEGACY_ARGON2_TIME_COST,
        memory_cost=LEGACY_ARGON2_MEMORY_COST,
        parallelism=LEGACY_ARGON2_PARALLELISM,
        hash_len=DEK_BYTES,
        type=Type.ID,
    )


def legacy_wrap_dek(dek: bytes, secret: str) -> tuple[bytes, bytes]:
    """Wrap a DEK the v1 way (test fixtures for the upgrade path only).

    Args:
        dek: 32-byte DEK.
        secret: Password or PIN.

    Returns:
        Tuple ``(vault_salt, encrypted_dek)``.
    """
    salt = secrets.token_bytes(VAULT_SALT_BYTES)
    return salt, encrypt_bytes(_legacy_kek(secret, salt), dek, aad=LEGACY_DEK_AAD)


def legacy_unwrap_dek(encrypted_dek: bytes, salt: bytes, secret: str) -> bytes:
    """Unwrap a v1 DEK with the user's password or PIN (one-time upgrade only).

    Args:
        encrypted_dek: Wrapped v1 DEK blob.
        salt: Per-user v1 Argon2id salt.
        secret: Password or PIN.

    Returns:
        32-byte plaintext DEK.
    """
    return decrypt_bytes(_legacy_kek(secret, salt), encrypted_dek, aad=LEGACY_DEK_AAD)


def legacy_blind_index(dek: bytes, value: str) -> str:
    """Compute a v1 blind index keyed directly with the DEK (upgrade/migration only).

    Args:
        dek: 32-byte DEK.
        value: Plaintext string.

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
    """Encrypt and authenticate a short claim set (guest/OAuth state) for an HttpOnly cookie.

    Never place vault key material in sealed cookies.

    Args:
        data: JSON-serializable claims.
        secret_key: 32-byte server key.
        ttl_seconds: Lifetime in seconds from now.

    Returns:
        URL-safe base64 token string.
    """
    envelope = dict(data)
    envelope["exp"] = int(time.time()) + ttl_seconds
    raw = json.dumps(envelope, separators=(",", ":")).encode("utf-8")
    blob = encrypt_bytes(secret_key, raw, aad=b"ww-session-v2")
    return base64.urlsafe_b64encode(blob).decode("ascii")


def unseal_session(token: str, secret_key: bytes) -> dict[str, Any] | None:
    """Decrypt and validate a sealed cookie token.

    Args:
        token: Cookie value produced by ``seal_session``.
        secret_key: 32-byte server key.

    Returns:
        Claims dictionary, or ``None`` if invalid or expired.
    """
    if not token:
        return None
    try:
        blob = base64.urlsafe_b64decode(token.encode("ascii"))
        envelope = json.loads(decrypt_bytes(secret_key, blob, aad=b"ww-session-v2"))
    except (ValueError, UnicodeEncodeError, binascii.Error):
        return None
    if not isinstance(envelope, dict) or int(envelope.get("exp", 0)) < int(time.time()):
        return None
    return envelope


def generate_invite_code() -> str:
    """Generate a human-friendly 6-character invite code formatted ``XXX-XXX``.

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
