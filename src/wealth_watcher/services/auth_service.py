"""Authentication, Zero-Knowledge vault lifecycle, Google OAuth, and invite code service."""

from __future__ import annotations

import base64
import hmac
import re
import secrets
from typing import Any
from urllib.parse import urlencode

import httpx

from wealth_watcher.core.config import (
    PENDING_AUTH_TTL_SECONDS,
    SESSION_TTL_SECONDS,
    get_admin_email,
    get_google_oauth_config,
    get_session_secret,
)
from wealth_watcher.core.context import UserSession, get_current_session
from wealth_watcher.core.crypto import (
    generate_dek,
    generate_invite_code,
    hash_password,
    normalize_invite_code,
    seal_session,
    unseal_session,
    unwrap_dek,
    verify_password,
    wrap_dek,
)
from wealth_watcher.core.guest_store import create_guest_sandbox, delete_guest_sandbox
from wealth_watcher.models.domain import (
    AuthenticationError,
    AuthorizationError,
    ResourceNotFoundError,
    ValidationError,
)
from wealth_watcher.models.schemas import (
    GoogleCompletePayload,
    GoogleResetVaultPayload,
    GoogleUnlockPayload,
    InviteCreatePayload,
    LoginPayload,
    RegisterPayload,
)
from wealth_watcher.repositories import InviteRepository, UserRepository

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
HTTP_OK = 200


def _normalize_email(raw: str) -> str:
    email = raw.strip().lower()
    if not EMAIL_RE.match(email):
        raise ValidationError("Informe um endereço de e-mail válido")
    return email


def _is_admin_email(email: str) -> bool:
    admin_email = get_admin_email()
    return bool(admin_email and email.lower() == admin_email)


def _session_dict(session: UserSession) -> dict[str, Any]:
    return {
        "authenticated": True,
        "user_id": session.user_id,
        "email": session.email,
        "name": session.name,
        "auth_provider": session.auth_provider,
        "is_guest": session.is_guest,
        "is_admin": session.is_admin,
        "google_enabled": get_google_oauth_config() is not None,
    }


def _seal_user_cookie(user: dict[str, Any], dek: bytes) -> str:
    claims = {
        "user_id": int(user["id"]),
        "email": str(user["email"]),
        "name": str(user.get("name") or ""),
        "auth_provider": str(user.get("auth_provider") or "email"),
        "is_guest": False,
        "is_admin": bool(user.get("is_admin")) or _is_admin_email(str(user["email"])),
        "dek_b64": base64.b64encode(dek).decode("ascii"),
    }
    return seal_session(claims, get_session_secret(), ttl_seconds=SESSION_TTL_SECONDS)


def _seal_guest_cookie(guest_id: str) -> str:
    claims = {
        "user_id": None,
        "email": "convidado@wealthwatcher.local",
        "name": "Convidado",
        "auth_provider": "guest",
        "is_guest": True,
        "guest_id": guest_id,
        "is_admin": False,
    }
    return seal_session(claims, get_session_secret(), ttl_seconds=SESSION_TTL_SECONDS)


def _decode_user_claims(claims: dict[str, Any]) -> UserSession | None:
    if bool(claims.get("is_guest")):
        guest_id = str(claims.get("guest_id") or "")
        if not guest_id:
            return None
        return UserSession(
            user_id=None,
            email=str(claims.get("email") or "convidado@wealthwatcher.local"),
            name=str(claims.get("name") or "Convidado"),
            auth_provider="guest",
            is_guest=True,
            guest_id=guest_id,
            is_admin=False,
            dek=None,
        )
    dek_b64 = claims.get("dek_b64")
    user_id = claims.get("user_id")
    if not dek_b64 or user_id is None:
        return None
    try:
        dek = base64.b64decode(str(dek_b64).encode("ascii"), validate=True)
    except ValueError:
        return None
    return UserSession(
        user_id=int(user_id),
        email=str(claims.get("email") or ""),
        name=str(claims.get("name") or ""),
        auth_provider=str(claims.get("auth_provider") or "email"),
        is_guest=False,
        guest_id=None,
        is_admin=bool(claims.get("is_admin")),
        dek=dek,
    )


def decode_session_cookie(token: str | None) -> UserSession | None:
    """Unseal a ``ww_session`` cookie into a ``UserSession`` instance.

    Args:
        token: Raw cookie string or ``None``.

    Returns:
        Decoded ``UserSession`` or ``None`` if absent/invalid/expired.
    """
    claims = unseal_session(token, get_session_secret()) if token else None
    return _decode_user_claims(claims) if claims else None


class AuthService:
    """Service coordinating authentication, Zero-Knowledge vaults, Google OAuth, and invites."""

    def __init__(
        self,
        user_repo: UserRepository | None = None,
        invite_repo: InviteRepository | None = None,
    ) -> None:
        """Initialize service with user and invite repositories.

        Args:
            user_repo: Optional ``UserRepository`` override.
            invite_repo: Optional ``InviteRepository`` override.
        """
        self._user_repo = user_repo or UserRepository()
        self._invite_repo = invite_repo or InviteRepository()

    def _consume_invite_if_required(self, email: str, raw_code: str) -> None:
        if _is_admin_email(email):
            return
        code = normalize_invite_code(raw_code)
        if not code or not self._invite_repo.consume(code):
            raise ValidationError("Código de convite inválido, expirado ou já utilizado")

    def get_auth_status(self, pending_google_token: str | None = None) -> dict[str, Any]:
        """Return current authentication status and any pending Google vault step.

        Args:
            pending_google_token: Optional sealed ``ww_google_pending`` cookie value.

        Returns:
            Status dictionary for frontend routing.
        """
        session = get_current_session()
        if session is not None:
            return _session_dict(session)

        pending = (
            unseal_session(pending_google_token, get_session_secret())
            if pending_google_token
            else None
        )
        return {
            "authenticated": False,
            "is_guest": False,
            "is_admin": False,
            "google_enabled": get_google_oauth_config() is not None,
            "pending_google": (
                {
                    "mode": pending.get("mode"),
                    "email": pending.get("email"),
                    "name": pending.get("name", ""),
                    "requires_invite": not _is_admin_email(str(pending.get("email") or "")),
                }
                if pending
                else None
            ),
        }

    def start_guest_session(self) -> tuple[dict[str, Any], str]:
        """Create an ephemeral in-memory guest sandbox and return session payload + cookie.

        Returns:
            Tuple ``(session_response, sealed_cookie_value)``.
        """
        box = create_guest_sandbox()
        cookie_val = _seal_guest_cookie(box.guest_id)
        session = UserSession(
            user_id=None,
            email="convidado@wealthwatcher.local",
            name="Convidado",
            auth_provider="guest",
            is_guest=True,
            guest_id=box.guest_id,
            is_admin=False,
            dek=None,
        )
        return _session_dict(session), cookie_val

    def register_email(self, payload: RegisterPayload) -> tuple[dict[str, Any], str]:
        """Register a new email/password account with a Zero-Knowledge encrypted vault.

        Args:
            payload: Registration details including invite code.

        Returns:
            Tuple ``(session_response, sealed_cookie_value)``.

        Raises:
            ValidationError: If email is invalid/duplicate or invite code is invalid.
        """
        email = _normalize_email(payload.email)
        if self._user_repo.get_by_email(email) is not None:
            raise ValidationError("Já existe uma conta cadastrada com este e-mail")

        self._consume_invite_if_required(email, payload.invite_code)

        dek = generate_dek()
        vault_salt, encrypted_dek = wrap_dek(dek, payload.password)
        is_admin = _is_admin_email(email)
        user = self._user_repo.create(
            email=email,
            name=payload.name.strip() or email.split("@", 1)[0],
            auth_provider="email",
            password_hash=hash_password(payload.password),
            vault_salt=vault_salt,
            encrypted_dek=encrypted_dek,
            is_admin=is_admin,
        )
        cookie_val = _seal_user_cookie(user, dek)
        session = UserSession(
            user_id=int(user["id"]),
            email=str(user["email"]),
            name=str(user["name"]),
            auth_provider="email",
            is_guest=False,
            guest_id=None,
            is_admin=is_admin,
            dek=dek,
        )
        return _session_dict(session), cookie_val

    def login_email(self, payload: LoginPayload) -> tuple[dict[str, Any], str]:
        """Authenticate an email/password account and unwrap its Zero-Knowledge DEK.

        Args:
            payload: Login credentials.

        Returns:
            Tuple ``(session_response, sealed_cookie_value)``.

        Raises:
            AuthenticationError: If credentials are invalid or account uses Google OAuth.
        """
        email = _normalize_email(payload.email)
        user = self._user_repo.get_by_email(email)
        if not user or not user.get("password_hash"):
            raise AuthenticationError("E-mail ou senha inválidos")
        if not verify_password(payload.password, str(user["password_hash"])):
            raise AuthenticationError("E-mail ou senha inválidos")

        try:
            dek = unwrap_dek(
                bytes(user["encrypted_dek"]),
                bytes(user["vault_salt"]),
                payload.password,
            )
        except ValueError as exc:
            raise AuthenticationError("Não foi possível desbloquear o cofre") from exc

        is_admin = bool(user.get("is_admin")) or _is_admin_email(email)
        cookie_val = _seal_user_cookie(user, dek)
        session = UserSession(
            user_id=int(user["id"]),
            email=str(user["email"]),
            name=str(user["name"]),
            auth_provider="email",
            is_guest=False,
            guest_id=None,
            is_admin=is_admin,
            dek=dek,
        )
        return _session_dict(session), cookie_val

    def logout_current(self) -> None:
        """Clean up guest sandbox memory if the active session is a guest."""
        session = get_current_session()
        if session is not None and session.is_guest and session.guest_id:
            delete_guest_sandbox(session.guest_id)

    def build_google_authorize_url(self) -> tuple[str, str]:
        """Build the Google OAuth 2.0 authorization URL and sealed CSRF state cookie.

        Returns:
            Tuple ``(authorize_url, sealed_state_cookie)``.

        Raises:
            ValidationError: If Google OAuth is not configured.
        """
        cfg = get_google_oauth_config()
        if cfg is None:
            raise ValidationError("Login com Google não está configurado neste servidor")
        client_id, _client_secret, redirect_uri = cfg
        state = secrets.token_urlsafe(24)
        params = urlencode(
            {
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": "openid email profile",
                "state": state,
                "prompt": "select_account",
            }
        )
        sealed_state = seal_session(
            {"state": state},
            get_session_secret(),
            ttl_seconds=PENDING_AUTH_TTL_SECONDS,
        )
        return f"{GOOGLE_AUTH_URL}?{params}", sealed_state

    async def handle_google_callback(
        self,
        *,
        code: str,
        state: str,
        sealed_state_cookie: str | None,
    ) -> tuple[str, str]:
        """Exchange Google OAuth code for user identity and issue a pending vault cookie.

        Args:
            code: Authorization code from Google.
            state: State parameter from Google.
            sealed_state_cookie: Sealed state cookie set at OAuth start.

        Returns:
            Tuple ``(redirect_path, sealed_pending_cookie)``.

        Raises:
            AuthenticationError: If state verification or Google token exchange fails.
        """
        cfg = get_google_oauth_config()
        if cfg is None:
            raise AuthenticationError("Login com Google não está configurado")
        state_claims = (
            unseal_session(sealed_state_cookie, get_session_secret())
            if sealed_state_cookie
            else None
        )
        expected_state = str(state_claims.get("state") or "") if state_claims else ""
        if not expected_state or not hmac.compare_digest(expected_state, state):
            raise AuthenticationError("Estado OAuth inválido ou expirado")

        client_id, client_secret, redirect_uri = cfg
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
            token_resp = await client.post(
                GOOGLE_TOKEN_URL,
                data={
                    "code": code,
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                },
            )
            if token_resp.status_code != HTTP_OK:
                raise AuthenticationError("Falha ao autenticar com o Google")
            access_token = str(token_resp.json().get("access_token") or "")
            if not access_token:
                raise AuthenticationError("Token de acesso do Google ausente")

            info_resp = await client.get(
                GOOGLE_USERINFO_URL,
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if info_resp.status_code != HTTP_OK:
                raise AuthenticationError("Falha ao obter perfil do Google")
            info = info_resp.json()

        google_sub = str(info.get("sub") or "").strip()
        email = str(info.get("email") or "").strip().lower()
        name = str(info.get("name") or email.split("@", 1)[0]).strip()
        if not google_sub or not email or info.get("email_verified") is not True:
            raise AuthenticationError("Perfil do Google incompleto ou e-mail não verificado")

        existing = self._user_repo.get_by_google_sub(google_sub)
        if existing is None and self._user_repo.get_by_email(email) is not None:
            raise AuthenticationError(
                "Já existe uma conta cadastrada com este e-mail; entre com seu método original"
            )
        if existing is not None:
            pending_claims = {
                "mode": "unlock",
                "user_id": int(existing["id"]),
                "email": str(existing["email"]),
                "name": str(existing["name"]),
            }
            redirect_path = "/?auth=google-unlock"
        else:
            pending_claims = {
                "mode": "setup",
                "google_sub": google_sub,
                "email": email,
                "name": name,
            }
            redirect_path = "/?auth=google-setup"

        sealed_pending = seal_session(
            pending_claims,
            get_session_secret(),
            ttl_seconds=PENDING_AUTH_TTL_SECONDS,
        )
        return redirect_path, sealed_pending

    def complete_google_setup(
        self,
        payload: GoogleCompletePayload,
        pending_token: str | None,
    ) -> tuple[dict[str, Any], str]:
        """Finish first-time Google signup by consuming invite code and creating vault PIN.

        Args:
            payload: Vault PIN and invite code.
            pending_token: Sealed ``ww_google_pending`` cookie value.

        Returns:
            Tuple ``(session_response, sealed_cookie_value)``.

        Raises:
            AuthenticationError: If pending Google session is invalid.
            ValidationError: If invite code is invalid or email already exists.
        """
        pending = unseal_session(pending_token, get_session_secret()) if pending_token else None
        if not pending or pending.get("mode") != "setup":
            raise AuthenticationError("Sessão de cadastro Google expirada; tente novamente")

        email = str(pending["email"]).lower()
        if self._user_repo.get_by_email(email) is not None:
            raise ValidationError("Conta já cadastrada para este e-mail")

        self._consume_invite_if_required(email, payload.invite_code)

        dek = generate_dek()
        vault_salt, encrypted_dek = wrap_dek(dek, payload.pin)
        is_admin = _is_admin_email(email)
        user = self._user_repo.create(
            email=email,
            name=str(pending.get("name") or email.split("@", 1)[0]),
            auth_provider="google",
            google_sub=str(pending["google_sub"]),
            vault_salt=vault_salt,
            encrypted_dek=encrypted_dek,
            is_admin=is_admin,
        )
        cookie_val = _seal_user_cookie(user, dek)
        session = UserSession(
            user_id=int(user["id"]),
            email=str(user["email"]),
            name=str(user["name"]),
            auth_provider="google",
            is_guest=False,
            guest_id=None,
            is_admin=is_admin,
            dek=dek,
        )
        return _session_dict(session), cookie_val

    def unlock_google_vault(
        self,
        payload: GoogleUnlockPayload,
        pending_token: str | None,
    ) -> tuple[dict[str, Any], str]:
        """Unwrap a returning Google user's DEK using their vault PIN.

        Args:
            payload: User-entered vault PIN.
            pending_token: Sealed ``ww_google_pending`` cookie value.

        Returns:
            Tuple ``(session_response, sealed_cookie_value)``.

        Raises:
            AuthenticationError: If pending token is invalid or PIN is wrong.
        """
        pending = unseal_session(pending_token, get_session_secret()) if pending_token else None
        if not pending or pending.get("mode") != "unlock":
            raise AuthenticationError("Sessão Google expirada; entre novamente")

        user = self._user_repo.get_by_id(int(pending["user_id"]))
        if not user:
            raise AuthenticationError("Usuário não encontrado")

        try:
            dek = unwrap_dek(
                bytes(user["encrypted_dek"]),
                bytes(user["vault_salt"]),
                payload.pin,
            )
        except ValueError as exc:
            raise AuthenticationError("PIN/frase-cofre incorreto") from exc

        is_admin = bool(user.get("is_admin")) or _is_admin_email(str(user["email"]))
        cookie_val = _seal_user_cookie(user, dek)
        session = UserSession(
            user_id=int(user["id"]),
            email=str(user["email"]),
            name=str(user["name"]),
            auth_provider=str(user["auth_provider"]),
            is_guest=False,
            guest_id=None,
            is_admin=is_admin,
            dek=dek,
        )
        return _session_dict(session), cookie_val

    def reset_google_vault(
        self,
        payload: GoogleResetVaultPayload,
        pending_token: str | None,
    ) -> tuple[dict[str, Any], str]:
        """Wipe encrypted portfolio data for a verified Google user and set a new vault PIN.

        Args:
            payload: New vault PIN.
            pending_token: Sealed ``ww_google_pending`` cookie value.

        Returns:
            Tuple ``(session_response, sealed_cookie_value)``.

        Raises:
            AuthenticationError: If pending Google session is invalid.
        """
        pending = unseal_session(pending_token, get_session_secret()) if pending_token else None
        if not pending or pending.get("mode") != "unlock":
            raise AuthenticationError("Sessão Google expirada; entre novamente")

        user = self._user_repo.get_by_id(int(pending["user_id"]))
        if not user:
            raise AuthenticationError("Usuário não encontrado")

        dek = generate_dek()
        vault_salt, encrypted_dek = wrap_dek(dek, payload.new_pin)
        self._user_repo.reset_vault(
            int(user["id"]),
            vault_salt=vault_salt,
            encrypted_dek=encrypted_dek,
        )
        is_admin = bool(user.get("is_admin")) or _is_admin_email(str(user["email"]))
        cookie_val = _seal_user_cookie(user, dek)
        session = UserSession(
            user_id=int(user["id"]),
            email=str(user["email"]),
            name=str(user["name"]),
            auth_provider=str(user["auth_provider"]),
            is_guest=False,
            guest_id=None,
            is_admin=is_admin,
            dek=dek,
        )
        return _session_dict(session), cookie_val

    def _require_admin(self) -> UserSession:
        session = get_current_session()
        if session is None:
            raise AuthenticationError("Autenticação necessária")
        if not session.is_admin:
            raise AuthorizationError("Acesso restrito ao administrador")
        return session

    def list_invites(self) -> list[dict[str, Any]]:
        """List all invite codes (admin only).

        Returns:
            List of invite code dictionaries.
        """
        self._require_admin()
        return self._invite_repo.list_all()

    def create_invite(self, payload: InviteCreatePayload) -> dict[str, Any]:
        """Generate and persist a new ``XXX-XXX`` invite code (admin only).

        Args:
            payload: Invite limits and optional note.

        Returns:
            Newly created invite record.
        """
        session = self._require_admin()
        code = generate_invite_code()
        return self._invite_repo.create(
            code=code,
            created_by=session.user_id,
            max_uses=payload.max_uses,
            note=payload.note.strip(),
        )

    def revoke_invite(self, code: str) -> dict[str, Any]:
        """Revoke an existing invite code (admin only).

        Args:
            code: Invite code string.

        Returns:
            Confirmation dictionary.

        Raises:
            ResourceNotFoundError: If the code does not exist.
        """
        self._require_admin()
        normalized = normalize_invite_code(code)
        if not normalized or not self._invite_repo.revoke(normalized):
            raise ResourceNotFoundError("Código de convite não encontrado")
        return {"status": "revoked", "code": normalized}
