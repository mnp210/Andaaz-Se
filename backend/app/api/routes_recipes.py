"""Structured recipe retrieval endpoint."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.dependencies import ServiceContainer, get_container, get_recipe_service
from app.schemas.common import ErrorResponse
from app.schemas.recipe import RecipeResponse
from app.services.recipe_service import RecipeService

router = APIRouter(prefix="/recipes", tags=["recipes"])


@router.get(
    "/{recipe_id}",
    response_model=RecipeResponse,
    responses={
        404: {"model": ErrorResponse, "description": "Recipe not found."},
        500: {"model": ErrorResponse, "description": "Database error."},
    },
)
async def get_recipe(
    recipe_id: str,
    request: Request,
    recipe_service: Annotated[RecipeService, Depends(get_recipe_service)],
    container: Annotated[ServiceContainer, Depends(get_container)],
) -> RecipeResponse:
    """Retrieve and validate a persisted structured recipe."""
    local_media_base_url = (
        f"{str(request.base_url).rstrip('/')}{container.settings.API_V1_PREFIX}"
        if container.storage.backend_name == "local"
        else None
    )
    return recipe_service.get_recipe(
        recipe_id,
        local_media_base_url=local_media_base_url,
    )
