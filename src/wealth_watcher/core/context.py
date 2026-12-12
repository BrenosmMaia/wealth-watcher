"""Request-scoped authentication context using ``contextvars``."""

from __future__ import annotations

from contextvars import ContextVar, Token
from dataclasses import dataclass

from .crypto import VaultKeys, derive_vault_keys


class VaultLockedError(PermissionError):
    """Raised when vault data is accessed without a verified per-request vault key."""


@dataclass(frozen=True, slots=True)
class UserSession:
    """Authenticated request session (either a real encrypted user or an ephemeral guest).

    ``dek`` is only ever populated from the per-request ``X-Vault-Key`` header after it has been
    verified against the user's stored ``key_check``; it is never persisted server-side.
    """

    user_id: int | None
    email: str
    name: str
    auth_provider: str
    is_guest: bool
    guest_id: str | None
    is_admin: bool
    dek: bytes | None
    vault_version: int = 2
    session_hash: str | None = None
    auth_time: int = 0


_current_session: ContextVar[UserSession | None] = ContextVar("ww_current_session", default=None)
_verified_manifest_users: ContextVar[set[int] | None] = ContextVar(
    "ww_verified_manifest_users", default=None
)


def begin_manifest_verification_scope() -> Token[set[int] | None]:
    """Start a per-request cache tracking users whose vault manifest was already verified.

    Returns:
        Reset token for ``end_manifest_verification_scope``.
    """
    return _verified_manifest_users.set(set())


def end_manifest_verification_scope(token: Token[set[int] | None]) -> None:
    """Clear the per-request manifest verification cache after a request completes.

    Args:
        token: Token returned by ``begin_manifest_verification_scope``.
    """
    _verified_manifest_users.reset(token)


def is_manifest_verified(user_id: int) -> bool:
    """Return whether ``user_id`` already passed vault manifest verification in this request.

    Args:
        user_id: Owning user primary key.

    Returns:
        ``True`` if verified in the active request scope, ``False`` otherwise.
    """
    verified = _verified_manifest_users.get()
    return verified is not None and user_id in verified


def mark_manifest_verified(user_id: int) -> None:
    """Record that ``user_id`` passed vault manifest verification in the active request scope.

    Args:
        user_id: Owning user primary key.
    """
    verified = _verified_manifest_users.get()
    if verified is not None:
        verified.add(user_id)


def set_current_session(session: UserSession | None) -> Token[UserSession | None]:
    """Bind a ``UserSession`` to the current execution context.

    Args:
        session: Active session or ``None``.

    Returns:
        Reset token for ``reset_current_session``.
    """
    return _current_session.set(session)


def reset_current_session(token: Token[UserSession | None]) -> None:
    """Restore the previous session context after a request finishes.

    Args:
        token: Token returned by ``set_current_session``.
    """
    _current_session.reset(token)


def get_current_session() -> UserSession | None:
    """Return the active ``UserSession`` if authenticated, else ``None``.

    Returns:
        Current ``UserSession`` or ``None``.
    """
    return _current_session.get()


def require_session() -> UserSession:
    """Return the active ``UserSession`` or raise ``PermissionError`` if unauthenticated.

    Returns:
        Active ``UserSession``.

    Raises:
        PermissionError: If no authenticated session is bound to the current context.
    """
    session = _current_session.get()
    if session is None:
        raise PermissionError("Sessão autenticada obrigatória")
    return session


def require_vault_ctx(session: UserSession) -> tuple[int, VaultKeys]:
    """Extract ``(user_id, vault_keys)`` from an unlocked, real user session.

    Args:
        session: Active non-guest ``UserSession``.

    Returns:
        Tuple ``(user_id, VaultKeys)`` with request-scoped subkeys.

    Raises:
        VaultLockedError: If the vault key is missing or the vault is still legacy v1.
    """
    if session.user_id is None or session.dek is None or session.vault_version < 2:  # noqa: PLR2004
        raise VaultLockedError("Cofre criptografado bloqueado; desbloqueie com sua senha ou PIN")
    return session.user_id, derive_vault_keys(session.dek)


def require_guest_id(session: UserSession) -> str:
    """Extract ``guest_id`` from an ephemeral guest session.

    Args:
        session: Active guest ``UserSession``.

    Returns:
        Guest identifier string.

    Raises:
        PermissionError: If ``guest_id`` is missing.
    """
    if not session.guest_id:
        raise PermissionError("Sessão de convidado inválida")
    return session.guest_id
