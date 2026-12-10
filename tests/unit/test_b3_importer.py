"""Unit tests for native B3 (Área do Investidor) spreadsheet import."""

from __future__ import annotations

import io
from datetime import UTC, datetime
from pathlib import Path

import httpx
import openpyxl
import pytest

from wealth_watcher.models.domain import ValidationError
from wealth_watcher.services.b3_importer import (
    _classify_b3_ticker_online,
    _clean_b3_code,
    _infer_b3_asset_type,
    _map_mov_operation,
    _normalize_b3_institution,
    _parse_b3_date,
    _parse_b3_number,
    clear_b3_ticker_cache,
    parse_b3_rows,
)
from wealth_watcher.services.importer_service import ImporterService


def _make_xlsx(rows: list[list[object]]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.mark.unit
def test_b3_pure_helpers() -> None:
    """B3 helper functions normalize institutions, dates, numbers, tickers, and asset classes."""
    assert _normalize_b3_institution(None) == "Não informada"
    assert _normalize_b3_institution("BANCO INTER") == "Banco Inter"
    assert _normalize_b3_institution("INTER DTVM LTDA") == "Banco Inter"
    assert _normalize_b3_institution("NU INVEST CORRETORA DE VALORES S.A.") == "NuInvest"
    assert _normalize_b3_institution("Corretora Custom") == "Corretora Custom"

    assert _parse_b3_date(datetime(2026, 3, 15, tzinfo=UTC)) == "2026-03-15"
    assert _parse_b3_date(datetime(1900, 1, 1, tzinfo=UTC)) is None
    assert _parse_b3_date("15/03/2026") == "2026-03-15"
    assert _parse_b3_date("2026-03-15") == "2026-03-15"
    assert _parse_b3_date("15/03/1950") is None
    assert _parse_b3_date("invalida") is None

    assert _parse_b3_number(None) == 0.0
    assert _parse_b3_number(10) == 10.0
    assert _parse_b3_number(-5.0) is None
    assert _parse_b3_number("-") == 0.0
    assert _parse_b3_number("R$ 1.234,56") == pytest.approx(1234.56)
    assert _parse_b3_number("1,234.56") == pytest.approx(1234.56)
    assert _parse_b3_number("38,50") == pytest.approx(38.5)
    assert _parse_b3_number("abc") is None

    assert _clean_b3_code("PETR4F") == "PETR4"
    assert _clean_b3_code("HGLG11") == "HGLG11"

    assert _infer_b3_asset_type("Tesouro Selic 2029", "")[0] == "Tesouro Direto"
    assert _infer_b3_asset_type("CDB Inter 110% CDI", "")[0] == "Renda Fixa Pós-Fixada"
    assert _infer_b3_asset_type("CDB Prefixado 14% a.a.", "")[0] == "Renda Fixa Pré Fixada"
    assert _infer_b3_asset_type("AAPL34 - APPLE", "AAPL34")[0] == "BDR"
    assert _infer_b3_asset_type("IVVB11 - ISHARES S&P 500", "IVVB11")[0] == "ETF"
    assert _infer_b3_asset_type("TAEE11 - TAESA UNT", "TAEE11")[0] == "Ação"
    assert _infer_b3_asset_type("HGLG11 - CSHG LOGISTICA FII", "HGLG11")[0] == "FII"
    assert _infer_b3_asset_type("PETR4 - PETROBRAS", "PETR4")[0] == "Ação"
    assert _infer_b3_asset_type("XPLG11", "XPLG11", resolve_online=False) == ("FII", "XPLG11")

    assert _map_mov_operation("transferencia - liquidacao", "credito") == "Aplicação"
    assert _map_mov_operation("transferencia - liquidacao", "debito") == "Resgate"
    assert _map_mov_operation("transferencia - liquidacao", "outro") is None
    assert _map_mov_operation("compra", "credito") == "Aplicação"
    assert _map_mov_operation("venda", "debito") == "Resgate"
    assert _map_mov_operation("dividendo", "credito") == "Dividendo"
    assert _map_mov_operation("direito de subscricao", "credito") is None


@pytest.mark.unit
def test_parse_b3_movimentacao_and_negociacao_all_branches() -> None:
    """Parser handles both B3 Movimentação and Negociação sheets plus validation errors."""
    mov_header = (
        "Entrada/Saída",
        "Data",
        "Movimentação",
        "Produto",
        "Instituição",
        "Quantidade",
        "Preço unitário",
        "Valor da Operação",
    )
    mov_rows: list[tuple[object, ...]] = [
        mov_header,
        (None, None, None, None, None, None, None, None),
        (
            "Credito",
            "15/03/2026",
            "Transferência - Liquidação",
            "PETR4 - PETROLEO BRASILEIRO S.A.",
            "INTER DTVM LTDA",
            100,
            38.5,
            "-",
        ),
        (
            "Credito",
            "20/03/2026",
            "Rendimento",
            "HGLG11 - CSHG LOGÍSTICA - FII",
            "NU INVEST CORRETORA",
            10,
            "-",
            "11,00",
        ),
        (
            "Credito",
            "22/03/2026",
            "Direito de Subscrição",
            "HGLG12 - DIREITO",
            "NU INVEST CORRETORA",
            10,
            "-",
            "-",
        ),
    ]
    records, fmt, ignored = parse_b3_rows(mov_rows)
    assert fmt == "movimentacao"
    assert ignored == 1
    assert len(records) == 2
    assert records[0]["total_value"] == pytest.approx(3850.0)
    assert records[0]["institution"] == "Banco Inter"
    assert records[1]["unit_price"] == pytest.approx(1.1)
    assert records[1]["asset_type"] == "FII"

    # Movimentação error branches
    bad_mov: list[tuple[object, ...]] = [
        mov_header,
        ("Credito", "bad-date", "Compra", "PETR4", "INTER", 10, 30, 300),
        ("Credito", "15/03/2026", "Compra", "", "INTER", 10, 30, 300),
        ("Credito", "15/03/2026", "Compra", "PETR4", "INTER", "bad", 30, 300),
    ]
    with pytest.raises(ValidationError) as exc_mov:
        parse_b3_rows(bad_mov)
    assert exc_mov.value.errors is not None
    assert len(exc_mov.value.errors) == 3

    with pytest.raises(ValidationError, match="Nenhuma movimentação importável"):
        parse_b3_rows([mov_header])

    # Negociação happy path
    neg_header = (
        "Data do Negócio",
        "Tipo de Movimentação",
        "Mercado",
        "Prazo/Vencimento",
        "Instituição",
        "Código de Negociação",
        "Quantidade",
        "Preço",
        "Valor",
    )
    neg_rows: list[tuple[object, ...]] = [
        neg_header,
        (None, None, None, None, None, None, None, None, None),
        (
            "15/03/2026",
            "Compra",
            "Mercado Fracionário",
            "-",
            "XP INVESTIMENTOS",
            "PETR4F",
            10,
            38.0,
            0,
        ),
        ("20/03/2026", "Venda", "Mercado à Vista", "-", "BTG PACTUAL", "IVVB11", 5, 350.0, 1750.0),
    ]
    clear_b3_ticker_cache()
    etf_transport = httpx.MockTransport(
        lambda _req: httpx.Response(
            200,
            json={
                "chart": {
                    "result": [{"meta": {"instrumentType": "ETF", "longName": "iShares S&P 500"}}]
                }
            },
        )
    )
    with httpx.Client(transport=etf_transport) as mock_http:
        neg_records, neg_fmt, neg_ignored = parse_b3_rows(neg_rows, http_client=mock_http)
    assert neg_fmt == "negociacao"
    assert neg_ignored == 0
    assert neg_records[0]["product"] == "PETR4"
    assert neg_records[0]["total_value"] == pytest.approx(380.0)
    assert neg_records[1]["operation"] == "Resgate"
    assert neg_records[1]["asset_type"] == "ETF"
    assert neg_records[1]["product"] == "IVVB11 - iShares S&P 500"

    # Negociação error branches
    bad_neg: list[tuple[object, ...]] = [
        neg_header,
        ("bad-date", "Compra", "Vista", "-", "XP", "PETR4", 10, 38.0, 380.0),
        ("15/03/2026", "Troca", "Vista", "-", "XP", "PETR4", 10, 38.0, 380.0),
        ("15/03/2026", "Compra", "Vista", "-", "XP", "", 10, 38.0, 380.0),
        ("15/03/2026", "Compra", "Vista", "-", "XP", "PETR4", 0, 38.0, 0.0),
    ]
    with pytest.raises(ValidationError) as exc_neg:
        parse_b3_rows(bad_neg)
    assert exc_neg.value.errors is not None
    assert len(exc_neg.value.errors) == 4

    with pytest.raises(ValidationError, match="Nenhuma negociação encontrada"):
        parse_b3_rows([neg_header])

    with pytest.raises(ValidationError, match="Cabeçalho da B3 não reconhecido"):
        parse_b3_rows([("ColA", "ColB")])


@pytest.mark.unit
def test_b3_online_ticker_classification() -> None:
    """Dynamic Yahoo Finance lookup distinguishes any B3 *11 ETF, FII, or Unit."""
    routes: dict[str, dict[str, object]] = {
        "IVVB11.SA": {"chart": {"result": [{"meta": {"instrumentType": "ETF"}}]}},
        "HGLG11.SA": {
            "chart": {
                "result": [{"meta": {"instrumentType": "EQUITY", "longName": "CSHG Logistica FII"}}]
            }
        },
        "TAEE11.SA": {
            "chart": {"result": [{"meta": {"instrumentType": "EQUITY", "longName": "Taesa S.A."}}]}
        },
        "EMPTY11.SA": {"chart": {"result": []}},
        "OTHER11.SA": {"chart": {"result": [{"meta": {"instrumentType": "FUTURE"}}]}},
    }

    def _handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "ERR11.SA" in url:
            raise httpx.ConnectError("down", request=request)
        for token, payload in routes.items():
            if token in url:
                return httpx.Response(200, json=payload)
        return httpx.Response(404)

    clear_b3_ticker_cache()
    with httpx.Client(transport=httpx.MockTransport(_handler)) as mock_http:
        assert _classify_b3_ticker_online("IVVB11", http_client=mock_http) == ("ETF", "")
        assert _classify_b3_ticker_online("IVVB11", http_client=mock_http) == ("ETF", "")
        assert _classify_b3_ticker_online("HGLG11", http_client=mock_http) == (
            "FII",
            "CSHG Logistica FII",
        )
        assert _classify_b3_ticker_online("TAEE11", http_client=mock_http) == (
            "Ação",
            "Taesa S.A.",
        )
        assert _classify_b3_ticker_online("EMPTY11", http_client=mock_http) is None
        assert _classify_b3_ticker_online("OTHER11", http_client=mock_http) is None
        assert _classify_b3_ticker_online("ERR11", http_client=mock_http) is None
        assert _classify_b3_ticker_online("MISS11", http_client=mock_http) is None


@pytest.mark.unit
def test_importer_service_b3_integration_and_errors(
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ImporterService routes template='b3', validates file/mode/corruption, and persists rows."""
    _ = isolated_db
    svc = ImporterService()

    with pytest.raises(ValidationError, match=r"Envie um arquivo \.xlsx"):
        svc.import_spreadsheet_bytes(
            filename="b3.csv", raw_bytes=b"a,b", template="b3", mode="merge"
        )
    with pytest.raises(ValidationError, match="Modo inválido"):
        svc.import_b3_bytes(filename="b3.xlsx", raw_bytes=b"PK", mode="invalid")
    with pytest.raises(ValidationError, match="arquivo inválido ou corrompido"):
        svc.import_b3_bytes(filename="b3.xlsx", raw_bytes=b"not-a-zip", mode="merge")
    with pytest.raises(ValidationError, match="Cabeçalho da B3 não reconhecido"):
        svc.import_b3_bytes(
            filename="b3.xlsx", raw_bytes=_make_xlsx([["ColA", "ColB"]]), mode="merge"
        )

    with monkeypatch.context() as mp:
        mp.setattr(
            "wealth_watcher.services.importer_service._read_xlsx_rows",
            lambda _raw: (_ for _ in ()).throw(RuntimeError("unexpected zip error")),
        )
        with pytest.raises(ValidationError, match="arquivo inválido ou corrompido"):
            svc.import_b3_bytes(filename="b3.xlsx", raw_bytes=b"PK", mode="merge")

    xlsx_bytes = _make_xlsx(
        [
            [
                "Data do Negócio",
                "Tipo de Movimentação",
                "Mercado",
                "Prazo/Vencimento",
                "Instituição",
                "Código de Negociação",
                "Quantidade",
                "Preço",
                "Valor",
            ],
            [
                "15/03/2026",
                "Compra",
                "Mercado Fracionário",
                "-",
                "INTER DTVM LTDA",
                "PETR4F",
                10,
                38.5,
                385.0,
            ],
        ]
    )
    # Default httpx.Client branch in _classify_b3_ticker_online
    clear_b3_ticker_cache()
    real_client = httpx.Client
    with monkeypatch.context() as mp:
        mp.setattr(
            httpx,
            "Client",
            lambda: real_client(
                transport=httpx.MockTransport(
                    lambda _req: httpx.Response(
                        200,
                        json={"chart": {"result": [{"meta": {"instrumentType": "ETF"}}]}},
                    )
                )
            ),
        )
        assert _classify_b3_ticker_online("BOVA11") == ("ETF", "")
    clear_b3_ticker_cache()

    res = svc.import_spreadsheet_bytes(
        filename="negociacao-2026.xlsx",
        raw_bytes=xlsx_bytes,
        template="b3",
        mode="merge",
    )
    assert res["template"] == "b3"
    assert res["b3_format"] == "negociacao"
    assert res["inserted"] == 1
