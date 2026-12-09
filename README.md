# Wealth Watcher

**Wealth Watcher** is a full-stack Brazilian investment portfolio tracker designed around **financial accuracy** and **Zero-Knowledge privacy** — built so you can track multi-asset portfolios, benchmark returns against CDI/IPCA/IBOVESPA/S&P 500, and safely share an instance with friends without even the database administrator being able to read anyone's holdings.

---

## Key Features

- **Brazilian Multi-Asset Engine**: Tracks Ações, FIIs, BDRs, ETFs, Crypto, Fixed Income (`% CDI`, `% a.a.`), Tesouro Direto (`LTN`, `IPCA+`, `Selic`), Funds, and Currencies with `Preço Médio`, FIFO fixed-income lots, splits, redemptions, and dividends.
- **Performance & Benchmarks (Rentabilidade)**: Modified-Dietz returns vs. **CDI**, **IPCA**, **IBOVESPA**, and **S&P 500** with 10-month and annual bar charts, clickable benchmark toggles, CAGR, Sharpe, Sortino, volatility, max drawdown, and beta.
- **Interactive Portfolio View (Minha Carteira)**: Collapsible grouping by Subcategory/Category, drill-down **Composition Treemap** (asset-class & P&L heatmap modes), asset detail drawer, and inline renaming for free-form assets.
- **Spreadsheet Import & Ledger**: Native `.xlsx`/`.csv` template with atomic row/column validation, visual example, and AI-prompt format copy, plus Kinvo `.xlsx` import, full transaction CRUD, and sanitized CSV export.
- **Rebalancing & Automatic Quotes**: Target-allocation deposit simulator and live quote/index sync from Yahoo Finance, CoinGecko, AwesomeAPI (`USD/BRL`), and Banco Central (`BCB SGS` CDI & 12-month IPCA).
- **Guest Mode, Multi-User Auth & Invites**: Instant in-memory Guest Sandbox with a demo portfolio, Email/Password (`Argon2id`) and Google OAuth 2.0 login, and invite-only registration using unambiguous `XXX-XXX` codes.

---

## Zero-Knowledge Privacy Model

Portfolio records (`transactions`, `price_overrides`, `allocation_targets`) are **never stored in plaintext in PostgreSQL**:

```mermaid
flowchart LR
    PW["Password / Vault PIN"] -->|Argon2id + salt| KEK["256-bit KEK"]
    KEK -->|AES-256-GCM wrap/unwrap| DEK["Random 256-bit DEK"]
    DEK -->|"AES-256-GCM (AAD: user:<id>)"| PG[("PostgreSQL 16 (Opaque Ciphertext)")]
    DEK -->|HMAC-SHA256| IDX["Per-User Blind Indexes"]
    DEK -.->|"Sealed HttpOnly Cookie (7d)"| BR["User Browser Session"]
```

- Each account gets a random 256-bit `DEK` wrapped by an **Argon2id** `KEK` derived from the user's password or Google vault PIN.
- PostgreSQL only stores wrapped keys, `AES-256-GCM` ciphertext blobs bound to `user:<id>` via AAD, and per-user `HMAC-SHA256` blind indexes.
- Active sessions keep the `DEK` inside a sealed `HttpOnly; SameSite=Lax` cookie — never persisted in plaintext on disk or in the database.
- Non-sensitive macro benchmarks (`CDI`, `IPCA`, `USD/BRL`) live in a shared `global_settings` table to avoid redundant upstream API calls.

---

## Architecture & Tech Stack

The backend is a **Traditional 3-Tier Layered Monolith** with strict top-down dependency rules enforced automatically in CI by **`import-linter`**:

```text
Controllers (FastAPI) ──► Services (Financial Engine & Auth) ──► Repositories (Encrypted PG / Guest Sandbox) ──► Models & Core
```

| Layer | Technology |
|---|---|
| **Backend API** | Python 3.12+, FastAPI, Uvicorn, `httpx`, `openpyxl`, `uv` |
| **Database & Migrations** | PostgreSQL 16, SQLAlchemy 2.0 Core, `psycopg` v3, Alembic |
| **Security & Crypto** | `cryptography` (`AES-256-GCM`), `argon2-cffi` (`Argon2id`), Fetch-Metadata CSRF, CSP, `TrustedHostMiddleware`, in-memory auth rate limiting |
| **Frontend SPA** | React 18, Vite 6, Recharts, Lucide Icons, Biome 2.6 (plain ES Modules JS, light theme default + dark mode, Privacy Mode) |
| **Quality & Security CI** | Ruff, `ty`, `import-linter`, `pytest` (**100% line coverage** against live Postgres 16), Biome, Semgrep CE, Trivy, OWASP ZAP, Schemathesis, Gitleaks, zizmor |
| **Packaging** | Multi-stage `Dockerfile` (unprivileged non-root runtime, read-only rootfs) + `docker-compose.yml` |

---

## Quick Preview (Docker)

**Prerequisites:**
- Docker Engine 24+ (or Docker Desktop)
- Docker Compose v2 (`docker compose`)

```bash
cp .env.example .env
docker compose up -d --build
```

Open **http://localhost:8000** and click **"Entrar como convidado"** to explore the demo portfolio immediately.

For local development setup, database commands, testing pyramid, and engineering guidelines, see [AGENTS.md](AGENTS.md) and [.env.example](.env.example).
