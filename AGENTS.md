# AGENTS.md

Guidance for AI coding agents working in the **Wealth Watcher** repository.

## Project Overview

**Wealth Watcher** is a full-stack Brazilian investment portfolio tracker built around Kinvo `.xlsx` statement imports:

- **Backend**: Python 3.12+, FastAPI, PostgreSQL 16 (SQLAlchemy 2.0 Core + `psycopg` v3 + Alembic), `openpyxl`, `httpx`, managed with **`uv`** (`src/` layout).
- **Frontend**: JavaScript (ES modules + React 18 + Vite 6 + Recharts + Lucide, **no TypeScript**), built into `web/dist` and served by FastAPI in production.
- **Language convention**: Code, identifiers, docstrings, and tests are written in **English**; user-facing UI labels and API error messages are in **Brazilian Portuguese (`pt-BR`)**.

## Repository Layout

```text
wealth_watcher/
├── src/wealth_watcher/
│   ├── main.py              # FastAPI app factory, lifespan auto-seeding, SPA static serving
│   ├── controllers/         # Presentation / HTTP layer (thin APIRouters only)
│   ├── services/            # Business logic layer (financial engine, Kinvo parser, quotes)
│   ├── repositories/        # Data access layer (all SQLite queries live here)
│   ├── models/              # Domain dataclasses/exceptions (domain.py) & Pydantic DTOs (schemas.py)
│   └── core/                # Paths/constants (config.py) & SQLite bootstrap (database.py)
├── tests/
│   ├── conftest.py          # Shared SQLite fixtures, xlsx factory, socketless AsgiClient
│   ├── unit/                # Isolated unit tests (@pytest.mark.unit) — must hit 100% coverage alone
│   ├── integration/         # Multi-layer SQLite + real Kinvo xlsx workflows (@pytest.mark.integration)
│   └── e2e/                 # Full ASGI stack journeys (@pytest.mark.e2e)
├── web/                     # React + Vite frontend & Biome config (web/biome.json)
├── kinvo--extrato-*.xlsx    # Default Kinvo portfolio statement auto-seeded when DB is empty
├── Dockerfile               # Multi-stage build (node:22-alpine + python:3.12-slim with uv)
├── docker-compose.yml       # Local container run with persistent volume `wealth_watcher_data`
├── Makefile                 # Unified local, quality, test, and Docker entrypoints
└── pyproject.toml           # Single source of truth for uv, Ruff, ty, pytest-cov, import-linter
```

## Architecture Rules (Enforced by `import-linter`)

The backend is a **Traditional 3-Tier Layered Monolith (MVC)** with strict top-down dependencies:

```text
controllers ──► services ──► repositories ──► core / models
```

All four contracts in `[tool.importlinter]` inside `pyproject.toml` **must stay green** (`uv run lint-imports`):

1. **Strict layer order**: `wealth_watcher.controllers` → `wealth_watcher.services` → `wealth_watcher.repositories` → `wealth_watcher.models` → `wealth_watcher.core`. No upward imports.
2. **No controller bypass**: `controllers` must never directly import `repositories` or `core.database`.
3. **No raw SQL in services**: `services` must never directly import `sqlalchemy`, `psycopg`, `sqlite3`, or `core.database`.
4. **Framework-agnostic domain**: `services` and `repositories` must never import `fastapi` or `starlette` (even transitively). Raise `ResourceNotFoundError` / `ValidationError` from `wealth_watcher.models.domain` in services and translate them to `HTTPException` in controllers.

## Financial Engine Invariants (Do Not Break)

- **Intra-day replay order**: Within a given date and product, process `split` first; process `sell` before `buy` when an existing open position covers the sell (handles same-day fixed-income maturity + reinvestment), otherwise `buy` before `sell` (day-trade); process `dividend` last.
- **Cost basis & lots**: Track Brazilian weighted average cost (`Preço Médio`) for realized/unrealized P&L and FIFO `Lot` entries for per-lot fixed-income / Tesouro Direto accrual start dates.
- **Splits (`Desdobramento X para Y`)**: Multiply quantity by `Y / X`, divide `last_tx_price` and lot `unit_cost` by `Y / X`, and preserve total `cost_basis` so fallback prices never falsely multiply equity.
- **Price override precedence**: `MarketService.sync_market_prices()` must **never** overwrite an existing `price_overrides` row with `source == "manual"`.
- **Institution normalization**: Always pass institution inputs through `normalize_institution()` (`INSTITUTION_MAP` in `core/config.py`).
- **Database URL**: Always resolve via `get_database_url()` (`DATABASE_URL` or `WEALTH_WATCHER_DATABASE_URL` env var, normalized to `postgresql+psycopg://`), never hardcode connection strings.

## Tooling & Code Style

### Python (`src/` and `tests/`)
- **Package manager**: Always use **`uv`** (`uv sync`, `uv run ...`). Never use `pip` directly. Keep `uv.lock` in sync with `pyproject.toml` so Docker's `uv sync --frozen --no-dev` succeeds.
- **Linter & Formatter**: **Ruff** (`line-length = 100`, Python 3.12 target, 28 enabled rule families).
- **Docstrings**: **Google-style docstrings** (`[tool.ruff.lint.pydocstyle] convention = "google"`) are mandatory on all modules, classes, and public functions.
- **Type checker**: **`ty==1.2.0`** (`uv run ty check src tests`) — zero errors and zero warnings allowed. Use `Generator` / `AsyncGenerator` for `@contextmanager` / `@asynccontextmanager`, and `Annotated[T, Query(...)]` in FastAPI routes.

### Frontend (`web/`)
- **Stack**: Plain JavaScript (`.js`/`.jsx`) + CSS (`web/src/styles.css`). Do not introduce TypeScript unless requested.
- **Linter & Formatter**: **Biome 2.6** (`web/biome.json`, `lineWidth: 100`, single quotes in JS, double quotes in JSX, React & a11y rules).
- Always associate `<label htmlFor="...">` with `<input id="...">`, specify explicit `type="button"` on non-submit buttons, and wrap async loaders used in `useEffect` with `useCallback`.

## Testing Requirements

- **100% line coverage is mandatory** (`fail_under = 100` in `pyproject.toml` for `wealth_watcher`).
- **Unit tests alone (`make test-unit`) must maintain 100% coverage** of `src/wealth_watcher/`.
- Add/update tests in the appropriate pyramid tier:
  - `tests/unit/` (`@pytest.mark.unit`): isolated layer & branch coverage.
  - `tests/integration/` (`@pytest.mark.integration`): real SQLite + real Kinvo `.xlsx` multi-layer flows.
  - `tests/e2e/` (`@pytest.mark.e2e`): full ASGI HTTP journeys using `AsgiClient` + `inline_threadpool` from `tests/conftest.py` (works reliably even in socket-restricted sandboxes).
- Never mutate the developer's local `wealth_watcher` database in tests; always use the `isolated_db` or `seeded_db` fixtures (which run against `wealth_watcher_test`).

## Common Commands

```bash
make install   # install Python (uv) + web (npm) dependencies
make format    # auto-format Python (Ruff) + web (Biome)
make ci        # run every CI quality gate locally (lint, arch, types, 100% coverage, web build)
```

For run, dev server, per-tier tests, security scans, and Docker targets, see `make help` or the `Makefile`.

## Definition of Done

Before concluding any task, verify:

1. `make ci` passes cleanly (Ruff, `import-linter` contracts `KEPT`, `ty` with 0 diagnostics, unit-only **and** full pytest runs at **100.00% coverage**, Biome, Vite build).
2. If dependencies in `pyproject.toml` changed: `uv.lock` is updated to match.
