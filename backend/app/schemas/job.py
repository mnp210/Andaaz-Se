"""Pydantic v2 schemas for processing jobs."""

from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import ErrorDetail


class JobStatus(StrEnum):
    """Allowed processing job lifecycle statuses."""

    QUEUED = "queued"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class JobStage(StrEnum):
    """Allowed processing pipeline stages."""

    UPLOADING = "uploading"
    TRANSCRIBING = "transcribing"
    EXTRACTING_FRAMES = "extracting_frames"
    VISUAL_ANALYSIS = "visual_analysis"
    ALIGNING = "aligning"
    GENERATING_RECIPE = "generating_recipe"
    VALIDATING = "validating"
    COMPLETED = "completed"


class ProcessVideoResponse(BaseModel):
    """Response returned when video processing is triggered."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "job_id": "job_example",
                "video_id": "vid_example",
                "status": "queued",
            }
        },
    )

    job_id: str = Field(..., min_length=1)
    video_id: str = Field(..., min_length=1)
    status: JobStatus


class JobStatusResponse(BaseModel):
    """Detailed status payload for a processing job."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "job_id": "job_example",
                "status": "processing",
                "stage": "visual_analysis",
                "progress": 65,
                "recipe_id": None,
                "error": None,
            }
        },
    )

    job_id: str = Field(..., min_length=1)
    status: JobStatus
    stage: JobStage
    progress: Annotated[int, Field(ge=0, le=100)]
    recipe_id: str | None = None
    error: ErrorDetail | None = None
