"""Business service for strict, type-adaptive asset validation and registration."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

import anyio
import httpx

from wealth_watcher.models.domain import ValidationError
from wealth_watcher.models.schemas import AssetRegistrationPayload, TransactionPayload

from .market_service import MarketService
from .transaction_service import TransactionService

MARKET_ASSET_KINDS = frozenset({"Ação", "BDR", "FII", "ETF", "Criptomoeda"})
ALLOWED_FIXED_INSTRUMENTS = frozenset({"CDB", "RDB", "LCI", "LCA", "CRI", "CRA", "Debênture"})
ALLOWED_FIXED_INDEXERS = frozenset({"CDI", "PRE", "IPCA"})
ALLOWED_TREASURY_BONDS = frozenset({"Tesouro Selic", "Tesouro Prefixado", "Tesouro IPCA+"})
ALLOWED_CURRENCIES: dict[str, str] = {
    "USD": "Dólar",
    "EUR": "Euro",
    "GBP": "Libra",
    "JPY": "Iene",
    "CHF": "Franco Suíço",
    "CAD": "Dólar Canadense",
}
ALLOWED_FUND_CATEGORIES = frozenset({"Ações", "Renda Fixa", "Multimercado"})
MIN_TREASURY_YEAR = 2024
MAX_TREASURY_YEAR = 2080
MAX_FIXED_RATE = 1000.0
MIN_MATURITY_YEAR = 1970
MAX_MATURITY_YEAR = 2100
CNPJ_LENGTH = 14
CNPJ_REMAINDER_CUTOFF = 2


def validate_cnpj(raw: str) -> bool:
    """Validate a Brazilian 14-digit CNPJ using official check digits.

    Args:
        raw: Raw CNPJ string (formatted or digits only).

    Returns:
        ``True`` if the CNPJ is valid, ``False`` otherwise.
    """
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) != CNPJ_LENGTH or len(set(digits)) == 1:
        return False

    def _calc_digit(base: str, weights: tuple[int, ...]) -> int:
        total = sum(int(d) * w for d, w in zip(base, weights, strict=True))
        rem = total % 11
        return 0 if rem < CNPJ_REMAINDER_CUTOFF else 11 - rem

    w1 = (5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)
    w2 = (6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)
    d1 = _calc_digit(digits[:12], w1)
    d2 = _calc_digit(digits[:13], w2)
    return digits[-2:] == f"{d1}{d2}"


def _format_rate_br(rate: float) -> str:
    return f"{rate:g}".replace(".", ",")


def _validate_fixed_income(payload: AssetRegistrationPayload) -> tuple[str, str, str]:
    instrument = payload.fixed_instrument.strip()
    if instrument not in ALLOWED_FIXED_INSTRUMENTS:
        raise ValidationError(
            "Instrumento de Renda Fixa inválido (use CDB, RDB, LCI, LCA, CRI, CRA ou Debênture)"
        )

    indexer = payload.fixed_indexer.strip().upper()
    if indexer not in ALLOWED_FIXED_INDEXERS:
        raise ValidationError("Indexador inválido (use CDI, PRE ou IPCA)")

    if payload.fixed_rate is None or payload.fixed_rate <= 0 or payload.fixed_rate > MAX_FIXED_RATE:
        raise ValidationError("Informe uma taxa anual/CDI válida maior que zero")

    issuer = payload.fixed_issuer.strip()
    if not issuer:
        raise ValidationError("Informe o emissor do título de Renda Fixa")

    maturity = payload.maturity_date.strip()
    try:
        parsed_maturity = datetime.strptime(maturity, "%Y-%m-%d").replace(tzinfo=UTC)
    except ValueError as exc:
        raise ValidationError("Informe uma data de vencimento válida (AAAA-MM-DD)") from exc
    if not (MIN_MATURITY_YEAR <= parsed_maturity.year <= MAX_MATURITY_YEAR):
        raise ValidationError("Informe uma data de vencimento dentro do intervalo permitido")

    rate_str = _format_rate_br(payload.fixed_rate)
    if indexer == "CDI":
        product = f"{instrument} {issuer} ({rate_str}% do CDI)"
        asset_type = "Renda Fixa Pós-Fixada"
    elif indexer == "PRE":
        product = f"{instrument} Pré {issuer} ({rate_str}% a.a.)"
        asset_type = "Renda Fixa Pré Fixada"
    else:
        product = f"{instrument} IPCA+ {issuer} (IPCA + {rate_str}% a.a.)"
        asset_type = "Renda Fixa Pós-Fixada"

    extra_note = f"Vencimento: {maturity}"
    notes = f"{payload.notes.strip()} | {extra_note}".strip(" |")
    return product, asset_type, notes


def _validate_treasury(payload: AssetRegistrationPayload) -> tuple[str, str, str]:
    bond = payload.treasury_bond.strip()
    if bond not in ALLOWED_TREASURY_BONDS:
        raise ValidationError("Título do Tesouro inválido (Selic, Prefixado ou IPCA+)")

    year = payload.maturity_year
    if year is None or not (MIN_TREASURY_YEAR <= year <= MAX_TREASURY_YEAR):
        raise ValidationError("Informe um ano de vencimento válido (entre 2024 e 2080)")

    if bond == "Tesouro Prefixado":
        product = f"Tesouro Prefixado {year} (LTN)"
    elif bond == "Tesouro IPCA+":
        product = f"Tesouro IPCA+ {year} (NTNB Princ)"
    else:
        product = f"Tesouro Selic {year}"
    return product, "Tesouro Direto", payload.notes.strip()


def _validate_currency(payload: AssetRegistrationPayload) -> tuple[str, str, str]:
    code = payload.currency_code.strip().upper()
    if code not in ALLOWED_CURRENCIES:
        raise ValidationError("Moeda inválida. Selecione uma das moedas suportadas.")
    return ALLOWED_CURRENCIES[code], "Moeda", payload.notes.strip()


def _validate_fund(payload: AssetRegistrationPayload) -> tuple[str, str, str]:
    category = payload.fund_category.strip()
    if category not in ALLOWED_FUND_CATEGORIES:
        raise ValidationError("Categoria de fundo inválida (Ações, Renda Fixa ou Multimercado)")

    name = payload.fund_name.strip()
    if not name:
        raise ValidationError("Informe o nome oficial do fundo de investimento")

    cnpj = payload.fund_cnpj.strip()
    if cnpj and not validate_cnpj(cnpj):
        raise ValidationError("CNPJ inválido. Verifique os 14 dígitos informados.")

    low = name.lower()
    if category == "Ações" and "ações" not in low and "acoes" not in low:
        product = f"{name} (Fundo de Ações)"
    elif category == "Renda Fixa" and "renda fixa" not in low:
        product = f"{name} (Fundo Renda Fixa)"
    else:
        product = name

    notes = payload.notes.strip()
    if cnpj:
        notes = f"{notes} | CNPJ: {cnpj}".strip(" |")
    return product, "Fundo", notes


class AssetValidationService:
    """Service enforcing strict per-type validation before registering assets."""

    def __init__(
        self,
        market_service: MarketService | None = None,
        transaction_service: TransactionService | None = None,
    ) -> None:
        """Initialize validation service with market and transaction services.

        Args:
            market_service: Market quote lookup service for online ticker verification.
            transaction_service: Transaction service used to persist validated entries.
        """
        self._market_service = market_service or MarketService()
        self._tx_service = transaction_service or TransactionService()

    async def register_validated_asset(
        self,
        payload: AssetRegistrationPayload,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        """Validate an asset according to its type and create its ledger transaction.

        Args:
            payload: Structured asset registration payload.
            http_client: Optional ``httpx.AsyncClient`` for online ticker verification.

        Returns:
            Dictionary with the created transaction and resolved canonical asset metadata.

        Raises:
            ValidationError: If the ticker does not exist online or structured fields are invalid.
        """
        kind = payload.asset_kind.strip()

        if kind in MARKET_ASSET_KINDS:
            sym = payload.symbol.strip().upper()
            if not sym:
                raise ValidationError("Informe e valide um ticker existente antes de cadastrar")
            lookup = await self._market_service.lookup_quote(sym, kind, http_client=http_client)
            if not lookup.get("found"):
                raise ValidationError(
                    f"Ticker '{sym}' não encontrado ou sem conexão online. "
                    "Cadastre apenas ativos existentes."
                )
            resolved_sym = str(lookup["symbol"])
            resolved_name = str(lookup.get("name") or resolved_sym)
            product = (
                f"{resolved_sym} - {resolved_name}"
                if resolved_name.upper() != resolved_sym
                else resolved_sym
            )
            asset_type = kind
            notes = f"{payload.notes.strip()} | Ticker validado: {lookup['yahoo_symbol']}".strip(
                " |"
            )
        elif kind == "Renda Fixa":
            product, asset_type, notes = _validate_fixed_income(payload)
        elif kind == "Tesouro Direto":
            product, asset_type, notes = _validate_treasury(payload)
        elif kind == "Moeda":
            product, asset_type, notes = _validate_currency(payload)
        elif kind == "Fundo":
            product, asset_type, notes = _validate_fund(payload)
        else:
            raise ValidationError(f"Tipo de ativo não suportado: '{kind}'")

        tx_payload = TransactionPayload(
            date=payload.date,
            product=product,
            asset_type=asset_type,
            operation=payload.operation,
            institution=payload.institution,
            unit_price=payload.unit_price,
            quantity=payload.quantity,
            cost=payload.cost,
            total_value=round(payload.quantity * payload.unit_price, 2),
            notes=notes,
        )
        created = await anyio.to_thread.run_sync(self._tx_service.create_transaction, tx_payload)
        return {
            "id": created["id"],
            "product": product,
            "asset_type": asset_type,
            "status": "registered",
        }
