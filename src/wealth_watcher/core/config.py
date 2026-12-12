"""Application paths, financial defaults, and visual constants."""

from __future__ import annotations

import hashlib
import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent.parent
DEFAULT_DATABASE_URL = (
    "postgresql+psycopg://wealth_watcher:wealth_watcher@127.0.0.1:5432/wealth_watcher"
)
DEFAULT_TEST_DATABASE_URL = (
    "postgresql+psycopg://wealth_watcher:wealth_watcher@127.0.0.1:5432/wealth_watcher_test"
)
FRONTEND_DIST = BASE_DIR / "web" / "dist"

DEFAULT_SETTINGS: dict[str, str] = {
    "cdi_annual": "14.15",
    "ipca_annual": "4.50",
    "usd_brl": "5.80",
    "last_quote_sync": "",
}

DEFAULT_TARGETS: dict[str, float] = {
    "Renda Fixa Pós-Fixada": 25.0,
    "Renda Fixa Pré Fixada": 10.0,
    "Tesouro Direto": 15.0,
    "Criptomoeda": 20.0,
    "Ação": 15.0,
    "BDR": 5.0,
    "Fundo": 5.0,
    "Moeda": 5.0,
}

ASSET_CLASS_COLORS: dict[str, str] = {
    "Criptomoeda": "#F59E0B",
    "Renda Fixa Pós-Fixada": "#10B981",
    "Renda Fixa Pré Fixada": "#06B6D4",
    "Tesouro Direto": "#3B82F6",
    "Ação": "#8B5CF6",
    "BDR": "#EC4899",
    "Fundo": "#6366F1",
    "Moeda": "#14B8A6",
    "FII": "#F97316",
    "ETF": "#A855F7",
    "Outros": "#94A3B8",
}

ASSET_CATEGORY_COLORS: dict[str, str] = {
    "Renda Fixa": "#10B981",
    "Renda Variável": "#6366F1",
    "Fundos": "#8B5CF6",
    "Moedas": "#14B8A6",
    "Outros": "#94A3B8",
}

ASSET_SUBCATEGORY_COLORS: dict[str, str] = {
    "Prefixada": "#06B6D4",
    "Pós-Fixada": "#10B981",
    "Inflação (IPCA+)": "#3B82F6",
    "Fundos de Renda Fixa": "#0EA5E9",
    "Criptomoedas": "#F59E0B",
    "BDR": "#EC4899",
    "Ações": "#8B5CF6",
    "ETF BR": "#A855F7",
    "Fundos de Ações": "#6366F1",
    "FIIs": "#F97316",
    "Fundo Multimercado": "#818CF8",
    "Moedas": "#14B8A6",
    "Outros": "#94A3B8",
}

INSTITUTION_COLORS: tuple[str, ...] = (
    "#6366F1",
    "#10B981",
    "#F59E0B",
    "#EC4899",
    "#3B82F6",
    "#14B8A6",
    "#8B5CF6",
)

INSTITUTION_MAP: dict[str, str] = {
    "BANCO INTER": "Banco Inter",
    "BINANCE": "Binance",
    "NUBANK": "Nubank",
    "ITAU CTVM": "Itaú CTVM",
    "NU INVEST CTVM": "NuInvest",
}


DEFAULT_ALLOWED_HOSTS: tuple[str, ...] = ("localhost", "127.0.0.1", "[::1]")
INVITE_CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
SESSION_COOKIE_NAME = "ww_session"
PENDING_GOOGLE_COOKIE_NAME = "ww_google_pending"
GOOGLE_STATE_COOKIE_NAME = "ww_google_state"
SESSION_TTL_SECONDS = 7 * 24 * 3600
PENDING_AUTH_TTL_SECONDS = 15 * 60
MIN_SESSION_SECRET_LEN = 32
_EPHEMERAL_SESSION_SECRET: bytes = secrets.token_bytes(32)


def normalize_database_url(raw_url: str) -> str:
    """Normalize a PostgreSQL connection URL to use the ``psycopg`` v3 driver.

    Args:
        raw_url: Raw connection string (``postgres://``, ``postgresql://``, or
            ``postgresql+psycopg://``).

    Returns:
        Normalized SQLAlchemy PostgreSQL connection URL.

    Raises:
        ValueError: If the URL does not use a PostgreSQL scheme.
    """
    cleaned = raw_url.strip()
    if cleaned.startswith("postgres://"):
        return "postgresql+psycopg://" + cleaned.removeprefix("postgres://")
    if cleaned.startswith("postgresql://"):
        return "postgresql+psycopg://" + cleaned.removeprefix("postgresql://")
    if cleaned.startswith("postgresql+psycopg://"):
        return cleaned
    raise ValueError("DATABASE_URL deve utilizar o dialeto PostgreSQL (postgresql://)")


def get_database_url() -> str:
    """Resolve the active PostgreSQL database URL from environment or local default.

    Returns:
        Normalized SQLAlchemy PostgreSQL connection URL.
    """
    raw = (
        os.environ.get("DATABASE_URL", "").strip()
        or os.environ.get("WEALTH_WATCHER_DATABASE_URL", "").strip()
        or DEFAULT_DATABASE_URL
    )
    return normalize_database_url(raw)


def get_allowed_hosts() -> list[str]:
    """Resolve allowed HTTP ``Host`` header values to prevent DNS rebinding.

    Returns:
        List of allowed hostnames from ``WEALTH_WATCHER_ALLOWED_HOSTS`` or localhost defaults.
    """
    raw = os.environ.get("WEALTH_WATCHER_ALLOWED_HOSTS", "")
    parsed = [item.strip() for item in raw.split(",") if item.strip()]
    return parsed or list(DEFAULT_ALLOWED_HOSTS)


def has_configured_session_secret() -> bool:
    """Return whether an explicit ``SESSION_SECRET`` environment variable is configured.

    Returns:
        ``True`` if ``WEALTH_WATCHER_SESSION_SECRET`` or ``SESSION_SECRET`` is non-empty.
    """
    return bool(
        os.environ.get("WEALTH_WATCHER_SESSION_SECRET", "").strip()
        or os.environ.get("SESSION_SECRET", "").strip()
    )


def get_session_secret() -> bytes:
    """Resolve the 32-byte AES-256 key used to seal ``HttpOnly`` session cookies.

    Returns:
        32-byte symmetric key derived from ``WEALTH_WATCHER_SESSION_SECRET`` /
        ``SESSION_SECRET``, or a process-local random secret when unset in development.

    Raises:
        ValueError: If a configured secret is shorter than ``MIN_SESSION_SECRET_LEN``.
    """
    raw = (
        os.environ.get("WEALTH_WATCHER_SESSION_SECRET", "").strip()
        or os.environ.get("SESSION_SECRET", "").strip()
    )
    if raw:
        if len(raw) < MIN_SESSION_SECRET_LEN:
            raise ValueError(
                f"SESSION_SECRET deve ter pelo menos {MIN_SESSION_SECRET_LEN} caracteres"
            )
        return hashlib.sha256(raw.encode("utf-8")).digest()
    return _EPHEMERAL_SESSION_SECRET


def is_production_mode() -> bool:
    """Return whether the server is running in production hardening mode.

    Returns:
        ``True`` when HTTPS cookies or Railway/production environment flags are active.
    """
    return (
        is_cookie_secure()
        or bool(os.environ.get("RAILWAY_ENVIRONMENT", "").strip())
        or os.environ.get("WEALTH_WATCHER_ENV", "").strip().lower() == "production"
    )


def is_trusted_proxy() -> bool:
    """Return whether forwarded client IP headers from a reverse proxy should be trusted.

    Returns:
        ``True`` when ``WEALTH_WATCHER_TRUST_PROXY`` or Railway runtime is active.
    """
    return os.environ.get("WEALTH_WATCHER_TRUST_PROXY", "").strip().lower() in {
        "1",
        "true",
        "yes",
    } or bool(os.environ.get("RAILWAY_ENVIRONMENT", "").strip())


def get_admin_email() -> str | None:
    """Resolve the configured admin email allowed to manage invite codes.

    Returns:
        Lowercased admin email string, or ``None`` if unset.
    """
    email = os.environ.get("WEALTH_WATCHER_ADMIN_EMAIL", "").strip().lower()
    return email or None


def get_google_oauth_config() -> tuple[str, str, str] | None:
    """Resolve Google OAuth 2.0 credentials when configured in the environment.

    Returns:
        Tuple ``(client_id, client_secret, redirect_uri)``, or ``None`` if unconfigured.
    """
    client_id = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
    client_secret = os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        return None
    redirect_uri = os.environ.get("GOOGLE_REDIRECT_URI", "").strip()
    if not redirect_uri:
        base_url = os.environ.get("APP_BASE_URL", "http://localhost:8000").strip().rstrip("/")
        redirect_uri = f"{base_url}/api/auth/google/callback"
    return client_id, client_secret, redirect_uri


def is_cookie_secure() -> bool:
    """Return whether auth cookies should set the ``Secure`` attribute.

    Returns:
        ``True`` when ``WEALTH_WATCHER_COOKIE_SECURE`` is enabled.
    """
    return os.environ.get("WEALTH_WATCHER_COOKIE_SECURE", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }


def is_docs_enabled() -> bool:
    """Return whether interactive OpenAPI documentation endpoints are enabled.

    Returns:
        ``True`` if ``WEALTH_WATCHER_ENABLE_DOCS`` is set to a truthy flag.
    """
    return os.environ.get("WEALTH_WATCHER_ENABLE_DOCS", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }
