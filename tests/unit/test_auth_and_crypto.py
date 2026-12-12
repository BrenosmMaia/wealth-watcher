"""Unit tests for v2 Zero-Knowledge vault crypto, sessions, tampering, legacy upgrade, and auth."""

from __future__ import annotations

import time
from importlib import metadata as importlib_metadata
from typing import Any

import httpx
import pytest
from argon2.low_level import Type, hash_secret_raw
from sqlalchemy import delete, insert, select, update
from sqlalchemy.exc import SQLAlchemyError

from tests.conftest import AsgiClient, derive_client_vault_material
from wealth_watcher import main as main_module
from wealth_watcher.core import guest_store, rate_limit
from wealth_watcher.core.config import SESSION_COOKIE_NAME, get_session_secret
from wealth_watcher.core.context import (
    UserSession,
    VaultLockedError,
    get_current_session,
    require_guest_id,
    require_session,
    require_vault_ctx,
    reset_current_session,
    set_current_session,
)
from wealth_watcher.core.crypto import (
    DEFAULT_KDF_PARAMS,
    PAYLOAD_PAD_BLOCK,
    VAULT_VERSION_LEGACY,
    b64decode_exact,
    b64encode,
    compute_blind_index,
    compute_key_check,
    compute_manifest_mac,
    decrypt_bytes,
    decrypt_json,
    derive_vault_keys,
    encrypt_bytes,
    encrypt_json,
    fake_prelogin_salt,
    generate_dek,
    generate_invite_code,
    generate_session_token,
    hash_auth_key,
    hash_session_token,
    hkdf_sha256,
    legacy_blind_index,
    legacy_hash_password,
    legacy_unwrap_dek,
    legacy_verify_password,
    legacy_wrap_dek,
    normalize_invite_code,
    seal_session,
    unseal_session,
    validate_kdf_params,
    vault_aad,
    verify_auth_key,
    verify_key_check,
)
from wealth_watcher.core.database import (
    get_conn,
    user_allocation_targets_table,
    user_price_overrides_table,
    user_sessions_table,
    user_transactions_table,
    users_table,
)
from wealth_watcher.models.domain import ValidationError, VaultIntegrityError
from wealth_watcher.repositories import (
    InviteRepository,
    PriceRepository,
    SessionRepository,
    SettingsRepository,
    TargetRepository,
    TransactionRepository,
    UserRepository,
)
from wealth_watcher.repositories._vault import update_vault_manifest
from wealth_watcher.services.auth_service import resolve_request_session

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
                {
                    "sub": state_mode["sub"],
                    "email": state_mode["email"],
                    "email_verified": state_mode.get("email_verified", True),
                    "name": "Google User",
                },
            )

    return _FakeClient


def _unwrap_client_dek(
    secret: str, salt_b64: str, kdf_params: dict[str, Any], enc_b64: str
) -> bytes:
    salt = b64decode_exact(salt_b64, 16)
    master = hash_secret_raw(
        secret=secret.encode("utf-8"),
        salt=salt,
        time_cost=int(kdf_params["t"]),
        memory_cost=int(kdf_params["m"]),
        parallelism=int(kdf_params["p"]),
        hash_len=32,
        type=Type.ID,
    )
    kek = hkdf_sha256(master, b"ww:v2:kek")
    return decrypt_bytes(kek, b64decode_exact(enc_b64), aad=b"ww:v2:dek")


def _derive_client_auth_key(secret: str, salt_b64: str, kdf_params: dict[str, Any]) -> str:
    salt = b64decode_exact(salt_b64, 16)
    master = hash_secret_raw(
        secret=secret.encode("utf-8"),
        salt=salt,
        time_cost=int(kdf_params["t"]),
        memory_cost=int(kdf_params["m"]),
        parallelism=int(kdf_params["p"]),
        hash_len=32,
        type=Type.ID,
    )
    return b64encode(hkdf_sha256(master, b"ww:v2:auth"))


def test_crypto_keys_kdf_and_padding() -> None:
    """Verify HKDF subkeys, key_check, auth_key, KDF validation, base64, and padding."""
    dek = generate_dek()
    assert len(dek) == 32
    keys = derive_vault_keys(dek)
    assert len({keys.enc, keys.idx, keys.manifest}) == 3

    check = compute_key_check(dek)
    assert len(check) == 64
    assert verify_key_check(dek, check) is True
    assert verify_key_check(dek, "") is False
    assert verify_key_check(b"short", check) is False

    auth_key = hkdf_sha256(b"master-secret", b"ww:v2:auth")
    stored_auth = hash_auth_key(auth_key)
    assert verify_auth_key(auth_key, stored_auth) is True
    assert verify_auth_key(auth_key, None) is False
    assert verify_auth_key(b"wrong", stored_auth) is False

    assert validate_kdf_params(DEFAULT_KDF_PARAMS) == DEFAULT_KDF_PARAMS
    with pytest.raises(ValueError, match="inválidos"):
        validate_kdf_params({"alg": "argon2id"})
    with pytest.raises(ValueError, match="fora dos limites"):
        validate_kdf_params({"alg": "pbkdf2", "m": 65536, "t": 3, "p": 1})
    with pytest.raises(ValueError, match="fora dos limites"):
        validate_kdf_params({"alg": "argon2id", "m": 1024, "t": 3, "p": 1})

    encoded = b64encode(dek)
    assert b64decode_exact(encoded, 32) == dek
    with pytest.raises(ValueError, match="Base64"):
        b64decode_exact("%%%")
    with pytest.raises(ValueError, match="Tamanho"):
        b64decode_exact(encoded, 16)

    aad = vault_aad("tx", 7, "row-1")
    jblob = encrypt_json(keys.enc, {"asset": "PETR4", "qty": 100}, aad=aad)
    assert (len(jblob) - 12 - 16) % PAYLOAD_PAD_BLOCK == 0
    assert decrypt_json(keys.enc, jblob, aad=aad) == {"asset": "PETR4", "qty": 100}


def test_crypto_legacy_helpers_sessions_and_invites() -> None:
    """Verify AES-GCM, blind index, manifest MAC, legacy v1 helpers, sealed tokens, and invites."""
    dek = generate_dek()
    keys = derive_vault_keys(dek)
    secret = get_session_secret()
    assert fake_prelogin_salt(secret, "a@b.com") == fake_prelogin_salt(secret, "a@b.com")
    assert len(fake_prelogin_salt(secret, "a@b.com")) == 16

    tok, tok_hash = generate_session_token()
    assert hash_session_token(tok) == tok_hash

    aad = vault_aad("tx", 7, "row-1")
    blob = encrypt_bytes(keys.enc, b"secret-portfolio", aad=aad)
    assert decrypt_bytes(keys.enc, blob, aad=aad) == b"secret-portfolio"
    with pytest.raises(ValueError, match="inválidos"):
        decrypt_bytes(keys.enc, b"short")
    with pytest.raises(ValueError, match="corrompidos"):
        decrypt_bytes(keys.enc, blob, aad=vault_aad("tx", 8, "row-1"))

    assert len(compute_blind_index(keys.idx, "PETR4")) == 64
    assert len(legacy_blind_index(dek, "PETR4")) == 64
    mac1 = compute_manifest_mac(keys.manifest, [("tx", "a", b"\x01"), ("price", "b", b"\x02")])
    mac2 = compute_manifest_mac(keys.manifest, [("price", "b", b"\x02"), ("tx", "a", b"\x01")])
    assert mac1 == mac2

    pw_hash = legacy_hash_password("StrongPass!123")
    assert legacy_verify_password("StrongPass!123", pw_hash) is True
    assert legacy_verify_password("WrongPass", pw_hash) is False
    assert legacy_verify_password("StrongPass!123", "not-a-hash") is False
    assert legacy_verify_password("StrongPass!123", None) is False
    salt, wrapped = legacy_wrap_dek(dek, "my-pin-999")
    assert legacy_unwrap_dek(wrapped, salt, "my-pin-999") == dek
    with pytest.raises(ValueError, match="corrompidos"):
        legacy_unwrap_dek(wrapped, salt, "wrong-pin")

    token = seal_session({"state": "abc"}, secret, ttl_seconds=60)
    unsealed = unseal_session(token, secret)
    assert unsealed is not None
    assert unsealed["state"] == "abc"
    assert unseal_session("", secret) is None
    assert unseal_session("!!!not-base64!!!", secret) is None
    assert unseal_session(seal_session({"state": "x"}, secret, ttl_seconds=-5), secret) is None

    code = generate_invite_code()
    assert len(code) == 7
    assert code[3] == "-"
    assert normalize_invite_code(" ab2 3cd ") == "AB2-3CD"
    assert normalize_invite_code("short") == ""


def test_context_guards_and_resolve_request_session(isolated_db: str) -> None:
    """Verify ContextVar guards and ``resolve_request_session`` cookie/header handling."""
    _ = isolated_db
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
    with pytest.raises(VaultLockedError):
        require_vault_ctx(broken_user)
    with pytest.raises(PermissionError):
        require_guest_id(broken_user)

    assert resolve_request_session(None) == (None, False)
    assert resolve_request_session("legacy-unprefixed-cookie") == (None, True)
    assert resolve_request_session("u:") == (None, True)
    assert resolve_request_session("u:nonexistent-token") == (None, True)
    assert resolve_request_session("g:bad") == (None, True)

    secret = get_session_secret()
    bad_guest = "g:" + seal_session({"is_guest": True}, secret)
    assert resolve_request_session(bad_guest) == (None, True)
    good_guest_tok = "g:" + seal_session({"is_guest": True, "guest_id": "g-1"}, secret)
    guest_sess, stale = resolve_request_session(good_guest_tok)
    assert stale is False
    assert guest_sess is not None
    assert guest_sess.is_guest is True

    user = UserRepository().get_by_email("tester@wealthwatcher.local")
    assert user is not None
    sess_repo = SessionRepository()
    raw_tok, tok_hash = generate_session_token()
    sess_repo.create(user_id=int(user["id"]), token_hash=tok_hash, ttl_seconds=60)
    active_sess, stale_u = resolve_request_session(f"u:{raw_tok}", "not-base64")
    assert stale_u is False
    assert active_sess is not None
    assert active_sess.dek is None

    exp_tok, exp_hash = generate_session_token()
    sess_repo.create(user_id=int(user["id"]), token_hash=exp_hash, ttl_seconds=-10, now=1000)
    assert sess_repo.get_active_with_user(exp_hash, now=2000) is None
    assert resolve_request_session(f"u:{exp_tok}") == (None, True)

    # delete_other_user_sessions keeps only keep_token_hash
    _t1, h1 = generate_session_token()
    _t2, h2 = generate_session_token()
    sess_repo.create(user_id=int(user["id"]), token_hash=h1, ttl_seconds=60)
    sess_repo.create(user_id=int(user["id"]), token_hash=h2, ttl_seconds=60)
    sess_repo.delete_other_user_sessions(int(user["id"]), keep_token_hash=h1)
    assert sess_repo.get_active_with_user(h1) is not None
    assert sess_repo.get_active_with_user(h2) is None
    sess_repo.delete(h1)


def test_guest_sandbox_store_and_repositories(
    isolated_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify Guest Sandbox TTL/eviction and full repository CRUD without touching Postgres."""
    _ = isolated_db
    box = guest_store.create_guest_sandbox()
    assert len(box.transactions) >= 8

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

        price_repo = PriceRepository()
        price_repo.upsert(
            product="Bitcoin", price=500000.0, source="manual", updated_at="2026-05-01"
        )
        price_repo.upsert_market_batch(
            [{"product": "Bitcoin", "price": 400000.0}, {"product": "SOL", "price": 900.0}],
            updated_at="2026-05-02",
        )
        assert price_repo.get_all()["Bitcoin"]["source"] == "manual"
        price_repo.rename_product("SOL", "Solana")
        assert "Solana" in price_repo.get_all()
        price_repo.delete("Solana")
        price_repo.delete_all()
        assert price_repo.get_all() == {}

        target_repo = TargetRepository()
        target_repo.replace_all([("Ação", 100.0)])
        assert target_repo.get_all() == {"Ação": 100.0}
    finally:
        reset_current_session(tok)
        guest_store.delete_guest_sandbox(g2.guest_id)


def test_v2_registration_invites_and_logout_revocation(
    isolated_db: str,
    monkeypatch: pytest.MonkeyPatch,
    inline_threadpool: None,
) -> None:
    """Verify v2 prelogin, client-derived registration, XXX-XXX invites, and session revocation."""
    _ = isolated_db, inline_threadpool
    monkeypatch.setenv("WEALTH_WATCHER_ADMIN_EMAIL", "admin@ww.local")
    app = main_module.create_app()
    client = AsgiClient(app, auto_cookie=False)

    assert client.request("GET", "/api/auth/me").json()["authenticated"] is False
    assert client.request("GET", "/api/auth/invites").status_code == 401
    assert client.request("POST", "/api/auth/invites", json_body={"max_uses": 1}).status_code == 401
    assert client.request("DELETE", "/api/auth/invites/ABC-234").status_code == 401
    assert client.request("GET", "/api/auth/vault/params").status_code == 401
    assert (
        client.request(
            "POST", "/api/auth/vault/unlock", json_body={"auth_key": "a" * 44}
        ).status_code
        == 401
    )

    assert (
        client.request("POST", "/api/auth/prelogin", json_body={"email": "bad"}).status_code == 400
    )
    pre_unknown = client.request("POST", "/api/auth/prelogin", json_body={"email": "new@ww.local"})
    assert pre_unknown.status_code == 200
    assert pre_unknown.json()["vault_version"] == 2
    pre_again = client.request("POST", "/api/auth/prelogin", json_body={"email": "new@ww.local"})
    assert pre_unknown.json()["kdf_salt"] == pre_again.json()["kdf_salt"]

    admin_mat, admin_dek, _ = derive_client_vault_material("AdminPassword123")
    for bad_mat, bad_hdr in (
        (admin_mat, {}),
        (admin_mat, {"x-vault-key": b64encode(generate_dek())}),
        (
            {**admin_mat, "encrypted_dek": b64encode(b"x" * 30)},
            {"x-vault-key": b64encode(admin_dek)},
        ),
        ({**admin_mat, "auth_key": "!" * 44}, {"x-vault-key": b64encode(admin_dek)}),
    ):
        assert (
            client.request(
                "POST",
                "/api/auth/register",
                json_body={"email": "admin@ww.local", "name": "Admin", **bad_mat},
                headers=bad_hdr,
            ).status_code
            == 400
        )

    reg_admin = client.request(
        "POST",
        "/api/auth/register",
        json_body={"email": "admin@ww.local", "name": "Admin", **admin_mat},
        headers={"x-vault-key": b64encode(admin_dek)},
    )
    assert reg_admin.status_code == 200
    assert reg_admin.json()["is_admin"] is True
    assert reg_admin.json()["vault_unlocked"] is True
    assert client.cookies[SESSION_COOKIE_NAME].startswith("u:")
    me_unlocked = client.request(
        "GET", "/api/auth/me", headers={"x-vault-key": b64encode(admin_dek)}
    ).json()
    assert me_unlocked["vault_unlocked"] is True

    inv = client.request("POST", "/api/auth/invites", json_body={"max_uses": 1, "note": "Amigo"})
    invite_code = inv.json()["code"]
    assert len(client.request("GET", "/api/auth/invites").json()) == 1
    assert client.request("DELETE", "/api/auth/invites/ZZZ-999").status_code == 404
    inv2 = client.request("POST", "/api/auth/invites", json_body={"max_uses": 1}).json()["code"]
    assert client.request("DELETE", f"/api/auth/invites/{inv2}").status_code == 200

    revoked_cookie = client.cookies[SESSION_COOKIE_NAME]
    assert client.request("POST", "/api/auth/logout").status_code == 200
    assert client.request("GET", "/api/auth/me").json()["authenticated"] is False
    monkeypatch.setenv("WEALTH_WATCHER_COOKIE_SECURE", "true")
    replay_after_logout = client.request(
        "GET",
        "/api/transactions",
        headers={
            "cookie": f"{SESSION_COOKIE_NAME}={revoked_cookie}",
            "x-vault-key": b64encode(admin_dek),
        },
    )
    monkeypatch.delenv("WEALTH_WATCHER_COOKIE_SECURE", raising=False)
    assert replay_after_logout.status_code == 401
    assert "ww_session=;" in replay_after_logout.headers.get("set-cookie", "")
    assert "; Secure" in replay_after_logout.headers.get("set-cookie", "")

    friend_mat, friend_dek, _ = derive_client_vault_material("FriendPassword1")
    for bad_email, code in (
        ("not-an-email", invite_code),
        ("admin@ww.local", invite_code),
        ("friend@ww.local", inv2),
    ):
        assert (
            client.request(
                "POST",
                "/api/auth/register",
                json_body={"email": bad_email, "invite_code": code, **friend_mat},
                headers={"x-vault-key": b64encode(friend_dek)},
            ).status_code
            == 400
        )


def test_v2_login_tab_unlock_and_ciphertext_storage(
    isolated_db: str,
    monkeypatch: pytest.MonkeyPatch,
    inline_threadpool: None,
) -> None:
    """Verify v2 login, ciphertext encryption in Postgres, tab unlock, and guest logout."""
    _ = isolated_db, inline_threadpool
    monkeypatch.delenv("WEALTH_WATCHER_ADMIN_EMAIL", raising=False)
    app = main_module.create_app()
    client = AsgiClient(app, auto_cookie=False)

    inv_code = generate_invite_code()
    InviteRepository().create(code=inv_code, created_by=None, max_uses=1, note="test")

    friend_mat, friend_dek, _ = derive_client_vault_material("FriendPassword1")
    reg_friend = client.request(
        "POST",
        "/api/auth/register",
        json_body={
            "email": "friend@ww.local",
            "name": "Amigo",
            "invite_code": inv_code,
            **friend_mat,
        },
        headers={"x-vault-key": b64encode(friend_dek)},
    )
    assert reg_friend.status_code == 200
    assert reg_friend.json()["is_admin"] is False
    assert client.request("GET", "/api/auth/invites").status_code == 403
    assert client.request("POST", "/api/auth/invites", json_body={"max_uses": 1}).status_code == 403
    assert client.request("DELETE", f"/api/auth/invites/{inv_code}").status_code == 403

    locked_resp = client.request("GET", "/api/transactions")
    assert locked_resp.status_code == 401
    assert locked_resp.json()["detail"]["code"] == "vault_locked"

    friend_hdr = {"x-vault-key": b64encode(friend_dek)}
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
        headers=friend_hdr,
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

    client.request("POST", "/api/auth/logout")
    assert client.request("POST", "/api/auth/login", json_body={"email": "bad"}).status_code == 400
    for body in (
        {"email": "nobody@ww.local", "auth_key": "a" * 44},
        {"email": "friend@ww.local"},
        {"email": "friend@ww.local", "auth_key": "!" * 44},
        {"email": "friend@ww.local", "auth_key": b64encode(b"x" * 32)},
    ):
        assert client.request("POST", "/api/auth/login", json_body=body).status_code == 401

    pre_friend = client.request(
        "POST", "/api/auth/prelogin", json_body={"email": "friend@ww.local"}
    ).json()
    friend_auth_key = _derive_client_auth_key(
        "FriendPassword1", pre_friend["kdf_salt"], pre_friend["kdf_params"]
    )
    ok_login = client.request(
        "POST",
        "/api/auth/login",
        json_body={"email": "friend@ww.local", "auth_key": friend_auth_key},
    )
    assert ok_login.status_code == 200
    unwrapped = _unwrap_client_dek(
        "FriendPassword1",
        pre_friend["kdf_salt"],
        pre_friend["kdf_params"],
        ok_login.json()["encrypted_dek"],
    )
    assert unwrapped == friend_dek
    tx_data = client.request(
        "GET", "/api/transactions", headers={"x-vault-key": b64encode(unwrapped)}
    ).json()
    assert tx_data["total"] == 1

    vparams = client.request("GET", "/api/auth/vault/params").json()
    for bad_unlock in ({}, {"auth_key": "!" * 44}, {"auth_key": b64encode(b"z" * 32)}):
        assert (
            client.request("POST", "/api/auth/vault/unlock", json_body=bad_unlock).status_code
            == 401
        )
    unlock_resp = client.request(
        "POST",
        "/api/auth/vault/unlock",
        json_body={
            "auth_key": _derive_client_auth_key(
                "FriendPassword1", vparams["kdf_salt"], vparams["kdf_params"]
            )
        },
    )
    assert unlock_resp.status_code == 200
    assert (
        _unwrap_client_dek(
            "FriendPassword1",
            vparams["kdf_salt"],
            vparams["kdf_params"],
            unlock_resp.json()["encrypted_dek"],
        )
        == friend_dek
    )

    guest_client = AsgiClient(app, auto_cookie=False)
    assert guest_client.request("POST", "/api/auth/guest").status_code == 200
    assert guest_client.request("POST", "/api/auth/logout").status_code == 200


def test_legacy_v1_to_v2_upgrade_email_and_google(
    isolated_db: str,
    inline_threadpool: None,
) -> None:
    """Verify transparent one-time upgrade of legacy v1 vaults (transactions, prices, targets)."""
    _ = isolated_db, inline_threadpool
    app = main_module.create_app()
    user_repo = UserRepository()

    legacy_dek = generate_dek()
    v1_salt, v1_wrapped = legacy_wrap_dek(legacy_dek, "OldPass123!")
    v1_user = user_repo.create(
        email="legacy@ww.local",
        name="Legacy",
        auth_provider="email",
        vault_salt=v1_salt,
        encrypted_dek=v1_wrapped,
        vault_version=VAULT_VERSION_LEGACY,
        password_hash=legacy_hash_password("OldPass123!"),
        is_admin=False,
    )
    uid = int(v1_user["id"])
    v1_aad = f"user:{uid}".encode()
    with get_conn() as conn:
        conn.execute(
            insert(user_transactions_table).values(
                user_id=uid,
                payload_enc=encrypt_bytes(
                    legacy_dek,
                    b'{"date":"2026-01-10","product":"PETR4","asset_type":"A\xc3\xa7\xc3\xa3o",'
                    b'"operation":"Aplica\xc3\xa7\xc3\xa3o","institution":"Nubank",'
                    b'"connection":"","unit_price":30.0,"quantity":10.0,"cost":0.0,'
                    b'"exchange_rate":0.0,"total_value":300.0,"source_order":0,'
                    b'"notes":"","fingerprint":"fp-legacy","created_at":"2026-01-10T00:00:00Z"}',
                    aad=v1_aad,
                ),
                fingerprint_mac=legacy_blind_index(legacy_dek, "fp-legacy"),
            )
        )
        conn.execute(
            insert(user_price_overrides_table).values(
                user_id=uid,
                product_mac=legacy_blind_index(legacy_dek, "PETR4"),
                payload_enc=encrypt_bytes(
                    legacy_dek,
                    b'{"product":"PETR4","price":42.5,"source":"manual","updated_at":"2026-02-01"}',
                    aad=v1_aad,
                ),
            )
        )
        conn.execute(
            insert(user_allocation_targets_table).values(
                user_id=uid,
                payload_enc=encrypt_bytes(legacy_dek, b'{"A\xc3\xa7\xc3\xa3o":100.0}', aad=v1_aad),
            )
        )

    client = AsgiClient(app, auto_cookie=False)
    pre = client.request("POST", "/api/auth/prelogin", json_body={"email": "legacy@ww.local"})
    assert pre.json() == {"vault_version": 1, "kdf_salt": None, "kdf_params": None}

    assert (
        client.request(
            "POST",
            "/api/auth/login",
            json_body={"email": "legacy@ww.local", "legacy_password": "wrong"},
        ).status_code
        == 401
    )
    login_v1 = client.request(
        "POST",
        "/api/auth/login",
        json_body={"email": "legacy@ww.local", "legacy_password": "OldPass123!"},
    )
    assert login_v1.status_code == 200
    assert login_v1.json()["upgrade_required"] is True
    assert b64decode_exact(login_v1.json()["legacy_dek"], 32) == legacy_dek

    assert (
        client.request(
            "GET", "/api/transactions", headers={"x-vault-key": login_v1.json()["legacy_dek"]}
        ).status_code
        == 401
    )
    assert client.request("GET", "/api/auth/vault/params").json()["vault_version"] == 1
    assert (
        client.request(
            "POST", "/api/auth/vault/unlock", json_body={"legacy_secret": "wrong"}
        ).status_code
        == 401
    )

    new_mat, _, _ = derive_client_vault_material("OldPass123!", dek=legacy_dek)
    assert (
        client.request(
            "POST",
            "/api/auth/vault/upgrade",
            json_body=new_mat,
            headers={"x-vault-key": b64encode(generate_dek())},
        ).status_code
        == 400
    )
    wrong_dek = generate_dek()
    wrong_mat, _, _ = derive_client_vault_material("OldPass123!", dek=wrong_dek)
    assert (
        client.request(
            "POST",
            "/api/auth/vault/upgrade",
            json_body=wrong_mat,
            headers={"x-vault-key": b64encode(wrong_dek)},
        ).status_code
        == 401
    )

    upgraded = client.request(
        "POST",
        "/api/auth/vault/upgrade",
        json_body=new_mat,
        headers={"x-vault-key": b64encode(legacy_dek)},
    )
    assert upgraded.status_code == 200
    assert upgraded.json()["vault_version"] == 2
    assert upgraded.json()["vault_unlocked"] is True
    assert (
        client.request(
            "POST",
            "/api/auth/vault/upgrade",
            json_body=new_mat,
            headers={"x-vault-key": b64encode(legacy_dek)},
        ).status_code
        == 400
    )

    hdr = {"x-vault-key": b64encode(legacy_dek)}
    txs = client.request("GET", "/api/transactions", headers=hdr).json()
    assert txs["total"] == 1
    assert txs["transactions"][0]["product"] == "PETR4"
    assert (
        client.request("GET", "/api/dashboard", headers=hdr).json()["positions"][0]["current_price"]
        == 42.5
    )
    refreshed_user = user_repo.get_by_id(uid)
    assert refreshed_user is not None
    assert refreshed_user["password_hash"] is None

    # Defensive UserRepository.upgrade_vault_v1_to_v2 guard on already-v2 user
    with pytest.raises(ValidationError, match="versão atual"):
        user_repo.upgrade_vault_v1_to_v2(
            user_id=uid,
            dek=legacy_dek,
            vault_salt=b"0" * 16,
            kdf_params="{}",
            encrypted_dek=b"x" * 60,
            auth_key_hash="a" * 64,
            key_check="b" * 64,
        )

    # Fallback when v2 user row has null kdf_params
    with get_conn() as conn:
        conn.execute(update(users_table).where(users_table.c.id == uid).values(kdf_params=None))
    assert (
        client.request("GET", "/api/auth/vault/params").json()["kdf_params"] == DEFAULT_KDF_PARAMS
    )


def test_legacy_v1_google_unlock_and_corrupt_upgrade(
    isolated_db: str,
    inline_threadpool: None,
) -> None:
    """Verify legacy v1 Google unlock, corrupt upgrade ciphertext (409), and corrupt v1 blob."""
    _ = isolated_db, inline_threadpool
    app = main_module.create_app()
    user_repo = UserRepository()

    v1_pin_dek = generate_dek()
    g_salt, g_wrap = legacy_wrap_dek(v1_pin_dek, "old-pin-123")
    g_v1 = user_repo.create(
        email="glegacy@ww.local",
        name="GLegacy",
        auth_provider="google",
        google_sub="g-legacy-sub",
        vault_salt=g_salt,
        encrypted_dek=g_wrap,
        vault_version=VAULT_VERSION_LEGACY,
        is_admin=False,
    )
    g_uid = int(g_v1["id"])
    g_tok, g_hash = generate_session_token()
    SessionRepository().create(user_id=g_uid, token_hash=g_hash)
    g_client = AsgiClient(app, auto_cookie=False)
    g_client.cookies[SESSION_COOKIE_NAME] = f"u:{g_tok}"
    assert g_client.request("POST", "/api/auth/vault/unlock", json_body={}).status_code == 401
    assert (
        g_client.request(
            "POST", "/api/auth/vault/unlock", json_body={"legacy_secret": "wrong"}
        ).status_code
        == 401
    )
    g_unlock = g_client.request(
        "POST", "/api/auth/vault/unlock", json_body={"legacy_secret": "old-pin-123"}
    )
    assert g_unlock.status_code == 200
    assert g_unlock.json()["upgrade_required"] is True

    with get_conn() as conn:
        conn.execute(
            insert(user_transactions_table).values(
                user_id=g_uid,
                payload_enc=b"corrupted-v1-ciphertext-blob",
            )
        )
    g_mat, _, _ = derive_client_vault_material("NewGooglePin!9", dek=v1_pin_dek)
    assert (
        g_client.request(
            "POST",
            "/api/auth/vault/upgrade",
            json_body=g_mat,
            headers={"x-vault-key": b64encode(v1_pin_dek)},
        ).status_code
        == 409
    )


def test_google_oauth_setup_unlock_and_vault_reset(
    isolated_db: str,
    monkeypatch: pytest.MonkeyPatch,
    inline_threadpool: None,
) -> None:
    """Verify Google OAuth v2 setup, unlock, reset confirmation/expiry, and session revocation."""
    _ = isolated_db, inline_threadpool
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET", raising=False)
    monkeypatch.setenv("WEALTH_WATCHER_ADMIN_EMAIL", "guser@gmail.com")

    app = main_module.create_app()
    client = AsgiClient(app, auto_cookie=False)

    assert client.request("GET", "/api/auth/google/start").status_code == 503
    assert (
        client.request(
            "GET", "/api/auth/google/callback", params={"code": "c", "state": "s"}
        ).status_code
        == 401
    )

    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-cid")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-csec")
    state_mode: dict[str, Any] = {
        "token_status": 200,
        "access_token": "gtok",
        "info_status": 200,
        "sub": "g-sub-1",
        "email": "guser@gmail.com",
    }
    monkeypatch.setattr(httpx, "AsyncClient", _make_fake_google_client(state_mode))

    oauth_state = (
        client.request("GET", "/api/auth/google/start")
        .headers["location"]
        .split("state=")[1]
        .split("&")[0]
    )
    assert (
        client.request(
            "GET", "/api/auth/google/callback", params={"code": "c", "state": "wrong"}
        ).status_code
        == 401
    )

    for patch in (
        {"token_status": 400},
        {"token_status": 200, "access_token": ""},
        {"access_token": "gtok", "info_status": 500},
        {"info_status": 200, "sub": ""},
        {"sub": "g-sub-1", "email_verified": False},
        {"email_verified": True, "email": "tester@wealthwatcher.local"},
    ):
        state_mode.update(patch)
        assert (
            client.request(
                "GET", "/api/auth/google/callback", params={"code": "c", "state": oauth_state}
            ).status_code
            == 401
        )
    state_mode.update(
        {
            "token_status": 200,
            "access_token": "gtok",
            "info_status": 200,
            "email": "guser@gmail.com",
        }
    )

    cb_new = client.request(
        "GET", "/api/auth/google/callback", params={"code": "ok-code", "state": oauth_state}
    )
    assert cb_new.status_code == 302
    assert cb_new.headers["location"] == "/?auth=google-setup"
    assert client.request("GET", "/api/auth/me").json()["pending_google"]["mode"] == "setup"

    g_mat, g_dek, _ = derive_client_vault_material("pin-123456")
    done = client.request(
        "POST",
        "/api/auth/google/complete",
        json_body=g_mat,
        headers={"x-vault-key": b64encode(g_dek)},
    )
    assert done.status_code == 200
    assert done.json()["auth_provider"] == "google"
    assert (
        client.request(
            "POST",
            "/api/auth/google/complete",
            json_body=g_mat,
            headers={"x-vault-key": b64encode(g_dek)},
        ).status_code
        == 401
    )

    g_hdr = {"x-vault-key": b64encode(g_dek)}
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
            headers=g_hdr,
        ).status_code
        == 201
    )

    client.request("POST", "/api/auth/logout")
    oauth_state2 = (
        client.request("GET", "/api/auth/google/start")
        .headers["location"]
        .split("state=")[1]
        .split("&")[0]
    )
    cb_existing = client.request(
        "GET", "/api/auth/google/callback", params={"code": "ok-2", "state": oauth_state2}
    )
    assert cb_existing.status_code == 302
    assert cb_existing.headers["location"] == "/?auth=google-unlock"
    assert client.request("GET", "/api/auth/me").json()["vault_unlocked"] is False

    vp = client.request("GET", "/api/auth/vault/params").json()
    unlock_ok = client.request(
        "POST",
        "/api/auth/vault/unlock",
        json_body={
            "auth_key": _derive_client_auth_key("pin-123456", vp["kdf_salt"], vp["kdf_params"])
        },
    )
    assert unlock_ok.status_code == 200
    assert (
        _unwrap_client_dek(
            "pin-123456", vp["kdf_salt"], vp["kdf_params"], unlock_ok.json()["encrypted_dek"]
        )
        == g_dek
    )


def test_google_vault_reset_confirmation_expiry_and_session_revocation(
    isolated_db: str,
    monkeypatch: pytest.MonkeyPatch,
    inline_threadpool: None,
) -> None:
    """Verify Google reset checks APAGAR confirmation, recency, and revokes other devices."""
    _ = isolated_db, inline_threadpool
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-cid")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-csec")
    monkeypatch.setenv("WEALTH_WATCHER_ADMIN_EMAIL", "greset@gmail.com")
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        _make_fake_google_client(
            {
                "token_status": 200,
                "access_token": "gtok",
                "info_status": 200,
                "sub": "g-sub-reset",
                "email": "greset@gmail.com",
            }
        ),
    )

    app = main_module.create_app()
    client = AsgiClient(app, auto_cookie=False)
    oauth_state = (
        client.request("GET", "/api/auth/google/start")
        .headers["location"]
        .split("state=")[1]
        .split("&")[0]
    )
    client.request("GET", "/api/auth/google/callback", params={"code": "ok", "state": oauth_state})
    g_mat, g_dek, _ = derive_client_vault_material("pin-123456")
    done = client.request(
        "POST",
        "/api/auth/google/complete",
        json_body=g_mat,
        headers={"x-vault-key": b64encode(g_dek)},
    )
    g_hdr = {"x-vault-key": b64encode(g_dek)}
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
        headers=g_hdr,
    )

    new_mat, new_dek, _ = derive_client_vault_material("new-pin-999")
    assert (
        client.request(
            "POST",
            "/api/auth/vault/reset",
            json_body={"confirm": "NOPE", **new_mat},
            headers={"x-vault-key": b64encode(new_dek)},
        ).status_code
        == 400
    )

    stale_tok, stale_hash = generate_session_token()
    SessionRepository().create(user_id=int(done.json()["user_id"]), token_hash=stale_hash)
    other_device = AsgiClient(app, auto_cookie=False)
    other_device.cookies[SESSION_COOKIE_NAME] = f"u:{stale_tok}"

    reset_resp = client.request(
        "POST",
        "/api/auth/vault/reset",
        json_body={"confirm": "APAGAR", **new_mat},
        headers={"x-vault-key": b64encode(new_dek)},
    )
    assert reset_resp.status_code == 200
    assert (
        client.request(
            "GET", "/api/transactions", headers={"x-vault-key": b64encode(new_dek)}
        ).json()["total"]
        == 0
    )
    assert client.request("GET", "/api/transactions", headers=g_hdr).status_code == 401
    assert other_device.request("GET", "/api/transactions", headers=g_hdr).status_code == 401

    with get_conn() as conn:
        conn.execute(update(user_sessions_table).values(auth_time=int(time.time()) - 2000))
    assert (
        client.request(
            "POST",
            "/api/auth/vault/reset",
            json_body={"confirm": "APAGAR", **new_mat},
            headers={"x-vault-key": b64encode(new_dek)},
        ).status_code
        == 401
    )

    email_user = UserRepository().get_by_email("tester@wealthwatcher.local")
    assert email_user is not None
    etok, ehash = generate_session_token()
    SessionRepository().create(user_id=int(email_user["id"]), token_hash=ehash)
    email_client = AsgiClient(app, auto_cookie=False)
    email_client.cookies[SESSION_COOKIE_NAME] = f"u:{etok}"
    assert (
        email_client.request(
            "POST",
            "/api/auth/vault/reset",
            json_body={"confirm": "APAGAR", **new_mat},
            headers={"x-vault-key": b64encode(new_dek)},
        ).status_code
        == 403
    )


def test_vault_tamper_detection_in_postgres(
    isolated_db: str,
    inline_threadpool: None,
) -> None:
    """Verify manifest MAC, row_uuid AAD, and product_mac tamper detection (409)."""
    _ = isolated_db, inline_threadpool
    tx_repo = TransactionRepository()
    price_repo = PriceRepository()
    tx1 = tx_repo.create(
        {
            "date": "2026-06-01",
            "product": "PETR4",
            "asset_type": "Ação",
            "operation": "Aplicação",
            "institution": "Nubank",
            "unit_price": 40.0,
            "quantity": 10.0,
            "total_value": 400.0,
            "fingerprint": "fp-t1",
        }
    )
    price_repo.upsert(product="OnlyManual", price=10.0, source="manual", updated_at="2026-06-01")
    price_repo.upsert_market_batch(
        [{"product": "OnlyManual", "price": 12.0}], updated_at="2026-06-02"
    )
    assert price_repo.get_all()["OnlyManual"]["price"] == 10.0

    user = UserRepository().get_by_email("tester@wealthwatcher.local")
    assert user is not None
    uid = int(user["id"])
    orig_mac = str(user["vault_manifest_mac"])

    app = main_module.create_app()
    client = AsgiClient(app)

    with get_conn() as conn:
        saved_row = (
            conn.execute(
                select(user_transactions_table).where(user_transactions_table.c.id == tx1["id"])
            )
            .mappings()
            .one()
        )
        conn.execute(
            delete(user_transactions_table).where(user_transactions_table.c.id == tx1["id"])
        )
    tamper_del = client.request("GET", "/api/transactions")
    assert tamper_del.status_code == 409
    assert tamper_del.json()["detail"]["code"] == "vault_integrity_error"

    with get_conn() as conn:
        conn.execute(
            insert(user_transactions_table).values(
                id=saved_row["id"],
                user_id=uid,
                row_uuid=saved_row["row_uuid"],
                payload_enc=saved_row["payload_enc"],
                fingerprint_mac=saved_row["fingerprint_mac"],
            )
        )
    assert client.request("GET", "/api/transactions").status_code == 200

    with get_conn() as conn:
        conn.execute(
            update(users_table).where(users_table.c.id == uid).values(vault_manifest_mac=None)
        )
    with pytest.raises(VaultIntegrityError, match="não inicializada"):
        tx_repo.list_chronological()
    with get_conn() as conn:
        conn.execute(
            update(users_table).where(users_table.c.id == uid).values(vault_manifest_mac=orig_mac)
        )

    with get_conn() as conn:
        conn.execute(
            update(user_transactions_table)
            .where(user_transactions_table.c.id == tx1["id"])
            .values(payload_enc=b"x" * 64)
        )
    with pytest.raises(VaultIntegrityError):
        tx_repo.list_chronological()

    sess = get_current_session()
    assert sess is not None
    assert sess.dek is not None
    keys = derive_vault_keys(sess.dek)
    with get_conn() as conn:
        conn.execute(
            update(user_transactions_table)
            .where(user_transactions_table.c.id == tx1["id"])
            .values(payload_enc=saved_row["payload_enc"], row_uuid=None)
        )
        update_vault_manifest(conn, uid, keys)
    with pytest.raises(VaultIntegrityError, match="sem identificador"):
        tx_repo.list_chronological()


def test_vault_price_override_tamper_detection(isolated_db: str) -> None:
    """Verify price override ``product_mac`` mismatch and corrupt ciphertext detection."""
    _ = isolated_db
    price_repo = PriceRepository()
    price_repo.upsert(product="OnlyManual", price=10.0, source="manual", updated_at="2026-06-01")
    price_repo.upsert_market_batch(
        [{"product": "OnlyManual", "price": 12.0}], updated_at="2026-06-02"
    )
    assert price_repo.get_all()["OnlyManual"]["price"] == 10.0

    user = UserRepository().get_by_email("tester@wealthwatcher.local")
    assert user is not None
    uid = int(user["id"])
    sess = get_current_session()
    assert sess is not None
    assert sess.dek is not None
    keys = derive_vault_keys(sess.dek)

    with get_conn() as conn:
        conn.execute(
            update(user_price_overrides_table)
            .where(user_price_overrides_table.c.user_id == uid)
            .values(
                payload_enc=encrypt_json(
                    keys.enc,
                    {
                        "product": "WRONG_NAME",
                        "price": 99.0,
                        "source": "manual",
                        "updated_at": "2026",
                    },
                    aad=vault_aad("price", uid, compute_blind_index(keys.idx, "OnlyManual")),
                )
            )
        )
        update_vault_manifest(conn, uid, keys)
    with pytest.raises(VaultIntegrityError, match="Índice de produto"):
        price_repo.get_all()

    with get_conn() as conn:
        conn.execute(
            update(user_price_overrides_table)
            .where(user_price_overrides_table.c.user_id == uid)
            .values(payload_enc=b"corrupt")
        )
        update_vault_manifest(conn, uid, keys)
    with pytest.raises(VaultIntegrityError, match="verificação criptográfica"):
        price_repo.get_all()


def test_auth_edge_guards_and_error_handlers(
    isolated_db: str,
    monkeypatch: pytest.MonkeyPatch,
    inline_threadpool: None,
) -> None:
    """Verify duplicate email, Google duplicate, missing user, VaultLockedError, and bad v1 blob."""
    _ = isolated_db, inline_threadpool
    monkeypatch.delenv("WEALTH_WATCHER_ADMIN_EMAIL", raising=False)
    app = main_module.create_app()
    user_repo = UserRepository()

    with pytest.raises(ValidationError, match="Já existe uma conta"):
        user_repo.create(
            email="tester@wealthwatcher.local",
            name="Dup",
            auth_provider="email",
            vault_salt=b"0" * 16,
            encrypted_dek=b"x" * 32,
            is_admin=False,
        )

    dup_mat, dup_dek, _ = derive_client_vault_material("DupPin123!")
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
    anon = AsgiClient(app, auto_cookie=False)
    assert anon.request("POST", "/api/auth/logout").status_code == 200
    anon.cookies["ww_google_pending"] = dup_pending
    assert (
        anon.request(
            "POST",
            "/api/auth/google/complete",
            json_body={"invite_code": "BAD-999", **dup_mat},
            headers={"x-vault-key": b64encode(dup_dek)},
        ).status_code
        == 400
    )

    user = user_repo.get_by_email("tester@wealthwatcher.local")
    assert user is not None
    fake_tok, fake_hash = generate_session_token()
    SessionRepository().create(user_id=int(user["id"]), token_hash=fake_hash)
    anon.cookies[SESSION_COOKIE_NAME] = f"u:{fake_tok}"
    monkeypatch.setattr(UserRepository, "get_by_id", lambda *_a: None)
    assert anon.request("GET", "/api/auth/vault/params").status_code == 401

    monkeypatch.setattr(
        "wealth_watcher.controllers.transaction_controller._transaction_service.list_transactions",
        lambda *_a, **_kw: (_ for _ in ()).throw(VaultLockedError("Cofre bloqueado")),
    )
    assert anon.request("POST", "/api/auth/guest").status_code == 200
    assert anon.request("GET", "/api/transactions").status_code == 401

    v1_salt, _ = legacy_wrap_dek(generate_dek(), "OldPass123!")
    user_repo.create(
        email="badv1@ww.local",
        name="BadV1",
        auth_provider="email",
        vault_salt=v1_salt,
        encrypted_dek=b"corrupt-v1-blob",
        vault_version=VAULT_VERSION_LEGACY,
        password_hash=legacy_hash_password("OldPass123!"),
        is_admin=False,
    )
    assert (
        anon.request(
            "POST",
            "/api/auth/login",
            json_body={"email": "badv1@ww.local", "legacy_password": "OldPass123!"},
        ).status_code
        == 401
    )


def test_rate_limiters_production_startup_proxy_and_healthcheck(
    isolated_db: str,
    monkeypatch: pytest.MonkeyPatch,
    inline_threadpool: None,
) -> None:
    """Verify IP + per-account 429s, trusted proxy IP, production fail-closed startup, and 503."""
    _ = isolated_db, inline_threadpool
    app = main_module.create_app()
    client = AsgiClient(app, auto_cookie=False)

    limiter = rate_limit.SlidingWindowRateLimiter(max_requests=2, window_seconds=10)
    monkeypatch.setattr(rate_limit, "MAX_TRACKED_KEYS", 2)
    assert limiter.allow("k1", now=100.0) is True
    assert limiter.allow("k1", now=101.0) is True
    assert limiter.allow("k1", now=102.0) is False
    assert limiter.allow("k1", now=111.0) is True
    assert limiter.allow("k2", now=111.0) is True
    assert limiter.allow("k3", now=111.0) is True
    limiter.clear()

    monkeypatch.setenv("WEALTH_WATCHER_TRUST_PROXY", "true")
    monkeypatch.setattr(rate_limit.auth_rate_limiter, "max_requests", 1)
    rate_limit.auth_rate_limiter.clear()
    _first = client.request(
        "POST",
        "/api/auth/login",
        json_body={"email": "nobody@ww.local", "auth_key": "a" * 44},
        headers={"x-forwarded-for": "203.0.113.9, 10.0.0.1"},
    )
    second = client.request(
        "POST",
        "/api/auth/login",
        json_body={"email": "nobody@ww.local", "auth_key": "a" * 44},
        headers={"x-forwarded-for": "203.0.113.9, 10.0.0.1"},
    )
    assert second.status_code == 429
    assert "retry-after" in second.headers

    rate_limit.auth_rate_limiter.clear()
    monkeypatch.setattr(rate_limit.auth_rate_limiter, "max_requests", 20)
    monkeypatch.setattr(rate_limit.account_rate_limiter, "max_requests", 1)
    rate_limit.account_rate_limiter.clear()
    client.request(
        "POST",
        "/api/auth/login",
        json_body={"email": "acct@ww.local", "auth_key": "a" * 44},
    )
    acct_429 = client.request(
        "POST",
        "/api/auth/login",
        json_body={"email": "acct@ww.local", "auth_key": "a" * 44},
    )
    assert acct_429.status_code == 429

    user = UserRepository().get_by_email("tester@wealthwatcher.local")
    assert user is not None
    utok, uhash = generate_session_token()
    SessionRepository().create(user_id=int(user["id"]), token_hash=uhash)
    client.cookies[SESSION_COOKIE_NAME] = f"u:{utok}"
    client.request("POST", "/api/auth/vault/unlock", json_body={"auth_key": "a" * 44})
    assert (
        client.request(
            "POST", "/api/auth/vault/unlock", json_body={"auth_key": "a" * 44}
        ).status_code
        == 429
    )

    monkeypatch.delenv("SESSION_SECRET", raising=False)
    monkeypatch.delenv("WEALTH_WATCHER_SESSION_SECRET", raising=False)
    monkeypatch.setenv("WEALTH_WATCHER_ENV", "production")
    with pytest.raises(RuntimeError, match="obrigatório em produção"):
        client.run_lifespan()

    monkeypatch.setenv("SESSION_SECRET", "prod-session-secret-with-at-least-32-bytes")
    assert any(e["type"] == "lifespan.startup.complete" for e in client.run_lifespan())

    def _fail_version(_name: str) -> str:
        raise importlib_metadata.PackageNotFoundError("wealth-watcher")

    monkeypatch.setattr(importlib_metadata, "version", _fail_version)
    assert main_module._get_app_version() == "0.3.0"

    def _boom_conn() -> Any:
        raise SQLAlchemyError("down")

    monkeypatch.setattr("wealth_watcher.repositories.settings_repository.get_conn", _boom_conn)
    assert SettingsRepository().ping() is False
    assert client.request("GET", "/api/health").status_code == 503


def test_middleware_skips_session_lookup_on_non_api_and_caches_manifest(
    isolated_db: str,
    inline_threadpool: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify non-API/health routes bypass session DB lookups and reads reuse manifest MAC."""
    _ = isolated_db, inline_threadpool
    app = main_module.create_app()
    client = AsgiClient(app)

    calls: list[str] = []
    orig_resolve = main_module.resolve_request_session

    def _spy_resolve(cookie: str | None, vault_key: str | None = None) -> tuple[Any, bool]:
        calls.append(str(cookie or ""))
        return orig_resolve(cookie, vault_key)

    monkeypatch.setattr(main_module, "resolve_request_session", _spy_resolve)

    assert client.request("GET", "/api/health").status_code == 200
    assert client.request("GET", "/").status_code == 200
    assert calls == []

    assert client.request("GET", "/api/auth/me").status_code == 200
    assert len(calls) == 1

    mac_calls = 0
    orig_compute = __import__(
        "wealth_watcher.repositories._vault", fromlist=["compute_manifest_mac"]
    ).compute_manifest_mac

    def _spy_mac(manifest_key: bytes, entries: list[tuple[str, str, bytes]]) -> str:
        nonlocal mac_calls
        mac_calls += 1
        return orig_compute(manifest_key, entries)

    monkeypatch.setattr("wealth_watcher.repositories._vault.compute_manifest_mac", _spy_mac)

    dash = client.request("GET", "/api/dashboard")
    assert dash.status_code == 200
    assert mac_calls == 1

    # Writes still verify unconditionally (before + after mutation).
    mac_calls = 0
    created = client.request(
        "POST",
        "/api/transactions",
        json_body={
            "date": "2026-06-02",
            "product": "ITUB4",
            "asset_type": "Ação",
            "operation": "Aplicação",
            "institution": "Nubank",
            "unit_price": 32.0,
            "quantity": 10.0,
        },
    )
    assert created.status_code == 201
    assert mac_calls == 2


def test_access_metadata_login_count_last_seen_and_user_agent(isolated_db: str) -> None:
    """Verify last_login_at, throttled last_seen_at, login_count, and sanitized user_agent."""
    _ = isolated_db
    user = UserRepository().get_by_email("tester@wealthwatcher.local")
    assert user is not None
    uid = int(user["id"])
    sess_repo = SessionRepository()

    _, h1 = generate_session_token()
    dirty_ua = "Mozilla/5.0\r\n\t(X11; Linux)\x00 " + ("A" * 300)
    s1 = sess_repo.create(user_id=uid, token_hash=h1, now=1_700_000_000, user_agent=dirty_ua)
    assert len(s1["user_agent"]) == 256
    assert "\r" not in s1["user_agent"]
    assert "\n" not in s1["user_agent"]
    assert "\x00" not in s1["user_agent"]

    u1 = UserRepository().get_by_id(uid)
    assert u1 is not None
    assert int(u1["login_count"]) == 1
    assert u1["last_login_at"] == u1["last_seen_at"]
    initial_seen = u1["last_seen_at"]

    # Within throttle window (< 300s): last_seen_at stays unchanged.
    res_fast = sess_repo.get_active_with_user(h1, now=1_700_000_100)
    assert res_fast is not None
    assert res_fast[1]["last_seen_at"] == initial_seen

    # Past throttle window (>= 300s): last_seen_at refreshes.
    res_later = sess_repo.get_active_with_user(h1, now=1_700_000_400)
    assert res_later is not None
    assert res_later[1]["last_seen_at"] != initial_seen

    # Corrupted or NULL last_seen_at also refreshes cleanly.
    with get_conn() as conn:
        conn.execute(
            update(users_table).where(users_table.c.id == uid).values(last_seen_at="not-a-date")
        )
    res_bad = sess_repo.get_active_with_user(h1, now=1_700_000_450)
    assert res_bad is not None
    assert res_bad[1]["last_seen_at"] != "not-a-date"

    with get_conn() as conn:
        conn.execute(update(users_table).where(users_table.c.id == uid).values(last_seen_at=None))
    res_none = sess_repo.get_active_with_user(h1, now=1_700_000_500)
    assert res_none is not None
    assert res_none[1]["last_seen_at"] is not None

    # Second login increments login_count to 2.
    _, h2 = generate_session_token()
    sess_repo.create(user_id=uid, token_hash=h2, now=1_700_001_000, user_agent="Chrome/130")
    u2 = UserRepository().get_by_id(uid)
    assert u2 is not None
    assert int(u2["login_count"]) == 2
