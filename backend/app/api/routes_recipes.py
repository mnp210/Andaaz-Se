"""Structured recipe retrieval endpoint."""

from typing import Annotated

from fastapi import APIRouter, Depends

from app.dependencies import get_recipe_service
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
    recipe_service: Annotated[RecipeService, Depends(get_recipe_service)],
) -> RecipeResponse:
    """Retrieve and validate a persisted structured recipe."""
    return recipe_service.get_recipe(recipe_id)
