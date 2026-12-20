"""Pydantic v2 models for probed video metadata and extracted media artifact manifests."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class ProbedVideoMetadata(BaseModel):
    """Normalized container, video-stream, and audio-stream metadata from ffprobe."""

    model_config = ConfigDict(extra="forbid")

    duration_seconds: Annotated[float, Field(gt=0.0)]
    size_bytes: Annotated[int, Field(gt=0)]
    container_format: str = Field(..., min_length=1)
    width: Annotated[int, Field(gt=0)]
    height: Annotated[int, Field(gt=0)]
    frame_rate: Annotated[float, Field(gt=0.0)]
    video_codec: str = Field(..., min_length=1)
    has_audio: bool
    audio_codec: str | None = None
    audio_sample_rate: Annotated[int, Field(gt=0)] | None = None
    audio_channels: Annotated[int, Field(gt=0)] | None = None


class ExtractedAudioArtifact(BaseModel):
    """Stored FLAC audio artifact ready for Amazon Transcribe."""

    model_config = ConfigDict(extra="forbid")

    storage_key: str = Field(..., min_length=1)
    format: Literal["flac"] = "flac"
    sample_rate: Annotated[int, Field(gt=0)]
    channels: Annotated[int, Field(ge=1, le=2)]
    size_bytes: Annotated[int, Field(gt=0)]


class ExtractedFrameArtifact(BaseModel):
    """Stored JPEG frame artifact anchored to its original video timeline timestamp."""

    model_config = ConfigDict(extra="forbid")

    frame_id: str = Field(..., min_length=1)
    timestamp_seconds: Annotated[float, Field(ge=0.0)]
    storage_key: str = Field(..., min_length=1)
    size_bytes: Annotated[int, Field(gt=0)]


class MediaArtifactManifest(BaseModel):
    """Complete manifest of probed metadata and stored media artifacts for a video."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
    video_id: str = Field(..., min_length=1)
    storage_backend: str = Field(..., min_length=1)
    original_video_key: str = Field(..., min_length=1)
    source_metadata: ProbedVideoMetadata
    audio: ExtractedAudioArtifact | None = None
    frames: list[ExtractedFrameArtifact] = Field(default_factory=list)
    frame_sample_interval_seconds: Annotated[float, Field(gt=0.0)]
    created_at: str = Field(..., min_length=1)
