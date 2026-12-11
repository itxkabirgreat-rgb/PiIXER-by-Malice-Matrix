"""GRABPIC FastAPI application entrypoint."""

from __future__ import annotations

import logging
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.api import auth, events, health, photos, processing, public, qr, storage
from app.core.config import Settings, get_settings
from app.core.database import dispose_engine
from app.core.exceptions import AppError
from app.core.logging import (
    configure_logging,
    event_id_ctx,
    get_logger,
    log_event,
    request_id_ctx,
    user_id_ctx,
)
from app.schemas.common import ErrorResponse

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging(settings.log_level)
    settings.local_storage_root.mkdir(parents=True, exist_ok=True)
    log_event(
        logger,
        logging.INFO,
        "GRABPIC backend starting",
        app_env=settings.app_env,
        local_storage_path=str(settings.local_storage_root),
        s3_configured=settings.is_s3_configured,
    )
    yield
    await dispose_engine()
    log_event(logger, logging.INFO, "GRABPIC backend stopped")


def create_app(settings_override: Settings | None = None) -> FastAPI:
    settings = settings_override or get_settings()
    docs_url = "/docs" if (settings.enable_swagger and settings.app_env != "production") else None
    redoc_url = "/redoc" if (settings.enable_swagger and settings.app_env != "production") else None
    openapi_url = (
        "/openapi.json" if (settings.enable_swagger and settings.app_env != "production") else None
    )

    app = FastAPI(
        title="GRABPIC API",
        version="0.1.0",
        description=(
            "GRABPIC Phase 1 API — Auth, Events, Dual Storage, Dynamic QR, and Bulk Photo Uploads"
        ),
        docs_url=docs_url,
        redoc_url=redoc_url,
        openapi_url=openapi_url,
        lifespan=lifespan,
    )
    if settings_override is not None:
        app.dependency_overrides[get_settings] = lambda: settings_override

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token", "X-Request-ID", "X-Internal-Token"],
    )

    @app.middleware("http")
    async def request_context_middleware(request: Request, call_next):
        req_id = request.headers.get("x-request-id") or str(uuid.uuid4())
        tok_req = request_id_ctx.set(req_id)
        tok_usr = user_id_ctx.set(None)
        tok_evt = event_id_ctx.set(None)
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = req_id
            response.headers.setdefault("X-Content-Type-Options", "nosniff")
            response.headers.setdefault("X-Frame-Options", "DENY")
            return response
        finally:
            request_id_ctx.reset(tok_req)
            user_id_ctx.reset(tok_usr)
            event_id_ctx.reset(tok_evt)

    @app.exception_handler(AppError)
    async def handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        log_event(
            logger,
            logging.WARNING,
            "Handled domain error",
            error_code=exc.error_code,
            status_code=exc.status_code,
        )
        body = ErrorResponse(
            error_code=exc.error_code,
            message=exc.message,
            request_id=request_id_ctx.get(),
            details=exc.details,
        )
        return JSONResponse(status_code=exc.status_code, content=body.model_dump())

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        errors = [
            {
                "field": ".".join(str(part) for part in err.get("loc", [])),
                "message": err.get("msg", "Invalid value"),
            }
            for err in exc.errors()
        ]
        log_event(logger, logging.WARNING, "Request validation failed", error_count=len(errors))
        body = ErrorResponse(
            error_code="validation_error",
            message="Input validation failed",
            request_id=request_id_ctx.get(),
            details={"errors": errors},
        )
        return JSONResponse(status_code=422, content=body.model_dump())

    @app.exception_handler(SQLAlchemyError)
    async def handle_db_error(_request: Request, exc: SQLAlchemyError) -> JSONResponse:
        log_event(
            logger,
            logging.ERROR,
            "Database exception intercepted",
            exception_type=exc.__class__.__name__,
        )
        body = ErrorResponse(
            error_code="database_error",
            message="A database error occurred while processing the request",
            request_id=request_id_ctx.get(),
        )
        return JSONResponse(status_code=500, content=body.model_dump())

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_request: Request, exc: Exception) -> JSONResponse:
        log_event(
            logger,
            logging.ERROR,
            "Unhandled internal exception",
            exception_type=exc.__class__.__name__,
        )
        body = ErrorResponse(
            error_code="internal_server_error",
            message="An unexpected internal error occurred",
            request_id=request_id_ctx.get(),
        )
        return JSONResponse(status_code=500, content=body.model_dump())

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(events.router)
    app.include_router(storage.router)
    app.include_router(photos.router)
    app.include_router(processing.router)
    app.include_router(qr.router)
    app.include_router(public.router)

    return app


app = create_app()
