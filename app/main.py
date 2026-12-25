"""FastAPI application entry point."""

from contextlib import asynccontextmanager
from collections.abc import AsyncIterator
import asyncio
from contextlib import suppress

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.config import validate_settings
from app.db import session_scope
from app.errors import AppError
from app.mcp_server import create_mcp_http_app, create_mcp_server, mcp_http_proxy
from app.routes.auth import router as auth_router
from app.routes.cart import router as cart_router
from app.routes.catalog import router as catalog_router
from app.routes.eval import router as eval_router
from app.routes.profile import router as profile_router
from app.routes.orders import router as orders_router
from app.services.simulator import advance_active_orders


async def _order_simulator_loop() -> None:
    """Advance active orders in independent, short-lived DB sessions."""

    while True:
        try:
            with session_scope() as session:
                advance_active_orders(session)
                session.commit()
        except asyncio.CancelledError:
            raise
        except Exception:
            # A transient database failure must not kill the application loop.
            pass
        await asyncio.sleep(2)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Validate configuration and run one order simulator per lifespan."""

    validate_settings()
    mcp_server = create_mcp_server()
    mcp_http_proxy.set_app(create_mcp_http_app(mcp_server))
    simulator_task = asyncio.create_task(_order_simulator_loop())
    try:
        async with mcp_server.session_manager.run():
            yield
    finally:
        mcp_http_proxy.clear_app()
        simulator_task.cancel()
        with suppress(asyncio.CancelledError):
            await simulator_task


app = FastAPI(title="Twiggy Genie", lifespan=lifespan)
app.include_router(auth_router)
app.include_router(cart_router)
app.include_router(catalog_router)
app.include_router(eval_router)
app.include_router(profile_router)
app.include_router(orders_router)


@app.exception_handler(AppError)
async def app_error_handler(_: Request, exc: AppError) -> JSONResponse:
    """Convert an application error into a stable structured response."""

    return JSONResponse(
        content={
            "error": {
                "code": exc.code,
                "message": exc.message,
                "next_step": exc.next_step,
            }
        },
        status_code=exc.status_code,
    )


@app.get("/api/health")
async def health() -> dict[str, bool]:
    """Report process health without requiring external services."""

    return {"ok": True}


# Mount MCP after all existing API and web routes have been registered.
app.mount("/mcp", mcp_http_proxy)
