"""Unit tests for Zero-Knowledge crypto, Guest Mode sandbox, invites, Google OAuth, and auth API."""

from __future__ import annotations

import base64
import time
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from tests.conftest import AsgiClient
from wealth_watcher import main as main_module
from wealth_watcher.core import guest_store
from wealth_watcher.core.config import get_session_secret
from wealth_watcher.core.context import (
    UserSession,
    get_current_session,
    require_guest_id,
    require_session,
    require_vault_ctx,
    reset_current_session,
    set_current_session,
)
from wealth_watcher.core.crypto import (
    compute_blind_index,
    decrypt_bytes,
    decrypt_json,
    encrypt_bytes,
    encrypt_json,
    generate_dek,
    generate_invite_code,
    hash_password,
    normalize_invite_code,
    seal_session,
    unseal_session,
    unwrap_dek,
    verify_password,
    wrap_dek,
)
from wealth_watcher.core.database import get_conn, user_transactions_table
from wealth_watcher.repositories import (
    PriceRepository,
    TargetRepository,
    TransactionRepository,
    UserRepository,
)
from wealth_watcher.services.auth_service import decode_session_cookie

pytestmark = pytest.mark.unit


class _FakeOAuthResp:
    def __init__(self, status: int, data: dict[str, Any]) -> None:
        self.status_code = status
        self._data = data

    def json(self) -> dict[str, Any]:
        return self._data


def _make_fake_google_client(state_mode: dict[str, Any]) -> type:
    class _FakeClient:
        def __init__(self, **_kw: Any) -> None:
            pass

        async def __aenter__(self) -> _FakeClient:
            return self

        async def __aexit__(self, *_a: object) -> None:
            return None

        async def post(self, _url: str, **_kw: Any) -> _FakeOAuthResp:
            return _FakeOAuthResp(
                state_mode["token_status"],
                {"access_token": state_mode["access_token"]},
            )

        async def get(self, _url: str, **_kw: Any) -> _FakeOAuthResp:
            return _FakeOAuthResp(
                state_mode["info_status"],
                {"sub": state_mode["sub"], "email": state_mode["email"], "name": "Google User"},
            )

    return _FakeClient


def test_crypto_primitives_and_invite_codes() -> None:
    """Verify Argon2id, AES-256-GCM DEK wrapping, session sealing, and XXX-XXX invite codes."""
    pw_hash = hash_password("StrongPass!123")
    assert verify_password("StrongPass!123", pw_hash) is True
    assert verify_password("WrongPass", pw_hash) is False
    assert verify_password("StrongPass!123", "not-a-hash") is False

    dek = generate_dek()
    assert len(dek) == 32
    blob = encrypt_bytes(dek, b"secret-portfolio", aad=b"user:1")
    assert decrypt_bytes(dek, blob, aad=b"user:1") == b"secret-portfolio"
    with pytest.raises(ValueError, match="inválidos"):
        decrypt_bytes(dek, b"short")
    with pytest.raises(ValueError, match="corrompidos"):
        decrypt_bytes(dek, blob, aad=b"user:2")

    salt, wrapped = wrap_dek(dek, "my-pin-999")
    assert unwrap_dek(wrapped, salt, "my-pin-999") == dek
    with pytest.raises(ValueError, match="corrompidos"):
        unwrap_dek(wrapped, salt, "wrong-pin")

    jblob = encrypt_json(dek, {"asset": "PETR4", "qty": 100})
    assert decrypt_json(dek, jblob) == {"asset": "PETR4", "qty": 100}
    assert len(compute_blind_index(dek, "PETR4")) == 64

    secret = get_session_secret()
    token = seal_session({"user_id": 7}, secret, ttl_seconds=60)
    unsealed = unseal_session(token, secret)
    assert unsealed is not None
    assert unsealed["user_id"] == 7
    assert unseal_session("", secret) is None
    assert unseal_session("!!!not-base64!!!", secret) is None
    expired = seal_session({"user_id": 7}, secret, ttl_seconds=-5)
    assert unseal_session(expired, secret) is None

    code = generate_invite_code()
    assert len(code) == 7
    assert code[3] == "-"
    assert normalize_invite_code(" ab2 3cd ") == "AB2-3CD"
    assert normalize_invite_code("short") == ""


def test_context_guards_and_decode_session_cookie_edges() -> None:
    """Verify ContextVar guards and malformed session cookie handling."""
    tok = set_current_session(None)
    try:
        assert get_current_session() is None
        with pytest.raises(PermissionError):
            require_session()
    finally:
        reset_current_session(tok)

    broken_user = UserSession(
        user_id=None,
        email="x@y.z",
        name="X",
        auth_provider="email",
        is_guest=False,
        guest_id=None,
        is_admin=False,
        dek=None,
    )
    with pytest.raises(PermissionError):
        require_vault_ctx(broken_user)
    with pytest.raises(PermissionError):
        require_guest_id(broken_user)

    secret = get_session_secret()
    assert decode_session_cookie(None) is None
    assert decode_session_cookie("bad") is None
    assert decode_session_cookie(seal_session({"is_guest": True}, secret)) is None
    assert decode_session_cookie(seal_session({"is_guest": False, "user_id": 1}, secret)) is None
    bad_b64_tok = seal_session(
        {"is_guest": False, "user_id": 1, "dek_b64": "%%%"},
        secret,
    )
    assert decode_session_cookie(bad_b64_tok) is None
    good_guest = decode_session_cookie(seal_session({"is_guest": True, "guest_id": "g-1"}, secret))
    assert good_guest is not None
    assert good_guest.is_guest is True
    good_user = decode_session_cookie(
        seal_session(
            {
                "is_guest": False,
                "user_id": 5,
                "email": "a@b.c",
                "dek_b64": base64.b64encode(generate_dek()).decode("ascii"),
            },
            secret,
        )
    )
    assert good_user is not None
    assert good_user.user_id == 5


def test_guest_sandbox_store_and_repositories(
    isolated_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify Guest Sandbox TTL/eviction and full repository CRUD without touching Postgres."""
    _ = isolated_db
    box = guest_store.create_guest_sandbox()
    assert len(box.transactions) >= 8

    # Evict expired and overflow sandboxes
    box.last_accessed = time.time() - (guest_store.GUEST_SESSION_TTL_SECONDS + 10)
    recreated = guest_store.get_guest_sandbox(box.guest_id)
    assert recreated.guest_id == box.guest_id

    monkeypatch.setattr(guest_store, "MAX_GUEST_SESSIONS", 2)
    g1 = guest_store.create_guest_sandbox()
    g2 = guest_store.create_guest_sandbox()
    _g3 = guest_store.create_guest_sandbox()
    assert g1.guest_id not in guest_store._sandboxes
    assert guest_store.get_guest_sandbox(g2.guest_id).guest_id == g2.guest_id

    guest_session = UserSession(
        user_id=None,
        email="convidado@wealthwatcher.local",
        name="Convidado",
        auth_provider="guest",
        is_guest=True,
        guest_id=g2.guest_id,
        is_admin=False,
        dek=None,
    )
    tok = set_current_session(guest_session)
    try:
        tx_repo = TransactionRepository()
        initial_count = tx_repo.count()
        created = tx_repo.create(
            {
                "date": "2026-05-01",
                "product": "CDB Sandbox",
                "asset_type": "Renda Fixa Pós-Fixada",
                "operation": "Aplicação",
                "institution": "Nubank",
                "unit_price": 100.0,
                "quantity": 5.0,
                "total_value": 500.0,
                "fingerprint": "g-fp-custom",
            }
        )
        assert tx_repo.count() == initial_count + 1
        assert tx_repo.update(created["id"], {**created, "quantity": 10.0}) is not None
        assert tx_repo.update(999999, created) is None
        assert tx_repo.rename_product("CDB Sandbox", "CDB Sandbox Novo") == 1
        assert len(tx_repo.list_by_product("CDB Sandbox Novo")) == 1
        assert tx_repo.delete(created["id"]) is True
        assert tx_repo.delete(created["id"]) is False

        # Guest bulk_import merge + replace
        res_m = tx_repo.bulk_import(
            [
                {**created, "fingerprint": "guest-fp-1"},
                {**created, "fingerprint": "g-new-fp"},
                {**created, "fingerprint": None},
            ],
            mode="merge",
        )
        assert res_m["skipped"] == 1
        assert res_m["inserted"] == 2
        res_r = tx_repo.bulk_import([{**created, "fingerprint": "g-only"}], mode="replace")
        assert res_r["inserted"] == 1
        assert tx_repo.count() == 1

        # Guest PriceRepository & TargetRepository
        price_repo = PriceRepository()
        price_repo.upsert(
            product="Bitcoin", price=500000.0, source="manual", updated_at="2026-05-01"
        )
        price_repo.upsert_market_batch(
            [{"product": "Bitcoin", "price": 400000.0}, {"product": "SOL", "price": 900.0}],
            updated_at="2026-05-02",
        )
        assert price_repo.get_all()["Bitcoin"]["source"] == "manual"
        assert price_repo.get_all()["SOL"]["price"] == 900.0
        price_repo.delete("SOL")
        price_repo.delete_all()
        assert price_repo.get_all() == {}

        target_repo = TargetRepository()
        target_repo.replace_all([("Ação", 100.0)])
        assert target_repo.get_all() == {"Ação": 100.0}
    finally:
        reset_current_session(tok)
        guest_store.delete_guest_sandbox(g2.guest_id)


def test_zero_knowledge_ciphertext_and_email_auth_invites_flow(
    isolated_db: str,
    monkeypatch: pytest.MonkeyPatch,
    inline_threadpool: None,
) -> None:
    """Verify email signup, XXX-XXX invites, login, logout, and ciphertext storage in Postgres."""
    _ = isolated_db, inline_threadpool
    monkeypatch.setenv("WEALTH_WATCHER_ADMIN_EMAIL", "admin@ww.local")
    app = main_module.create_app()
    client = AsgiClient(app, auto_cookie=False)

    # Anonymous status & admin invites blocked
    assert client.request("GET", "/api/auth/me").json()["authenticated"] is False
    assert client.request("GET", "/api/auth/invites").status_code == 401
    assert client.request("POST", "/api/auth/invites", json_body={"max_uses": 1}).status_code == 401
    assert client.request("DELETE", "/api/auth/invites/ABC-234").status_code == 401

    # Admin registers without invite code
    reg_admin = client.request(
        "POST",
        "/api/auth/register",
        json_body={"email": "admin@ww.local", "password": "AdminPassword123", "name": "Admin"},
    )
    assert reg_admin.status_code == 200
    assert reg_admin.json()["is_admin"] is True
    assert client.request("GET", "/api/auth/me").json()["authenticated"] is True

    # Admin creates and lists invite codes
    inv = client.request("POST", "/api/auth/invites", json_body={"max_uses": 1, "note": "Amigo"})
    assert inv.status_code == 200
    invite_code = inv.json()["code"]
    assert len(client.request("GET", "/api/auth/invites").json()) == 1

    # Revoke missing vs valid invite
    assert client.request("DELETE", "/api/auth/invites/ZZZ-999").status_code == 404
    inv2 = client.request("POST", "/api/auth/invites", json_body={"max_uses": 1}).json()["code"]
    assert client.request("DELETE", f"/api/auth/invites/{inv2}").status_code == 200

    # Admin logs out
    assert client.request("POST", "/api/auth/logout").status_code == 200
    assert client.request("GET", "/api/auth/me").json()["authenticated"] is False

    # Friend cannot register without valid invite or duplicate email or bad email
    assert (
        client.request(
            "POST",
            "/api/auth/register",
            json_body={
                "email": "not-an-email",
                "password": "FriendPassword1",
                "invite_code": invite_code,
            },
        ).status_code
        == 400
    )
    assert (
        client.request(
            "POST",
            "/api/auth/register",
            json_body={
                "email": "admin@ww.local",
                "password": "FriendPassword1",
                "invite_code": invite_code,
            },
        ).status_code
        == 400
    )
    assert (
        client.request(
            "POST",
            "/api/auth/register",
            json_body={
                "email": "friend@ww.local",
                "password": "FriendPassword1",
                "invite_code": inv2,
            },
        ).status_code
        == 400
    )

    # Friend registers with valid invite code
    reg_friend = client.request(
        "POST",
        "/api/auth/register",
        json_body={
            "email": "friend@ww.local",
            "password": "FriendPassword1",
            "name": "Amigo",
            "invite_code": invite_code,
        },
    )
    assert reg_friend.status_code == 200
    assert reg_friend.json()["is_admin"] is False

    # Non-admin cannot manage invites (403)
    assert client.request("GET", "/api/auth/invites").status_code == 403
    assert client.request("POST", "/api/auth/invites", json_body={"max_uses": 1}).status_code == 403
    assert client.request("DELETE", f"/api/auth/invites/{invite_code}").status_code == 403

    # Friend adds a transaction -> verify raw Postgres payload_enc does NOT contain plaintext!
    tx_resp = client.request(
        "POST",
        "/api/transactions",
        json_body={
            "date": "2026-06-01",
            "product": "SEGREDOPETR4",
            "asset_type": "Ação",
            "operation": "Aplicação",
            "institution": "Banco Inter",
            "unit_price": 40.0,
            "quantity": 100.0,
        },
    )
    assert tx_resp.status_code == 201
    with get_conn() as conn:
        raw_blobs = list(
            conn.execute(
                select(user_transactions_table.c.payload_enc).where(
                    user_transactions_table.c.user_id == reg_friend.json()["user_id"]
                )
            ).scalars()
        )
    assert len(raw_blobs) == 1
    assert b"SEGREDOPETR4" not in bytes(raw_blobs[0])

    # Logout and test email login errors + success
    client.request("POST", "/api/auth/logout")
    assert (
        client.request(
            "POST", "/api/auth/login", json_body={"email": "bad-email", "password": "x"}
        ).status_code
        == 400
    )
    assert (
        client.request(
            "POST", "/api/auth/login", json_body={"email": "nobody@ww.local", "password": "x"}
        ).status_code
        == 401
    )
    assert (
        client.request(
            "POST",
            "/api/auth/login",
            json_body={"email": "friend@ww.local", "password": "WrongPassword"},
        ).status_code
        == 401
    )
    ok_login = client.request(
        "POST",
        "/api/auth/login",
        json_body={"email": "friend@ww.local", "password": "FriendPassword1"},
    )
    assert ok_login.status_code == 200
    assert client.request("GET", "/api/transactions").json()["total"] == 1

    # Guest logout cleans up sandbox
    guest_client = AsgiClient(app, auto_cookie=False)
    assert guest_client.request("POST", "/api/auth/guest").status_code == 200
    assert guest_client.request("POST", "/api/auth/logout").status_code == 200


def test_google_oauth_setup_unlock_and_vault_reset(
    isolated_db: str,
    monkeypatch: pytest.MonkeyPatch,
    inline_threadpool: None,
) -> None:
    """Verify Google OAuth 2.0 start/callback, first-time PIN setup, unlock, and vault reset."""
    _ = isolated_db, inline_threadpool
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET", raising=False)
    monkeypatch.setenv("WEALTH_WATCHER_ADMIN_EMAIL", "guser@gmail.com")

    app = main_module.create_app()
    client = AsgiClient(app, auto_cookie=False)

    # Unconfigured Google OAuth -> 503 / 401
    assert client.request("GET", "/api/auth/google/start").status_code == 503
    assert (
        client.request(
            "GET", "/api/auth/google/callback", params={"code": "c", "state": "s"}
        ).status_code
        == 401
    )

    # Configure Google OAuth
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-cid")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-csec")

    # Mock httpx.AsyncClient for Google token + userinfo
    state_mode: dict[str, Any] = {
        "token_status": 200,
        "access_token": "gtok",
        "info_status": 200,
        "sub": "g-sub-1",
        "email": "guser@gmail.com",
    }
    monkeypatch.setattr(httpx, "AsyncClient", _make_fake_google_client(state_mode))

    # Start OAuth flow
    start = client.request("GET", "/api/auth/google/start")
    assert start.status_code == 302
    loc = start.headers["location"]
    oauth_state = loc.split("state=")[1].split("&")[0]

    # Bad state rejected
    assert (
        client.request(
            "GET", "/api/auth/google/callback", params={"code": "c", "state": "wrong"}
        ).status_code
        == 401
    )

    # Token HTTP error, missing access_token, userinfo error, incomplete profile
    for patch in (
        {"token_status": 400},
        {"token_status": 200, "access_token": ""},
        {"access_token": "gtok", "info_status": 500},
        {"info_status": 200, "sub": ""},
    ):
        state_mode.update(patch)
        assert (
            client.request(
                "GET", "/api/auth/google/callback", params={"code": "c", "state": oauth_state}
            ).status_code
            == 401
        )

    # Valid new Google user callback -> redirects to google-setup
    state_mode.update(
        {"token_status": 200, "access_token": "gtok", "info_status": 200, "sub": "g-sub-1"}
    )
    cb_new = client.request(
        "GET", "/api/auth/google/callback", params={"code": "ok-code", "state": oauth_state}
    )
    assert cb_new.status_code == 302
    assert cb_new.headers["location"] == "/?auth=google-setup"

    # /api/auth/me exposes pending_google setup state
    me_pending = client.request("GET", "/api/auth/me").json()
    assert me_pending["pending_google"]["mode"] == "setup"

    # Wrong endpoint (unlock during setup) -> 401
    assert (
        client.request("POST", "/api/auth/google/unlock", json_body={"pin": "123456"}).status_code
        == 401
    )
    assert (
        client.request(
            "POST", "/api/auth/google/reset-vault", json_body={"new_pin": "654321"}
        ).status_code
        == 401
    )

    # Complete setup with PIN
    done = client.request("POST", "/api/auth/google/complete", json_body={"pin": "pin-123456"})
    assert done.status_code == 200
    assert done.json()["auth_provider"] == "google"

    # Duplicate complete without pending cookie -> 401
    assert (
        client.request(
            "POST", "/api/auth/google/complete", json_body={"pin": "pin-123456"}
        ).status_code
        == 401
    )

    # Create a transaction, then logout and return via Google OAuth (existing user -> google-unlock)
    assert (
        client.request(
            "POST",
            "/api/transactions",
            json_body={
                "date": "2026-06-01",
                "product": "TESOURO",
                "asset_type": "Tesouro Direto",
                "operation": "Aplicação",
                "institution": "Nubank",
                "unit_price": 100.0,
                "quantity": 10.0,
            },
        ).status_code
        == 201
    )
    client.request("POST", "/api/auth/logout")

    start2 = client.request("GET", "/api/auth/google/start")
    oauth_state2 = start2.headers["location"].split("state=")[1].split("&")[0]
    cb_existing = client.request(
        "GET", "/api/auth/google/callback", params={"code": "ok-2", "state": oauth_state2}
    )
    assert cb_existing.status_code == 302
    assert cb_existing.headers["location"] == "/?auth=google-unlock"

    # Wrong PIN -> 401, right PIN -> 200 and decrypts transaction
    assert (
        client.request("POST", "/api/auth/google/unlock", json_body={"pin": "wrong"}).status_code
        == 401
    )
    ok_unlock = client.request("POST", "/api/auth/google/unlock", json_body={"pin": "pin-123456"})
    assert ok_unlock.status_code == 200
    assert client.request("GET", "/api/transactions").json()["total"] == 1

    # Forgot PIN -> reset vault wipes old encrypted transactions and unlocks with new PIN
    client.request("POST", "/api/auth/logout")
    start3 = client.request("GET", "/api/auth/google/start")
    oauth_state3 = start3.headers["location"].split("state=")[1].split("&")[0]
    client.request(
        "GET", "/api/auth/google/callback", params={"code": "ok-3", "state": oauth_state3}
    )
    reset_resp = client.request(
        "POST", "/api/auth/google/reset-vault", json_body={"new_pin": "new-pin-999"}
    )
    assert reset_resp.status_code == 200
    assert client.request("GET", "/api/transactions").json()["total"] == 0


def test_auth_edge_branches_for_full_coverage(
    isolated_db: str,
    monkeypatch: pytest.MonkeyPatch,
    inline_threadpool: None,
) -> None:
    """Cover remaining edge branches in PriceRepository, UserRepository, and AuthService."""
    _ = isolated_db, inline_threadpool
    monkeypatch.delenv("WEALTH_WATCHER_ADMIN_EMAIL", raising=False)

    # 1) PriceRepository.upsert_market_batch when every item is already manual -> early return
    price_repo = PriceRepository()
    price_repo.upsert(product="OnlyManual", price=10.0, source="manual", updated_at="2026-06-01")
    price_repo.upsert_market_batch(
        [{"product": "OnlyManual", "price": 12.0}], updated_at="2026-06-02"
    )
    assert price_repo.get_all()["OnlyManual"]["price"] == 10.0

    # 2) UserRepository.reset_vault with explicit password_hash & corrupted DEK on login_email
    user_repo = UserRepository()
    user = user_repo.get_by_email("tester@wealthwatcher.local")
    assert user is not None
    user_repo.reset_vault(
        int(user["id"]),
        vault_salt=b"0" * 16,
        encrypted_dek=b"corrupted-dek-blob-data",
        password_hash=hash_password("ResetPass123"),
    )
    app = main_module.create_app()
    client = AsgiClient(app, auto_cookie=False)
    corrupt_login = client.request(
        "POST",
        "/api/auth/login",
        json_body={"email": "tester@wealthwatcher.local", "password": "ResetPass123"},
    )
    assert corrupt_login.status_code == 401

    # 3) Google complete ValidationError (duplicate email) and unlock/reset missing user
    secret = get_session_secret()
    dup_pending = seal_session(
        {
            "mode": "setup",
            "google_sub": "g-dup",
            "email": "tester@wealthwatcher.local",
            "name": "T",
        },
        secret,
    )
    client.cookies["ww_google_pending"] = dup_pending
    assert (
        client.request(
            "POST",
            "/api/auth/google/complete",
            json_body={"pin": "pin-123456", "invite_code": "BAD-999"},
        ).status_code
        == 400
    )

    missing_unlock = seal_session(
        {"mode": "unlock", "user_id": 999999, "email": "gone@ww.local", "name": "Gone"},
        secret,
    )
    client.cookies["ww_google_pending"] = missing_unlock
    assert (
        client.request(
            "POST", "/api/auth/google/unlock", json_body={"pin": "pin-123456"}
        ).status_code
        == 401
    )
    assert (
        client.request(
            "POST", "/api/auth/google/reset-vault", json_body={"new_pin": "pin-654321"}
        ).status_code
        == 401
    )
