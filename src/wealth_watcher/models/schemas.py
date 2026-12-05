"""Pydantic DTO schemas for HTTP API payloads."""

from __future__ import annotations

from pydantic import BaseModel, Field


class TransactionPayload(BaseModel):
    """Request body schema for creating or updating a portfolio transaction."""

    date: str
    product: str = Field(..., min_length=1)
    asset_type: str = Field(..., min_length=1)
    operation: str = Field(..., min_length=1)
    institution: str = Field(..., min_length=1)
    connection: str = ""
    unit_price: float = 0.0
    quantity: float = 0.0
    cost: float = 0.0
    exchange_rate: float = 0.0
    total_value: float | None = None
    notes: str = ""


class PriceOverridePayload(BaseModel):
    """Request body schema for setting a manual asset unit price."""

    product: str
    price: float = Field(..., gt=0)


class TargetItem(BaseModel):
    """Target allocation percentage for a single asset class."""

    asset_type: str
    target_pct: float = Field(..., ge=0, le=100)


class TargetsPayload(BaseModel):
    """Request body schema containing all target asset class weights."""

    targets: list[TargetItem]


class RebalanceSimulatePayload(BaseModel):
    """Request body schema for simulating a smart rebalancing deposit."""

    new_deposit: float = Field(default=0.0, ge=0)


class SettingsPayload(BaseModel):
    """Request body schema for updating financial benchmark parameters."""

    cdi_annual: float | None = None
    ipca_annual: float | None = None
    usd_brl: float | None = None


class AssetRegistrationPayload(BaseModel):
    """Structured request body for strictly validated asset registration."""

    asset_kind: str = Field(..., min_length=1)
    date: str
    institution: str = Field(..., min_length=1)
    operation: str = "Aplicação"
    quantity: float = Field(..., gt=0)
    unit_price: float = Field(..., gt=0)
    cost: float = Field(default=0.0, ge=0)
    notes: str = ""

    # Market-traded (Ação, BDR, FII, ETF, Criptomoeda)
    symbol: str = ""

    # Fixed income (CDB, RDB, LCI, LCA, CRI, CRA, Debênture)
    fixed_instrument: str = ""
    fixed_indexer: str = ""
    fixed_rate: float | None = None
    fixed_issuer: str = ""
    maturity_date: str = ""

    # Brazilian Treasury (Tesouro Direto)
    treasury_bond: str = ""
    maturity_year: int | None = None

    # Currency (Moeda)
    currency_code: str = ""

    # Investment fund (Fundo)
    fund_category: str = ""
    fund_name: str = ""
    fund_cnpj: str = ""
