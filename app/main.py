"""FastAPI application entry point."""

from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.config import validate_settings
from app.errors import AppError


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Validate configuration during startup without opening a database."""

    validate_settings()
    yield


app = FastAPI(title="Twiggy Genie", lifespan=lifespan)


@app.exception_handler(AppError)
async def app_error_handler(_: Request, exc: AppError) -> JSONResponse:
    """Convert an application error into a stable structured response."""

    return JSONResponse(
        status_code=400,
        content={
            "error": {
                "code": exc.code,
                "message": exc.message,
                "next_step": exc.next_step,
            }
        },
    )


@app.get("/api/health")
async def health() -> dict[str, bool]:
    """Report process health without requiring external services."""

    return {"ok": True}
