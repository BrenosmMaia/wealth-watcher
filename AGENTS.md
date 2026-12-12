# AGENTS.md

Developer, contributor, and AI coding agent guide for **Wealth Watcher**.

## Project Overview

**Wealth Watcher** is a full-stack Brazilian investment portfolio tracker with client-derived encrypted PostgreSQL vaults (Zero-Knowledge at Rest):

- **Backend**: Python 3.12+, FastAPI, PostgreSQL 16 (SQLAlchemy 2.0 Core + `psycopg` v3 + Alembic), `cryptography` (`AES-256-GCM`), `argon2-cffi` (`Argon2id`), `openpyxl`, `httpx`, managed with **`uv`** (`src/` layout).
- **Frontend**: JavaScript (ES modules + React 18 + Vite 6 + Recharts + Lucide, **no TypeScript**), built into `web/dist` and served by FastAPI in production.
- **Language convention**: Code, identifiers, docstrings, and tests are written in **English**; user-facing UI labels and API error messages are in **Brazilian Portuguese (`pt-BR`)**.

## Repository Layout

```text
wealth_watcher/
├── src/wealth_watcher/
│   ├── main.py              # FastAPI app factory, SecurityMiddleware, rate limits, SPA serving
│   ├── controllers/         # Presentation / HTTP layer (thin APIRouters only)
│   ├── services/            # Business logic (financial engine, portfolio_math, importer, auth, quotes)
│   ├── repositories/        # Data access layer (encrypted PostgreSQL vault & guest sandbox routing)
│   ├── models/              # Domain dataclasses/exceptions (domain.py) & Pydantic DTOs (schemas.py)
│   └── core/                # Config, crypto, contextvars session, guest sandbox, rate limit, DB engine
├── migrations/              # Alembic schema migrations (0001_initial_schema, 0002_auth_and_encrypted_vault, 0003_vault_v2_zero_knowledge, 0004_access_metadata)
├── tests/
│   ├── conftest.py          # Shared PostgreSQL test fixtures, xlsx factory, socketless AsgiClient
│   ├── unit/                # Isolated unit tests (@pytest.mark.unit) — must hit 100% coverage alone
│   ├── integration/         # Multi-layer PostgreSQL + spreadsheet workflows (@pytest.mark.integration)
│   └── e2e/                 # Full ASGI stack journeys (@pytest.mark.e2e)
├── web/                     # React + Vite frontend & Biome config (web/biome.json)
├── alembic.ini              # Alembic configuration (resolves URL via get_database_url())
├── .env.example             # Environment variable template for local & production deploys
├── Dockerfile               # Multi-stage build (node:22-alpine + python:3.12-slim with uv)
├── docker-compose.yml       # Hardened PostgreSQL 16 + Wealth Watcher container stack
├── Makefile                 # Unified local, DB, quality, test, and Docker entrypoints
└── pyproject.toml           # Single source of truth for uv, Ruff, ty, pytest-cov, import-linter
```

## Architecture Rules (Enforced by `import-linter`)

The backend is a **Traditional 3-Tier Layered Monolith (MVC)** with strict top-down dependencies:

```text
controllers ──► services ──► repositories ──► models ──► core
```

All four contracts in `[tool.importlinter]` inside `pyproject.toml` **must stay green** (`uv run lint-imports`):

1. **Strict layer order**: `wealth_watcher.controllers` → `wealth_watcher.services` → `wealth_watcher.repositories` → `wealth_watcher.models` → `wealth_watcher.core`. No upward imports.
2. **No controller bypass**: `controllers` must never directly import `repositories` or `core.database`.
3. **No raw DB access in services**: `services` must never directly import `sqlalchemy`, `psycopg`, `sqlite3`, or `core.database`.
4. **Framework-agnostic domain**: `services` and `repositories` must never import `fastapi` or `starlette` (even transitively). Raise `DomainError` subclasses (`ResourceNotFoundError`, `ValidationError`, `AuthenticationError`, `AuthorizationError`) in services and translate them to `HTTPException` in controllers.

## Financial Engine & Security Invariants (Do Not Break)

- **Intra-day replay order**: Within a given date and product, process `split` first; process `sell` before `buy` when an existing open position covers the sell (handles same-day fixed-income maturity + reinvestment), otherwise `buy` before `sell` (day-trade); process `dividend` last.
- **Cost basis & lots**: Track Brazilian weighted average cost (`Preço Médio`) for realized/unrealized P&L and FIFO `Lot` entries for per-lot fixed-income / Tesouro Direto accrual start dates.
- **Splits (`Desdobramento X para Y`)**: Multiply quantity by `Y / X`, divide `last_tx_price` and lot `unit_cost` by `Y / X`, and preserve total `cost_basis` so fallback prices never falsely multiply equity.
- **Price override precedence**: `MarketService.sync_market_prices()` must **never** overwrite an existing `user_price_overrides` entry with `source == "manual"`.
- **Encrypted vault isolation (v2 — Zero-Knowledge at Rest)**: Never store plaintext passwords, `KEK`, `DEK`, or portfolio data in PostgreSQL, cookies, or `localStorage`; derive domain-separated subkeys (`VaultKeys`: `enc`, `idx`, `manifest`) from the per-request `X-Vault-Key` DEK, bind every ciphertext with `vault_aad(purpose, user_id, key)` (`ww:v2:{purpose}:{user_id}:{key}`), and guard all vault reads/writes with `verify_vault_manifest()` / `update_vault_manifest()`. Guest sessions must stay strictly inside the in-memory `GuestSandbox`.
- **Institution normalization**: Always pass institution inputs through `normalize_institution()` (`INSTITUTION_MAP` in `core/config.py`).
- **Database URL**: Always resolve via `get_database_url()` (`DATABASE_URL` or `WEALTH_WATCHER_DATABASE_URL` env var, normalized to `postgresql+psycopg://`), never hardcode connection strings.

## Local Development Setup

```bash
cp .env.example .env   # optional: customize admin email, session secret, Google OAuth
make install           # install Python (uv) + web (npm) dependencies
make db-up             # start local PostgreSQL 16 container & create wealth_watcher_test
make db-upgrade        # apply Alembic migrations
make invite-new        # generate a XXX-XXX invite code (or set WEALTH_WATCHER_ADMIN_EMAIL)
make build             # build web/dist
make run               # start FastAPI on http://localhost:8000
```

For frontend hot reload, run `make run` in one terminal and `make dev-web` (`http://localhost:5173`) in another.

## Tooling & Code Style

### Python (`src/`, `migrations/`, and `tests/`)
- **Package manager**: Always use **`uv`** (`uv sync`, `uv run ...`). Never use `pip` directly. Keep `uv.lock` in sync with `pyproject.toml` so Docker's `uv sync --frozen --no-dev` succeeds.
- **Linter & Formatter**: **Ruff** (`line-length = 100`, Python 3.12 target, 32 enabled rule families including `G`, `LOG`, `FAST`, and `DOC` via `explicit-preview-rules`).
- **Docstrings**: **Google-style docstrings** (`[tool.ruff.lint.pydocstyle] convention = "google"`) are mandatory on all modules, classes, and public functions.
- **Type checker**: **`ty==1.2.0`** (`uv run ty check src tests`) — zero errors and zero warnings allowed. Use `Generator` / `AsyncGenerator` for `@contextmanager` / `@asynccontextmanager`, and `Annotated[T, Query(...)]` in FastAPI routes.

### Frontend (`web/`)
- **Stack**: Plain JavaScript (`.js`/`.jsx`) + CSS (`web/src/styles.css`). Do not introduce TypeScript unless requested.
- **Linter & Formatter**: **Biome 2.6** (`web/biome.json`, `lineWidth: 100`, single quotes in JS, double quotes in JSX, React & a11y rules) — keep **0 errors and 0 warnings**.
- Always associate `<label htmlFor="...">` with `<input id="...">`, specify explicit `type="button"` on non-submit buttons, and wrap async loaders used in `useEffect` with `useCallback`.

## Testing Requirements

- **100% line coverage is mandatory** (`fail_under = 100` in `pyproject.toml` for `wealth_watcher`).
- **Unit tests alone (`make test-unit`) must maintain 100% coverage** of `src/wealth_watcher/`.
- Add/update tests in the appropriate pyramid tier:
  - `tests/unit/` (`@pytest.mark.unit`): isolated layer & branch coverage.
  - `tests/integration/` (`@pytest.mark.integration`): multi-layer PostgreSQL + spreadsheet flows.
  - `tests/e2e/` (`@pytest.mark.e2e`): full ASGI HTTP journeys using `AsgiClient` + `inline_threadpool` from `tests/conftest.py`.
- Never mutate the developer's local `wealth_watcher` database in tests; always use the `isolated_db` or `seeded_db` fixtures (which run against `wealth_watcher_test`).

## Common Commands

```bash
make install     # install Python (uv) + web (npm) dependencies
make db-up       # start local PostgreSQL 16 + ensure wealth_watcher_test DB exists
make db-upgrade  # run Alembic migrations
make invite-new  # generate a new XXX-XXX invite code
make format      # auto-format Python (Ruff) + web (Biome)
make ci          # run every CI quality gate locally (lint, arch, types, 100% coverage, web build)
```

For all targets (per-tier tests, security scans, Docker), run `make help` or check [Makefile](Makefile).

## Definition of Done

Before concluding any task, verify:

1. `make ci` passes cleanly (Ruff, `import-linter` contracts `KEPT`, `ty` with 0 diagnostics, unit-only **and** full pytest runs at **100.00% coverage**, Biome with 0 errors/0 warnings, Vite build).
2. If dependencies or version in `pyproject.toml` changed: `uv.lock` is updated to match (`uv lock --check`).
3. If schema changed: Alembic migration added and verified (`upgrade` + `downgrade`).
