# Stage 1: Build JavaScript web app
FROM node:22-alpine AS web-builder

WORKDIR /app/web

COPY web/package.json web/package-lock.json* ./
RUN npm ci

COPY web/ ./
RUN npm run build


# Stage 2: Python runtime serving API + compiled web app
FROM python:3.12-slim AS runtime

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    WEALTH_WATCHER_DB_PATH=/app/data/wealth_watcher.db \
    PATH="/app/.venv/bin:$PATH"

# Apply latest Debian security patches and create unprivileged runtime user (fixed UID/GID)
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home-dir /app --no-create-home app

COPY pyproject.toml uv.lock ./
COPY src/ ./src/
RUN uv sync --frozen --no-dev --no-cache

# Copy optional local Kinvo .xlsx spreadsheets if present (README.md ensures COPY never fails)
COPY README.md *.xlsx ./
COPY --from=web-builder /app/web/dist ./web/dist

RUN mkdir -p /app/data && chown app:app /app/data

USER app

EXPOSE 8000

CMD ["uvicorn", "wealth_watcher.main:app", "--host", "0.0.0.0", "--port", "8000"]
