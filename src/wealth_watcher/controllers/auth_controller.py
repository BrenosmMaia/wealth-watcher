"""HTTP controller for authentication, Guest Mode, Google OAuth, vault unlock, and invites."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse

from wealth_watcher.core.config import (
    GOOGLE_STATE_COOKIE_NAME,
    PENDING_AUTH_TTL_SECONDS,
    PENDING_GOOGLE_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    is_cookie_secure,
)
from wealth_watcher.models.domain import (
    AuthenticationError,
    AuthorizationError,
    ResourceNotFoundError,
    ValidationError,
)
from wealth_watcher.models.schemas import (
    GoogleCompletePayload,
    InviteCreatePayload,
    LoginPayload,
    PreloginPayload,
    RegisterPayload,
    VaultResetPayload,
    VaultUnlockPayload,
    VaultUpgradePayload,
)
from wealth_watcher.services import AuthService

router = APIRouter(prefix="/api/auth", tags=["Auth"])
_auth_service = AuthService()


def _set_cookie(response: Response, name: str, value: str, max_age: int) -> None:
    response.set_cookie(
        key=name,
        value=value,
        max_age=max_age,
        httponly=True,
        secure=is_cookie_secure(),
        samesite="lax",
        path="/",
    )


def _clear_cookie(response: Response, name: str) -> None:
    response.delete_cookie(
        key=name,
        path="/",
        httponly=True,
        secure=is_cookie_secure(),
        samesite="lax",
    )


@router.get("/me")
def auth_me(request: Request) -> dict[str, Any]:
    """Return current session status, vault unlock status, and any pending Google setup step.

    Args:
        request: Incoming HTTP request.

    Returns:
        Authentication status dictionary.
    """
    return _auth_service.get_auth_status(request.cookies.get(PENDING_GOOGLE_COOKIE_NAME))


@router.post("/guest")
def login_guest(response: Response) -> dict[str, Any]:
    """Start an ephemeral in-memory Guest Mode session with a dummy portfolio.

    Args:
        response: FastAPI response object for setting the session cookie.

    Returns:
        Guest session status dictionary.
    """
    data, cookie_val = _auth_service.start_guest_session()
    _set_cookie(response, SESSION_COOKIE_NAME, cookie_val, SESSION_TTL_SECONDS)
    _clear_cookie(response, PENDING_GOOGLE_COOKIE_NAME)
    return data


@router.post("/prelogin")
def prelogin(payload: PreloginPayload) -> dict[str, Any]:
    """Return KDF salt and parameters so the browser can derive keys before login.

    Args:
        payload: Request body with email address.

    Returns:
        Dictionary with ``vault_version``, ``kdf_salt``, and ``kdf_params``.

    Raises:
        HTTPException: 400 if email format is invalid.
    """
    try:
        return _auth_service.prelogin(payload)
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/register")
def register_email(
    payload: RegisterPayload,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    """Create a new email account with client-derived v2 Zero-Knowledge vault keys.

    Args:
        payload: Registration body with email, name, invite code, and ``VaultMaterial``.
        request: Incoming HTTP request containing the ``X-Vault-Key`` header.
        response: FastAPI response object for setting the session cookie.

    Returns:
        Authenticated session status dictionary.

    Raises:
        HTTPException: 400 on validation, crypto material, or invite code errors.
    """
    try:
        data, cookie_val = _auth_service.register_email(
            payload,
            request.headers.get("x-vault-key"),
            user_agent=request.headers.get("user-agent", ""),
        )
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _set_cookie(response, SESSION_COOKIE_NAME, cookie_val, SESSION_TTL_SECONDS)
    return data


@router.post("/login")
def login_email(
    payload: LoginPayload,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    """Authenticate an email account and return its wrapped DEK (or v1 upgrade DEK).

    Args:
        payload: Login credentials (``auth_key`` or ``legacy_password``).
        request: Incoming HTTP request for capturing client metadata.
        response: FastAPI response object for setting the session cookie.

    Returns:
        Authenticated session dictionary plus wrapped DEK.

    Raises:
        HTTPException: 400 on malformed email, 401 on invalid credentials.
    """
    try:
        data, cookie_val = _auth_service.login_email(
            payload, user_agent=request.headers.get("user-agent", "")
        )
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AuthenticationError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    _set_cookie(response, SESSION_COOKIE_NAME, cookie_val, SESSION_TTL_SECONDS)
    return data


@router.get("/vault/params")
def vault_params() -> dict[str, Any]:
    """Return KDF salt and parameters for unlocking the active session's vault.

    Returns:
        Dictionary with ``vault_version``, ``kdf_salt``, and ``kdf_params``.

    Raises:
        HTTPException: 401 if no real authenticated session is active.
    """
    try:
        return _auth_service.get_vault_params()
    except AuthenticationError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


@router.post("/vault/unlock")
def vault_unlock(payload: VaultUnlockPayload) -> dict[str, Any]:
    """Verify the user's unlock proof and return the wrapped DEK for local unwrapping.

    Args:
        payload: Client-derived ``auth_key`` (v2) or ``legacy_secret`` (v1).

    Returns:
        ``{"encrypted_dek": ...}`` or ``{"legacy_dek": ..., "upgrade_required": True}``.

    Raises:
        HTTPException: 401 if unauthenticated or proof is incorrect.
    """
    try:
        return _auth_service.unlock_vault(payload)
    except AuthenticationError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


@router.post("/vault/upgrade")
def vault_upgrade(payload: VaultUpgradePayload, request: Request) -> dict[str, Any]:
    """Upgrade an authenticated user's legacy v1 vault atomically to v2.

    Args:
        payload: Client-derived v2 ``VaultMaterial``.
        request: Incoming HTTP request carrying the existing DEK in ``X-Vault-Key``.

    Returns:
        Updated session dictionary with ``vault_unlocked: True`` and ``vault_version: 2``.

    Raises:
        HTTPException: 400 on validation/state error, 401 on auth/key mismatch.
    """
    try:
        return _auth_service.upgrade_vault(payload, request.headers.get("x-vault-key"))
    except AuthenticationError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/vault/reset")
def vault_reset(payload: VaultResetPayload, request: Request) -> dict[str, Any]:
    """Wipe a Google user's encrypted vault and re-initialize with fresh v2 credentials.

    Args:
        payload: Confirmation string ``APAGAR`` and new ``VaultMaterial``.
        request: Incoming HTTP request carrying the new DEK in ``X-Vault-Key``.

    Returns:
        Updated session dictionary with ``vault_unlocked: True``.

    Raises:
        HTTPException: 401 if unauthenticated or Google auth expired, 403 if not Google,
            400 on confirmation or material errors.
    """
    try:
        return _auth_service.reset_vault(payload, request.headers.get("x-vault-key"))
    except AuthenticationError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except AuthorizationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/logout")
def logout(response: Response) -> dict[str, str]:
    """Revoke server-side session, clear auth cookies, and clean up guest sandbox.

    Args:
        response: FastAPI response object for clearing cookies.

    Returns:
        Logout status dictionary.
    """
    _auth_service.logout_current()
    _clear_cookie(response, SESSION_COOKIE_NAME)
    _clear_cookie(response, PENDING_GOOGLE_COOKIE_NAME)
    _clear_cookie(response, GOOGLE_STATE_COOKIE_NAME)
    return {"status": "logged_out"}


@router.get("/google/start")
def google_start() -> RedirectResponse:
    """Redirect browser to Google OAuth 2.0 consent screen.

    Returns:
        RedirectResponse to Google OAuth endpoint.

    Raises:
        HTTPException: 503 when Google OAuth is not configured.
    """
    try:
        url, sealed_state = _auth_service.build_google_authorize_url()
    except ValidationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    resp = RedirectResponse(url=url, status_code=302)
    _set_cookie(resp, GOOGLE_STATE_COOKIE_NAME, sealed_state, PENDING_AUTH_TTL_SECONDS)
    return resp


@router.get("/google/callback")
async def google_callback(
    request: Request,
    code: Annotated[str, Query(min_length=1)],
    state: Annotated[str, Query(min_length=1)],
) -> RedirectResponse:
    """Handle Google OAuth callback and redirect to vault PIN setup or session unlock.

    Args:
        request: Incoming HTTP request with OAuth state cookie.
        code: Authorization code from Google.
        state: CSRF state parameter from Google.

    Returns:
        RedirectResponse back to the SPA.

    Raises:
        HTTPException: 401 if Google OAuth verification fails.
    """
    try:
        redirect_path, session_cookie, pending_cookie = await _auth_service.handle_google_callback(
            code=code,
            state=state,
            sealed_state_cookie=request.cookies.get(GOOGLE_STATE_COOKIE_NAME),
            user_agent=request.headers.get("user-agent", ""),
        )
    except AuthenticationError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    resp = RedirectResponse(url=redirect_path, status_code=302)
    _clear_cookie(resp, GOOGLE_STATE_COOKIE_NAME)
    if session_cookie is not None:
        _clear_cookie(resp, PENDING_GOOGLE_COOKIE_NAME)
        _set_cookie(resp, SESSION_COOKIE_NAME, session_cookie, SESSION_TTL_SECONDS)
    elif pending_cookie is not None:
        _set_cookie(resp, PENDING_GOOGLE_COOKIE_NAME, pending_cookie, PENDING_AUTH_TTL_SECONDS)
    return resp


@router.post("/google/complete")
def google_complete(
    payload: GoogleCompletePayload,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    """Complete first-time Google registration with invite code and v2 vault material.

    Args:
        payload: Invite code and client-derived ``VaultMaterial``.
        request: Incoming HTTP request carrying pending Google cookie and ``X-Vault-Key``.
        response: FastAPI response object for setting session cookie.

    Returns:
        Authenticated session status dictionary.

    Raises:
        HTTPException: 401 if pending cookie expired, 400 on validation/invite errors.
    """
    try:
        data, cookie_val = _auth_service.complete_google_setup(
            payload,
            request.cookies.get(PENDING_GOOGLE_COOKIE_NAME),
            request.headers.get("x-vault-key"),
            user_agent=request.headers.get("user-agent", ""),
        )
    except AuthenticationError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _clear_cookie(response, PENDING_GOOGLE_COOKIE_NAME)
    _set_cookie(response, SESSION_COOKIE_NAME, cookie_val, SESSION_TTL_SECONDS)
    return data


@router.get("/invites")
def list_invites() -> list[dict[str, Any]]:
    """List all invite codes (admin only).

    Returns:
        List of invite code records.

    Raises:
        HTTPException: 401 if unauthenticated, 403 if not admin.
    """
    try:
        return _auth_service.list_invites()
    except AuthenticationError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except AuthorizationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.post("/invites")
def create_invite(payload: InviteCreatePayload) -> dict[str, Any]:
    """Create a new ``XXX-XXX`` invite code (admin only).

    Args:
        payload: Max uses and optional note.

    Returns:
        Created invite code record.

    Raises:
        HTTPException: 401 if unauthenticated, 403 if not admin.
    """
    try:
        return _auth_service.create_invite(payload)
    except AuthenticationError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except AuthorizationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.delete("/invites/{code}")
def revoke_invite(code: str) -> dict[str, Any]:
    """Revoke an invite code (admin only).

    Args:
        code: Invite code string.

    Returns:
        Revocation status dictionary.

    Raises:
        HTTPException: 401 if unauthenticated, 403 if not admin, 404 if missing.
    """
    try:
        return _auth_service.revoke_invite(code)
    except AuthenticationError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except AuthorizationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
