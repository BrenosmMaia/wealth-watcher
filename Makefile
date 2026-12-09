.PHONY: help install build run dev-web db-up db-down db-upgrade invite-new lint format typecheck arch test test-unit test-integration test-e2e ci check security docker-build docker-up docker-down docker-logs

help: ## Show available commands
	@echo "Wealth Watcher — Available commands:"
	@echo "  make install           Install Python (uv) and JavaScript (npm) dependencies"
	@echo "  make build             Build the web frontend for production (web/dist)"
	@echo "  make db-up             Start local PostgreSQL 16 container and ensure test DB exists"
	@echo "  make db-down           Stop local PostgreSQL container"
	@echo "  make db-upgrade        Apply Alembic migrations to DATABASE_URL"
	@echo "  make invite-new        Generate a new XXX-XXX registration invite code"
	@echo "  make run               Start the local server (http://localhost:8000)"
	@echo "  make dev-web           Start the Vite dev server with hot reload (http://localhost:5173)"
	@echo "  make format            Format Python (ruff) and web (biome) code"
	@echo "  make lint              Lint Python (ruff + import-linter) and web (biome)"
	@echo "  make typecheck         Run Python static type checking with ty"
	@echo "  make arch              Validate 3-tier architecture contracts with import-linter"
	@echo "  make test              Run full test pyramid with 100% coverage requirement"
	@echo "  make test-unit         Run unit tests only (must hit 100% coverage)"
	@echo "  make test-integration  Run integration tests only"
	@echo "  make test-e2e          Run end-to-end ASGI tests only"
	@echo "  make ci                Run every CI quality gate locally (lint, arch, types, tests, web build)"
	@echo "  make check             Alias for make ci"
	@echo "  make security          Run local SAST (Semgrep CE) and workflow audit (zizmor)"
	@echo "  make docker-build      Build the Docker image"
	@echo "  make docker-up         Build and start the container via docker compose"
	@echo "  make docker-down       Stop and remove docker compose containers"
	@echo "  make docker-logs       Stream container logs"

install: ## Install Python and JavaScript dependencies
	uv sync
	npm install --prefix web

build: ## Build the JavaScript web frontend
	npm run build --prefix web

db-up: ## Start local PostgreSQL 16 container and create the test database if missing
	docker compose up -d db
	@until docker compose exec -T db pg_isready -U wealth_watcher -d wealth_watcher >/dev/null 2>&1; do sleep 1; done
	@docker compose exec -T db psql -U wealth_watcher -d postgres -tc "SELECT 1 FROM pg_database WHERE datname = 'wealth_watcher_test'" | grep -q 1 || docker compose exec -T db psql -U wealth_watcher -d postgres -c "CREATE DATABASE wealth_watcher_test"

db-down: ## Stop local PostgreSQL container
	docker compose stop db

db-upgrade: ## Apply Alembic database migrations
	uv run alembic upgrade head

invite-new: ## Generate a new XXX-XXX invite code in PostgreSQL
	uv run python -c "from wealth_watcher.core.crypto import generate_invite_code; from wealth_watcher.repositories import InviteRepository; rec = InviteRepository().create(code=generate_invite_code(), created_by=None, max_uses=1, note='CLI'); print('Código de convite gerado:', rec['code'])"

run: ## Run the application locally (API + compiled web app)
	uv run uvicorn wealth_watcher.main:app --reload --port 8000

dev-web: ## Start the Vite development server (hot reload)
	npm run dev --prefix web

format: ## Format Python (ruff) and JavaScript/CSS (biome) code
	uv run ruff format src tests
	npm run format --prefix web

lint: ## Lint Python (ruff + import-linter) and web (biome)
	uv run ruff check src tests
	uv run lint-imports
	npm run lint --prefix web

typecheck: ## Run ty type checker on Python sources
	uv run ty check src tests

arch: ## Validate 3-tier architecture contracts (import-linter)
	uv run lint-imports

test: ## Run the full test pyramid with 100% coverage
	uv run pytest -v --cov=wealth_watcher --cov-report=term-missing

test-unit: ## Run unit tests only with 100% coverage
	uv run pytest -m unit -v --cov=wealth_watcher --cov-report=term-missing

test-integration: ## Run integration tests only
	uv run pytest -m integration -v

test-e2e: ## Run end-to-end ASGI tests only
	uv run pytest -m e2e -v

ci: ## Run every CI quality gate locally (mirrors .github/workflows/ci.yml)
	uv run ruff format --check src tests
	uv run ruff check src tests
	uv run lint-imports
	uv run ty check src tests
	uv run pytest -m unit --cov=wealth_watcher --cov-report=term-missing
	uv run pytest --cov=wealth_watcher --cov-report=term-missing
	npm run check --prefix web
	npm run build --prefix web

check: ci ## Alias for ci

security: ## Run local SAST and workflow audit (subset of .github/workflows/security.yml)
	uvx semgrep@1.188.0 scan --config p/python --config p/javascript --config p/react --config p/dockerfile --config p/owasp-top-ten --config p/security-audit --config p/cwe-top-25 --metrics=off --error
	uvx zizmor@1.33.1 --offline .github/workflows

docker-build: ## Build the Docker image
	docker compose build

docker-up: ## Build and start the app with Docker Compose
	docker compose up -d --build

docker-down: ## Stop and remove Docker Compose containers
	docker compose down

docker-logs: ## Follow container logs
	docker compose logs -f
