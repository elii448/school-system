"""Application factory: middleware, problem+json handlers, router registration."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import settings
from app.database import engine
from app.errors import PROBLEM_JSON, AppError, NotFound, ValidationFailed
from app.routers import ROUTERS, health

API_PREFIX = "/api/v1"
REQUEST_ID_HEADER = "X-Request-ID"


class RequestIDMiddleware(BaseHTTPMiddleware):
    """Echo ``X-Request-ID`` (or mint one) on every response."""

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = request.headers.get(REQUEST_ID_HEADER) or uuid.uuid4().hex
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers[REQUEST_ID_HEADER] = request_id
        return response


def _json(
    request: Request, *, status: int, body: dict[str, object], headers: dict[str, str] | None = None
) -> JSONResponse:
    merged = {REQUEST_ID_HEADER: getattr(request.state, "request_id", "")}
    if headers:
        merged.update(headers)
    return JSONResponse(status_code=status, content=body, headers=merged, media_type=PROBLEM_JSON)


def _register_error_handlers(application: FastAPI) -> None:
    @application.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError) -> JSONResponse:
        return _json(
            request, status=exc.status_code, body=exc.problem(), headers=exc.headers or None
        )

    @application.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            {
                "loc": list(error.get("loc", ())),
                "message": error.get("msg", ""),
                "type": error.get("type", ""),
            }
            for error in exc.errors()
        ]
        problem = ValidationFailed("Request validation failed", errors=details)
        return _json(request, status=problem.status_code, body=problem.problem())

    @application.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        # Keep the framework's own 404/405 inside the same problem+json envelope.
        problem = NotFound(str(exc.detail), status_code=exc.status_code)
        return _json(
            request,
            status=problem.status_code,
            body=problem.problem(),
            headers=dict(exc.headers or {}),
        )


@asynccontextmanager
async def lifespan(_application: FastAPI) -> AsyncIterator[None]:
    yield
    await engine.dispose()


def create_app() -> FastAPI:
    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=f"{API_PREFIX}/docs",
        redoc_url=None,
        lifespan=lifespan,
    )
    application.add_middleware(RequestIDMiddleware)
    _register_error_handlers(application)

    # Unauthenticated health, registered before the versioned routers so nothing
    # can shadow it, and mounted a second time under /api/v1.
    application.include_router(health.router, tags=["health"])
    application.include_router(health.router, prefix=API_PREFIX, tags=["health"])

    for module, prefix, tag in ROUTERS:
        application.include_router(module.router, prefix=f"{API_PREFIX}{prefix}", tags=[tag])

    return application


app = create_app()
