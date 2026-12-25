"""FastAPI application entry point."""

from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.config import validate_settings
from app.errors import AppError
from app.routes.auth import router as auth_router
from app.routes.cart import router as cart_router
from app.routes.catalog import router as catalog_router
from app.routes.eval import router as eval_router
from app.routes.profile import router as profile_router
from app.routes.orders import router as orders_router


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Validate configuration during startup without opening a database."""

    validate_settings()
    yield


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
