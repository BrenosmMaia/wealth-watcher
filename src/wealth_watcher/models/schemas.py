"""Pydantic DTO schemas for HTTP API payloads."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

MAX_MONETARY_VALUE = 1e12


class TransactionPayload(BaseModel):
    """Request body schema for creating or updating a portfolio transaction."""

    date: str = Field(..., min_length=1, max_length=32)
    product: str = Field(..., min_length=1, max_length=255)
    asset_type: str = Field(..., min_length=1, max_length=64)
    operation: str = Field(..., min_length=1, max_length=128)
    institution: str = Field(..., min_length=1, max_length=128)
    connection: str = Field(default="", max_length=64)
    unit_price: float = Field(default=0.0, ge=0, le=MAX_MONETARY_VALUE, allow_inf_nan=False)
    quantity: float = Field(default=0.0, ge=0, le=MAX_MONETARY_VALUE, allow_inf_nan=False)
    cost: float = Field(default=0.0, ge=0, le=MAX_MONETARY_VALUE, allow_inf_nan=False)
    exchange_rate: float = Field(default=0.0, ge=0, le=MAX_MONETARY_VALUE, allow_inf_nan=False)
    total_value: float | None = Field(
        default=None, ge=0, le=MAX_MONETARY_VALUE, allow_inf_nan=False
    )
    notes: str = Field(default="", max_length=1000)


class PriceOverridePayload(BaseModel):
    """Request body schema for setting a manual asset unit price."""

    product: str = Field(..., min_length=1, max_length=255)
    price: float = Field(..., gt=0, le=MAX_MONETARY_VALUE, allow_inf_nan=False)


class RenameAssetPayload(BaseModel):
    """Request body schema for renaming a free-form (non-market) asset."""

    product: str = Field(..., min_length=1, max_length=255)
    new_name: str = Field(..., min_length=1, max_length=255)


class TargetItem(BaseModel):
    """Target allocation percentage for a single asset class."""

    asset_type: str = Field(..., min_length=1, max_length=64)
    target_pct: float = Field(..., ge=0, le=100, allow_inf_nan=False)


class TargetsPayload(BaseModel):
    """Request body schema containing all target asset class weights."""

    targets: list[TargetItem] = Field(..., max_length=100)


class RebalanceSimulatePayload(BaseModel):
    """Request body schema for simulating a smart rebalancing deposit."""

    new_deposit: float = Field(default=0.0, ge=0, le=MAX_MONETARY_VALUE, allow_inf_nan=False)


class SettingsPayload(BaseModel):
    """Request body schema for updating financial benchmark parameters."""

    cdi_annual: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    ipca_annual: float | None = Field(default=None, ge=-20, le=100, allow_inf_nan=False)
    usd_brl: float | None = Field(default=None, gt=0, le=1000, allow_inf_nan=False)


class AssetRegistrationPayload(BaseModel):
    """Structured request body for strictly validated asset registration."""

    asset_kind: str = Field(..., min_length=1, max_length=64)
    date: str = Field(..., min_length=1, max_length=32)
    institution: str = Field(..., min_length=1, max_length=128)
    operation: str = Field(default="Aplicação", min_length=1, max_length=128)
    quantity: float = Field(..., gt=0, le=MAX_MONETARY_VALUE, allow_inf_nan=False)
    unit_price: float = Field(..., gt=0, le=MAX_MONETARY_VALUE, allow_inf_nan=False)
    cost: float = Field(default=0.0, ge=0, le=MAX_MONETARY_VALUE, allow_inf_nan=False)
    notes: str = Field(default="", max_length=1000)

    # Market-traded (Ação, BDR, FII, ETF, Criptomoeda)
    symbol: str = Field(default="", max_length=32)

    # Fixed income (CDB, RDB, LCI, LCA, CRI, CRA, Debênture)
    fixed_instrument: str = Field(default="", max_length=32)
    fixed_indexer: str = Field(default="", max_length=16)
    fixed_rate: float | None = Field(default=None, allow_inf_nan=False)
    fixed_issuer: str = Field(default="", max_length=128)
    maturity_date: str = Field(default="", max_length=32)

    # Brazilian Treasury (Tesouro Direto)
    treasury_bond: str = Field(default="", max_length=64)
    maturity_year: int | None = None

    # Currency (Moeda)
    currency_code: str = Field(default="", max_length=16)

    # Investment fund (Fundo)
    fund_category: str = Field(default="", max_length=64)
    fund_name: str = Field(default="", max_length=200)
    fund_cnpj: str = Field(default="", max_length=32)


class VaultMaterialPayload(BaseModel):
    """Shared client-derived v2 vault key material submitted at setup, upgrade, or reset."""

    auth_key: str = Field(..., min_length=32, max_length=128)
    kdf_salt: str = Field(..., min_length=16, max_length=64)
    kdf_params: dict[str, Any]
    encrypted_dek: str = Field(..., min_length=32, max_length=256)
    key_check: str = Field(..., min_length=64, max_length=64)


class PreloginPayload(BaseModel):
    """Request body schema for fetching a user's KDF parameters before login."""

    email: str = Field(..., min_length=3, max_length=254)


class RegisterPayload(VaultMaterialPayload):
    """Request body schema for creating an email account with client-derived v2 vault keys."""

    email: str = Field(..., min_length=3, max_length=254)
    name: str = Field(default="", max_length=120)
    invite_code: str = Field(default="", max_length=32)


class LoginPayload(BaseModel):
    """Request body schema for email authentication (v2 ``auth_key`` or legacy v1 password)."""

    email: str = Field(..., min_length=3, max_length=254)
    auth_key: str | None = Field(default=None, min_length=32, max_length=128)
    legacy_password: str | None = Field(default=None, min_length=1, max_length=128)


class VaultUnlockPayload(BaseModel):
    """Request body schema for unlocking an active session's encrypted vault."""

    auth_key: str | None = Field(default=None, min_length=32, max_length=128)
    legacy_secret: str | None = Field(default=None, min_length=1, max_length=128)


class VaultUpgradePayload(VaultMaterialPayload):
    """Request body schema for upgrading a legacy v1 vault to client-derived v2."""


class VaultResetPayload(VaultMaterialPayload):
    """Request body schema for wiping and re-initializing a Google user's encrypted vault."""

    confirm: str = Field(..., min_length=1, max_length=16)


class GoogleCompletePayload(VaultMaterialPayload):
    """Request body schema for completing first-time Google OAuth v2 vault setup."""

    invite_code: str = Field(default="", max_length=32)


class InviteCreatePayload(BaseModel):
    """Request body schema for admin creation of a new XXX-XXX invite code."""

    max_uses: int = Field(default=1, ge=1, le=100)
    note: str = Field(default="", max_length=120)


class SimulatorItemPayload(BaseModel):
    """Single asset configuration for historical return simulation."""

    id: str = Field(..., min_length=1, max_length=64)
    asset_kind: str = Field(..., min_length=1, max_length=32)
    purchase_date: str = Field(..., min_length=10, max_length=10)
    invested_amount: float = Field(default=1000.0, gt=0, le=MAX_MONETARY_VALUE, allow_inf_nan=False)
    monthly_contribution: float = Field(
        default=0.0, ge=0, le=MAX_MONETARY_VALUE, allow_inf_nan=False
    )
    symbol: str = Field(default="", max_length=32)
    currency_code: str = Field(default="", max_length=16)
    custom_initial_price: float | None = Field(
        default=None, gt=0, le=MAX_MONETARY_VALUE, allow_inf_nan=False
    )
    fixed_instrument: str = Field(default="", max_length=32)
    fixed_indexer: str = Field(default="", max_length=16)
    fixed_rate: float | None = Field(default=None, ge=0, le=1000, allow_inf_nan=False)
    treasury_bond: str = Field(default="", max_length=64)
    label: str = Field(default="", max_length=120)


class SimulatorRequestPayload(BaseModel):
    """Request body schema for simulating one or more historical asset returns."""

    items: list[SimulatorItemPayload] = Field(..., min_length=1, max_length=15)
    include_cdi: bool = Field(default=False)
    include_ibov: bool = Field(default=False)


class PortfolioAllocationPayload(BaseModel):
    """Single asset allocation weight for simplified portfolio simulation."""

    id: str = Field(..., min_length=1, max_length=64)
    asset_kind: str = Field(..., min_length=1, max_length=32)
    weight_pct: float = Field(..., gt=0, le=100, allow_inf_nan=False)
    symbol: str = Field(default="", max_length=32)
    currency_code: str = Field(default="", max_length=16)
    fixed_instrument: str = Field(default="", max_length=32)
    fixed_indexer: str = Field(default="", max_length=16)
    fixed_rate: float | None = Field(default=None, ge=0, le=1000, allow_inf_nan=False)
    treasury_bond: str = Field(default="", max_length=64)
    label: str = Field(default="", max_length=120)


class PortfolioTransactionPayload(BaseModel):
    """Single dated Buy/Sell entry for complete spreadsheet-style portfolio simulation."""

    id: str = Field(..., min_length=1, max_length=64)
    date: str = Field(..., min_length=10, max_length=10)
    operation: str = Field(default="Compra", min_length=1, max_length=16)
    amount: float = Field(..., gt=0, le=MAX_MONETARY_VALUE, allow_inf_nan=False)
    asset_kind: str = Field(..., min_length=1, max_length=32)
    symbol: str = Field(default="", max_length=32)
    currency_code: str = Field(default="", max_length=16)
    fixed_instrument: str = Field(default="", max_length=32)
    fixed_indexer: str = Field(default="", max_length=16)
    fixed_rate: float | None = Field(default=None, ge=0, le=1000, allow_inf_nan=False)
    treasury_bond: str = Field(default="", max_length=64)
    label: str = Field(default="", max_length=120)


class PortfolioSimulationRequestPayload(BaseModel):
    """Request body schema for simulating a full multi-asset portfolio."""

    mode: str = Field(default="simplified", min_length=1, max_length=16)
    start_date: str | None = Field(default=None, min_length=10, max_length=10)
    initial_amount: float = Field(default=10000.0, gt=0, le=MAX_MONETARY_VALUE, allow_inf_nan=False)
    monthly_contribution: float = Field(
        default=0.0, ge=0, le=MAX_MONETARY_VALUE, allow_inf_nan=False
    )
    allocations: list[PortfolioAllocationPayload] = Field(default_factory=list, max_length=25)
    transactions: list[PortfolioTransactionPayload] = Field(default_factory=list, max_length=200)
    include_cdi: bool = Field(default=False)
    include_ibov: bool = Field(default=False)
