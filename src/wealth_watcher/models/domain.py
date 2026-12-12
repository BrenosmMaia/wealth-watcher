"""Core domain entities and service-layer exceptions."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any


class DomainError(Exception):
    """Base exception raised by business services."""


class ResourceNotFoundError(DomainError):
    """Raised when a requested domain resource does not exist."""


class AuthenticationError(DomainError):
    """Raised when user authentication or vault decryption fails."""


class AuthorizationError(DomainError):
    """Raised when an authenticated user lacks permission for an action."""


class VaultIntegrityError(DomainError):
    """Raised when ciphertext authentication, row binding, or vault manifest MAC fails."""


class RateLimitError(DomainError):
    """Raised when an account or vault operation exceeds its sliding-window rate limit."""


class ValidationError(DomainError):
    """Raised when input violates domain validation rules."""

    def __init__(self, message: str, *, errors: list[dict[str, Any]] | None = None) -> None:
        """Initialize validation error with optional structured field/row details.

        Args:
            message: Human-readable validation summary.
            errors: Optional list of structured error dictionaries.
        """
        super().__init__(message)
        self.errors = errors


@dataclass
class Lot:
    """Single purchase lot tracked in FIFO order for fixed-income accrual."""

    date: date
    quantity: float
    unit_cost: float
    total_cost: float


@dataclass
class AssetState:
    """Running position state accumulated while replaying asset transactions."""

    product: str
    asset_type: str
    institution: str
    quantity: float = 0.0
    cost_basis: float = 0.0
    total_bought: float = 0.0
    total_sold: float = 0.0
    total_costs: float = 0.0
    realized_pnl: float = 0.0
    dividends_received: float = 0.0
    last_tx_price: float = 0.0
    last_tx_date: str = ""
    first_tx_date: str = ""
    tx_count: int = 0
    lots: list[Lot] = field(default_factory=list)
    realized_events: list[dict[str, Any]] = field(default_factory=list)
    dividend_events: list[dict[str, Any]] = field(default_factory=list)
