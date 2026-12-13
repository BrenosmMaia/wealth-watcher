"""FastAPI application entry point, security middleware, and 3-tier router registration."""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from http.cookies import SimpleCookie
from importlib import metadata as importlib_metadata
from pathlib import Path, PureWindowsPath
from urllib.parse import unquote, urlparse

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette import concurrency
from starlette.datastructures import Headers
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from wealth_watcher.controllers import ALL_ROUTERS
from wealth_watcher.core.config import (
    FRONTEND_DIST,
    SESSION_COOKIE_NAME,
    get_allowed_hosts,
    get_session_secret,
    has_configured_session_secret,
    is_cookie_secure,
    is_docs_enabled,
    is_production_mode,
    is_trusted_proxy,
)
from wealth_watcher.core.context import (
    VaultLockedError,
    begin_manifest_verification_scope,
    end_manifest_verification_scope,
    reset_current_session,
    set_current_session,
)
from wealth_watcher.core.database import dispose_engine, init_db
from wealth_watcher.core.rate_limit import auth_rate_limiter
from wealth_watcher.models.domain import RateLimitError, VaultIntegrityError
from wealth_watcher.services import resolve_request_session

logger = logging.getLogger(__name__)

STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
RATE_LIMITED_AUTH_PATHS = frozenset(
    {
        "/api/auth/prelogin",
        "/api/auth/login",
        "/api/auth/register",
        "/api/auth/vault/unlock",
        "/api/auth/vault/reset",
        "/api/auth/google/complete",
    }
)
SAFE_FETCH_SITES = frozenset({"same-origin", "none"})
CSRF_HEADER_NAME = "x-requested-with"
VAULT_KEY_HEADER_NAME = "x-vault-key"
SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
    (
        b"content-security-policy",
        (
            b"default-src 'self'; "
            b"script-src 'self' 'wasm-unsafe-eval'; "
            b"worker-src 'self'; "
            b"style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            b"font-src 'self' https://fonts.gstatic.com; "
            b"img-src 'self' data:; "
            b"connect-src 'self'; "
            b"base-uri 'self'; "
            b"form-action 'self'; "
            b"frame-ancestors 'none'"
        ),
    ),
)


def _is_same_origin_request(headers: Headers) -> bool:
    """Verify Fetch Metadata, Origin header, and custom CSRF header on mutating calls.

    Args:
        headers: Incoming HTTP request headers.

    Returns:
        ``True`` if the request satisfies same-origin CSRF checks, ``False`` otherwise.
    """
    fetch_site = headers.get("sec-fetch-site", "").strip().lower()
    if fetch_site and fetch_site not in SAFE_FETCH_SITES:
        return False

    origin = headers.get("origin", "").strip()
    host = headers.get("host", "").strip().lower()
    if origin:
        parsed = urlparse(origin)
        if parsed.scheme not in {"http", "https"} or parsed.netloc.lower() != host:
            return False

    return bool(headers.get(CSRF_HEADER_NAME, "").strip())


def _resolve_client_ip(scope: Scope, headers: Headers) -> str:
    if is_trusted_proxy():
        forwarded = headers.get("x-forwarded-for", "").strip()
        if forwarded:
            first_hop = forwarded.split(",", 1)[0].strip()
            if first_hop:
                return first_hop
    client = scope.get("client")
    return str(client[0]) if client else "unknown"


def _expired_session_cookie_bytes() -> bytes:
    cookie = f"{SESSION_COOKIE_NAME}=; Path=/; Max-Age=0; HttpOnly; SameSite=lax"
    if is_cookie_secure():
        cookie += "; Secure"
    return cookie.encode("latin-1")


def _resolve_dist_file(dist_dir: Path, requested_path: str) -> tuple[Path | None, bool]:
    """Safely resolve a static file inside ``dist_dir`` and flag traversal attempts.

    Args:
        dist_dir: Compiled frontend root directory.
        requested_path: Relative URL path captured by the SPA catch-all route.

    Returns:
        Two-tuple ``(resolved_file_or_none, is_traversal_attempt)``.
    """
    if not requested_path:
        return None, False
    decoded = unquote(requested_path)
    rel = Path(decoded)
    win_rel = PureWindowsPath(decoded)
    is_unsafe = (
        "\x00" in requested_path
        or "\x00" in decoded
        or requested_path.startswith(("/", "\\"))
        or decoded.startswith(("/", "\\"))
        or rel.is_absolute()
        or bool(rel.drive)
        or bool(win_rel.drive)
        or ".." in rel.parts
        or ".." in win_rel.parts
    )
    if is_unsafe:
        return None, True
    dist_root = dist_dir.resolve()
    candidate = (dist_root / rel).resolve()
    if not candidate.is_relative_to(dist_root):
        return None, True
    try:
        resolved = candidate if candidate.is_file() else None
    except OSError:
        resolved = None
    return resolved, False


def _extract_cookie(headers: Headers, name: str) -> str | None:
    raw_cookie = headers.get("cookie", "")
    if not raw_cookie:
        return None
    jar = SimpleCookie()
    jar.load(raw_cookie)
    morsel = jar.get(name)
    return morsel.value if morsel is not None else None


def _cache_control_for_path(path: str) -> bytes:
    if path.startswith("/assets/"):
        return b"public, max-age=31536000, immutable"
    if path.startswith("/api/"):
        return b"no-store"
    return b"no-cache"


class SecurityMiddleware:
    """Pure ASGI middleware enforcing opaque session auth, vault lock, CSRF, and headers."""

    def __init__(self, app: ASGIApp) -> None:
        """Initialize the middleware wrapping the downstream ASGI app.

        Args:
            app: Downstream ASGI application.
        """
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Process ASGI events, applying HTTP security policies and response headers.

        Args:
            scope: ASGI connection scope.
            receive: ASGI receive callable.
            send: ASGI send callable.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        method = str(scope.get("method", "GET")).upper()
        path = str(scope.get("path", ""))
        clear_stale_session_cookie = False

        async def send_with_security_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                raw_headers = list(message.get("headers", []))
                existing_keys = {k.lower() for k, _ in raw_headers}
                for key, value in SECURITY_HEADERS:
                    if key not in existing_keys:
                        raw_headers.append((key, value))
                if b"cache-control" not in existing_keys:
                    raw_headers.append((b"cache-control", _cache_control_for_path(path)))
                if clear_stale_session_cookie and not any(
                    k.lower() == b"set-cookie" and v.startswith(b"ww_session=")
                    for k, v in raw_headers
                ):
                    raw_headers.append((b"set-cookie", _expired_session_cookie_bytes()))
                message = {**message, "headers": raw_headers}
            await send(message)

        if method in STATE_CHANGING_METHODS and not _is_same_origin_request(headers):
            resp = JSONResponse(
                status_code=403,
                content={"detail": "Requisição bloqueada por política CSRF"},
            )
            await resp(scope, receive, send_with_security_headers)
            return

        if method == "POST" and path in RATE_LIMITED_AUTH_PATHS:
            client_ip = _resolve_client_ip(scope, headers)
            if not auth_rate_limiter.allow(f"{client_ip}:{path}"):
                resp = JSONResponse(
                    status_code=429,
                    content={"detail": "Muitas tentativas. Aguarde um minuto e tente novamente."},
                    headers={"Retry-After": str(auth_rate_limiter.window_seconds)},
                )
                await resp(scope, receive, send_with_security_headers)
                return

        needs_session = path.startswith("/api/") and path != "/api/health"
        if needs_session:
            session, stale_cookie = await concurrency.run_in_threadpool(
                resolve_request_session,
                _extract_cookie(headers, SESSION_COOKIE_NAME),
                headers.get(VAULT_KEY_HEADER_NAME),
            )
            clear_stale_session_cookie = stale_cookie
        else:
            session = None

        is_protected_api = needs_session and not path.startswith("/api/auth/")
        if is_protected_api and session is None:
            resp = JSONResponse(
                status_code=401,
                content={"detail": "Autenticação necessária"},
            )
            await resp(scope, receive, send_with_security_headers)
            return

        vault_locked = (
            is_protected_api
            and session is not None
            and not session.is_guest
            and session.dek is None
        )
        if vault_locked:
            msg = "Cofre criptografado bloqueado; desbloqueie com sua senha ou PIN"
            resp = JSONResponse(
                status_code=401,
                content={"detail": {"message": msg, "code": "vault_locked"}},
            )
            await resp(scope, receive, send_with_security_headers)
            return

        token = set_current_session(session)
        manifest_token = begin_manifest_verification_scope()
        try:
            await self.app(scope, receive, send_with_security_headers)
        finally:
            end_manifest_verification_scope(manifest_token)
            reset_current_session(token)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
    """Validate security config, initialize PostgreSQL schema on startup, and dispose on shutdown.

    Args:
        _app: FastAPI application instance.

    Yields:
        Control back to FastAPI for the application lifetime.

    Raises:
        RuntimeError: If running in production mode without a configured ``SESSION_SECRET``.
    """
    if not has_configured_session_secret():
        if is_production_mode():
            raise RuntimeError(
                "WEALTH_WATCHER_SESSION_SECRET obrigatório em produção (mínimo 32 caracteres)."
            )
        logger.warning(
            "SESSION_SECRET não configurado; usando chave efêmera em memória "
            "(sessões de convidado serão encerradas ao reiniciar o servidor)."
        )
    else:
        get_session_secret()
    init_db()
    try:
        yield
    finally:
        dispose_engine()


def _get_app_version() -> str:
    try:
        return importlib_metadata.version("wealth-watcher")
    except importlib_metadata.PackageNotFoundError:
        return "0.3.0"


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance.

    Returns:
        Configured ``FastAPI`` application with all API routers and SPA serving.
    """
    docs_enabled = is_docs_enabled()
    application = FastAPI(
        title="Wealth Watcher API",
        description="API de acompanhamento de carteira de investimentos (Arquitetura em 3 Camadas)",
        version=_get_app_version(),
        lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )

    @application.exception_handler(VaultLockedError)
    def handle_vault_locked(_request: Request, exc: VaultLockedError) -> JSONResponse:
        return JSONResponse(
            status_code=401,
            content={"detail": {"message": str(exc), "code": "vault_locked"}},
        )

    @application.exception_handler(VaultIntegrityError)
    def handle_vault_integrity(_request: Request, exc: VaultIntegrityError) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={"detail": {"message": str(exc), "code": "vault_integrity_error"}},
        )

    @application.exception_handler(RateLimitError)
    def handle_rate_limit(_request: Request, exc: RateLimitError) -> JSONResponse:
        return JSONResponse(
            status_code=429,
            content={"detail": str(exc)},
            headers={"Retry-After": str(auth_rate_limiter.window_seconds)},
        )

    # No CORS middleware on purpose: the SPA is served same-origin by FastAPI in production and
    # through the Vite ``/api`` proxy in development. SecurityMiddleware enforces CSRF headers,
    # opaque session auth, per-request vault key checks, rate limits, and defensive headers;
    # TrustedHostMiddleware blocks DNS rebinding.
    application.add_middleware(GZipMiddleware, minimum_size=1000)
    application.add_middleware(SecurityMiddleware)
    application.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=get_allowed_hosts(),
    )

    for router in ALL_ROUTERS:
        application.include_router(router)

    if (FRONTEND_DIST / "assets").exists():
        application.mount(
            "/assets",
            StaticFiles(directory=str(FRONTEND_DIST / "assets")),
            name="assets",
        )

    @application.get("/{full_path:path}", response_model=None)
    def serve_spa(full_path: str) -> FileResponse | dict[str, str]:
        """Serve the compiled JavaScript frontend with SPA fallback routing.

        Args:
            full_path: Requested relative URL path.

        Returns:
            Static asset or ``index.html`` response, or a status message if unbuilt.

        Raises:
            HTTPException: If an unknown ``/api/`` route or unsafe path traversal is requested.
        """
        normalized_path = full_path.lstrip("/")
        if normalized_path == "api" or normalized_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Endpoint não encontrado")
        candidate, is_traversal = _resolve_dist_file(FRONTEND_DIST, full_path)
        if is_traversal:
            raise HTTPException(status_code=404, detail="Arquivo não encontrado")
        index_file = FRONTEND_DIST / "index.html"
        if index_file.exists():
            if candidate is not None:
                return FileResponse(str(candidate))
            return FileResponse(str(index_file))
        return {
            "message": (
                "Wealth Watcher API rodando. Execute o build do frontend ou use Vite dev server."
            )
        }

    return application


app = create_app()
