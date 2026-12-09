"""HTTP controller for authentication, Guest Mode, Google OAuth, and admin invite codes."""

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
    GoogleResetVaultPayload,
    GoogleUnlockPayload,
    InviteCreatePayload,
    LoginPayload,
    RegisterPayload,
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
    response.delete_cookie(key=name, path="/", httponly=True, samesite="lax")


@router.get("/me")
def auth_me(request: Request) -> dict[str, Any]:
    """Return current session status and any pending Google vault step.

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


@router.post("/register")
def register_email(payload: RegisterPayload, response: Response) -> dict[str, Any]:
    """Create a new email/password account with a Zero-Knowledge encrypted vault.

    Args:
        payload: Registration body with email, password, name, and invite code.
        response: FastAPI response object for setting the session cookie.

    Returns:
        Authenticated session status dictionary.

    Raises:
        HTTPException: 400 on validation or invite code errors.
    """
    try:
        data, cookie_val = _auth_service.register_email(payload)
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _set_cookie(response, SESSION_COOKIE_NAME, cookie_val, SESSION_TTL_SECONDS)
    return data


@router.post("/login")
def login_email(payload: LoginPayload, response: Response) -> dict[str, Any]:
    """Authenticate an email/password account and unlock its encrypted vault.

    Args:
        payload: Login credentials.
        response: FastAPI response object for setting the session cookie.

    Returns:
        Authenticated session status dictionary.

    Raises:
        HTTPException: 400 on malformed email, 401 on invalid credentials.
    """
    try:
        data, cookie_val = _auth_service.login_email(payload)
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AuthenticationError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    _set_cookie(response, SESSION_COOKIE_NAME, cookie_val, SESSION_TTL_SECONDS)
    return data


@router.post("/logout")
def logout(response: Response) -> dict[str, str]:
    """Clear auth cookies and clean up any ephemeral guest sandbox.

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
    """Handle Google OAuth callback and redirect to vault PIN setup or unlock.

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
        redirect_path, sealed_pending = await _auth_service.handle_google_callback(
            code=code,
            state=state,
            sealed_state_cookie=request.cookies.get(GOOGLE_STATE_COOKIE_NAME),
        )
    except AuthenticationError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    resp = RedirectResponse(url=redirect_path, status_code=302)
    _clear_cookie(resp, GOOGLE_STATE_COOKIE_NAME)
    _set_cookie(resp, PENDING_GOOGLE_COOKIE_NAME, sealed_pending, PENDING_AUTH_TTL_SECONDS)
    return resp


@router.post("/google/complete")
def google_complete(
    payload: GoogleCompletePayload,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    """Complete first-time Google registration with invite code and vault PIN.

    Args:
        payload: Vault PIN and invite code.
        request: Incoming HTTP request carrying pending Google cookie.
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
        )
    except AuthenticationError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _clear_cookie(response, PENDING_GOOGLE_COOKIE_NAME)
    _set_cookie(response, SESSION_COOKIE_NAME, cookie_val, SESSION_TTL_SECONDS)
    return data


@router.post("/google/unlock")
def google_unlock(
    payload: GoogleUnlockPayload,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    """Unlock a returning Google account's encrypted vault with their PIN.

    Args:
        payload: User's vault PIN.
        request: Incoming HTTP request carrying pending Google cookie.
        response: FastAPI response object for setting session cookie.

    Returns:
        Authenticated session status dictionary.

    Raises:
        HTTPException: 401 if pending cookie expired or PIN is incorrect.
    """
    try:
        data, cookie_val = _auth_service.unlock_google_vault(
            payload,
            request.cookies.get(PENDING_GOOGLE_COOKIE_NAME),
        )
    except AuthenticationError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    _clear_cookie(response, PENDING_GOOGLE_COOKIE_NAME)
    _set_cookie(response, SESSION_COOKIE_NAME, cookie_val, SESSION_TTL_SECONDS)
    return data


@router.post("/google/reset-vault")
def google_reset_vault(
    payload: GoogleResetVaultPayload,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    """Wipe a verified Google user's encrypted vault and re-initialize with a new PIN.

    Args:
        payload: New vault PIN.
        request: Incoming HTTP request carrying pending Google cookie.
        response: FastAPI response object for setting session cookie.

    Returns:
        Authenticated session status dictionary.

    Raises:
        HTTPException: 401 if pending Google cookie expired.
    """
    try:
        data, cookie_val = _auth_service.reset_google_vault(
            payload,
            request.cookies.get(PENDING_GOOGLE_COOKIE_NAME),
        )
    except AuthenticationError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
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
