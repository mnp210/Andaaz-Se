"""Export synchronized OpenAPI specification, Recipe JSON Schema, and example payloads."""

import json
from pathlib import Path
from typing import Any

import yaml

from app.config import Settings
from app.main import create_app
from app.processing.mock_processor import build_mock_recipe
from app.schemas.common import ErrorDetail, ErrorResponse
from app.schemas.job import (
    JobStage,
    JobStatus,
    JobStatusResponse,
    ProcessVideoResponse,
)
from app.schemas.recipe import RecipeResponse, RecipeStep
from app.schemas.video import VideoUploadResponse
from app.services.recipe_service import EVIDENCE_FRAMES_UNAVAILABLE_WARNING

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONTRACTS_DIR = REPO_ROOT / "contracts"


def build_openapi_dict() -> dict[str, Any]:
    """Generate the canonical OpenAPI schema from the FastAPI application."""
    canonical_app = create_app(Settings(_env_file=None))
    return canonical_app.openapi()


def build_recipe_json_schema() -> dict[str, Any]:
    """Generate the JSON Schema for RecipeResponse."""
    schema = RecipeResponse.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    return schema


def build_contract_examples() -> dict[str, dict[str, Any]]:
    """Build schema-validated contract example dictionaries keyed by filename."""
    upload = VideoUploadResponse(
        video_id="vid_example",
        filename="recipe.mp4",
        status="uploaded",
    )
    job_queued = ProcessVideoResponse(
        job_id="job_example",
        video_id="vid_example",
        status=JobStatus.QUEUED,
    )
    job_processing = JobStatusResponse(
        job_id="job_example",
        status=JobStatus.PROCESSING,
        stage=JobStage.VISUAL_ANALYSIS,
        progress=65,
        recipe_id=None,
        error=None,
    )
    job_completed = JobStatusResponse(
        job_id="job_example",
        status=JobStatus.COMPLETED,
        stage=JobStage.COMPLETED,
        progress=100,
        recipe_id="rcp_example",
        error=None,
    )
    persisted_mock = build_mock_recipe(recipe_id="rcp_example")
    recipe = RecipeResponse(
        recipe_id=persisted_mock.recipe_id,
        title=persisted_mock.title,
        language=persisted_mock.language,
        summary=persisted_mock.summary,
        video_url=None,
        ingredients=persisted_mock.ingredients,
        steps=[
            RecipeStep(
                step_number=s.step_number,
                start_time=s.start_time,
                end_time=s.end_time,
                original_speech=s.original_speech,
                instruction=s.instruction,
                visual_cue=s.visual_cue,
                quantity_status=s.quantity_status,
                speech_confidence=s.speech_confidence,
                visual_confidence=s.visual_confidence,
                alignment_confidence=s.alignment_confidence,
                evidence_frames=[],
            )
            for s in persisted_mock.steps
        ],
        warnings=[*persisted_mock.warnings, EVIDENCE_FRAMES_UNAVAILABLE_WARNING],
    )
    error = ErrorResponse(
        error=ErrorDetail(
            code="VIDEO_NOT_FOUND",
            message="Video not found.",
        )
    )

    return {
        "upload-response.json": upload.model_dump(mode="json"),
        "job-queued.json": job_queued.model_dump(mode="json"),
        "job-processing.json": job_processing.model_dump(mode="json"),
        "job-completed.json": job_completed.model_dump(mode="json"),
        "recipe-response.json": recipe.model_dump(mode="json"),
        "error-response.json": error.model_dump(mode="json"),
    }


def export_contracts(output_dir: Path = DEFAULT_CONTRACTS_DIR) -> None:
    """Write openapi.yaml, recipe.schema.json, and example JSON files to disk."""
    examples_dir = output_dir / "examples"
    examples_dir.mkdir(parents=True, exist_ok=True)

    openapi_path = output_dir / "openapi.yaml"
    openapi_yaml = yaml.safe_dump(
        build_openapi_dict(),
        sort_keys=False,
        allow_unicode=True,
    )
    openapi_path.write_text(openapi_yaml, encoding="utf-8")

    recipe_schema_path = output_dir / "recipe.schema.json"
    recipe_schema_path.write_text(
        json.dumps(build_recipe_json_schema(), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    for filename, payload in build_contract_examples().items():
        target = examples_dir / filename
        target.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )


if __name__ == "__main__":
    export_contracts()
