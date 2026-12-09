"""Bounded in-memory ephemeral portfolio sandbox for Guest Mode sessions."""

from __future__ import annotations

import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

from .config import DEFAULT_TARGETS

MAX_GUEST_SESSIONS = 200
GUEST_SESSION_TTL_SECONDS = 30 * 60

DUMMY_GUEST_TRANSACTIONS: tuple[dict[str, Any], ...] = (
    {
        "date": "2025-01-10",
        "product": "CDB Banco Inter (115% do CDI)",
        "asset_type": "Renda Fixa Pós-Fixada",
        "operation": "Aplicação",
        "institution": "Banco Inter",
        "connection": "",
        "unit_price": 1000.0,
        "quantity": 18.0,
        "cost": 0.0,
        "exchange_rate": 0.0,
        "total_value": 18000.0,
        "source_order": 1,
        "notes": "Reserva de oportunidade",
        "fingerprint": "guest-fp-1",
    },
    {
        "date": "2025-02-05",
        "product": "Tesouro IPCA+ 2035",
        "asset_type": "Tesouro Direto",
        "operation": "Aplicação",
        "institution": "Nubank",
        "connection": "",
        "unit_price": 2100.0,
        "quantity": 6.0,
        "cost": 0.0,
        "exchange_rate": 0.0,
        "total_value": 12600.0,
        "source_order": 2,
        "notes": "Aposentadoria",
        "fingerprint": "guest-fp-2",
    },
    {
        "date": "2025-03-12",
        "product": "PETR4 - PETROBRAS PN",
        "asset_type": "Ação",
        "operation": "Aplicação",
        "institution": "Banco Inter",
        "connection": "",
        "unit_price": 35.5,
        "quantity": 200.0,
        "cost": 0.0,
        "exchange_rate": 0.0,
        "total_value": 7100.0,
        "source_order": 3,
        "notes": "",
        "fingerprint": "guest-fp-3",
    },
    {
        "date": "2025-04-18",
        "product": "HGLG11 - CSHG LOGISTICA FII",
        "asset_type": "FII",
        "operation": "Aplicação",
        "institution": "Nubank",
        "connection": "",
        "unit_price": 158.0,
        "quantity": 45.0,
        "cost": 0.0,
        "exchange_rate": 0.0,
        "total_value": 7110.0,
        "source_order": 4,
        "notes": "",
        "fingerprint": "guest-fp-4",
    },
    {
        "date": "2025-05-20",
        "product": "IVVB11 - ISHARES S&P 500",
        "asset_type": "BDR",
        "operation": "Aplicação",
        "institution": "Banco Inter",
        "connection": "",
        "unit_price": 340.0,
        "quantity": 25.0,
        "cost": 0.0,
        "exchange_rate": 0.0,
        "total_value": 8500.0,
        "source_order": 5,
        "notes": "Exposição dólar / EUA",
        "fingerprint": "guest-fp-5",
    },
    {
        "date": "2025-06-15",
        "product": "Bitcoin",
        "asset_type": "Criptomoeda",
        "operation": "Aplicação",
        "institution": "Binance",
        "connection": "",
        "unit_price": 320000.0,
        "quantity": 0.03,
        "cost": 0.0,
        "exchange_rate": 0.0,
        "total_value": 9600.0,
        "source_order": 6,
        "notes": "Alocação cripto",
        "fingerprint": "guest-fp-6",
    },
    {
        "date": "2025-08-10",
        "product": "CDB XP (14,2% a.a.)",
        "asset_type": "Renda Fixa Pré Fixada",
        "operation": "Aplicação",
        "institution": "XP Investimentos",
        "connection": "",
        "unit_price": 1000.0,
        "quantity": 8.0,
        "cost": 0.0,
        "exchange_rate": 0.0,
        "total_value": 8000.0,
        "source_order": 7,
        "notes": "",
        "fingerprint": "guest-fp-7",
    },
    {
        "date": "2025-09-15",
        "product": "HGLG11 - CSHG LOGISTICA FII",
        "asset_type": "FII",
        "operation": "Dividendo",
        "institution": "Nubank",
        "connection": "",
        "unit_price": 1.10,
        "quantity": 45.0,
        "cost": 0.0,
        "exchange_rate": 0.0,
        "total_value": 49.50,
        "source_order": 8,
        "notes": "Provento mensal",
        "fingerprint": "guest-fp-8",
    },
    {
        "date": "2025-10-20",
        "product": "Dólar Americano",
        "asset_type": "Moeda",
        "operation": "Aplicação",
        "institution": "Nomad",
        "connection": "",
        "unit_price": 5.55,
        "quantity": 1000.0,
        "cost": 0.0,
        "exchange_rate": 0.0,
        "total_value": 5550.0,
        "source_order": 9,
        "notes": "Reserva em dólar",
        "fingerprint": "guest-fp-9",
    },
)

DUMMY_GUEST_PRICES: dict[str, dict[str, Any]] = {
    "PETR4 - PETROBRAS PN": {
        "product": "PETR4 - PETROBRAS PN",
        "price": 39.20,
        "source": "market",
        "updated_at": "2026-12-08T12:00:00Z",
    },
    "HGLG11 - CSHG LOGISTICA FII": {
        "product": "HGLG11 - CSHG LOGISTICA FII",
        "price": 164.50,
        "source": "market",
        "updated_at": "2026-12-08T12:00:00Z",
    },
    "IVVB11 - ISHARES S&P 500": {
        "product": "IVVB11 - ISHARES S&P 500",
        "price": 388.00,
        "source": "market",
        "updated_at": "2026-12-08T12:00:00Z",
    },
    "Bitcoin": {
        "product": "Bitcoin",
        "price": 465000.00,
        "source": "market",
        "updated_at": "2026-12-08T12:00:00Z",
    },
}


@dataclass
class GuestSandbox:
    """In-memory portfolio state for a single ephemeral guest session."""

    guest_id: str
    last_accessed: float = field(default_factory=time.time)
    next_tx_id: int = 1
    transactions: list[dict[str, Any]] = field(default_factory=list)
    price_overrides: dict[str, dict[str, Any]] = field(default_factory=dict)
    allocation_targets: dict[str, float] = field(default_factory=dict)


_sandboxes: OrderedDict[str, GuestSandbox] = OrderedDict()


def _prune_expired() -> None:
    now = time.time()
    expired = [
        gid
        for gid, box in _sandboxes.items()
        if (now - box.last_accessed) > GUEST_SESSION_TTL_SECONDS
    ]
    for gid in expired:
        _sandboxes.pop(gid, None)
    while len(_sandboxes) > MAX_GUEST_SESSIONS:
        _sandboxes.popitem(last=False)


def _new_seeded_sandbox(guest_id: str) -> GuestSandbox:
    box = GuestSandbox(
        guest_id=guest_id,
        price_overrides={k: dict(v) for k, v in DUMMY_GUEST_PRICES.items()},
        allocation_targets=dict(DEFAULT_TARGETS),
    )
    for idx, rec in enumerate(DUMMY_GUEST_TRANSACTIONS, start=1):
        row = dict(rec)
        row["id"] = idx
        row["created_at"] = "2026-01-01T00:00:00Z"
        box.transactions.append(row)
    box.next_tx_id = len(DUMMY_GUEST_TRANSACTIONS) + 1
    return box


def create_guest_sandbox() -> GuestSandbox:
    """Create and register a freshly seeded ephemeral guest sandbox.

    Returns:
        New ``GuestSandbox`` instance.
    """
    _prune_expired()
    guest_id = secrets.token_urlsafe(16)
    box = _new_seeded_sandbox(guest_id)
    _sandboxes[guest_id] = box
    _prune_expired()
    return box


def get_guest_sandbox(guest_id: str) -> GuestSandbox:
    """Fetch an existing guest sandbox or re-seed one if expired/evicted.

    Args:
        guest_id: Ephemeral guest identifier from the session cookie.

    Returns:
        Active ``GuestSandbox`` instance.
    """
    _prune_expired()
    box = _sandboxes.get(guest_id)
    if box is None:
        box = _new_seeded_sandbox(guest_id)
        _sandboxes[guest_id] = box
    else:
        box.last_accessed = time.time()
        _sandboxes.move_to_end(guest_id)
    return box


def delete_guest_sandbox(guest_id: str) -> None:
    """Delete an ephemeral guest sandbox on logout.

    Args:
        guest_id: Ephemeral guest identifier.
    """
    _sandboxes.pop(guest_id, None)


def clear_all_guest_sandboxes() -> None:
    """Clear all in-memory guest sandboxes (used in tests)."""
    _sandboxes.clear()
