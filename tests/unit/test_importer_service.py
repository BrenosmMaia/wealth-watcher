"""Unit tests for ImporterService and Kinvo spreadsheet parsing helpers."""

from __future__ import annotations

import io
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

import openpyxl
import pytest

from tests.conftest import SAMPLE_KINVO_TX_COUNT, make_kinvo_xlsx_bytes
from wealth_watcher.models.domain import ResourceNotFoundError, ValidationError
from wealth_watcher.services import importer_service
from wealth_watcher.services.importer_service import (
    ImporterService,
    find_default_spreadsheet,
    make_fingerprint,
    normalize_date,
    normalize_institution,
    parse_kinvo_xlsx,
    parse_number,
    parse_wealth_watcher_spreadsheet,
)

pytestmark = pytest.mark.unit


def test_normalize_institution_and_date_and_numbers() -> None:
    """Verify institution, date, and localized number normalization edge cases."""
    assert normalize_institution(None) == "Não informada"
    assert normalize_institution("   ") == "Não informada"
    assert normalize_institution("BANCO INTER ") == "Banco Inter"
    assert normalize_institution("ITAU CTVM") == "Itaú CTVM"
    assert normalize_institution("XP   Investimentos") == "XP Investimentos"

    assert normalize_date(datetime(2026, 5, 1, tzinfo=UTC)) == "2026-05-01"
    assert normalize_date("2026-05-01") == "2026-05-01"
    assert normalize_date("01/05/2026") == "2026-05-01"
    assert normalize_date("01-05-2026") == "2026-05-01"
    assert normalize_date("01/05/26") == "2026-05-01"
    with pytest.raises(ValueError, match="Formato de data inválido"):
        normalize_date("not-a-date")
    with pytest.raises(ValueError, match="Formato de data inválido"):
        normalize_date("9999-99-99")
    with pytest.raises(ValueError, match="Formato de data inválido"):
        normalize_date("2025-02-31")
    with pytest.raises(ValueError, match="intervalo permitido"):
        normalize_date("1969-12-31")
    with pytest.raises(ValueError, match="intervalo permitido"):
        normalize_date(datetime(2101, 1, 1, tzinfo=UTC))

    assert parse_number(None) == 0.0
    assert parse_number("") == 0.0
    assert parse_number("R$   ") == 0.0
    assert parse_number(42) == 42.0
    assert parse_number("R$ 1.234,56") == 1234.56
    assert parse_number("1,234.56") == 1234.56
    assert parse_number("12,50") == 12.50
    assert parse_number("99.95") == 99.95
    with pytest.raises(ValueError, match="Valor numérico inválido"):
        parse_number(float("nan"))
    with pytest.raises(ValueError, match="Valor numérico inválido"):
        parse_number("inf")

    fp1 = make_fingerprint(
        date="2026-01-01",
        product="BTC",
        operation="Aplicação",
        institution="Binance",
        unit_price=100.0,
        quantity=1.0,
        total_value=100.0,
    )
    assert len(fp1) == 24


def test_parse_kinvo_xlsx_edge_cases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify workbook parsing with blank rows, fallback sheet, empty sheets, and auto totals."""
    raw = make_kinvo_xlsx_bytes(
        [
            [None, None, None, None, None, None, None, None, None, None, None],
            [
                "01/12/2026",
                "PETR4 - PETROBRAS",
                "Ação",
                "Aplicação",
                "NUBANK",
                "b3",
                38.0,
                10,
                0,
                0,
                0,
            ],
            [
                "02/12/2026",
                "PETR4 - PETROBRAS",
                "Ação",
                "Desdobramento 1 para 2",
                "NUBANK",
                "",
                0,
                0,
                0,
                0,
                0,
            ],
        ],
        sheet_name="Planilha1",
    )
    records = parse_kinvo_xlsx(raw)
    assert len(records) == 2
    assert records[0]["total_value"] == 380.0
    assert records[0]["institution"] == "Nubank"
    assert records[1]["total_value"] == 0.0

    # Workbook with minimal headers (missing optional columns hits _get_cell -> None)
    minimal_wb = make_kinvo_xlsx_bytes(
        [["Data", "Produto"], ["01/12/2026", "Bitcoin"]],
        include_header=False,
    )
    minimal_records = parse_kinvo_xlsx(minimal_wb)
    assert len(minimal_records) == 1
    assert minimal_records[0]["institution"] == "Não informada"

    # Empty workbook with zero rows
    empty_wb = make_kinvo_xlsx_bytes([], include_header=False)
    assert parse_kinvo_xlsx(empty_wb) == []

    # Workbook where wb.active is None
    fake_wb = MagicMock()
    fake_wb.sheetnames = []
    fake_wb.active = None
    monkeypatch.setattr(openpyxl, "load_workbook", lambda *_a, **_kw: fake_wb)
    assert parse_kinvo_xlsx(empty_wb) == []


def test_find_default_spreadsheet_variants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify default spreadsheet discovery for Kinvo, generic xlsx, and empty directory."""
    monkeypatch.setattr(importer_service, "BASE_DIR", tmp_path)
    assert find_default_spreadsheet() is None

    other = tmp_path / "carteira.xlsx"
    other.write_bytes(b"x")
    assert find_default_spreadsheet() == other

    kinvo = tmp_path / "kinvo-extrato.xlsx"
    kinvo.write_bytes(b"y")
    assert find_default_spreadsheet() == kinvo


def test_importer_service_validation_and_seeding(
    isolated_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify ImporterService error handling, import modes, reset, and seeding branches."""
    svc = ImporterService()

    with pytest.raises(ValidationError, match=r"\.xlsx"):
        svc.import_kinvo_bytes(filename="extrato.csv", raw_bytes=b"1,2")

    with pytest.raises(ValidationError, match="Modo inválido"):
        svc.import_kinvo_bytes(filename="extrato.xlsx", raw_bytes=b"abc", mode="append")

    with pytest.raises(ValidationError, match="Erro ao ler planilha"):
        svc.import_kinvo_bytes(filename="extrato.xlsx", raw_bytes=b"not-a-zip", mode="merge")

    empty_xlsx = make_kinvo_xlsx_bytes([])
    with pytest.raises(ValidationError, match="Nenhuma transação"):
        svc.import_kinvo_bytes(filename="extrato.xlsx", raw_bytes=empty_xlsx, mode="merge")

    valid_xlsx = make_kinvo_xlsx_bytes(
        [
            [
                "01/12/2026",
                "Bitcoin",
                "Criptomoeda",
                "Aplicação",
                "BINANCE",
                "",
                300000,
                0.01,
                0,
                0,
                3000,
            ]
        ]
    )
    res = svc.import_kinvo_bytes(filename="ok.xlsx", raw_bytes=valid_xlsx, mode="merge")
    assert res["inserted"] == 1

    # Already populated -> seed_default_if_empty returns None
    assert svc.seed_default_if_empty() is None

    # Reset to synthetic default spreadsheet succeeds
    reset_res = svc.reset_to_default()
    assert reset_res["inserted"] == SAMPLE_KINVO_TX_COUNT

    # Missing default spreadsheet raises ResourceNotFoundError on reset and returns None on seed
    monkeypatch.setattr(importer_service, "BASE_DIR", tmp_path)
    with pytest.raises(ResourceNotFoundError, match="Planilha padrão não encontrada"):
        svc.reset_to_default()

    # Empty DB + missing default spreadsheet -> seed returns None
    svc._tx_repo.bulk_import([], mode="replace")
    assert svc.seed_default_if_empty() is None


def test_xlsx_security_limits_and_xml_dtd_rejection(
    isolated_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify ZIP size, entry count, decompression bomb, XML DTD, and row-cap protections."""
    _ = isolated_db
    svc = ImporterService()

    # 1) Compressed size limit
    monkeypatch.setattr(importer_service, "MAX_XLSX_BYTES", 10)
    with pytest.raises(ValidationError, match="limite máximo"):
        svc.import_kinvo_bytes(filename="big.xlsx", raw_bytes=b"x" * 32)
    monkeypatch.setattr(importer_service, "MAX_XLSX_BYTES", 10 * 1024 * 1024)

    # 2) Excess ZIP entries
    many_entries_buf = io.BytesIO()
    with zipfile.ZipFile(many_entries_buf, "w") as zf:
        for i in range(5):
            zf.writestr(f"f{i}.txt", "ok")
    monkeypatch.setattr(importer_service, "MAX_XLSX_ENTRIES", 3)
    with pytest.raises(ValidationError, match="entradas internas"):
        parse_kinvo_xlsx(many_entries_buf.getvalue())
    monkeypatch.setattr(importer_service, "MAX_XLSX_ENTRIES", 256)

    # 3) Excess uncompressed size (zip bomb protection)
    bomb_buf = io.BytesIO()
    with zipfile.ZipFile(bomb_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/sheet1.xml", "A" * 2048)
    monkeypatch.setattr(importer_service, "MAX_XLSX_UNCOMPRESSED_BYTES", 512)
    with pytest.raises(ValidationError, match="descompressão"):
        parse_kinvo_xlsx(bomb_buf.getvalue())
    monkeypatch.setattr(importer_service, "MAX_XLSX_UNCOMPRESSED_BYTES", 50 * 1024 * 1024)

    # 4) XML DTD / ENTITY rejection (XXE / Billion Laughs protection)
    dtd_buf = io.BytesIO()
    with zipfile.ZipFile(dtd_buf, "w") as zf:
        zf.writestr("xl/workbook.xml", '<?xml version="1.0"?><!DOCTYPE foo><root/>')
    with pytest.raises(ValidationError, match="DTD/ENTITY"):
        svc.import_kinvo_bytes(filename="dtd.xlsx", raw_bytes=dtd_buf.getvalue())

    # 5) Row count cap
    three_rows = make_kinvo_xlsx_bytes(
        [
            ["01/12/2026", "Bitcoin", "Criptomoeda", "Aplicação", "BINANCE", "", 1, 1, 0, 0, 1],
            ["02/12/2026", "Bitcoin", "Criptomoeda", "Aplicação", "BINANCE", "", 1, 1, 0, 0, 1],
            ["03/12/2026", "Bitcoin", "Criptomoeda", "Aplicação", "BINANCE", "", 1, 1, 0, 0, 1],
        ]
    )
    monkeypatch.setattr(importer_service, "MAX_XLSX_ROWS", 2)
    with pytest.raises(ValidationError, match="limite máximo de 2 linhas"):
        parse_kinvo_xlsx(three_rows)


def _make_ww_xlsx_bytes(rows: list[list[object]]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def test_wealth_watcher_spreadsheet_csv_and_xlsx_success(isolated_db: Path) -> None:
    """Verify Wealth Watcher CSV (semicolon & latin-1) and XLSX parsing + import."""
    _ = isolated_db
    svc = ImporterService()

    csv_content = (
        "Data;Ativo;Tipo;Operação;Quantidade;Preço Unitário;Instituição;Taxa;Taxas;Valor Total\n"
        "15/03/2026;PETR4;Ação;Compra;100;38,50;BANCO INTER;;4,90;\n"
        ";;;;;;;;;\n"
        "20/03/2026;HGLG11;FII;Dividendo;10;1,10;Nubank;;0;11,00\n"
        "25/03/2026;PETR4;Acao;Desdobramento 1 para 2;0;0;Banco Inter;;;\n"
        "28/03/2026;ITUB4;Ação;Compra;10;0;Itaú;;;350,00\n"
        "01/04/2026;CDB Inter;Renda Fixa Pós-Fixada;Compra;1;5000,00;Banco Inter;110;0;\n"
        "02/04/2026;CDB Pré;Renda Fixa Pré Fixada;Compra;1;2000,00;Banco Inter;14,5;0;\n"
        "03/04/2026;CDB 105% CDI;Renda Fixa Pós-Fixada;Compra;1;1000,00;Inter;105% CDI;0;\n"
    ).encode("latin-1")

    res_csv = svc.import_spreadsheet_bytes(
        filename="carteira.csv",
        raw_bytes=csv_content,
        template="wealth_watcher",
        mode="merge",
    )
    assert res_csv["template"] == "wealth_watcher"
    assert res_csv["inserted"] == 7

    records = parse_wealth_watcher_spreadsheet("carteira.csv", csv_content)
    assert records[0]["operation"] == "Aplicação"
    assert records[0]["total_value"] == 3850.0
    assert records[0]["institution"] == "Banco Inter"
    assert records[2]["operation"] == "Desdobramento 1 para 2"
    assert records[2]["total_value"] == 0.0
    assert records[3]["unit_price"] == 35.0
    assert records[4]["product"] == "CDB Inter (110% CDI)"
    assert records[5]["product"] == "CDB Pré (14,5% a.a.)"
    assert records[6]["product"] == "CDB 105% CDI"

    xlsx_bytes = _make_ww_xlsx_bytes(
        [
            ["Data", "Ativo", "Tipo", "Operação", "Quantidade", "Preço Unitário", "Instituição"],
            ["2026-04-01", "BTC", "Cripto", "Compra", 0.01, 500000, "Binance"],
        ]
    )
    res_xlsx = svc.import_spreadsheet_bytes(
        filename="carteira.xlsx",
        raw_bytes=xlsx_bytes,
        template="wealth_watcher",
        mode="replace",
    )
    assert res_xlsx["inserted"] == 1

    # Kinvo delegation through import_spreadsheet_bytes
    kinvo_bytes = make_kinvo_xlsx_bytes(
        [
            [
                "01/12/2026",
                "Bitcoin",
                "Criptomoeda",
                "Aplicação",
                "BINANCE",
                "",
                300000,
                0.01,
                0,
                0,
                3000,
            ]
        ]
    )
    res_kinvo = svc.import_spreadsheet_bytes(
        filename="kinvo.xlsx", raw_bytes=kinvo_bytes, template="kinvo", mode="merge"
    )
    assert res_kinvo["template"] == "kinvo"
    assert res_kinvo["inserted"] == 1


def test_wealth_watcher_spreadsheet_atomic_validation_errors(
    isolated_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify atomic validation errors, missing headers, limits, and corrupt files."""
    _ = isolated_db
    svc = ImporterService()

    # Invalid template / extension / mode / corrupt file
    with pytest.raises(ValidationError, match="Modelo inválido"):
        svc.import_spreadsheet_bytes(filename="a.csv", raw_bytes=b"x", template="other")
    with pytest.raises(ValidationError, match=r"\.xlsx ou \.csv"):
        svc.import_spreadsheet_bytes(filename="a.txt", raw_bytes=b"x", template="wealth_watcher")
    with pytest.raises(ValidationError, match="Modo inválido"):
        svc.import_spreadsheet_bytes(
            filename="a.csv", raw_bytes=b"x", template="wealth_watcher", mode="bad"
        )
    with pytest.raises(ValidationError, match="Erro ao ler planilha"):
        svc.import_spreadsheet_bytes(
            filename="corrupt.xlsx", raw_bytes=b"not-a-zip", template="wealth_watcher"
        )

    # Empty CSV & empty XLSX & active=None
    with pytest.raises(ValidationError, match="vazia"):
        parse_wealth_watcher_spreadsheet("empty.csv", b"   \n  ")
    with pytest.raises(ValidationError, match="vazia"):
        parse_wealth_watcher_spreadsheet("empty.xlsx", _make_ww_xlsx_bytes([]))

    # Missing required headers
    with pytest.raises(ValidationError) as exc_hdr:
        parse_wealth_watcher_spreadsheet("hdr.csv", b"Data,Ativo\n15/03/2026,PETR4\n")
    assert exc_hdr.value.errors is not None
    assert len(exc_hdr.value.errors) == 5

    # Header only (no data rows)
    header_only = b"Data,Ativo,Tipo,Operacao,Quantidade,Preco Unitario,Instituicao\n"
    with pytest.raises(ValidationError, match="Nenhuma movimentação"):
        parse_wealth_watcher_spreadsheet("only_hdr.csv", header_only)

    # Row-level atomic errors across every field
    bad_csv = (
        "Data,Ativo,Tipo,Operação,Quantidade,Preço Unitário,Instituição,Taxas,Valor Total\n"
        "15/03/2026,PETR4,Ação,Compra,10,38.50,Inter,0,385\n"
        ",,,,,,,-1,abc\n"
        "99/99/2026,PETR4,TipoDesconhecido,OperacaoDesconhecida,abc,-5,Inter,0,0\n"
        "15/03/2026,PETR4,Ação,Compra,0,0,Inter,0,0\n"
    ).encode()
    with pytest.raises(ValidationError) as exc_rows:
        svc.import_spreadsheet_bytes(filename="bad.csv", raw_bytes=bad_csv)
    assert exc_rows.value.errors is not None
    assert len(exc_rows.value.errors) >= 10
    # Atomic guarantee: valid row 2 must NOT have been imported
    assert svc._tx_repo.count() == 0

    # CSV size limit & row limit & XLSX row limit & wb.active is None
    monkeypatch.setattr(importer_service, "MAX_XLSX_BYTES", 8)
    with pytest.raises(ValidationError, match="limite máximo"):
        parse_wealth_watcher_spreadsheet("big.csv", b"1234567890")
    monkeypatch.setattr(importer_service, "MAX_XLSX_BYTES", 10 * 1024 * 1024)

    monkeypatch.setattr(importer_service, "MAX_XLSX_ROWS", 1)
    two_row_csv = (
        b"Data,Ativo,Tipo,Operacao,Quantidade,Preco Unitario,Instituicao\n"
        b"15/03/2026,PETR4,Acao,Compra,1,10,Inter\n"
        b"16/03/2026,PETR4,Acao,Compra,1,10,Inter\n"
    )
    with pytest.raises(ValidationError, match="limite máximo de 1 linhas"):
        parse_wealth_watcher_spreadsheet("rows.csv", two_row_csv)

    two_row_xlsx = _make_ww_xlsx_bytes(
        [
            ["Data", "Ativo", "Tipo", "Operacao", "Quantidade", "Preco Unitario", "Instituicao"],
            ["15/03/2026", "PETR4", "Acao", "Compra", 1, 10, "Inter"],
            ["16/03/2026", "PETR4", "Acao", "Compra", 1, 10, "Inter"],
        ]
    )
    with pytest.raises(ValidationError, match="limite máximo de 1 linhas"):
        parse_wealth_watcher_spreadsheet("rows.xlsx", two_row_xlsx)
    monkeypatch.setattr(importer_service, "MAX_XLSX_ROWS", 50_000)

    fake_wb = MagicMock()
    fake_wb.active = None
    monkeypatch.setattr(openpyxl, "load_workbook", lambda *_a, **_kw: fake_wb)
    with pytest.raises(ValidationError, match="vazia"):
        parse_wealth_watcher_spreadsheet("none_ws.xlsx", two_row_xlsx)
