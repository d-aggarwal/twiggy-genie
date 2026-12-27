"""FastAPI application entry point."""

from contextlib import asynccontextmanager
from collections.abc import AsyncIterator
import asyncio
from contextlib import suppress
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings, validate_settings
from app.db import session_scope
from app.errors import AppError
from app.mcp_server import create_mcp_http_app, create_mcp_server, mcp_http_proxy
from app.routes.auth import router as auth_router
from app.routes.cart import router as cart_router
from app.routes.catalog import router as catalog_router
from app.routes.eval import router as eval_router
from app.routes.profile import router as profile_router
from app.routes.orders import router as orders_router
from app.routes.chat import router as chat_router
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
settings = get_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.mcp_allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "Accept",
        "MCP-Session-Id",
        "Last-Event-ID",
        "MCP-Protocol-Version",
    ],
    expose_headers=["MCP-Session-Id"],
)
app.include_router(auth_router)
app.include_router(cart_router)
app.include_router(catalog_router)
app.include_router(eval_router)
app.include_router(profile_router)
app.include_router(orders_router)
app.include_router(chat_router)


WEB_DIST = Path(__file__).resolve().parent.parent / "web" / "dist"


@app.middleware("http")
async def serve_frontend(request: Request, call_next):
    """Serve the built SPA without intercepting API or MCP requests."""

    path = request.url.path
    if path.startswith("/api") or path == "/mcp" or path.startswith("/mcp/"):
        return await call_next(request)

    if WEB_DIST.is_dir():
        requested = (WEB_DIST / path.lstrip("/")).resolve()
        try:
            requested.relative_to(WEB_DIST.resolve())
        except ValueError:
            requested = WEB_DIST / "index.html"
        if requested.is_file():
            return FileResponse(requested)
        index = WEB_DIST / "index.html"
        if index.is_file():
            return FileResponse(index)

    return await call_next(request)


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


_PROTECTED_REST_PREFIXES = (
    "/api/cart",
    "/api/restaurants",
    "/api/profile",
    "/api/orders",
)


def _custom_openapi() -> dict:
    if app.openapi_schema:
        return app.openapi_schema

    schema = get_openapi(
        title=app.title,
        version=app.version,
        routes=app.routes,
    )
    schema.setdefault("components", {}).setdefault("securitySchemes", {})[
        "BearerAuth"
    ] = {
        "type": "http",
        "scheme": "bearer",
    }

    for path, operations in schema.get("paths", {}).items():
        is_protected = path == "/api/auth/logout" or path.startswith(
            _PROTECTED_REST_PREFIXES
        )
        if is_protected:
            for operation in operations.values():
                if isinstance(operation, dict):
                    operation["security"] = [{"BearerAuth": []}]

    app.openapi_schema = schema
    return schema


app.openapi = _custom_openapi


# Mount MCP after all existing API and web routes have been registered.
app.mount("/mcp", mcp_http_proxy)
