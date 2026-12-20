"""Tests verifying contracts/ files remain synchronized with FastAPI and Pydantic models."""

import json

import yaml

from app.contracts import (
    DEFAULT_CONTRACTS_DIR,
    build_openapi_dict,
    build_recipe_json_schema,
)
from app.schemas.common import ErrorResponse
from app.schemas.job import JobStatusResponse, ProcessVideoResponse
from app.schemas.recipe import RecipeResponse
from app.schemas.video import VideoUploadResponse


def test_openapi_yaml_is_synchronized_with_fastapi_app() -> None:
    """contracts/openapi.yaml matches the live FastAPI OpenAPI document."""
    openapi_path = DEFAULT_CONTRACTS_DIR / "openapi.yaml"
    assert openapi_path.is_file()

    persisted_spec = yaml.safe_load(openapi_path.read_text(encoding="utf-8"))
    live_spec = build_openapi_dict()

    expected_paths = {
        "/api/v1/health",
        "/api/v1/videos",
        "/api/v1/videos/{video_id}/process",
        "/api/v1/jobs/{job_id}",
        "/api/v1/recipes/{recipe_id}",
        "/api/v1/media/videos/{video_id}/frames/{frame_id}.jpg",
        "/api/v1/media/videos/{video_id}/video",
    }
    assert set(live_spec["paths"].keys()) == expected_paths
    assert persisted_spec == live_spec


def test_recipe_json_schema_is_synchronized_with_pydantic_model() -> None:
    """contracts/recipe.schema.json matches RecipeResponse.model_json_schema()."""
    schema_path = DEFAULT_CONTRACTS_DIR / "recipe.schema.json"
    assert schema_path.is_file()

    persisted_schema = json.loads(schema_path.read_text(encoding="utf-8"))
    assert persisted_schema == build_recipe_json_schema()


def test_contract_example_payloads_validate_against_pydantic_schemas() -> None:
    """Every JSON fixture in contracts/examples/ validates against its Pydantic v2 model."""
    examples_dir = DEFAULT_CONTRACTS_DIR / "examples"

    upload = VideoUploadResponse.model_validate_json(
        (examples_dir / "upload-response.json").read_text(encoding="utf-8")
    )
    assert upload.status == "uploaded"

    queued = ProcessVideoResponse.model_validate_json(
        (examples_dir / "job-queued.json").read_text(encoding="utf-8")
    )
    assert queued.status.value == "queued"

    processing = JobStatusResponse.model_validate_json(
        (examples_dir / "job-processing.json").read_text(encoding="utf-8")
    )
    assert processing.status.value == "processing"

    completed = JobStatusResponse.model_validate_json(
        (examples_dir / "job-completed.json").read_text(encoding="utf-8")
    )
    assert completed.status.value == "completed"
    assert completed.progress == 100

    recipe = RecipeResponse.model_validate_json(
        (examples_dir / "recipe-response.json").read_text(encoding="utf-8")
    )
    assert recipe.recipe_id == "rcp_example"

    error = ErrorResponse.model_validate_json(
        (examples_dir / "error-response.json").read_text(encoding="utf-8")
    )
    assert error.error.code == "VIDEO_NOT_FOUND"
