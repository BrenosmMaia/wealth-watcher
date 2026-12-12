"""PostgreSQL repository for server-side opaque user sessions."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, insert, select, update

from wealth_watcher.core.config import SESSION_TTL_SECONDS
from wealth_watcher.core.database import get_conn, user_sessions_table, users_table

MAX_USER_AGENT_LEN = 256
LAST_SEEN_THROTTLE_SECONDS = 300


def _sanitize_user_agent(raw: str) -> str:
    cleaned = " ".join("".join(ch for ch in (raw or "") if ch >= " ").split())
    return cleaned[:MAX_USER_AGENT_LEN]


def _format_utc_iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=UTC).isoformat(timespec="seconds")


def _should_touch_last_seen(raw_iso: object, now_ts: int) -> bool:
    if not raw_iso or not isinstance(raw_iso, str):
        return True
    try:
        parsed = datetime.fromisoformat(raw_iso)
    except ValueError:
        return True
    return now_ts - int(parsed.timestamp()) >= LAST_SEEN_THROTTLE_SECONDS


class SessionRepository:
    """Data access repository for the ``user_sessions`` table."""

    def create(
        self,
        *,
        user_id: int,
        token_hash: str,
        ttl_seconds: int = SESSION_TTL_SECONDS,
        auth_time: int | None = None,
        now: int | None = None,
        user_agent: str = "",
        wrap_secret: str | None = None,
    ) -> dict[str, Any]:
        """Persist a new server-side session record, prune expired rows, and record login metadata.

        Args:
            user_id: Authenticated user primary key.
            token_hash: SHA-256 hex digest of the opaque session cookie token.
            ttl_seconds: Lifetime in seconds from ``now``.
            auth_time: Unix timestamp of interactive login/OAuth verification.
            now: Optional epoch timestamp override for deterministic tests.
            user_agent: Optional client ``User-Agent`` header value.
            wrap_secret: Optional random base64 secret for client-side Split-Key persistence.

        Returns:
            Inserted session record dictionary.
        """
        ts = int(time.time()) if now is None else now
        verified_at = ts if auth_time is None else auth_time
        now_iso = _format_utc_iso(ts)
        s = user_sessions_table
        u = users_table
        with get_conn() as conn:
            conn.execute(delete(s).where(s.c.expires_at < ts))
            row = (
                conn.execute(
                    insert(s)
                    .values(
                        token_hash=token_hash,
                        user_id=user_id,
                        auth_time=verified_at,
                        created_at=ts,
                        expires_at=ts + ttl_seconds,
                        user_agent=_sanitize_user_agent(user_agent),
                        wrap_secret=wrap_secret,
                    )
                    .returning(s)
                )
                .mappings()
                .one()
            )
            conn.execute(
                update(u)
                .where(u.c.id == user_id)
                .values(
                    last_login_at=now_iso,
                    last_seen_at=now_iso,
                    login_count=u.c.login_count + 1,
                )
            )
            return dict(row)

    def get_active_with_user(
        self, token_hash: str, *, now: int | None = None
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        """Resolve an active session alongside the fresh ``users`` row.

        Deletes expired session rows lazily when encountered.

        Args:
            token_hash: SHA-256 hex digest of the opaque cookie token.
            now: Optional epoch timestamp override for deterministic tests.

        Returns:
            Tuple ``(session_row, user_row)``, or ``None`` if absent or expired.
        """
        ts = int(time.time()) if now is None else now
        s = user_sessions_table
        u = users_table
        with get_conn() as conn:
            sess = conn.execute(select(s).where(s.c.token_hash == token_hash)).mappings().first()
            if sess is None:
                return None
            if int(sess["expires_at"]) < ts:
                conn.execute(delete(s).where(s.c.token_hash == token_hash))
                return None
            user = conn.execute(select(u).where(u.c.id == sess["user_id"])).mappings().first()
            if user is None:  # pragma: no cover - cascaded FK guarantees cleanup
                return None
            user_dict = dict(user)
            if _should_touch_last_seen(user_dict.get("last_seen_at"), ts):
                now_iso = _format_utc_iso(ts)
                conn.execute(
                    update(u).where(u.c.id == sess["user_id"]).values(last_seen_at=now_iso)
                )
                user_dict["last_seen_at"] = now_iso
            return dict(sess), user_dict

    def delete(self, token_hash: str) -> None:
        """Revoke a single session token immediately.

        Args:
            token_hash: SHA-256 hex digest of the session token to revoke.
        """
        s = user_sessions_table
        with get_conn() as conn:
            conn.execute(delete(s).where(s.c.token_hash == token_hash))

    def delete_other_user_sessions(
        self, user_id: int, *, keep_token_hash: str | None = None
    ) -> None:
        """Revoke all sessions belonging to ``user_id`` except ``keep_token_hash``.

        Args:
            user_id: Target user primary key.
            keep_token_hash: Optional active session token hash to preserve.
        """
        s = user_sessions_table
        stmt = delete(s).where(s.c.user_id == user_id)
        if keep_token_hash is not None:
            stmt = stmt.where(s.c.token_hash != keep_token_hash)
        with get_conn() as conn:
            conn.execute(stmt)
