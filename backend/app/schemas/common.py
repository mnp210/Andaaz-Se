"""Shared API response and error schemas."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class HealthResponse(BaseModel):
    """Health check response payload."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"] = "ok"


class ErrorDetail(BaseModel):
    """Inner error code and human-readable message."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(..., min_length=1, examples=["VIDEO_NOT_FOUND"])
    message: str = Field(..., min_length=1, examples=["Video not found."])


class ErrorResponse(BaseModel):
    """Standardized API error envelope."""

    model_config = ConfigDict(extra="forbid")

    error: ErrorDetail
