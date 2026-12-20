"""FastAPI application factory and exception handlers."""

from http import HTTPStatus
import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.router import api_router
from app.config import Settings, get_settings
from app.dependencies import build_service_container
from app.errors import AppError
from app.services.storage import VideoStorage

logger = logging.getLogger(__name__)


def _error_payload(code: str, message: str) -> dict[str, dict[str, str]]:
    """Build the standardized API error envelope."""
    return {
        "error": {
            "code": code,
            "message": message,
        }
    }


def _http_error_code(status_code: int) -> str:
    """Map an HTTP status code to a stable uppercase error code."""
    try:
        return HTTPStatus(status_code).name
    except ValueError:
        return "HTTP_ERROR"


def create_app(
    settings: Settings | None = None,
    *,
    storage: VideoStorage | None = None,
) -> FastAPI:
    """Create and configure the FastAPI application."""
    cfg = settings or get_settings()

    application = FastAPI(
        title=cfg.APP_NAME,
        version=cfg.APP_VERSION,
        description=(
            "Backend API for Andaaz Se family-recipe preservation: video upload, "
            "asynchronous job tracking, and validated structured recipe retrieval."
        ),
        docs_url="/docs" if cfg.APP_ENV != "production" else None,
        redoc_url="/redoc" if cfg.APP_ENV != "production" else None,
    )

    application.state.container = build_service_container(cfg, storage=storage)

    application.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_payload(exc.code, exc.message),
        )

    @application.exception_handler(StarletteHTTPException)
    async def http_exception_handler(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        message = exc.detail if isinstance(exc.detail, str) else "Request failed."
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_payload(_http_error_code(exc.status_code), message),
        )

    @application.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=_error_payload("VALIDATION_ERROR", "Invalid request."),
        )

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(
        request: Request, exc: Exception
    ) -> JSONResponse:
        logger.exception("Unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content=_error_payload(
                "INTERNAL_SERVER_ERROR", "An unexpected error occurred."
            ),
        )

    application.include_router(api_router, prefix=cfg.API_V1_PREFIX)
    return application


app = create_app()
