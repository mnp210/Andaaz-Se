"""Top-level API v1 router."""

from fastapi import APIRouter

from app.api.routes_health import router as health_router
from app.api.routes_jobs import router as jobs_router
from app.api.routes_media import router as media_router
from app.api.routes_recipes import router as recipes_router
from app.api.routes_videos import router as videos_router
from app.schemas.common import ErrorResponse

api_router = APIRouter(
    responses={
        422: {
            "model": ErrorResponse,
            "description": "Request validation error.",
        }
    }
)
api_router.include_router(health_router)
api_router.include_router(videos_router)
api_router.include_router(jobs_router)
api_router.include_router(recipes_router)
api_router.include_router(media_router)
