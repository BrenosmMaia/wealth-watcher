# Changelog

All notable changes to **Wealth Watcher** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.1.2] - 2026-12-15

### Added

- **Apache License 2.0 (`LICENSE`, `pyproject.toml`, `README.md`)**: Added the Apache 2.0 open-source license and package metadata ahead of making the repository public.

## [1.1.1] - 2026-12-13

### Added

- **Installable PWA (`web/public/manifest.webmanifest`, `web/public/sw.js`, `web/index.html`)**: Added Web App Manifest, dynamic light/dark `theme-color`, Apple web-app meta tags, and a minimalist Service Worker that caches only immutable `/assets/*` bundles (never `/api/*`).
- **Mobile Bottom-Sheet Navigation (`web/src/components/Sidebar.jsx`)**: Grouped mobile bottom navigation into the 4 primary tabs plus a **"Mais"** drawer containing secondary tabs (including *Cenário Macro*, *Simulador*, and *Ajustes*) and quick Privacy/Theme/Logout controls.
- **URL Hash Tab Sync & Persisted Privacy Mode (`web/src/App.jsx`)**: Synced the active tab with `window.location.hash` (preserving the current tab across page reloads and enabling browser Back/Forward navigation) and persisted the privacy toggle (`ww_privacy`) in `localStorage`.
- **Skeleton Loaders & Unified In-Memory Tab Cache (`web/src/components/Skeleton.jsx`, `web/src/utils/tabCache.js`)**: Replaced plain loading messages with shimmer skeletons and added a shared in-memory tab cache across *Rentabilidade*, *Cenário Macro*, *Rebalanceamento*, and *Lançamentos* (cleared on logout/account switch).

### Changed

- **Frontend Code-Splitting (`web/src/App.jsx`, `web/vite.config.js`)**: Lazy-loaded all main tab views and modals via `React.lazy` + `Suspense` and split `recharts` and `lucide-react` into separate vendor chunks, cutting the initial JS entry bundle from ~900 kB to ~79 kB (~27 kB gzip).
- **HTTP GZip Compression & Asset Caching (`src/wealth_watcher/main.py`)**: Enabled `GZipMiddleware` (`minimum_size=1000`) and explicit `Cache-Control` policies (`public, max-age=31536000, immutable` for `/assets/*`, `no-store` for `/api/*`, `no-cache` for SPA HTML/SW).

## [1.1.0] - 2026-12-12

### Added

- **Cenário Macro Tab (`GET /api/macro/scenario`, `services/macro_service.py`, `web/src/components/MacroScenarioView.jsx`)**: New macroeconomic forecast hub consolidating:
  - **Boletim Focus (BCB Olinda API)**: Annual median forecasts for **IPCA**, **Selic**, **PIB Total**, and **Câmbio** across 4 years with 1-week and 4-week trend indicators, **Mercado Geral vs. Top 5** toggle, meeting-by-meeting Selic fan chart (min/max dispersion band + median), and weekly Focus evolution chart.
  - **COPOM & FED Thermometers**: Implicit rate-decision probability bars (*Manter* / *Subir* / *Reduzir*) for the next **COPOM** meeting (derived from BCB Focus meeting distribution, matched to the next upcoming meeting date) and the next **FOMC** meeting (computed with the CME FedWatch formula from CBOT `ZQ` Fed Funds Futures + NY Fed official EFFR API).
  - **US Yield Curve & Macro Calendar**: Maturity-scaled US Treasury yield curve (`3M`, `5Y`, `10Y`, `30Y`) with `10Y − 3M` slope indicator, Brazil × US interest-rate spread, and upcoming COPOM & FOMC decision countdowns.
  - **Portfolio Macro Exposure & Sensitivity**: Classifies open portfolio positions into 5 macro factors (**Pós-fixado**, **IPCA+**, **Prefixado**, **Dólar & Exterior**, **Renda Variável BR**) and estimates annual/monthly post-fixed income sensitivity to the Focus Selic projection.
  - **Resilient Caching & Partial-Failure Fallback**: Dedicated in-memory TTL caches (6h for Focus, 30m for complete market rates, 60s on partial failures), transparent fallback to Focus reference Selic when BCB SGS is temporarily unavailable (`503`), manual refresh (`force_refresh=true`), and explicit warning banners.

## [1.0.2] - 2026-12-12

### Added

- **Split-Key Persistent Browser Unlock (`web/src/vaultDeviceStore.js`, `GET /api/auth/vault/wrap-secret`, Alembic `0006_session_wrap_secret`)**: Added a *"Manter-se conectado neste dispositivo"* option (enabled by default) across login, signup, vault unlock, and Google setup forms so closing and reopening browser tabs keeps the encrypted vault unlocked without re-entering the password. The DEK is double-wrapped in IndexedDB with a non-extractable WebCrypto `CryptoKey` (`extractable: false`) plus a per-session random `wrap_secret` stored in `user_sessions` — preserving Zero-Knowledge at Rest on the server while guaranteeing immediate revocation on logout or session expiry.

## [1.0.1] - 2026-12-12

### Removed

- **Legacy v1 Vault Upgrade Path & `argon2-cffi` Backend Dependency**: Removed all v1 server-side password/DEK helpers (`core/crypto.py`), the one-time `POST /api/auth/vault/upgrade` endpoint and `VaultUpgradePayload` schema, legacy v1 branches in `AuthService` and `web/src/vaultAuth.js`, and the `argon2-cffi` Python dependency now that all accounts are on client-derived v2 vaults.
- **Obsolete `users.password_hash` Column (`migrations/versions/0005_drop_legacy_v1_columns.py`)**: Dropped `users.password_hash` and enforced `NOT NULL` constraints on v2 vault columns (`users.kdf_params`, `users.auth_key_hash`, `users.key_check`, `users.vault_manifest_mac`, and `user_transactions.row_uuid`).

## [1.0.0] - 2026-12-12

### Added

- **Client-Derived Encrypted Vault v2 — Zero-Knowledge at Rest (`web/src/vaultCrypto.js`, `web/src/vaultCrypto.worker.js`, `core/crypto.py`)**: Passwords and PINs never leave the browser — `Argon2id` (`64 MiB`, `t=3`, `p=1`) runs in a dedicated WebAssembly Web Worker (`hash-wasm`, terminated after derivation to reclaim memory) and splits via `HKDF-SHA256` into `auth_key` (server stores only `sha256(auth_key)`) and `kek` (wraps/unwraps the 256-bit DEK locally with `AES-256-GCM`).
- **Revocable Server-Side Sessions & Cross-Tab Vault Sync (`repositories/session_repository.py`, `X-Vault-Key`)**: Replaced DEK-bearing session cookies with opaque server-side tokens (SHA-256 hashed in `user_sessions`, immediately revocable on logout and vault reset) and per-request `X-Vault-Key` header verification against `key_check`, with `BroadcastChannel` cross-tab unlock and logout sync so opening new tabs stays unlocked without writing the DEK to disk.
- **Vault Integrity & Tamper Detection (`repositories/_vault.py`, Alembic `0003_vault_v2_zero_knowledge`)**: Added HKDF domain-separated subkeys (`enc`, `idx`, `manifest`), per-row `row_uuid` and table/owner/row AAD binding (`ww:v2:{purpose}:{user_id}:{row_key}`), blind-index verification on price overrides, order-independent `vault_manifest_mac` with `FOR SHARE`/`FOR UPDATE` locking (cached per request for reads), and 256-byte JSON payload padding.
- **Access Metadata Tracking (`migrations/versions/0004_access_metadata.py`, `repositories/session_repository.py`)**: Added non-financial access metadata (`last_login_at`, throttled `last_seen_at`, and `login_count` on `users`, plus sanitized `user_agent` on `user_sessions`).
- **Transparent v1 → v2 Upgrade & Auth Hardening**: Added `/api/auth/prelogin` (with deterministic fake salts to prevent email enumeration), `/api/auth/vault/params`, `/api/auth/vault/unlock`, `/api/auth/vault/upgrade` (atomic one-time migration for existing v1 accounts), `/api/auth/vault/reset` (requiring `APAGAR` confirmation within 15 minutes of Google login), and per-account rate limiting (`account_rate_limiter`).

### Changed

- **Non-Blocking Async I/O**: Skipped session DB lookups for static assets and `/api/health` in `SecurityMiddleware`, and offloaded synchronous session/PostgreSQL/spreadsheet operations inside `async` routes and services to worker threads (`run_in_threadpool` / `anyio.to_thread.run_sync`).
- **Production Hardening & Lint Rules**: Required `SESSION_SECRET` (`>= 32` chars) in production mode, restricted `X-Forwarded-For` trust to `is_trusted_proxy()`, added `worker-src 'self'` to CSP, cleared residual vault keys on Guest Mode login, and enabled Ruff `G`, `LOG`, `FAST`, and `DOC` rules.

## [0.6.1] - 2026-12-12

### Added

- **Upstream 429 Rate-Limit Protection (`core/upstream_http.py`)**: Added per-provider proactive request pacing (e.g. `0.35s` Yahoo, `1.0s` CoinGecko, `0.30s` BCB/AwesomeAPI, `0.25s` Coinbase), exponential backoff with `Retry-After` support on `429`/`503`, a 60s per-provider cooldown after exhausted `429` responses to avoid extending IP bans, browser-realistic Yahoo Finance headers, and optional `COINGECKO_DEMO_API_KEY` header support.
- **Explicit Data-Availability Warnings in UI**:
  - **Partial Quote Sync**: *Atualizar Cotações* now explicitly lists failed assets in an error/warning toast instead of showing a green success message when some quotes fail.
  - **Pending Market Quotes Banner**: **Visão Geral** highlights open market/crypto/currency assets still priced by their last transaction (`last_tx`).
  - **Asset Detail Daily History**: Displays an explicit notice when daily market history is unavailable and only ledger dates are shown.

### Changed

- **No Silent Synthetic Benchmarks (`PerformanceService`)**: Removed straight-line synthetic `10.5%`/`12%` fallback curves for **IBOVESPA** and **S&P 500**; unavailable benchmarks are omitted from charts/tables and flagged via `unavailable_benchmarks` in the UI.
- **Strict BCB Validation & Benchmark Warnings (`SimulatorService`)**: Simulating `% CDI` or `IPCA+` assets now raises a clear `ValidationError` when official BCB series are unavailable instead of falling back to fixed rates; unavailable optional benchmarks (`CDI`/`Ibovespa`) are omitted with explicit `warnings` shown in the UI.

## [0.6.0] - 2026-12-11

### Added

- **Recurring Contributions (DCA) in Simulator**: Added optional monthly contribution (`Aporte Mensal — DCA`) support to single-asset and simplified portfolio simulations, replicating the exact monthly cash flow across **CDI** and **Ibovespa** benchmarks for fair comparisons.
- **Full Portfolio Simulator (`POST /api/simulator/portfolio`)**: Added the **Simular Carteira** sub-tab inside **Simulador** with two modes:
  - **Simplificada (Alocação %)**: Buy & Hold simulation from a start date, initial deposit, optional monthly DCA, and percentage weights (with live 100% progress bar and *"Distribuir igualmente"* helper).
  - **Completa (Planilha R$)**: Inline editable spreadsheet of dated `Compra`/`Venda` entries in BRL (auto-calculating quantities from historical prices), consolidated KPIs, `%` vs. `R$` chart (with dashed **Total Aportado** line), benchmarks, final asset breakdown table, and `localStorage` persistence.
- **Custom Theme-Aware DatePicker**: Added a reusable `DatePicker` component (`DD/MM/AAAA`, quick month/year dropdowns, *"Hoje"* shortcut, viewport-aware positioning) replacing native browser date inputs across the app.
- **Wealth Watcher Brand Logo**: Created vector SVG icon (`web/public/logo.svg`) and applied it as the browser favicon, sidebar brand icon, and login screen logo.

### Changed

- **Unified Bounded In-Memory Cache (`core/cache.py`)**: Replaced ad-hoc cache dicts with thread-safe, LRU-bounded `TTLCache` and superset `DateRangeCache` primitives across the backend — **1 hour TTL** for historical Yahoo/BCB daily series (reusing wider cached date windows on narrower queries), monthly benchmarks (`^BVSP`, `^GSPC`), and B3 `*11` metadata; **30 minutes TTL** for hot live quotes, crypto BRL prices, macro indicators (`USD/BRL`, CDI, IPCA), and asset search autocomplete (with frontend auto-sync aligned to 30 min) + concurrent fetching (`asyncio.gather`) in `SimulatorService`.
- **Structured Upstream API Warning Logs (`core/logging_utils.py`)**: All external API calls (Yahoo Finance, CoinGecko, Coinbase, AwesomeAPI, BCB) now emit single-line `WARNING` logs with provider, public symbol/series, HTTP status code, and truncated error details on non-200 responses or network/parse exceptions.
- **Login Screen Copy**: Simplified login subtitle to *"Carteira Inteligente · Privacidade Total"* and clarified encryption notice copy (*"antes de ir para o banco de dados"*).

### Fixed

- **Cloud-Resilient Crypto Quote Sync**: Added Coinbase Spot (`{ticker}-BRL`, `{ticker}-USD × USD/BRL`) and Yahoo Finance `{ticker}-USD × USD/BRL` fallbacks in `MarketService` so crypto quotes stay accurate on cloud datacenter IPs (e.g. Railway) when CoinGecko rate-limits free requests.
- **Duplicate Simulator Request**: Fixed a React effect double-fetch in `SimulatorView` that triggered `POST /api/simulator/simulate` twice whenever a new asset was added.

## [0.5.0] - 2026-12-09

### Added

- **Native B3 Spreadsheet Import (`template="b3"`)**: Added **Modelo B3** in **Importar & Ajustes**, auto-detecting both official B3 Área do Investidor `.xlsx` formats (**Extrato de Movimentação** and **Extrato de Negociação**), stripping fractional market suffixes (`PETR4F → PETR4`), normalizing B3 broker names, skipping non-ledger B3 rows automatically, and dynamically classifying `*11` tickers (ETF, FII, Unit) via Yahoo Finance metadata with official name enrichment.
- **`ETF BR` Subcategory**: Added `Renda Variável › ETF BR` with a dedicated chart/Treemap color (`#A855F7`), classifying international index ETFs dynamically into `Renda Variável › BDR` via official index names (removing the hardcoded `BDR_TICKER_OVERRIDES` list) and domestic ETFs into `Renda Variável › ETF BR`.
- **Automated Release Tagging & PR Version Gate**: Added `.github/workflows/release.yml` to automatically publish the git tag (`vX.Y.Z`) and GitHub Release from `pyproject.toml` + `CHANGELOG.md` on every merge to `main`, and extended `ci.yml` to enforce a `pyproject.toml` version bump with a matching `CHANGELOG.md` section on every PR.

### Changed

- **Wealth Watcher CSV Export (`GET /api/transactions/export`)**: Updated ledger CSV export to match the native **Modelo Wealth Watcher** template (`Data;Ativo;Tipo;Operação;Quantidade;Preço Unitário;Instituição;Taxa;Taxas;Valor Total;Observações`, exporting `Compra`/`Venda`) so exported backups can be re-imported losslessly without edits.

## [0.4.0] - 2026-12-08

### Added

- **Simulador Tab (`POST /api/simulator/simulate`, `GET /api/simulator/price`)**: New sidebar tab below **Proventos & Vendas** to simulate historical single-asset returns (`Ação`, `BDR`, `FII`, `ETF`, `Criptomoeda`, `Moeda`, `Renda Fixa` `% CDI`/`Prefixado`/`IPCA+`, and `Tesouro Direto`) using Yahoo Finance total-return (`adjclose`) and BCB SGS daily CDI / monthly IPCA series, with multi-asset comparison lines, `%` vs. `R$` toggle, optional **CDI** and **Ibovespa** benchmarks, optional custom entry price override, and browser `localStorage` persistence.
- **Daily Asset Return History (`GET /api/simulator/asset-history`)**: Reconstructs daily returns and invested vs. equity progression for any portfolio position from real ledger events combined with daily market/curve valuation.
- **Extended Performance Periods**: Added **Últimos 3 anos (`36m`)**, **Últimos 2 anos (`24m`)**, and **Personalizado (`custom` `De`/`Até`)** period filters in **Rentabilidade**.
- **In-Memory Caching & Auto Quote Sync**: Added 10-minute backend RAM cache for public Yahoo Finance benchmarks (`^BVSP`, `^GSPC`), frontend RAM cache for the **Rentabilidade** tab (invalidated on data mutations/logout), and silent background market-quote sync on login when quotes are older than 15 minutes.

### Changed

- **Asset Detail Drawer**: Replaced the average-price chart with daily **Rentabilidade (%)** and **Aplicado vs. Saldo (R$)** charts, and reorganized highlight KPI cards (**Saldo Atual**, **Valor Aplicado**, **Lucro Não Realizado** in `%` + `R$`, **Preço Médio**, and **Preço Atual**).
- **Performance UI & Chart Readability**: Grouped preset periods into a compact dropdown alongside a separate **Personalizado** toggle, and updated chart axis tick colors to theme-aware `var(--text-secondary)` for crisp contrast in both light and dark modes.

## [0.3.0] - 2026-12-08

### Added

- **Multi-user Auth & Login Screen**: Added **Entrar com e-mail**, **Criar conta**, **Entrar com Google** (OAuth 2.0 with `email_verified` and strict `sub` binding), and **Entrar como convidado**.
- **Zero-Knowledge Encrypted PostgreSQL Vault**: User portfolios (`transactions`, `price_overrides`, `allocation_targets`) are encrypted with per-user `AES-256-GCM` keys wrapped via `Argon2id` (never stored in plaintext in PostgreSQL), with `HMAC-SHA256` blind indexes and sealed `HttpOnly` session cookies.
- **Guest Mode Sandbox**: Ephemeral in-memory sandbox pre-loaded with a demo Brazilian portfolio (zero database writes) and a top banner to create an account.
- **Invite-Only Registration (`XXX-XXX`)**: Unambiguous 6-character invite codes managed via the admin panel in **Importar & Ajustes** or `make invite-new`.
- **Alembic Migrations & Operational Polish**: Added `alembic.ini`, revisions `0001_initial_schema` and `0002_auth_and_encrypted_vault`, `make db-up`/`db-down`/`db-upgrade`, in-memory auth rate limiting (`429`), real PostgreSQL `/api/health` readiness check (`503` on failure), React `ErrorBoundary`, and `.env.example`.

### Changed

- **PostgreSQL 16 Everywhere**: Migrated completely from SQLite to PostgreSQL 16 (SQLAlchemy 2.0 Core + `psycopg` v3) across local dev, Docker Compose, and CI.
- **Code Quality & UX**: Set light theme as default, extracted pure valuation helpers into `portfolio_math.py`, resolved all Biome lint/a11y warnings (`0 errors, 0 warnings`), and updated `README.md` and `AGENTS.md`.

### Removed

- Removed legacy `WEALTH_WATCHER_API_TOKEN` bearer auth, startup Kinvo auto-seeding, and `POST /api/import/reset-default`.

## [0.2.0] - 2026-12-08

### Added

- **Modelo Wealth Watcher spreadsheet import (`POST /api/import/spreadsheet`)**: Default spreadsheet import format supporting `.xlsx` and `.csv` (auto-detecting `;`/`,` delimiters and UTF-8/Latin-1 encodings) with 7 required columns (`Data`, `Operação`, `Ativo`, `Tipo`, `Instituição`, `Quantidade`, `Preço Unitário`) and 3 optional columns (`Taxa`, `Taxas`, `Valor Total`), atomic all-or-nothing validation with detailed row/column error reporting, a visual example table in **Importar & Ajustes**, and an AI prompt tip with a **Copiar formato** button. Kinvo `.xlsx` remains available as a secondary format (`Modelo Kinvo`).
- **Interactive Portfolio Composition Treemap (`CompositionMap`)**: Added a drill-down Recharts treemap below the **Minha Carteira** table with grouping levels (`Subcategoria`, `Categoria`, `Ativos`, `Instituição`), breadcrumb navigation, and color-mode toggle (`Cor: Classe` vs. `Cor: Rentab.` heatmap).
- **Portfolio Table Grouping**: Added an **Agrupar por** selector (`Subcategoria` default, `Categoria`, `Não agrupar`) in **Minha Carteira** with collapsible group summary rows.
- **Performance Return Bar Charts**: Replaced the monthly returns table in **Rentabilidade** with a 10-month bar chart (**Rentabilidade Mensal (Últimos 10 Meses)**) and added an annual returns bar chart (**Rentabilidade por Ano**), both with independent clickable benchmark toggles (`CDI`, `IPCA`, `IBOVESPA`, `S&P 500`).
- **Automatic IPCA 12m Sync**: `MarketService.sync_market_prices()` now automatically fetches 12-month IPCA from Banco Central (`bcdata.sgs.13522`) alongside CDI and USD/BRL.
- **Free-form Asset Renaming (`PUT /api/positions/rename`)**: Added inline asset renaming in the **Asset Detail Drawer** for free-form assets (e.g., CDBs, Tesouro Direto, Funds, Currencies), migrating all transactions and price overrides while blocking exchange-traded assets (`Ação`, `FII`, `BDR`, `ETF`) and `Criptomoeda`.

### Changed

- Reclassified multimercado funds under `Renda Variável › Fundo Multimercado` (previously `Fundos › Multimercado`).
- Widened the **Asset Detail Drawer** to ~50% viewport width on desktop, replaced the `Realizado & Proventos` KPI card with `Preço Atual`, and removed the manual unit-price override form from the drawer.
- Removed manual benchmark inputs from **Importar & Ajustes** and moved **Cotações & Índices Automáticos** into a compact, low-profile footer bar.

## [0.1.4] - 2026-12-06

### Security

- Fixed path traversal / arbitrary file read in the SPA catch-all route (`serve_spa`) by canonicalizing paths with `Path.resolve()`, rejecting absolute/drive/`..`/null-byte paths, and enforcing strict containment inside `FRONTEND_DIST`.
- Added pure-ASGI `SecurityMiddleware` and `TrustedHostMiddleware` in `create_app()`: blocks cross-origin CSRF on all state-changing routes (including `multipart/form-data` Kinvo uploads and bodyless `POST` endpoints) via Fetch Metadata (`Sec-Fetch-Site`), `Origin` matching, and custom `X-Requested-With` header validation; blocks DNS rebinding via `WEALTH_WATCHER_ALLOWED_HOSTS` (defaulting to localhost/loopback); adds optional bearer-token authentication (`WEALTH_WATCHER_API_TOKEN`) with constant-time comparison and SPA auth prompt; disables `/docs`, `/redoc`, and `/openapi.json` by default (`WEALTH_WATCHER_ENABLE_DOCS`); and injects `Content-Security-Policy` (`frame-ancestors 'none'`), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, and `Permissions-Policy` headers.
- Mitigated partial SSRF / URL path & query injection in `MarketService` and `PerformanceService` by validating Yahoo Finance tickers against a strict allowlist regex, URL-encoding path segments, passing query parameters via `httpx` `params`, capping synced assets per run, and disabling redirect following.
- Neutralized CSV formula injection (CWE-1236) in `TransactionService.export_csv_bytes()` by prefixing formula-active cells (`=`, `+`, `-`, `@`, `\t`, `\r`) with a single quote.
- Hardened Kinvo `.xlsx` uploads against memory/decompression DoS and XML DTD/ENTITY payloads: streaming 10 MB upload cap (HTTP 413), ZIP entry count and 50 MB uncompressed size verification, DTD/ENTITY rejection, `openpyxl` `read_only=True` streaming with a 50,000-row cap, and generic error messages without raw exception leakage.
- Hardened input validation across Pydantic DTOs (`allow_inf_nan=False`, realistic numeric bounds, string/list length caps), `normalize_date` (strict calendar parsing and `1970-2100` year range), `TransactionService` (`ValidationError` -> HTTP 400), and financial math helpers (strict decimal regexes, clamped accrual rates/days, and capped monthly evolution horizons).
- Hardened container build and runtime: excluded `*.xlsx` and `.env*` in `.dockerignore`, removed `COPY README.md *.xlsx` from `Dockerfile`, bound `docker-compose.yml` to `127.0.0.1:8000:8000`, and enabled `read_only: true`, `tmpfs: [/tmp]`, `cap_drop: [ALL]`, `no-new-privileges:true`, and memory/PID limits.
- Added free-for-private-repo automated security gates in `.github/workflows/security.yml` and `Makefile`: expanded Semgrep CE rulesets (`p/owasp-top-ten`, `p/security-audit`, `p/cwe-top-25`), Trivy IaC/misconfiguration scanning (`trivy config`) for `Dockerfile` and `docker-compose.yml`, OWASP ZAP baseline DAST (`ghcr.io/zaproxy/zaproxy:stable` with `.github/zap/rules.tsv`), and Schemathesis OpenAPI property fuzzing (`not_a_server_error`); also bounded transaction path IDs to SQLite 64-bit integers, made `allocation_targets` replacement idempotent on duplicate asset types, and guarded `OSError` on oversized SPA paths.

## [0.1.3] - 2026-12-06

### Removed

- Removed `.github/dependabot.yml` to stop automated dependency PRs; dependency and container vulnerabilities continue to be enforced by `.github/workflows/security.yml` (OSV-Scanner and Trivy) on PRs.

## [0.1.2] - 2026-12-05

### Added

- GitHub Actions CI workflow (`.github/workflows/ci.yml`) running on PRs and pushes to `main` with PR `CHANGELOG.md` requirement, Ruff, `import-linter`, `ty`, 100% coverage `pytest`, Biome, Vite build, and multi-stage Docker build checks. Hardened by default: all actions pinned to full commit SHAs, workflow-level `permissions: {}` with per-job `contents: read`, `persist-credentials: false` on every checkout, per-job `timeout-minutes`, and `github.base_ref` passed via environment variable instead of inline script interpolation.
- Dedicated open-source security workflow (`.github/workflows/security.yml`) running on PRs, pushes to `main`, weekly schedule, and manual dispatch: Semgrep CE SAST (Python, JavaScript, React, Dockerfile), OSV-Scanner for `uv.lock` and `web/package-lock.json`, Gitleaks full-history secret scanning, zizmor GitHub Actions auditing, and Trivy Docker image vulnerability scanning (checksum-verified binaries). No third-party accounts or tokens required.
- Dependabot configuration (`.github/dependabot.yml`) for GitHub Actions, `uv`, `npm` (`web/`), and Docker base images.
- `make ci` target mirroring every `ci.yml` quality gate locally (Ruff, `import-linter`, `ty`, unit-only and full 100% coverage pytest runs, Biome, Vite build; `make check` kept as an alias) and `make security` target running Semgrep CE and zizmor locally. `AGENTS.md` now points agents to `make install` / `make format` / `make ci` and uses `make ci` as the Definition of Done.

### Fixed

- Set `GIT_DEFAULT_HASH=sha256` in `.github/workflows/ci.yml` so `actions/checkout` properly initializes and fetches from SHA-256 GitHub repositories.

### Security

- Removed the wildcard `CORSMiddleware` (`allow_origins=["*"]` with credentials) from `create_app()`, so foreign websites can no longer read API responses or send preflighted (JSON, `PUT`, `DELETE`) requests from a browser; the SPA keeps working same-origin in production and via the Vite `/api` proxy in development.
- Docker runtime now runs as an unprivileged `app` user (UID/GID `10001`) instead of `root`, starting `uvicorn` directly from the project virtualenv. Existing `wealth_watcher_data` volumes need a one-time `chown` (see README).

### Security

- Removed the wildcard `CORSMiddleware` (`allow_origins=["*"]` with credentials) from `create_app()`, so foreign websites can no longer read API responses or send preflighted (JSON, `PUT`, `DELETE`) requests from a browser; the SPA keeps working same-origin in production and via the Vite `/api` proxy in development.
- Docker runtime now runs as an unprivileged `app` user (UID/GID `10001`) instead of `root`, starting `uvicorn` directly from the project virtualenv. Existing `wealth_watcher_data` volumes need a one-time `chown` (see README).

## [0.1.0] - 2026-12-05

### Added

- **3-Tier Layered Monolith Backend (`src/wealth_watcher/`)**:
  - FastAPI REST API + SQLite persistence with strict `controllers → services → repositories → models / core` layering enforced by `import-linter`.
  - Financial engine supporting weighted average cost (`Preço Médio`), FIFO fixed-income lots (`% do CDI` and `% a.a.`), Brazilian Treasury valuation curves (`Tesouro Prefixado LTN`, `Tesouro IPCA+`, `Tesouro Selic`), stock/BDR splits, redemptions with realized P&L, and dividends.
  - Hierarchical asset classification (`Category › Subcategory`) across `Renda Fixa`, `Renda Variável`, `Fundos`, and `Moedas`.
  - Kinvo `.xlsx` statement importer with deduplication (`merge` / `replace`) and automatic institution normalization.
  - Live market quote synchronization (Yahoo Finance, CoinGecko, AwesomeAPI USD/BRL, BCB Selic/CDI) while preserving manual price overrides.
  - Performance & benchmark analytics (`GET /api/performance`) comparing Modified-Dietz portfolio returns against CDI, IPCA, IBOVESPA, and S&P 500 with CAGR, volatility, Sharpe ratio, Sortino ratio, max drawdown, and beta.
  - Strict, type-adaptive asset validation and registration (`POST /api/assets/register` and `GET /api/prices/search`) with real-time online ticker verification for exchange/crypto assets, structured Fixed Income and Treasury forms, closed currency allowlist, and CNPJ check-digit validation for investment funds.
- **React + Vite Web Interface (`web/`)**:
  - **Visão Geral (Dashboard)**, **Rentabilidade**, **Minha Carteira**, **Lançamentos**, **Rebalanceamento**, **Proventos & Vendas**, and **Importar & Ajustes** views in `pt-BR`.
  - Unified adaptive asset registration form in both **Novo Lançamento** and **Importar & Ajustes**.
  - Asset detail drawer, inline manual price editing, privacy mode, and dark/light themes.
- **Developer Tooling, Quality & Containerization**:
  - Python tooling with `uv`, Ruff (28 rule families + Google-style docstrings), `ty==1.2.0`, `import-linter`, and `pytest` (unit, integration, and E2E pyramid with 100% coverage enforcement).
  - Frontend linting and formatting with Biome 2.6.
  - Multi-stage `Dockerfile`, `docker-compose.yml` with persistent SQLite volume, `Makefile`, `README.md`, and `AGENTS.md`.
