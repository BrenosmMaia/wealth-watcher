"""SQLite connection management and schema bootstrapping."""

from __future__ import annotations

import sqlite3
from collections.abc import Generator
from contextlib import contextmanager

from .config import DEFAULT_SETTINGS, DEFAULT_TARGETS, get_db_path


@contextmanager
def get_conn() -> Generator[sqlite3.Connection]:
    """Open a managed SQLite connection with row-dictionary access.

    Yields:
        An active SQLite connection that commits on clean exit.
    """
    conn = sqlite3.connect(str(get_db_path()))
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    """Create database tables, indexes, and default configuration if absent."""
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL,
                product TEXT NOT NULL,
                asset_type TEXT NOT NULL,
                operation TEXT NOT NULL,
                institution TEXT NOT NULL,
                connection TEXT DEFAULT '',
                unit_price REAL NOT NULL DEFAULT 0.0,
                quantity REAL NOT NULL DEFAULT 0.0,
                cost REAL NOT NULL DEFAULT 0.0,
                exchange_rate REAL NOT NULL DEFAULT 0.0,
                total_value REAL NOT NULL DEFAULT 0.0,
                source_order INTEGER NOT NULL DEFAULT 0,
                notes TEXT DEFAULT '',
                fingerprint TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );

            CREATE INDEX IF NOT EXISTS idx_tx_date ON transactions(date);
            CREATE INDEX IF NOT EXISTS idx_tx_product ON transactions(product);
            CREATE INDEX IF NOT EXISTS idx_tx_fingerprint ON transactions(fingerprint);

            CREATE TABLE IF NOT EXISTS price_overrides (
                product TEXT PRIMARY KEY,
                price REAL NOT NULL,
                source TEXT NOT NULL DEFAULT 'manual',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS allocation_targets (
                asset_type TEXT PRIMARY KEY,
                target_pct REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )

        for key, value in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (key, value),
            )

        existing_targets = conn.execute(
            "SELECT COUNT(*) AS cnt FROM allocation_targets"
        ).fetchone()["cnt"]
        if existing_targets == 0:
            for asset_type, pct in DEFAULT_TARGETS.items():
                conn.execute(
                    """
                    INSERT OR IGNORE INTO allocation_targets (asset_type, target_pct)
                    VALUES (?, ?)
                    """,
                    (asset_type, pct),
                )
