"""Application paths, financial defaults, and visual constants."""

from __future__ import annotations

import os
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


def is_auto_seed_enabled() -> bool:
    """Return whether default Kinvo auto-seeding should run on startup when empty.

    Returns:
        ``True`` unless ``WEALTH_WATCHER_AUTO_SEED`` is explicitly disabled.
    """
    raw = os.environ.get("WEALTH_WATCHER_AUTO_SEED")
    if raw is None:
        return True
    return raw.strip().lower() in {"1", "true", "yes"}


def get_allowed_hosts() -> list[str]:
    """Resolve allowed HTTP ``Host`` header values to prevent DNS rebinding.

    Returns:
        List of allowed hostnames from ``WEALTH_WATCHER_ALLOWED_HOSTS`` or localhost defaults.
    """
    raw = os.environ.get("WEALTH_WATCHER_ALLOWED_HOSTS", "")
    parsed = [item.strip() for item in raw.split(",") if item.strip()]
    return parsed or list(DEFAULT_ALLOWED_HOSTS)


def get_api_token() -> str | None:
    """Resolve the optional API bearer token from ``WEALTH_WATCHER_API_TOKEN``.

    Returns:
        Configured bearer token string, or ``None`` when authentication is not enabled.
    """
    token = os.environ.get("WEALTH_WATCHER_API_TOKEN", "").strip()
    return token or None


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
