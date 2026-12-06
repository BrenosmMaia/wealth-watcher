# Changelog

All notable changes to **Wealth Watcher** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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
