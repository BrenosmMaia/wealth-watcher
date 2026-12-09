"""PostgreSQL connection management, SQLAlchemy Core schema, and bootstrapping."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager

from sqlalchemy import (
    BigInteger,
    Column,
    Connection,
    Double,
    Engine,
    Index,
    Integer,
    MetaData,
    Table,
    Text,
    create_engine,
    func,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert

from .config import DEFAULT_SETTINGS, DEFAULT_TARGETS, get_database_url

metadata = MetaData()

transactions_table = Table(
    "transactions",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("date", Text, nullable=False),
    Column("product", Text, nullable=False),
    Column("asset_type", Text, nullable=False),
    Column("operation", Text, nullable=False),
    Column("institution", Text, nullable=False),
    Column("connection", Text, nullable=False, server_default=text("''")),
    Column("unit_price", Double, nullable=False, server_default=text("0.0")),
    Column("quantity", Double, nullable=False, server_default=text("0.0")),
    Column("cost", Double, nullable=False, server_default=text("0.0")),
    Column("exchange_rate", Double, nullable=False, server_default=text("0.0")),
    Column("total_value", Double, nullable=False, server_default=text("0.0")),
    Column("source_order", Integer, nullable=False, server_default=text("0")),
    Column("notes", Text, nullable=False, server_default=text("''")),
    Column("fingerprint", Text, nullable=True),
    Column(
        "created_at",
        Text,
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP::text"),
    ),
    Index("idx_tx_date", "date"),
    Index("idx_tx_product", "product"),
    Index("idx_tx_fingerprint", "fingerprint"),
)

price_overrides_table = Table(
    "price_overrides",
    metadata,
    Column("product", Text, primary_key=True),
    Column("price", Double, nullable=False),
    Column("source", Text, nullable=False, server_default=text("'manual'")),
    Column("updated_at", Text, nullable=False),
)

allocation_targets_table = Table(
    "allocation_targets",
    metadata,
    Column("asset_type", Text, primary_key=True),
    Column("target_pct", Double, nullable=False),
)

settings_table = Table(
    "settings",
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
    """Create database tables, indexes, and default configuration if absent."""
    engine = get_engine()
    metadata.create_all(engine)

    with engine.begin() as conn:
        if DEFAULT_SETTINGS:
            stmt = (
                pg_insert(settings_table)
                .values([{"key": k, "value": v} for k, v in DEFAULT_SETTINGS.items()])
                .on_conflict_do_nothing(index_elements=["key"])
            )
            conn.execute(stmt)

        existing_targets = conn.execute(
            select(func.count()).select_from(allocation_targets_table)
        ).scalar_one()
        if existing_targets == 0 and DEFAULT_TARGETS:
            target_stmt = (
                pg_insert(allocation_targets_table)
                .values(
                    [
                        {"asset_type": asset, "target_pct": pct}
                        for asset, pct in DEFAULT_TARGETS.items()
                    ]
                )
                .on_conflict_do_nothing(index_elements=["asset_type"])
            )
            conn.execute(target_stmt)
