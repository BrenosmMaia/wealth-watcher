"""HTTP presentation layer (FastAPI controllers / routers)."""

from .auth_controller import router as auth_router
from .dashboard_controller import router as dashboard_router
from .import_controller import router as import_router
from .macro_controller import router as macro_router
from .portfolio_controller import router as portfolio_router
from .rebalance_controller import router as rebalance_router
from .settings_controller import router as settings_router
from .simulator_controller import router as simulator_router
from .transaction_controller import router as transaction_router

ALL_ROUTERS = (
    auth_router,
    dashboard_router,
    portfolio_router,
    transaction_router,
    import_router,
    rebalance_router,
    settings_router,
    simulator_router,
    macro_router,
)

__all__ = [
    "ALL_ROUTERS",
    "auth_router",
    "dashboard_router",
    "import_router",
    "macro_router",
    "portfolio_router",
    "rebalance_router",
    "settings_router",
    "simulator_router",
    "transaction_router",
]
