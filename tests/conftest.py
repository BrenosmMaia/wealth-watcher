"""Shared pytest fixtures and in-process ASGI test client for Wealth Watcher."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import secrets
from collections.abc import Coroutine, Generator, MutableMapping
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import anyio
import anyio._core._fileio as anyio_fileio
import openpyxl
import pytest
from fastapi import FastAPI, routing
from sqlalchemy import text
from starlette import concurrency

from wealth_watcher.core.cache import clear_all_caches
from wealth_watcher.core.config import (
    DEFAULT_TEST_DATABASE_URL,
    SESSION_COOKIE_NAME,
)
from wealth_watcher.core.context import (
    UserSession,
    get_current_session,
    reset_current_session,
    set_current_session,
)
from wealth_watcher.core.crypto import (
    VAULT_VERSION_CURRENT,
    b64encode,
    compute_key_check,
    encrypt_bytes,
    generate_dek,
    generate_session_token,
    hash_auth_key,
    hkdf_sha256,
)
from wealth_watcher.core.database import get_conn, init_db
from wealth_watcher.core.guest_store import clear_all_guest_sandboxes
from wealth_watcher.core.rate_limit import account_rate_limiter, auth_rate_limiter
from wealth_watcher.core.upstream_http import reset_upstream_state
from wealth_watcher.repositories import SessionRepository, UserRepository
from wealth_watcher.repositories.user_repository import empty_vault_manifest
from wealth_watcher.services import ImporterService, importer_service

FAST_TEST_KDF_PARAMS: dict[str, Any] = {"alg": "argon2id", "m": 19456, "t": 2, "p": 1}


def derive_test_master_key(secret: str, salt: bytes, kdf_params: dict[str, Any]) -> bytes:
    """Fast deterministic KDF stand-in for browser Argon2id in Python test helpers.

    Returns:
        32-byte derived master key.
    """
    iterations = max(1, int(kdf_params.get("t", 2)))
    return hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), salt, iterations, dklen=32)


def derive_client_vault_material(
    secret: str,
    *,
    dek: bytes | None = None,
    kdf_params: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], bytes, bytes]:
    """Simulate browser-side KDF + HKDF + AES-GCM v2 vault material derivation.

    Returns:
        Tuple ``(vault_material_dict, dek_bytes, auth_key_bytes)``.
    """
    params = dict(kdf_params or FAST_TEST_KDF_PARAMS)
    salt = secrets.token_bytes(16)
    master = derive_test_master_key(secret, salt, params)
    auth_key = hkdf_sha256(master, b"ww:v2:auth")
    kek = hkdf_sha256(master, b"ww:v2:kek")
    vault_dek = dek if dek is not None else generate_dek()
    encrypted_dek = encrypt_bytes(kek, vault_dek, aad=b"ww:v2:dek")
    material = {
        "auth_key": b64encode(auth_key),
        "kdf_salt": b64encode(salt),
        "kdf_params": params,
        "encrypted_dek": b64encode(encrypted_dek),
        "key_check": compute_key_check(vault_dek),
    }
    return material, vault_dek, auth_key


SAMPLE_KINVO_ROWS: list[list[object]] = [
    [
        "10/01/2025",
        "RDB NUBANK (120% do CDI)",
        "Renda Fixa Pós-Fixada",
        "Aplicação",
        "NU INVEST",
        "",
        1064.5,
        10.0,
        0,
        0,
        10645.0,
    ],
    [
        "15/01/2025",
        "Bitcoin",
        "Criptomoeda",
        "Aplicação",
        "BINANCE",
        "",
        300000.0,
        0.1,
        0,
        0,
        30000.0,
    ],
    [
        "20/02/2025",
        "Ethereum",
        "Criptomoeda",
        "Aplicação",
        "BINANCE",
        "",
        15000.0,
        1.0,
        0,
        0,
        15000.0,
    ],
    [
        "05/03/2025",
        "PETR4 - PETROBRAS PN",
        "Ação",
        "Aplicação",
        "NU INVEST",
        "",
        35.0,
        100.0,
        0,
        0,
        3500.0,
    ],
    [
        "10/03/2025",
        "OBTC3 - ORANJEBTC ON",
        "Ação",
        "Aplicação",
        "NU INVEST",
        "",
        10.0,
        1000.0,
        0,
        0,
        10000.0,
    ],
    [
        "15/04/2025",
        "BSOX39 - BKR SEMICONDDRN",
        "BDR",
        "Aplicação",
        "NU INVEST",
        "",
        50.0,
        102.0,
        0,
        0,
        5100.0,
    ],
    [
        "15/05/2025",
        "CDB BANCO INTER (13,5% a.a.)",
        "Renda Fixa Pré Fixada",
        "Aplicação",
        "BANCO INTER",
        "",
        1000.0,
        20.0,
        0,
        0,
        20000.0,
    ],
    [
        "01/06/2025",
        "Tesouro IPCA+ 2035",
        "Tesouro Direto",
        "Aplicação",
        "NU INVEST",
        "",
        2000.0,
        10.0,
        0,
        0,
        20000.0,
    ],
    [
        "15/06/2025",
        "BSOX39 - BKR SEMICONDDRN",
        "BDR",
        "Desdobramento 1 para 2.00",
        "NU INVEST",
        "",
        0.0,
        0.0,
        0,
        0,
        0.0,
    ],
    [
        "01/07/2025",
        "Tesouro Prefixado 2029",
        "Tesouro Direto",
        "Aplicação",
        "NU INVEST",
        "",
        800.0,
        15.0,
        0,
        0,
        12000.0,
    ],
    [
        "20/07/2025",
        "BSOX39 - BKR SEMICONDDRN",
        "BDR",
        "Dividendos",
        "NU INVEST",
        "",
        0.017549,
        204.0,
        0,
        0,
        3.58,
    ],
    [
        "10/08/2025",
        "RDB NUBANK (120% do CDI)",
        "Renda Fixa Pós-Fixada",
        "Resgate",
        "NU INVEST",
        "",
        1159.851005653,
        10.0,
        0,
        0,
        11598.51005653,
    ],
    [
        "10/08/2025",
        "RDB NUBANK (120% do CDI)",
        "Renda Fixa Pós-Fixada",
        "Aplicação",
        "NU INVEST",
        "",
        1000.0,
        10.0,
        0,
        0,
        10000.0,
    ],
    [
        "01/09/2025",
        "Tesouro Selic 2029",
        "Tesouro Direto",
        "Aplicação",
        "NU INVEST",
        "",
        15000.0,
        1.0,
        0,
        0,
        15000.0,
    ],
    [
        "05/09/2025",
        "PETR4 - PETROBRAS PN",
        "Ação",
        "Resgate",
        "NU INVEST",
        "",
        40.0,
        100.0,
        0,
        0,
        4000.0,
    ],
    [
        "15/10/2025",
        "Dólar Americano",
        "Moeda",
        "Aplicação",
        "NOMAD",
        "",
        5.5,
        2000.0,
        0,
        0,
        11000.0,
    ],
]
SAMPLE_KINVO_TX_COUNT = len(SAMPLE_KINVO_ROWS)
SAMPLE_OPEN_ASSETS_COUNT = 10
SAMPLE_CLOSED_ASSETS_COUNT = 1


def run_coro[T](coro: Coroutine[Any, Any, T]) -> T:
    """Execute a synchronous-completing coroutine without creating OS sockets.

    Args:
        coro: Coroutine object to step to completion.

    Returns:
        Final return value produced by the coroutine.
    """

    async def _inline_run_sync(func: Any, *args: Any, **_kwargs: Any) -> Any:
        return func(*args)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(anyio.to_thread, "run_sync", _inline_run_sync)
        try:
            while True:
                coro.send(None)
        except StopIteration as stop:
            return stop.value


def make_kinvo_xlsx_bytes(
    rows: list[list[object]],
    *,
    sheet_name: str = "Extrato",
    include_header: bool = True,
) -> bytes:
    """Create an in-memory Kinvo-format Excel workbook for testing.

    Args:
        rows: Data rows matching Kinvo statement columns.
        sheet_name: Worksheet title.
        include_header: Whether to prepend the standard Kinvo header row.

    Returns:
        Raw ``.xlsx`` workbook bytes.
    """
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = sheet_name
    if include_header:
        ws.append(
            [
                "Data",
                "Produto",
                "Tipo",
                "Descrição",
                "Instituição",
                "Conexão",
                "Valor",
                "Quantidade",
                "Custo",
                "Câmbio",
                "Valor Total",
            ]
        )
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class AsgiResponse:
    """Simple HTTP response wrapper returned by ``AsgiClient``."""

    def __init__(self, status_code: int, headers: dict[str, str], content: bytes) -> None:
        """Initialize the response wrapper.

        Args:
            status_code: HTTP status code.
            headers: Lowercased HTTP response headers.
            content: Raw response body bytes.
        """
        self.status_code = status_code
        self.headers = headers
        self.content = content

    @property
    def text(self) -> str:
        """Decode body bytes as UTF-8 text."""
        return self.content.decode("utf-8")

    def json(self) -> Any:
        """Parse body bytes as JSON.

        Returns:
            Decoded JSON response payload.
        """
        return json.loads(self.content.decode("utf-8"))


class AsgiClient:
    """In-process ASGI client executing the full FastAPI middleware and routing stack."""

    def __init__(self, app: FastAPI, *, auto_cookie: bool = True) -> None:
        """Initialize the ASGI client for a FastAPI application.

        Args:
            app: FastAPI application instance.
            auto_cookie: Whether to seed the client's cookie jar from the active test session.
        """
        self.app = app
        self.cookies: dict[str, str] = {}
        self.default_headers: dict[str, str] = {}
        if auto_cookie:
            session = get_current_session()
            if session is not None and not session.is_guest and session.user_id is not None:
                token, token_hash = generate_session_token()
                SessionRepository().create(user_id=session.user_id, token_hash=token_hash)
                self.cookies[SESSION_COOKIE_NAME] = f"u:{token}"
                if session.dek is not None:
                    self.default_headers["x-vault-key"] = base64.b64encode(session.dek).decode(
                        "ascii"
                    )

    def run_lifespan(self) -> list[MutableMapping[str, Any]]:
        """Execute ASGI lifespan startup and shutdown events.

        Returns:
            List of emitted ASGI lifespan events.
        """
        events_in = iter(
            [
                {"type": "lifespan.startup"},
                {"type": "lifespan.shutdown"},
            ]
        )
        events_out: list[MutableMapping[str, Any]] = []

        async def receive() -> dict[str, Any]:
            return next(events_in)

        async def send(message: MutableMapping[str, Any]) -> None:
            events_out.append(message)

        run_coro(self.app({"type": "lifespan", "asgi": {"version": "3.0"}}, receive, send))
        return events_out

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        body: bytes = b"",
        headers: dict[str, str] | None = None,
        include_host: bool = True,
        include_csrf: bool = True,
        include_vault_key: bool = True,
    ) -> AsgiResponse:
        """Send an HTTP request through the full FastAPI ASGI stack.

        Args:
            method: HTTP verb (e.g., ``"GET"``, ``"POST"``).
            path: URL path beginning with ``"/"``.
            params: Optional query string parameters.
            json_body: Optional JSON-serializable body.
            body: Optional raw request body bytes.
            headers: Optional HTTP headers mapping.
            include_host: Whether to attach a default ``Host: 127.0.0.1:8000`` header.
            include_csrf: Whether to attach the default anti-CSRF header on mutating methods.
            include_vault_key: Whether to attach the seeded ``X-Vault-Key`` header.

        Returns:
            ``AsgiResponse`` with status, headers, and body.
        """
        req_headers = {k.lower(): v for k, v in (headers or {}).items()}
        if include_host:
            req_headers.setdefault("host", "127.0.0.1:8000")
        if include_csrf and method.upper() in {"POST", "PUT", "PATCH", "DELETE"}:
            req_headers.setdefault("x-requested-with", "WealthWatcher")
        if include_vault_key and "x-vault-key" in self.default_headers:
            req_headers.setdefault("x-vault-key", self.default_headers["x-vault-key"])
        if self.cookies and "cookie" not in req_headers:
            req_headers["cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        payload = body
        if json_body is not None:
            payload = json.dumps(json_body).encode("utf-8")
            req_headers.setdefault("content-type", "application/json")
        if payload:
            req_headers.setdefault("content-length", str(len(payload)))

        query_bytes = urlencode(params or {}, doseq=True).encode("utf-8")
        raw_headers = [(k.encode("latin-1"), v.encode("latin-1")) for k, v in req_headers.items()]

        sent: list[MutableMapping[str, Any]] = []
        sent_req = False

        async def receive() -> dict[str, Any]:
            nonlocal sent_req
            if not sent_req:
                sent_req = True
                return {"type": "http.request", "body": payload, "more_body": False}
            return {"type": "http.disconnect"}

        async def send(message: MutableMapping[str, Any]) -> None:
            sent.append(message)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method.upper(),
            "scheme": "http",
            "path": path,
            "raw_path": path.encode("utf-8"),
            "query_string": query_bytes,
            "headers": raw_headers,
            "server": ("testserver", 80),
            "client": ("127.0.0.1", 12345),
        }
        run_coro(self.app(scope, receive, send))

        start = next(m for m in sent if m["type"] == "http.response.start")
        resp_headers: dict[str, str] = {}
        for k_b, v_b in start.get("headers", []):
            k = k_b.decode("latin-1").lower()
            v = v_b.decode("latin-1")
            resp_headers[k] = v
            if k == "set-cookie":
                jar = SimpleCookie()
                jar.load(v)
                for cname, morsel in jar.items():
                    if morsel["max-age"] == "0" or morsel.value == "":
                        self.cookies.pop(cname, None)
                    else:
                        self.cookies[cname] = morsel.value
        resp_body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
        return AsgiResponse(int(start["status"]), resp_headers, resp_body)

    def post_multipart(
        self,
        path: str,
        *,
        file_field: str,
        filename: str,
        file_bytes: bytes,
        fields: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        include_csrf: bool = True,
    ) -> AsgiResponse:
        """Send a ``multipart/form-data`` POST request with a file upload.

        Args:
            path: Target URL path.
            file_field: Multipart form field name for the uploaded file.
            filename: Uploaded filename.
            file_bytes: Binary file contents.
            fields: Optional additional form fields.
            headers: Optional extra HTTP headers.
            include_csrf: Whether to include the default anti-CSRF header.

        Returns:
            ``AsgiResponse`` produced by FastAPI.
        """
        boundary = "----WealthWatcherBoundary7MA4YWxkTrZu0gW"
        parts: list[bytes] = []
        for key, val in (fields or {}).items():
            parts.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n'
                f"{val}\r\n".encode()
            )
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; '
            f'filename="{filename}"\r\n'
            f"Content-Type: application/octet-stream\r\n\r\n".encode()
            + file_bytes
            + b"\r\n"
        )
        parts.append(f"--{boundary}--\r\n".encode())
        body = b"".join(parts)
        req_headers = {"content-type": f"multipart/form-data; boundary={boundary}"}
        if headers:
            req_headers.update(headers)
        return self.request(
            "POST",
            path,
            body=body,
            headers=req_headers,
            include_csrf=include_csrf,
        )


@pytest.fixture
def sample_kinvo_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create a synthetic default Kinvo spreadsheet directory for isolated tests.

    Args:
        tmp_path: Temporary pytest directory.
        monkeypatch: Pytest monkeypatch helper.

    Returns:
        Path to the directory containing ``kinvo--extrato-sample.xlsx``.
    """
    repo_dir = tmp_path / "sample_repo"
    repo_dir.mkdir(parents=True, exist_ok=True)
    xlsx_path = repo_dir / "kinvo--extrato-sample.xlsx"
    xlsx_path.write_bytes(make_kinvo_xlsx_bytes(SAMPLE_KINVO_ROWS))
    monkeypatch.setattr(importer_service, "BASE_DIR", repo_dir)
    return repo_dir


@pytest.fixture(scope="session", autouse=True)
def _force_test_database_url() -> Generator[None]:
    """Pin ``DATABASE_URL`` to the dedicated test database for the entire pytest session.

    Prevents any test (even one calling ``monkeypatch.undo()`` or omitting ``isolated_db``)
    from accidentally writing to the developer's local ``wealth_watcher`` database.
    """
    test_url = os.environ.get("WEALTH_WATCHER_TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL)
    prev_db_url = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = test_url
    try:
        yield
    finally:
        if prev_db_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = prev_db_url


@pytest.fixture(autouse=True)
def _clear_in_memory_caches() -> Generator[None]:
    """Ensure every test starts and ends with clean in-memory caches and upstream state."""
    clear_all_caches()
    reset_upstream_state(pacing_enabled=False)
    try:
        yield
    finally:
        clear_all_caches()
        reset_upstream_state(pacing_enabled=False)


@pytest.fixture
def isolated_db(monkeypatch: pytest.MonkeyPatch, sample_kinvo_dir: Path) -> Generator[str]:
    """Reset the dedicated PostgreSQL test database and bind an authenticated test user vault.

    Args:
        monkeypatch: Pytest monkeypatch helper.
        sample_kinvo_dir: Temporary directory with the synthetic default spreadsheet.

    Yields:
        Active PostgreSQL test database URL.
    """
    _ = sample_kinvo_dir
    test_url = os.environ.get("WEALTH_WATCHER_TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL)
    monkeypatch.setenv("DATABASE_URL", test_url)
    clear_all_guest_sandboxes()
    auth_rate_limiter.clear()
    account_rate_limiter.clear()
    init_db()
    with get_conn() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE user_sessions, user_transactions, user_price_overrides, "
                "user_allocation_targets, invite_codes, users, global_settings "
                "RESTART IDENTITY CASCADE"
            )
        )
    init_db()

    material, dek, auth_key = derive_client_vault_material("test-password-123")
    user = UserRepository().create(
        email="tester@wealthwatcher.local",
        name="Tester",
        auth_provider="email",
        vault_salt=base64.b64decode(material["kdf_salt"]),
        encrypted_dek=base64.b64decode(material["encrypted_dek"]),
        vault_version=VAULT_VERSION_CURRENT,
        kdf_params=json.dumps(material["kdf_params"]),
        auth_key_hash=hash_auth_key(auth_key),
        key_check=material["key_check"],
        vault_manifest_mac=empty_vault_manifest(dek),
        is_admin=True,
    )
    session = UserSession(
        user_id=int(user["id"]),
        email=str(user["email"]),
        name=str(user["name"]),
        auth_provider="email",
        is_guest=False,
        guest_id=None,
        is_admin=True,
        dek=dek,
        vault_version=VAULT_VERSION_CURRENT,
    )
    token = set_current_session(session)
    try:
        yield test_url
    finally:
        reset_current_session(token)
        clear_all_guest_sandboxes()
        auth_rate_limiter.clear()
        account_rate_limiter.clear()


@pytest.fixture
def seeded_db(isolated_db: str) -> str:
    """Seed the isolated PostgreSQL test database from the synthetic default Kinvo spreadsheet.

    Args:
        isolated_db: Initialized empty PostgreSQL test database URL.

    Returns:
        Active PostgreSQL test database URL.
    """
    result = ImporterService().seed_default_if_empty()
    assert result is not None
    assert result["inserted"] == SAMPLE_KINVO_TX_COUNT
    return isolated_db


class _InlineCancelScope:
    """Minimal cancel scope for socketless in-process ASGI streaming tests."""

    def __init__(self, *, shield: bool = False, deadline: float = 0.0) -> None:
        self.shield = shield
        self.deadline = deadline
        self.cancelled = False

    def __enter__(self) -> _InlineCancelScope:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def cancel(self) -> None:
        self.cancelled = True


class _InlineTaskGroup:
    """Minimal AnyIO task group executing streaming tasks inline."""

    def __init__(self) -> None:
        self.cancel_scope = _InlineCancelScope()
        self._tasks: list[tuple[Any, tuple[Any, ...]]] = []

    async def __aenter__(self) -> _InlineTaskGroup:
        return self

    def start_soon(self, func: Any, *args: Any) -> None:
        self._tasks.append((func, args))

    async def __aexit__(self, *_args: object) -> None:
        for func, args in self._tasks:
            await func(*args)


@pytest.fixture
def inline_threadpool(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run Starlette/AnyIO threadpool and streaming primitives inline without sockets.

    Args:
        monkeypatch: Pytest monkeypatch helper.
    """

    async def _run_inline(func: Any, *args: Any, **kwargs: Any) -> Any:
        return func(*args, **kwargs)

    async def _run_sync(func: Any, *args: Any, **_kwargs: Any) -> Any:
        return func(*args)

    monkeypatch.setattr(concurrency, "run_in_threadpool", _run_inline)
    monkeypatch.setattr(routing, "run_in_threadpool", _run_inline)
    monkeypatch.setattr(anyio.to_thread, "run_sync", _run_sync)
    monkeypatch.setattr(anyio, "create_task_group", _InlineTaskGroup)
    monkeypatch.setattr(anyio, "CancelScope", _InlineCancelScope)
    monkeypatch.setattr(anyio_fileio, "CancelScope", _InlineCancelScope)
