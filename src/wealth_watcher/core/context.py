"""Request-scoped authentication context using ``contextvars``."""

from __future__ import annotations

from contextvars import ContextVar, Token
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class UserSession:
    """Authenticated request session (either a real encrypted user or an ephemeral guest)."""

    user_id: int | None
    email: str
    name: str
    auth_provider: str
    is_guest: bool
    guest_id: str | None
    is_admin: bool
    dek: bytes | None


_current_session: ContextVar[UserSession | None] = ContextVar("ww_current_session", default=None)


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


def require_vault_ctx(session: UserSession) -> tuple[int, bytes, bytes]:
    """Extract ``(user_id, dek, aad)`` from a real authenticated user session.

    Args:
        session: Active non-guest ``UserSession``.

    Returns:
        Tuple ``(user_id, dek, aad)``.

    Raises:
        PermissionError: If vault key material is missing.
    """
    if session.user_id is None or session.dek is None:
        raise PermissionError("Cofre criptografado bloqueado")
    return session.user_id, session.dek, f"user:{session.user_id}".encode()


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
