"""Shared pytest fixtures and in-process ASGI test client for Wealth Watcher."""

from __future__ import annotations

import io
import json
from collections.abc import Coroutine, MutableMapping
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import anyio
import anyio._core._fileio as anyio_fileio
import openpyxl
import pytest
from fastapi import FastAPI, routing
from starlette import concurrency

from wealth_watcher.core.database import init_db
from wealth_watcher.services import ImporterService


def run_coro[T](coro: Coroutine[Any, Any, T]) -> T:
    """Execute a synchronous-completing coroutine without creating OS sockets.

    Args:
        coro: Coroutine object to step to completion.

    Returns:
        Final return value produced by the coroutine.
    """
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
        """Parse body bytes as JSON."""
        return json.loads(self.content.decode("utf-8"))


class AsgiClient:
    """In-process ASGI client executing the full FastAPI middleware and routing stack."""

    def __init__(self, app: FastAPI) -> None:
        """Initialize the ASGI client for a FastAPI application.

        Args:
            app: FastAPI application instance.
        """
        self.app = app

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
    ) -> AsgiResponse:
        """Send an HTTP request through the full FastAPI ASGI stack.

        Args:
            method: HTTP verb (e.g., ``"GET"``, ``"POST"``).
            path: URL path beginning with ``"/"``.
            params: Optional query string parameters.
            json_body: Optional JSON-serializable body.
            body: Optional raw request body bytes.
            headers: Optional HTTP headers mapping.

        Returns:
            ``AsgiResponse`` with status, headers, and body.
        """
        req_headers = {k.lower(): v for k, v in (headers or {}).items()}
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
        resp_headers = {
            k.decode("latin-1").lower(): v.decode("latin-1") for k, v in start.get("headers", [])
        }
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
    ) -> AsgiResponse:
        """Send a ``multipart/form-data`` POST request with a file upload.

        Args:
            path: Target URL path.
            file_field: Multipart form field name for the uploaded file.
            filename: Uploaded filename.
            file_bytes: Binary file contents.
            fields: Optional additional form fields.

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
        return self.request(
            "POST",
            path,
            body=body,
            headers={"content-type": f"multipart/form-data; boundary={boundary}"},
        )


@pytest.fixture
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create an empty initialized SQLite database isolated to this test.

    Args:
        tmp_path: Temporary pytest directory.
        monkeypatch: Pytest monkeypatch helper.

    Returns:
        Path to the temporary SQLite file.
    """
    db_file = tmp_path / "test_wealth.db"
    monkeypatch.setenv("WEALTH_WATCHER_DB_PATH", str(db_file))
    init_db()
    return db_file


@pytest.fixture
def seeded_db(isolated_db: Path) -> Path:
    """Seed the isolated SQLite database from the repository's Kinvo spreadsheet.

    Args:
        isolated_db: Initialized empty SQLite database path.

    Returns:
        Path to the seeded SQLite file.
    """
    result = ImporterService().seed_default_if_empty()
    assert result is not None
    assert result["inserted"] == 104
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
