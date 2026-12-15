# Wealth Watcher

**Wealth Watcher** is a full-stack Brazilian investment portfolio tracker designed around **financial accuracy** and **client-derived encrypted vaults (Zero-Knowledge at Rest)** — built so you can track multi-asset portfolios, benchmark returns against CDI/IPCA/IBOVESPA/S&P 500, and safely share an instance with friends without even the database administrator being able to read anyone's holdings.

---

## Key Features

- **Brazilian Multi-Asset Engine**: Tracks Ações, FIIs, BDRs, ETFs, Crypto, Fixed Income (`% CDI`, `% a.a.`), Tesouro Direto (`LTN`, `IPCA+`, `Selic`), Funds, and Currencies with `Preço Médio`, FIFO fixed-income lots, splits, redemptions, and dividends.
- **Performance & Benchmarks (Rentabilidade)**: Modified-Dietz returns vs. **CDI**, **IPCA**, **IBOVESPA**, and **S&P 500** with 10-month and annual bar charts, clickable benchmark toggles, CAGR, Sharpe, Sortino, volatility, max drawdown, and beta.
- **Interactive Portfolio View (Minha Carteira)**: Collapsible grouping by Subcategory/Category, drill-down **Composition Treemap** (asset-class & P&L heatmap modes), asset detail drawer, and inline renaming for free-form assets.
- **Spreadsheet Import & Ledger**: Native `.xlsx`/`.csv` template with atomic row/column validation, visual example, and AI-prompt format copy, plus Kinvo `.xlsx` import, full transaction CRUD, and sanitized CSV export.
- **Rebalancing & Automatic Quotes**: Target-allocation deposit simulator and live quote/index sync from Yahoo Finance, CoinGecko, AwesomeAPI (`USD/BRL`), and Banco Central (`BCB SGS` CDI & 12-month IPCA).
- **Guest Mode, Multi-User Auth & Invites**: Instant in-memory Guest Sandbox with a demo portfolio, Email/Password (`Argon2id`) and Google OAuth 2.0 login, and invite-only registration using unambiguous `XXX-XXX` codes.

---

## Client-Derived Encrypted Vaults (Zero-Knowledge at Rest)

Portfolio records (`transactions`, `price_overrides`, `allocation_targets`) are **never stored in plaintext in PostgreSQL**, and user passwords/PINs **never leave the browser**:

```mermaid
flowchart LR
    PW["Password / Vault PIN (Browser)"] -->|"Argon2id (WASM Worker)"| MK["256-bit Master Key"]
    MK -->|HKDF-SHA256| AK["auth_key (SHA-256 on server)"]
    MK -->|HKDF-SHA256| KEK["256-bit KEK (Browser only)"]
    KEK -->|AES-256-GCM wrap/unwrap| DEK["Random 256-bit DEK"]
    DEK -->|"X-Vault-Key header (per request)"| API["FastAPI (HKDF: enc / idx / manifest)"]
    API -->|"AES-256-GCM (AAD: ww:v2:kind:uid:row)"| PG[("PostgreSQL 16 (Opaque Ciphertext + Manifest MAC)")]
    DEK -.->|"Tab sessionStorage + BroadcastChannel"| BR["Open Browser Tabs"]
```

- **Client-side key derivation**: `Argon2id` (`64 MiB`, `t=3`, `p=1`) runs in a dedicated WebAssembly Web Worker (`hash-wasm`, terminated immediately after derivation) and splits via `HKDF-SHA256` into `auth_key` (server stores only `sha256(auth_key)`) and `kek` (wraps/unwraps the random 256-bit `DEK` locally).
- **Zero-Knowledge at Rest & tamper detection**: PostgreSQL stores only wrapped DEKs, 256-byte-padded `AES-256-GCM` ciphertexts bound to `(table, user_id, row_key)` via AAD (`row_uuid` on transactions), per-user `HMAC-SHA256` blind indexes, and an order-independent `vault_manifest_mac` covering every row a user owns.
- **Revocable sessions & cross-tab sync**: `HttpOnly; SameSite=Lax` cookies hold only opaque server-side session tokens (`user_sessions`, SHA-256 hashed, revocable on logout/reset) — never the `DEK`. The unlocked `DEK` stays in tab `sessionStorage`, is shared across open same-origin tabs via `BroadcastChannel` (never written to `localStorage`/disk), and is sent per request in `X-Vault-Key`.
- **Threat-model boundary**: Protects completely against PostgreSQL dumps, DBA/backup inspection, offline password cracking, silent DB tampering, and stolen session cookies alone; because the financial engine runs server-side, the application server handles the `DEK` and decrypted portfolio transiently in memory during active requests.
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
| **Security & Crypto** | Browser `hash-wasm` (`Argon2id` Web Worker) + WebCrypto (`HKDF-SHA256`, `AES-256-GCM`), Python `cryptography` (`AES-256-GCM`, `HKDF`, `HMAC-SHA256` manifest MAC), opaque revocable sessions, Fetch-Metadata CSRF, CSP, `TrustedHostMiddleware`, IP & per-account rate limiting |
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

## License

Licensed under the [Apache License 2.0](LICENSE).
