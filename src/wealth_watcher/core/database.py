"""PostgreSQL connection management, Zero-Knowledge encrypted vault schema, and bootstrapping."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Connection,
    Engine,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Table,
    Text,
    create_engine,
    text,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert

from .config import DEFAULT_SETTINGS, get_database_url

metadata = MetaData()

users_table = Table(
    "users",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("email", Text, nullable=False, unique=True),
    Column("name", Text, nullable=False, server_default=text("''")),
    Column("auth_provider", Text, nullable=False, server_default=text("'email'")),
    Column("google_sub", Text, nullable=True, unique=True),
    Column("vault_salt", LargeBinary, nullable=False),
    Column("encrypted_dek", LargeBinary, nullable=False),
    Column("vault_version", Integer, nullable=False, server_default=text("2")),
    Column("kdf_params", Text, nullable=False),
    Column("auth_key_hash", Text, nullable=False),
    Column("key_check", Text, nullable=False),
    Column("vault_manifest_mac", Text, nullable=False),
    Column("is_admin", Boolean, nullable=False, server_default=text("false")),
    Column("last_login_at", Text, nullable=True),
    Column("last_seen_at", Text, nullable=True),
    Column("login_count", Integer, nullable=False, server_default=text("0")),
    Column(
        "created_at",
        Text,
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP::text"),
    ),
)

user_sessions_table = Table(
    "user_sessions",
    metadata,
    Column("token_hash", Text, primary_key=True),
    Column("user_id", BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("auth_time", BigInteger, nullable=False),
    Column("created_at", BigInteger, nullable=False),
    Column("expires_at", BigInteger, nullable=False),
    Column("user_agent", Text, nullable=False, server_default=text("''")),
    Column("wrap_secret", Text, nullable=True),
    Index("idx_usess_user_id", "user_id"),
    Index("idx_usess_expires", "expires_at"),
)

invite_codes_table = Table(
    "invite_codes",
    metadata,
    Column("code", Text, primary_key=True),
    Column("created_by", BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    Column("max_uses", Integer, nullable=False, server_default=text("1")),
    Column("uses_count", Integer, nullable=False, server_default=text("0")),
    Column("revoked", Boolean, nullable=False, server_default=text("false")),
    Column("note", Text, nullable=False, server_default=text("''")),
    Column(
        "created_at",
        Text,
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP::text"),
    ),
)

user_transactions_table = Table(
    "user_transactions",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("user_id", BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("row_uuid", Text, nullable=False),
    Column("payload_enc", LargeBinary, nullable=False),
    Column("fingerprint_mac", Text, nullable=True),
    Index("idx_utx_user_id", "user_id"),
    Index("idx_utx_user_fp", "user_id", "fingerprint_mac"),
    Index("idx_utx_user_uuid", "user_id", "row_uuid", unique=True),
)

user_price_overrides_table = Table(
    "user_price_overrides",
    metadata,
    Column("user_id", BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("product_mac", Text, primary_key=True),
    Column("payload_enc", LargeBinary, nullable=False),
)

user_allocation_targets_table = Table(
    "user_allocation_targets",
    metadata,
    Column("user_id", BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("payload_enc", LargeBinary, nullable=False),
)

global_settings_table = Table(
    "global_settings",
    metadata,
    Column("key", Text, primary_key=True),
    Column("value", Text, nullable=False),
)

_engine_cache: dict[str, Engine] = {}


def get_engine() -> Engine:
    """Return a cached SQLAlchemy PostgreSQL engine for the active ``DATABASE_URL``.

    Returns:
        Configured SQLAlchemy ``Engine`` with connection pooling enabled.
    """
    url = get_database_url()
    engine = _engine_cache.get(url)
    if engine is None:
        engine = create_engine(
            url,
            pool_pre_ping=True,
            pool_size=5,
            max_overflow=10,
            pool_recycle=1800,
        )
        _engine_cache[url] = engine
    return engine


def dispose_engine() -> None:
    """Dispose all cached SQLAlchemy engines and release pooled connections."""
    for engine in _engine_cache.values():
        engine.dispose()
    _engine_cache.clear()


@contextmanager
def get_conn() -> Generator[Connection]:
    """Open a managed transactional PostgreSQL connection.

    Yields:
        An active SQLAlchemy ``Connection`` that commits on clean exit and rolls back on error.
    """
    with get_engine().begin() as conn:
        yield conn


def init_db() -> None:
    """Create database tables, indexes, and default global benchmarks if absent."""
    engine = get_engine()
    metadata.create_all(engine)

    with engine.begin() as conn:
        if DEFAULT_SETTINGS:
            stmt = (
                pg_insert(global_settings_table)
                .values([{"key": k, "value": v} for k, v in DEFAULT_SETTINGS.items()])
                .on_conflict_do_nothing(index_elements=["key"])
            )
            conn.execute(stmt)
