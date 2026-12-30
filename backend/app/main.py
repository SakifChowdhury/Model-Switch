"""
main.py
-------
FastAPI application entry point.

Startup sequence:
  1. Initialise the database (create tables).
  2. Mount all API routers.
  3. Register global exception handlers.
  4. Configure CORS.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncGenerator

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

# Load local .env files into os.environ (without overwriting existing env vars)
# so BaseProviderAdapter._get_api_key() can find provider keys under uvicorn.
_BACKEND_DIR = Path(__file__).resolve().parent.parent
load_dotenv(_BACKEND_DIR / ".env", override=False)
load_dotenv(_BACKEND_DIR.parent / ".env", override=False)

from app.api import health, models, openai_api, providers, requests_api, router_api
import app.providers  # noqa: F401 - Register provider adapters
from app.config import get_settings
from app.core.exceptions import (
    AllModelsFailedError,
    ConfigurationError,
    NoEligibleModelError,
    ProviderError,
    RouterBaseError,
)
from app.database import ensure_db_initialized, init_db

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Lifespan
# ─────────────────────────────────────────────────────────────────────────────

async def _background_startup_sync() -> None:
    """Non-blocking startup model sync; never crashes or blocks app boot."""
    from app.database import get_session
    from app.services.sync import sync_all_providers

    try:
        async with get_session() as session:
            results = await sync_all_providers(session)
            if results:
                logger.info("Startup model sync completed: %s", results)
    except Exception as exc:
        logger.warning("Startup model sync skipped/failed (non-fatal): %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    import asyncio
    import os

    settings = get_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    logger.info("Starting %s v%s", settings.app_name, settings.app_version)
    if os.getenv("VERCEL"):
        await ensure_db_initialized()
        sync_task = None
    else:
        await init_db()
        sync_task = asyncio.create_task(_background_startup_sync())
    logger.info("Database initialised.")
    yield
    if sync_task is not None and not sync_task.done():
        sync_task.cancel()
    logger.info("Shutting down.")


# ─────────────────────────────────────────────────────────────────────────────
# Application factory
# ─────────────────────────────────────────────────────────────────────────────

def create_app() -> FastAPI:
    import os

    settings = get_settings()

    if os.getenv("VERCEL") and not os.getenv("ROUTER_API_KEY"):
        raise RuntimeError(
            "ROUTER_API_KEY must be set in environment variables when running on Vercel."
        )

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=(
            "Local-first AI Model Router — register multiple providers and models, "
            "route requests to the best available model, and fall back automatically."
        ),
        docs_url="/docs",
        redoc_url="/redoc",
        lifespan=lifespan,
        redirect_slashes=False,
    )

    # ── CORS ──────────────────────────────────────────────────────────────
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ── Routers ───────────────────────────────────────────────────────────
    app.include_router(providers.router, prefix="/api/v1")
    app.include_router(models.router, prefix="/api/v1")
    app.include_router(router_api.router, prefix="/api/v1")
    app.include_router(health.router, prefix="/api/v1")
    app.include_router(requests_api.router, prefix="/api/v1")
    app.include_router(openai_api.router)


    # ── Global exception handlers ─────────────────────────────────────────
    @app.exception_handler(NoEligibleModelError)
    async def _no_eligible_model(request: Request, exc: NoEligibleModelError) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

    @app.exception_handler(AllModelsFailedError)
    async def _all_failed(request: Request, exc: AllModelsFailedError) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "attempted": exc.attempted,
                }
            },
        )

    @app.exception_handler(ProviderError)
    async def _provider_error(request: Request, exc: ProviderError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code or 502,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

    @app.exception_handler(ConfigurationError)
    async def _config_error(request: Request, exc: ConfigurationError) -> JSONResponse:
        return JSONResponse(
            status_code=500,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

    @app.exception_handler(RouterBaseError)
    async def _base_error(request: Request, exc: RouterBaseError) -> JSONResponse:
        return JSONResponse(
            status_code=500,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

    # ── Root probe ────────────────────────────────────────────────────────
    @app.get("/", include_in_schema=False)
    @app.get("/api", include_in_schema=False)
    @app.get("/api/", include_in_schema=False)
    async def root() -> dict:
        return {
            "name": settings.app_name,
            "version": settings.app_version,
            "status": "healthy",
            "docs": "/docs",
            "health": "/api/v1/health",
            "chat": "/api/v1/chat/completions",
        }


    return app


app = create_app()


# ─────────────────────────────────────────────────────────────────────────────
# Dev server entry point
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import uvicorn

    s = get_settings()
    uvicorn.run("app.main:app", host=s.host, port=s.port, reload=s.debug)
