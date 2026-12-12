"""Authentication, client-derived v2 Zero-Knowledge vaults, Google OAuth, and invite codes."""

from __future__ import annotations

import hmac
import json
import re
import secrets
import time
from typing import Any
from urllib.parse import urlencode

import anyio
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
    AES_NONCE_BYTES,
    AES_TAG_BYTES,
    DEFAULT_KDF_PARAMS,
    DEK_BYTES,
    VAULT_SALT_BYTES,
    VAULT_VERSION_CURRENT,
    VAULT_VERSION_LEGACY,
    b64decode_exact,
    b64encode,
    compute_key_check,
    fake_prelogin_salt,
    generate_invite_code,
    generate_session_token,
    hash_auth_key,
    hash_session_token,
    legacy_unwrap_dek,
    legacy_verify_password,
    normalize_invite_code,
    seal_session,
    unseal_session,
    validate_kdf_params,
    verify_auth_key,
    verify_key_check,
)
from wealth_watcher.core.guest_store import create_guest_sandbox, delete_guest_sandbox
from wealth_watcher.core.rate_limit import account_rate_limiter
from wealth_watcher.models.domain import (
    AuthenticationError,
    AuthorizationError,
    RateLimitError,
    ResourceNotFoundError,
    ValidationError,
)
from wealth_watcher.models.schemas import (
    GoogleCompletePayload,
    InviteCreatePayload,
    LoginPayload,
    PreloginPayload,
    RegisterPayload,
    VaultMaterialPayload,
    VaultResetPayload,
    VaultUnlockPayload,
    VaultUpgradePayload,
)
from wealth_watcher.repositories import InviteRepository, SessionRepository, UserRepository
from wealth_watcher.repositories.user_repository import empty_vault_manifest

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
HTTP_OK = 200
MIN_WRAPPED_DEK_BYTES = AES_NONCE_BYTES + DEK_BYTES + AES_TAG_BYTES
USER_COOKIE_PREFIX = "u:"
GUEST_COOKIE_PREFIX = "g:"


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
        "vault_unlocked": bool(
            session.is_guest
            or (session.dek is not None and session.vault_version >= VAULT_VERSION_CURRENT)
        ),
        "vault_version": session.vault_version,
    }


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
    return GUEST_COOKIE_PREFIX + seal_session(
        claims, get_session_secret(), ttl_seconds=SESSION_TTL_SECONDS
    )


def _validate_vault_material(
    payload: VaultMaterialPayload,
    vault_key_b64: str | None,
) -> tuple[bytes, bytes, bytes, dict[str, Any], bytes, str]:
    if not vault_key_b64 or not vault_key_b64.strip():
        raise ValidationError("Cabeçalho X-Vault-Key obrigatório")
    try:
        dek = b64decode_exact(vault_key_b64.strip(), DEK_BYTES)
        auth_key = b64decode_exact(payload.auth_key, DEK_BYTES)
        kdf_salt = b64decode_exact(payload.kdf_salt, VAULT_SALT_BYTES)
        kdf_params = validate_kdf_params(payload.kdf_params)
        encrypted_dek = b64decode_exact(payload.encrypted_dek)
    except ValueError as exc:
        raise ValidationError("Material criptográfico do cofre inválido") from exc
    if len(encrypted_dek) < MIN_WRAPPED_DEK_BYTES:
        raise ValidationError("Chave empacotada do cofre inválida")
    key_check = str(payload.key_check).lower()
    if not verify_key_check(dek, key_check):
        raise ValidationError("Verificador de chave do cofre inválido")
    return dek, auth_key, kdf_salt, kdf_params, encrypted_dek, key_check


def _parse_kdf_params_json(raw: str | None) -> dict[str, Any]:
    if not raw:
        return dict(DEFAULT_KDF_PARAMS)
    return dict(json.loads(raw))


def _resolve_guest_cookie(cookie_token: str) -> tuple[UserSession | None, bool]:
    claims = unseal_session(cookie_token.removeprefix(GUEST_COOKIE_PREFIX), get_session_secret())
    if not claims or not bool(claims.get("is_guest")) or not claims.get("guest_id"):
        return None, True
    return (
        UserSession(
            user_id=None,
            email=str(claims.get("email") or "convidado@wealthwatcher.local"),
            name=str(claims.get("name") or "Convidado"),
            auth_provider="guest",
            is_guest=True,
            guest_id=str(claims["guest_id"]),
            is_admin=False,
            dek=None,
            vault_version=VAULT_VERSION_CURRENT,
        ),
        False,
    )


def resolve_request_session(
    cookie_token: str | None,
    vault_key_b64: str | None = None,
    *,
    session_repo: SessionRepository | None = None,
) -> tuple[UserSession | None, bool]:
    """Resolve an incoming ``ww_session`` cookie and optional ``X-Vault-Key`` header.

    Returns ``(session_or_none, stale_cookie)`` where ``stale_cookie`` indicates that
    a non-empty cookie was invalid, expired, or revoked and should be cleared by the client.

    Args:
        cookie_token: Raw ``ww_session`` cookie value or ``None``.
        vault_key_b64: Optional per-request base64 DEK from ``X-Vault-Key``.
        session_repo: Optional ``SessionRepository`` override.

    Returns:
        Tuple ``(UserSession | None, stale_cookie)``.
    """
    if not cookie_token:
        return None, False

    if cookie_token.startswith(GUEST_COOKIE_PREFIX):
        return _resolve_guest_cookie(cookie_token)

    raw_token = (
        cookie_token.removeprefix(USER_COOKIE_PREFIX)
        if cookie_token.startswith(USER_COOKIE_PREFIX)
        else ""
    )
    if not raw_token:
        return None, True

    token_hash = hash_session_token(raw_token)
    resolved = (session_repo or SessionRepository()).get_active_with_user(token_hash)
    if resolved is None:
        return None, True

    sess_row, user_row = resolved
    vault_ver = int(user_row["vault_version"])
    dek: bytes | None = None
    if vault_key_b64 and vault_ver >= VAULT_VERSION_CURRENT and user_row.get("key_check"):
        try:
            candidate = b64decode_exact(vault_key_b64.strip(), DEK_BYTES)
        except ValueError:
            candidate = None
        if candidate is not None and verify_key_check(candidate, str(user_row["key_check"])):
            dek = candidate

    email = str(user_row["email"])
    is_admin = bool(user_row.get("is_admin")) or _is_admin_email(email)
    return (
        UserSession(
            user_id=int(user_row["id"]),
            email=email,
            name=str(user_row.get("name") or ""),
            auth_provider=str(user_row.get("auth_provider") or "email"),
            is_guest=False,
            guest_id=None,
            is_admin=is_admin,
            dek=dek,
            vault_version=vault_ver,
            session_hash=token_hash,
            auth_time=int(sess_row["auth_time"]),
        ),
        False,
    )


class AuthService:
    """Service coordinating authentication, client-derived vaults, Google OAuth, and invites."""

    def __init__(
        self,
        user_repo: UserRepository | None = None,
        invite_repo: InviteRepository | None = None,
        session_repo: SessionRepository | None = None,
    ) -> None:
        """Initialize service with user, invite, and session repositories.

        Args:
            user_repo: Optional ``UserRepository`` override.
            invite_repo: Optional ``InviteRepository`` override.
            session_repo: Optional ``SessionRepository`` override.
        """
        self._user_repo = user_repo or UserRepository()
        self._invite_repo = invite_repo or InviteRepository()
        self._session_repo = session_repo or SessionRepository()

    def _consume_invite_if_required(self, email: str, raw_code: str) -> None:
        if _is_admin_email(email):
            return
        code = normalize_invite_code(raw_code)
        if not code or not self._invite_repo.consume(code):
            raise ValidationError("Código de convite inválido, expirado ou já utilizado")

    def _create_user_session(
        self,
        user: dict[str, Any],
        *,
        dek: bytes | None = None,
        auth_time: int | None = None,
        user_agent: str = "",
    ) -> tuple[UserSession, str]:
        token, token_hash = generate_session_token()
        ts = int(time.time()) if auth_time is None else auth_time
        self._session_repo.create(
            user_id=int(user["id"]),
            token_hash=token_hash,
            ttl_seconds=SESSION_TTL_SECONDS,
            auth_time=ts,
            user_agent=user_agent,
        )
        email = str(user["email"])
        is_admin = bool(user.get("is_admin")) or _is_admin_email(email)
        session = UserSession(
            user_id=int(user["id"]),
            email=email,
            name=str(user.get("name") or ""),
            auth_provider=str(user.get("auth_provider") or "email"),
            is_guest=False,
            guest_id=None,
            is_admin=is_admin,
            dek=dek,
            vault_version=int(user["vault_version"]),
            session_hash=token_hash,
            auth_time=ts,
        )
        return session, f"{USER_COOKIE_PREFIX}{token}"

    def _require_user_session(self) -> tuple[UserSession, dict[str, Any]]:
        session = get_current_session()
        if session is None or session.is_guest or session.user_id is None:
            raise AuthenticationError("Autenticação necessária")
        user = self._user_repo.get_by_id(session.user_id)
        if user is None:
            raise AuthenticationError("Usuário não encontrado")
        return session, user

    def get_auth_status(self, pending_google_token: str | None = None) -> dict[str, Any]:
        """Return current authentication status and any pending Google setup step.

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
            "vault_unlocked": False,
            "pending_google": (
                {
                    "mode": pending.get("mode"),
                    "email": pending.get("email"),
                    "name": pending.get("name", ""),
                    "requires_invite": not _is_admin_email(str(pending.get("email") or "")),
                }
                if pending and pending.get("mode") == "setup"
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
            vault_version=VAULT_VERSION_CURRENT,
        )
        return _session_dict(session), cookie_val

    def prelogin(self, payload: PreloginPayload) -> dict[str, Any]:
        """Return KDF salt and Argon2id parameters for an email address without leaking existence.

        Unknown or Google accounts receive a deterministic fake v2 salt so account existence
        cannot be enumerated.

        Args:
            payload: Request payload containing the target email.

        Returns:
            Dictionary with ``vault_version``, ``kdf_salt``, and ``kdf_params``.
        """
        email = _normalize_email(payload.email)
        user = self._user_repo.get_by_email(email)
        if user is not None and str(user.get("auth_provider") or "email") == "email":
            if int(user["vault_version"]) == VAULT_VERSION_LEGACY:
                return {"vault_version": VAULT_VERSION_LEGACY, "kdf_salt": None, "kdf_params": None}
            return {
                "vault_version": int(user["vault_version"]),
                "kdf_salt": b64encode(bytes(user["vault_salt"])),
                "kdf_params": _parse_kdf_params_json(user.get("kdf_params")),
            }
        return {
            "vault_version": VAULT_VERSION_CURRENT,
            "kdf_salt": b64encode(fake_prelogin_salt(get_session_secret(), email)),
            "kdf_params": dict(DEFAULT_KDF_PARAMS),
        }

    def register_email(
        self,
        payload: RegisterPayload,
        vault_key_b64: str | None,
        *,
        user_agent: str = "",
    ) -> tuple[dict[str, Any], str]:
        """Register a new email account with a client-derived v2 Zero-Knowledge vault.

        Args:
            payload: Registration details, invite code, and client-derived ``VaultMaterial``.
            vault_key_b64: Base64 DEK from the ``X-Vault-Key`` header.
            user_agent: Optional client ``User-Agent`` header value.

        Returns:
            Tuple ``(session_response, session_cookie_value)``.

        Raises:
            ValidationError: If email, crypto material, or invite code is invalid.
        """
        email = _normalize_email(payload.email)
        if self._user_repo.get_by_email(email) is not None:
            raise ValidationError("Já existe uma conta cadastrada com este e-mail")

        dek, auth_key, kdf_salt, kdf_params, encrypted_dek, key_check = _validate_vault_material(
            payload, vault_key_b64
        )
        self._consume_invite_if_required(email, payload.invite_code)

        is_admin = _is_admin_email(email)
        user = self._user_repo.create(
            email=email,
            name=payload.name.strip() or email.split("@", 1)[0],
            auth_provider="email",
            vault_salt=kdf_salt,
            encrypted_dek=encrypted_dek,
            vault_version=VAULT_VERSION_CURRENT,
            kdf_params=json.dumps(kdf_params),
            auth_key_hash=hash_auth_key(auth_key),
            key_check=key_check,
            vault_manifest_mac=empty_vault_manifest(dek),
            is_admin=is_admin,
        )
        session, cookie_val = self._create_user_session(user, dek=dek, user_agent=user_agent)
        return _session_dict(session), cookie_val

    def login_email(
        self,
        payload: LoginPayload,
        *,
        user_agent: str = "",
    ) -> tuple[dict[str, Any], str]:
        """Authenticate an email account via v2 ``auth_key`` or legacy v1 password.

        Args:
            payload: Login credentials.
            user_agent: Optional client ``User-Agent`` header value.

        Returns:
            Tuple ``(login_response, session_cookie_value)``.

        Raises:
            RateLimitError: If per-account login attempts exceed the threshold.
            AuthenticationError: If credentials are invalid.
        """
        email = _normalize_email(payload.email)
        if not account_rate_limiter.allow(f"login:{email}"):
            raise RateLimitError(
                "Muitas tentativas de login para esta conta. Aguarde um minuto e tente novamente."
            )

        user = self._user_repo.get_by_email(email)
        if not user or str(user.get("auth_provider") or "email") != "email":
            raise AuthenticationError("E-mail ou senha inválidos")

        if int(user["vault_version"]) == VAULT_VERSION_LEGACY:
            if not payload.legacy_password or not legacy_verify_password(
                payload.legacy_password, user.get("password_hash")
            ):
                raise AuthenticationError("E-mail ou senha inválidos")
            try:
                legacy_dek = legacy_unwrap_dek(
                    bytes(user["encrypted_dek"]),
                    bytes(user["vault_salt"]),
                    payload.legacy_password,
                )
            except ValueError as exc:
                raise AuthenticationError("Não foi possível desbloquear o cofre") from exc
            self._user_repo.set_legacy_key_check(int(user["id"]), compute_key_check(legacy_dek))
            session, cookie_val = self._create_user_session(user, user_agent=user_agent)
            return {
                **_session_dict(session),
                "legacy_dek": b64encode(legacy_dek),
                "upgrade_required": True,
            }, cookie_val

        if not payload.auth_key:
            raise AuthenticationError("E-mail ou senha inválidos")
        try:
            auth_key = b64decode_exact(payload.auth_key, DEK_BYTES)
        except ValueError as exc:
            raise AuthenticationError("E-mail ou senha inválidos") from exc
        if not verify_auth_key(auth_key, user.get("auth_key_hash")):
            raise AuthenticationError("E-mail ou senha inválidos")

        session, cookie_val = self._create_user_session(user, user_agent=user_agent)
        return {
            **_session_dict(session),
            "encrypted_dek": b64encode(bytes(user["encrypted_dek"])),
        }, cookie_val

    def get_vault_params(self) -> dict[str, Any]:
        """Return the authenticated user's KDF parameters for unlocking their vault.

        Returns:
            Dictionary with ``vault_version``, ``kdf_salt``, and ``kdf_params``.
        """
        _session, user = self._require_user_session()
        if int(user["vault_version"]) == VAULT_VERSION_LEGACY:
            return {"vault_version": VAULT_VERSION_LEGACY, "kdf_salt": None, "kdf_params": None}
        return {
            "vault_version": int(user["vault_version"]),
            "kdf_salt": b64encode(bytes(user["vault_salt"])),
            "kdf_params": _parse_kdf_params_json(user.get("kdf_params")),
        }

    def unlock_vault(self, payload: VaultUnlockPayload) -> dict[str, Any]:
        """Verify unlock credentials for the active session and return the wrapped DEK.

        Args:
            payload: Client-derived ``auth_key`` (v2) or ``legacy_secret`` (v1).

        Returns:
            ``{"encrypted_dek": ...}`` for v2, or ``{"legacy_dek": ..., "upgrade_required": True}``.

        Raises:
            RateLimitError: If per-user unlock attempts exceed the threshold.
            AuthenticationError: If credentials are invalid.
        """
        session, user = self._require_user_session()
        if not account_rate_limiter.allow(f"unlock:{session.user_id}"):
            raise RateLimitError(
                "Muitas tentativas de desbloqueio. Aguarde um minuto e tente novamente."
            )

        if int(user["vault_version"]) == VAULT_VERSION_LEGACY:
            if not payload.legacy_secret:
                raise AuthenticationError("Senha ou PIN obrigatório")
            if (
                str(user.get("auth_provider") or "email") == "email"
                and user.get("password_hash")
                and not legacy_verify_password(payload.legacy_secret, user["password_hash"])
            ):
                raise AuthenticationError("Senha ou PIN incorreto")
            try:
                legacy_dek = legacy_unwrap_dek(
                    bytes(user["encrypted_dek"]),
                    bytes(user["vault_salt"]),
                    payload.legacy_secret,
                )
            except ValueError as exc:
                raise AuthenticationError("Senha ou PIN incorreto") from exc
            self._user_repo.set_legacy_key_check(int(user["id"]), compute_key_check(legacy_dek))
            return {"legacy_dek": b64encode(legacy_dek), "upgrade_required": True}

        if not payload.auth_key:
            raise AuthenticationError("Chave de autenticação obrigatória")
        try:
            auth_key = b64decode_exact(payload.auth_key, DEK_BYTES)
        except ValueError as exc:
            raise AuthenticationError("Senha ou PIN incorreto") from exc
        if not verify_auth_key(auth_key, user.get("auth_key_hash")):
            raise AuthenticationError("Senha ou PIN incorreto")
        return {"encrypted_dek": b64encode(bytes(user["encrypted_dek"]))}

    def upgrade_vault(
        self, payload: VaultUpgradePayload, vault_key_b64: str | None
    ) -> dict[str, Any]:
        """Migrate an authenticated user's legacy v1 vault to client-derived v2.

        Args:
            payload: Client-derived v2 ``VaultMaterial``.
            vault_key_b64: Existing 32-byte DEK sent in ``X-Vault-Key``.

        Returns:
            Updated session dictionary with ``vault_unlocked: True`` and ``vault_version: 2``.

        Raises:
            ValidationError: If the vault is already v2 or material is invalid.
            AuthenticationError: If the submitted DEK does not match the v1 vault.
        """
        session, user = self._require_user_session()
        if int(user["vault_version"]) != VAULT_VERSION_LEGACY:
            raise ValidationError("Cofre já está na versão atual")

        dek, auth_key, kdf_salt, kdf_params, encrypted_dek, key_check = _validate_vault_material(
            payload, vault_key_b64
        )
        if not verify_key_check(dek, user.get("key_check")):
            raise AuthenticationError("Chave do cofre não confere com a conta")

        updated_user = self._user_repo.upgrade_vault_v1_to_v2(
            user_id=int(user["id"]),
            dek=dek,
            vault_salt=kdf_salt,
            kdf_params=json.dumps(kdf_params),
            encrypted_dek=encrypted_dek,
            auth_key_hash=hash_auth_key(auth_key),
            key_check=key_check,
        )
        upgraded_session = UserSession(
            user_id=int(updated_user["id"]),
            email=str(updated_user["email"]),
            name=str(updated_user.get("name") or ""),
            auth_provider=str(updated_user.get("auth_provider") or "email"),
            is_guest=False,
            guest_id=None,
            is_admin=session.is_admin,
            dek=dek,
            vault_version=int(updated_user["vault_version"]),
            session_hash=session.session_hash,
            auth_time=session.auth_time,
        )
        return _session_dict(upgraded_session)

    def reset_vault(self, payload: VaultResetPayload, vault_key_b64: str | None) -> dict[str, Any]:
        """Wipe encrypted portfolio data for a recently Google-authenticated user and init v2.

        Args:
            payload: Explicit ``APAGAR`` confirmation plus new client-derived ``VaultMaterial``.
            vault_key_b64: New 32-byte DEK sent in ``X-Vault-Key``.

        Returns:
            Updated session dictionary with ``vault_unlocked: True``.

        Raises:
            AuthorizationError: If account does not use Google OAuth.
            AuthenticationError: If Google login is older than ``PENDING_AUTH_TTL_SECONDS``.
            ValidationError: If confirmation string or crypto material is invalid.
        """
        session, user = self._require_user_session()
        if str(user.get("auth_provider") or "") != "google":
            raise AuthorizationError("Reset de cofre disponível apenas para contas Google")
        if int(time.time()) - session.auth_time > PENDING_AUTH_TTL_SECONDS:
            raise AuthenticationError(
                "Sessão Google expirada para reset; entre novamente com o Google para confirmar"
            )
        if payload.confirm.strip() != "APAGAR":
            raise ValidationError("Digite APAGAR para confirmar a exclusão permanente do cofre")

        dek, auth_key, kdf_salt, kdf_params, encrypted_dek, key_check = _validate_vault_material(
            payload, vault_key_b64
        )
        updated_user = self._user_repo.reset_vault(
            int(user["id"]),
            vault_salt=kdf_salt,
            kdf_params=json.dumps(kdf_params),
            encrypted_dek=encrypted_dek,
            auth_key_hash=hash_auth_key(auth_key),
            key_check=key_check,
            vault_manifest_mac=empty_vault_manifest(dek),
            keep_session_hash=session.session_hash,
        )
        reset_session = UserSession(
            user_id=int(updated_user["id"]),
            email=str(updated_user["email"]),
            name=str(updated_user.get("name") or ""),
            auth_provider="google",
            is_guest=False,
            guest_id=None,
            is_admin=session.is_admin,
            dek=dek,
            vault_version=int(updated_user["vault_version"]),
            session_hash=session.session_hash,
            auth_time=session.auth_time,
        )
        return _session_dict(reset_session)

    def logout_current(self) -> None:
        """Revoke the active server-side session or delete the active guest sandbox."""
        session = get_current_session()
        if session is None:
            return
        if session.is_guest and session.guest_id:
            delete_guest_sandbox(session.guest_id)
        elif session.session_hash:
            self._session_repo.delete(session.session_hash)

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
        user_agent: str = "",
    ) -> tuple[str, str | None, str | None]:
        """Exchange Google OAuth code and either create a locked session or issue setup cookie.

        Args:
            code: Authorization code from Google.
            state: State parameter from Google.
            sealed_state_cookie: Sealed state cookie set at OAuth start.
            user_agent: Optional client ``User-Agent`` header value.

        Returns:
            Tuple ``(redirect_path, session_cookie_or_none, pending_setup_cookie_or_none)``.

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

        return await anyio.to_thread.run_sync(
            self._resolve_google_callback_user, google_sub, email, name, user_agent
        )

    def _resolve_google_callback_user(
        self, google_sub: str, email: str, name: str, user_agent: str = ""
    ) -> tuple[str, str | None, str | None]:
        existing = self._user_repo.get_by_google_sub(google_sub)
        if existing is None and self._user_repo.get_by_email(email) is not None:
            raise AuthenticationError(
                "Já existe uma conta cadastrada com este e-mail; entre com seu método original"
            )
        if existing is not None:
            _session, session_cookie = self._create_user_session(existing, user_agent=user_agent)
            return "/?auth=google-unlock", session_cookie, None

        sealed_pending = seal_session(
            {"mode": "setup", "google_sub": google_sub, "email": email, "name": name},
            get_session_secret(),
            ttl_seconds=PENDING_AUTH_TTL_SECONDS,
        )
        return "/?auth=google-setup", None, sealed_pending

    def complete_google_setup(
        self,
        payload: GoogleCompletePayload,
        pending_token: str | None,
        vault_key_b64: str | None,
        *,
        user_agent: str = "",
    ) -> tuple[dict[str, Any], str]:
        """Finish first-time Google signup with invite code and client-derived ``VaultMaterial``.

        Args:
            payload: Invite code and client-derived v2 ``VaultMaterial``.
            pending_token: Sealed ``ww_google_pending`` cookie value.
            vault_key_b64: Base64 DEK from the ``X-Vault-Key`` header.
            user_agent: Optional client ``User-Agent`` header value.

        Returns:
            Tuple ``(session_response, session_cookie_value)``.

        Raises:
            AuthenticationError: If pending Google session is invalid.
            ValidationError: If invite code, email, or crypto material is invalid.
        """
        pending = unseal_session(pending_token, get_session_secret()) if pending_token else None
        if not pending or pending.get("mode") != "setup":
            raise AuthenticationError("Sessão de cadastro Google expirada; tente novamente")

        email = str(pending["email"]).lower()
        if self._user_repo.get_by_email(email) is not None:
            raise ValidationError("Conta já cadastrada para este e-mail")

        dek, auth_key, kdf_salt, kdf_params, encrypted_dek, key_check = _validate_vault_material(
            payload, vault_key_b64
        )
        self._consume_invite_if_required(email, payload.invite_code)

        is_admin = _is_admin_email(email)
        user = self._user_repo.create(
            email=email,
            name=str(pending.get("name") or email.split("@", 1)[0]),
            auth_provider="google",
            google_sub=str(pending["google_sub"]),
            vault_salt=kdf_salt,
            encrypted_dek=encrypted_dek,
            vault_version=VAULT_VERSION_CURRENT,
            kdf_params=json.dumps(kdf_params),
            auth_key_hash=hash_auth_key(auth_key),
            key_check=key_check,
            vault_manifest_mac=empty_vault_manifest(dek),
            is_admin=is_admin,
        )
        session, cookie_val = self._create_user_session(user, dek=dek, user_agent=user_agent)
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
