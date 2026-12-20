"""Application service container and FastAPI dependency providers."""

from dataclasses import dataclass

from fastapi import Request

from app.config import Settings
from app.processing.mock_processor import MockRecipeProcessor
from app.repositories.database import Database
from app.repositories.job_repository import JobRepository
from app.repositories.recipe_repository import RecipeRepository
from app.repositories.video_repository import VideoRepository
from app.services.job_service import JobService
from app.services.recipe_service import RecipeService
from app.services.storage import VideoStorage
from app.services.storage_factory import build_storage
from app.services.video_service import VideoService


@dataclass(slots=True)
class ServiceContainer:
    """Runtime container holding repositories, storage, and domain services."""

    settings: Settings
    database: Database
    storage: VideoStorage
    video_repo: VideoRepository
    job_repo: JobRepository
    recipe_repo: RecipeRepository
    mock_processor: MockRecipeProcessor
    video_service: VideoService
    job_service: JobService
    recipe_service: RecipeService


def build_service_container(
    settings: Settings,
    *,
    storage: VideoStorage | None = None,
) -> ServiceContainer:
    """Assemble repositories, storage backend, and domain services from Settings."""
    database = Database(settings.DATABASE_URL)
    storage_backend = storage or build_storage(settings)

    video_repo = VideoRepository(database)
    job_repo = JobRepository(database)
    recipe_repo = RecipeRepository(database)

    mock_processor = MockRecipeProcessor(
        video_repo=video_repo,
        job_repo=job_repo,
        recipe_repo=recipe_repo,
    )

    video_service = VideoService(
        video_repo=video_repo,
        storage=storage_backend,
        max_video_mb=settings.MAX_VIDEO_MB,
    )
    job_service = JobService(
        job_repo=job_repo,
        pipeline_mode=settings.PIPELINE_MODE,
    )
    recipe_service = RecipeService(
        recipe_repo=recipe_repo,
        video_repo=video_repo,
        storage=storage_backend,
        presigned_expires_seconds=settings.PRESIGNED_URL_EXPIRES_SECONDS,
    )

    return ServiceContainer(
        settings=settings,
        database=database,
        storage=storage_backend,
        video_repo=video_repo,
        job_repo=job_repo,
        recipe_repo=recipe_repo,
        mock_processor=mock_processor,
        video_service=video_service,
        job_service=job_service,
        recipe_service=recipe_service,
    )


def get_container(request: Request) -> ServiceContainer:
    """Retrieve the active ServiceContainer attached to the FastAPI app state."""
    container: ServiceContainer = request.app.state.container
    return container


def get_video_service(request: Request) -> VideoService:
    """FastAPI dependency returning VideoService."""
    return get_container(request).video_service


def get_job_service(request: Request) -> JobService:
    """FastAPI dependency returning JobService."""
    return get_container(request).job_service


def get_recipe_service(request: Request) -> RecipeService:
    """FastAPI dependency returning RecipeService."""
    return get_container(request).recipe_service
