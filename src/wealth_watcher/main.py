"""FastAPI application entry point and 3-tier router registration."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from wealth_watcher.controllers import ALL_ROUTERS
from wealth_watcher.core.config import FRONTEND_DIST
from wealth_watcher.core.database import init_db
from wealth_watcher.services import ImporterService


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
    """Initialize SQLite schema and auto-seed the default spreadsheet on startup.

    Args:
        _app: FastAPI application instance.

    Yields:
        Control back to FastAPI for the application lifetime.
    """
    init_db()
    ImporterService().seed_default_if_empty()
    yield


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance.

    Returns:
        Configured ``FastAPI`` application with all API routers and SPA serving.
    """
    application = FastAPI(
        title="Wealth Watcher API",
        description="API de acompanhamento de carteira de investimentos (Arquitetura em 3 Camadas)",
        version="1.0.0",
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    for router in ALL_ROUTERS:
        application.include_router(router)

    if (FRONTEND_DIST / "assets").exists():
        application.mount(
            "/assets",
            StaticFiles(directory=str(FRONTEND_DIST / "assets")),
            name="assets",
        )

    @application.get("/{full_path:path}", response_model=None)
    def serve_spa(full_path: str) -> FileResponse | dict[str, str]:
        """Serve the compiled JavaScript frontend with SPA fallback routing.

        Args:
            full_path: Requested relative URL path.

        Returns:
            Static asset or ``index.html`` response, or a status message if unbuilt.

        Raises:
            HTTPException: If an unknown ``/api/`` route is requested.
        """
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Endpoint não encontrado")
        index_file = FRONTEND_DIST / "index.html"
        if index_file.exists():
            candidate = FRONTEND_DIST / full_path
            if full_path and candidate.is_file():
                return FileResponse(str(candidate))
            return FileResponse(str(index_file))
        return {
            "message": (
                "Wealth Watcher API rodando. Execute o build do frontend ou use Vite dev server."
            )
        }

    return application


app = create_app()
