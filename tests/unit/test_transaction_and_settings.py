"""Unit tests for TransactionService and SettingsService."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError as PydanticValidationError

from wealth_watcher.models.domain import ResourceNotFoundError, ValidationError
from wealth_watcher.models.schemas import SettingsPayload, TransactionPayload
from wealth_watcher.services import SettingsService, TransactionService, importer_service
from wealth_watcher.services.transaction_service import sanitize_csv_cell

pytestmark = pytest.mark.unit


def test_transaction_service_filters_crud_and_csv(isolated_db: Path) -> None:
    """Verify all TransactionService filters, CRUD error cases, and CSV generation."""
    svc = TransactionService()

    tx1 = svc.create_transaction(
        TransactionPayload(
            date="01/06/2026",
            product="BSOX39 - BKR SEMICONDDRN",
            asset_type="BDR",
            operation="Aplicação",
            institution="NUBANK",
            unit_price=72.0,
            quantity=10,
            cost=1.0,
            notes="Compra inicial",
        )
    )
    svc.create_transaction(
        TransactionPayload(
            date="2026-11-04",
            product="BSOX39 - BKR SEMICONDDRN",
            asset_type="BDR",
            operation="Desdobramento 1 para 3.00",
            institution="NUBANK",
            unit_price=0.0,
            quantity=0.0,
            total_value=0.0,
        )
    )
    svc.create_transaction(
        TransactionPayload(
            date="2026-12-01",
            product="Bitcoin",
            asset_type="Criptomoeda",
            operation="Resgate",
            institution="BINANCE",
            unit_price=300000.0,
            quantity=0.01,
            total_value=3000.0,
        )
    )

    assert svc.list_transactions()["total"] == 3
    assert svc.list_transactions(asset_type="BDR")["total"] == 2
    assert svc.list_transactions(institution="Binance")["total"] == 1
    assert svc.list_transactions(operation="Desdobramento")["total"] == 1
    assert svc.list_transactions(operation="Resgate")["total"] == 1
    assert svc.list_transactions(product="Bitcoin")["total"] == 1
    assert svc.list_transactions(date_from="2026-11-01", date_to="2026-11-30")["total"] == 1
    assert svc.list_transactions(search="Compra inicial")["total"] == 1
    assert svc.list_transactions(search="inexistente")["total"] == 0

    updated = svc.update_transaction(
        tx1["id"],
        TransactionPayload(
            date="2026-06-02",
            product="BSOX39 - BKR SEMICONDDRN",
            asset_type="BDR",
            operation="Aplicação",
            institution="Nubank",
            unit_price=75.0,
            quantity=10,
        ),
    )
    assert updated["total_value"] == 750.0

    with pytest.raises(ResourceNotFoundError, match="Lançamento não encontrado"):
        svc.update_transaction(
            999999,
            TransactionPayload(
                date="2026-06-02",
                product="X",
                asset_type="Ação",
                operation="Aplicação",
                institution="Nubank",
            ),
        )

    csv_bytes = svc.export_csv_bytes()
    csv_text = csv_bytes.decode("utf-8-sig")
    assert (
        "Data;Ativo;Tipo;Operação;Quantidade;Preço Unitário;Instituição;Taxa;Taxas;Valor Total"
        in csv_text
    )
    assert "BSOX39 - BKR SEMICONDDRN" in csv_text
    assert ";Compra;" in csv_text
    assert ";Venda;" in csv_text

    # Round-trip: exported CSV imports cleanly back as Modelo Wealth Watcher
    reimport = importer_service.ImporterService().import_spreadsheet_bytes(
        filename="wealth-watcher-extrato.csv",
        raw_bytes=csv_bytes,
        template="wealth_watcher",
        mode="replace",
    )
    assert reimport["inserted"] == 3
    tx_reloaded = svc.list_transactions(product="BSOX39 - BKR SEMICONDDRN")["transactions"]
    tx1_id = next(t["id"] for t in tx_reloaded if t["operation"] == "Aplicação")

    assert svc.delete_transaction(tx1_id) == {"status": "deleted", "id": tx1_id}
    with pytest.raises(ResourceNotFoundError, match="Lançamento não encontrado"):
        svc.delete_transaction(tx1_id)

    # Invalid dates raise domain ValidationError instead of leaking ValueError
    with pytest.raises(ValidationError, match="Formato de data inválido"):
        svc.create_transaction(
            TransactionPayload(
                date="2025-02-31",
                product="BAD",
                asset_type="Ação",
                operation="Aplicação",
                institution="Nubank",
            )
        )
    with pytest.raises(ValidationError, match="intervalo permitido"):
        svc.update_transaction(
            1,
            TransactionPayload(
                date="0001-01-01",
                product="BAD",
                asset_type="Ação",
                operation="Aplicação",
                institution="Nubank",
            ),
        )

    # CSV formula injection neutralization
    assert sanitize_csv_cell(None) == ""
    assert sanitize_csv_cell("PETR4") == "PETR4"
    for payload in ("=1+1", "+SUM(A1)", "-2+3", "@SUM(1)", "  =HYPERLINK()", "\t=CMD"):
        assert sanitize_csv_cell(payload).startswith("'")

    svc.create_transaction(
        TransactionPayload(
            date="2026-12-02",
            product="=1+1",
            asset_type="Ação",
            operation="Aplicação",
            institution="Nubank",
            notes="+FORMULA()",
        )
    )
    sanitized_csv = svc.export_csv_bytes().decode("utf-8-sig")
    assert ";'=1+1;" in sanitized_csv
    assert ";'+FORMULA()" in sanitized_csv


def test_settings_service_read_and_update(
    isolated_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify SettingsService reading and partial/full/empty updates."""
    svc = SettingsService()

    initial = svc.read_settings()
    assert initial["default_spreadsheet"] is not None
    assert initial["settings"]["cdi_annual"] == "14.15"

    # Empty payload returns existing settings without modification
    same = svc.update_settings(SettingsPayload())
    assert same["settings"]["cdi_annual"] == "14.15"

    updated = svc.update_settings(
        SettingsPayload(cdi_annual=13.25, ipca_annual=4.10, usd_brl=5.6543)
    )
    assert updated["settings"]["cdi_annual"] == "13.25"
    assert updated["settings"]["ipca_annual"] == "4.10"
    assert updated["settings"]["usd_brl"] == "5.6543"

    monkeypatch.setattr(importer_service, "BASE_DIR", tmp_path)
    assert svc.read_settings()["default_spreadsheet"] is None

    # Out-of-bounds and non-finite settings are rejected by schema validation
    for bad_kwargs in (
        {"cdi_annual": -1.0},
        {"cdi_annual": 150.0},
        {"ipca_annual": -150.0},
        {"usd_brl": 0.0},
        {"cdi_annual": float("nan")},
        {"usd_brl": float("inf")},
    ):
        with pytest.raises(PydanticValidationError):
            SettingsPayload(**bad_kwargs)
