# Wealth Watcher

Full-stack Brazilian investment portfolio tracker built with a **Python API (FastAPI + SQLite)** following a **Traditional 3-Tier Layered Monolith (MVC)** architecture and a **JavaScript web interface (React + Vite + Recharts)**, pre-configured to import **Kinvo (.xlsx)** statements.

> **Language convention**: All source code, identifiers, tests, and developer docs are in **English**; user-facing UI labels and API error messages are in **Brazilian Portuguese (`pt-BR`)**.

## Features

- **Dashboard**: Total equity, cost basis, unrealized P&L, realized P&L, dividends, monthly wealth evolution, monthly deposits vs. withdrawals, hierarchical allocation by category/subcategory, and custody by institution.
- **Performance (Rentabilidade)**: Time-weighted monthly returns (Modified Dietz) compared against **CDI**, **IPCA**, **IBOVESPA (`^BVSP`)**, and **S&P 500 (`^GSPC`)**, with annualized CAGR, % of CDI, real return, annualized volatility, Sharpe ratio, Sortino ratio, max drawdown, beta vs. IBOVESPA, and a monthly returns table.
- **Portfolio Positions**: Search, cascading **Category › Subcategory** and institution filters, sorting, closed positions toggle, inline manual price overrides, and **Asset Detail Drawer** (average-price progression and full transaction history).
- **Financial Engine**:
  - Automatic per-lot (FIFO) accrual for post-fixed (% of CDI) and pre-fixed (% p.a.) fixed income.
  - Estimated valuation curves for Brazilian Treasury bonds (`Tesouro Prefixado LTN`, `Tesouro IPCA+`, `Tesouro Selic`).
  - Native handling of stock/BDR splits (e.g., `BSOX39` 1-to-3), redemptions with weighted average cost realized P&L, and dividends.
  - Hierarchical asset classification (`Renda Fixa › Prefixada / Pós-Fixada / Inflação (IPCA+)`, `Renda Variável › Criptomoedas / BDR / Ações / Fundos de Ações / FIIs`, `Fundos › Multimercado`, `Moedas`).
  - Online market quote sync (CoinGecko, Yahoo Finance B3, AwesomeAPI USD/BRL, BCB Selic/CDI).
- **Transactions Ledger**: Full CRUD, filters by date/class/operation/institution, and CSV export.
- **Rebalancing & Smart Deposit Simulator**: Target percentages per asset class with a deposit-only allocation simulator.
- **Kinvo Import & UX**: Drag-and-drop `.xlsx` upload with deduplication (merge or replace), Privacy Mode, and Dark/Light themes.

## Repository Structure & 3-Tier Architecture

The backend uses Python's `src/` layout with strict top-down dependencies (**`Controllers → Services → Repositories → Models / Core`**) enforced by `import-linter`:

```text
wealth_watcher/
├── src/wealth_watcher/
│   ├── main.py                # FastAPI app factory, lifespan auto-seeding, SPA static serving
│   ├── controllers/           # Presentation / HTTP layer (thin APIRouters)
│   ├── services/              # Business logic layer (portfolio, performance, Kinvo, market quotes)
│   ├── repositories/          # Data access layer (isolated SQLite persistence)
│   ├── models/                # Domain dataclasses/exceptions and Pydantic DTO schemas
│   └── core/                  # Configuration constants and SQLite connection lifecycle
├── tests/                     # Test pyramid (unit/, integration/, e2e/) — 100% coverage
├── web/                       # React + Vite + Recharts frontend + Biome linter/formatter
├── Dockerfile                 # Multi-stage build (Node + Python/uv)
├── docker-compose.yml         # Containerized run with persistent SQLite volume
├── Makefile                   # Unified local, quality, test, and Docker entrypoints
└── pyproject.toml             # uv dependencies, Ruff, ty, pytest-cov, and import-linter config
```

## Quick Start (Local)

```bash
make install
make build
make run
```

Open: **http://localhost:8000**

> On first launch, `kinvo--extrato-carteira*.xlsx` in the repository root is automatically imported into the local SQLite database (`data/wealth_watcher.db`).

### Development Mode (Frontend Hot Reload)

In two terminals:

```bash
# Terminal 1 (Python API)
make run

# Terminal 2 (Vite Dev Server with /api proxy)
make dev-web
```

Open **http://localhost:5173**.

## Running with Docker

```bash
make docker-up
```

Open **http://localhost:8000**. SQLite data is persisted in the `wealth_watcher_data` Docker volume.

The container runs as the unprivileged `app` user (UID/GID `10001`). If you created the
`wealth_watcher_data` volume with an older root-based image, fix its ownership once:

```bash
docker compose run --rm --user root wealth-watcher chown -R 10001:10001 /app/data
```

- Stream logs: `make docker-logs`
- Stop container: `make docker-down`

## Quality, Architecture & Tests

```bash
make format            # Ruff (Python) + Biome (JS/JSX/CSS)
make lint              # Ruff + import-linter + Biome
make arch              # Validate 3-tier architecture contracts (import-linter)
make typecheck         # Static type checking with ty 1.2.0
make test-unit         # Unit tests only (enforces 100% line coverage)
make test-integration  # Integration tests (real SQLite + real Kinvo xlsx)
make test-e2e          # End-to-end ASGI tests
make ci                # Every CI quality gate locally (same steps as .github/workflows/ci.yml)
make security          # Local SAST (Semgrep CE) + GitHub Actions audit (zizmor)
```
