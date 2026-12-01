"""PDF Generator Service — FastAPI application factory."""

import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import STATIC_DIR, settings
from app.errors import ServiceError
from app.observability import configure_logging, log_requests
from app.routes import router

logger = logging.getLogger(__name__)


def get_allowed_origins() -> list[str]:
    """Get allowed CORS origins based on environment.

    In dev mode every origin is allowed; otherwise ``ALLOWED_ORIGINS`` is parsed
    as a comma-separated list. An empty list blocks all cross-origin requests.
    """
    if settings.DEV_MODE:
        return ["*"]

    origins = settings.ALLOWED_ORIGINS

    if not origins:
        logger.warning("ALLOWED_ORIGINS is not set! CORS will block all requests.")
        return []

    allowed = [origin.strip() for origin in origins.split(",") if origin.strip()]
    logger.info("CORS Origins configured: %s", allowed)

    return allowed


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    configure_logging(settings.LOG_FORMAT)

    app = FastAPI(
        title=settings.APP_TITLE,
        description=settings.APP_DESCRIPTION,
        version=settings.APP_VERSION,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=get_allowed_origins(),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID"],
    )
    app.middleware("http")(log_requests)

    @app.exception_handler(ServiceError)
    async def handle_service_error(request: Request, error: ServiceError) -> JSONResponse:
        """Return service errors as ``{"detail": ..., "code": ...}``."""
        return JSONResponse(
            status_code=error.status_code,
            content={"detail": error.message, "code": error.code},
            headers=error.headers,
        )

    app.include_router(router)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    return app
