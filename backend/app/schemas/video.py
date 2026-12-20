"""Pydantic v2 schemas for video upload operations."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class VideoUploadResponse(BaseModel):
    """Response returned after a video is uploaded."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "video_id": "vid_example",
                "filename": "recipe.mp4",
                "status": "uploaded",
            }
        },
    )

    video_id: str = Field(..., min_length=1)
    filename: str = Field(..., min_length=1)
    status: Literal["uploaded"] = "uploaded"
