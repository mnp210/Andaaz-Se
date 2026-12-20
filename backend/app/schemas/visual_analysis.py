"""Pydantic v2 schemas for normalized multimodal cooking visual analysis."""

from pathlib import PurePosixPath
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.media import ExtractedFrameArtifact

ConfidenceScore = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]
TimestampSeconds = Annotated[float, Field(ge=0.0, allow_inf_nan=False)]


class VisualEvidenceFrame(BaseModel):
    """Reference to an actual extracted frame supporting a visual observation."""

    model_config = ConfigDict(extra="forbid")

    timestamp: TimestampSeconds
    frame_key: str = Field(..., min_length=1)

    @field_validator("frame_key")
    @classmethod
    def strip_frame_key(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("frame_key must not be blank.")
        return stripped


class VisualObservation(BaseModel):
    """Structured observation of a visible cooking action anchored to original video frames."""

    model_config = ConfigDict(extra="forbid")

    observation_id: str = Field(..., min_length=1)
    start_time: TimestampSeconds
    end_time: TimestampSeconds
    action: str = Field(..., min_length=1)
    description: str = Field(..., min_length=1)
    visible_ingredients: list[str] = Field(default_factory=list)
    visible_utensils: list[str] = Field(default_factory=list)
    visual_confidence: ConfidenceScore | None = None
    evidence_frames: list[VisualEvidenceFrame] = Field(default_factory=list)

    @field_validator("observation_id", "action", "description")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Required observation text field must not be blank.")
        return stripped

    @field_validator("visible_ingredients", "visible_utensils")
    @classmethod
    def clean_string_list(cls, items: list[str]) -> list[str]:
        cleaned: list[str] = []
        seen: set[str] = set()
        for item in items:
            text = str(item).strip()
            if text and text.lower() not in seen:
                cleaned.append(text)
                seen.add(text.lower())
        return cleaned

    @model_validator(mode="after")
    def validate_time_bounds(self) -> "VisualObservation":
        if self.end_time < self.start_time:
            raise ValueError("Observation end_time must be >= start_time.")
        return self


class VisualAnalysisDocument(BaseModel):
    """Normalized visual-analysis artifact stored at videos/{video_id}/visual_analysis.json."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
    analysis_version: str = Field(default="1.0", min_length=1)
    video_id: str = Field(..., min_length=1)
    provider: Literal["mock", "aws_bedrock", "ollama", "none"]
    model_id: str | None = None
    created_at: str = Field(..., min_length=1)
    observations: list[VisualObservation] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    @field_validator("video_id", "analysis_version", "created_at")
    @classmethod
    def strip_required(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Required visual analysis field must not be blank.")
        return stripped


def _normalize_frame_reference_key(raw_ref: str) -> str:
    """Normalize harmless path/quote wrappers without ever inventing a frame identifier."""
    cleaned = raw_ref.strip().strip('"').strip("'").replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    cleaned = cleaned.lstrip("/")
    return cleaned


def _build_manifest_frame_lookup(
    manifest_frames: list[ExtractedFrameArtifact],
) -> tuple[dict[str, ExtractedFrameArtifact], dict[str, ExtractedFrameArtifact]]:
    """Build exact storage_key map plus unambiguous alias map scoped strictly to supplied frames."""
    exact_by_key: dict[str, ExtractedFrameArtifact] = {}
    alias_candidates: dict[str, list[ExtractedFrameArtifact]] = {}

    for frame in manifest_frames:
        exact_by_key[frame.storage_key] = frame
        normalized_key = _normalize_frame_reference_key(frame.storage_key)
        basename = PurePosixPath(normalized_key).name
        aliases = {normalized_key, frame.frame_id.strip()}
        if basename:
            aliases.add(basename)
            stem = PurePosixPath(basename).stem
            if stem:
                aliases.add(stem)
        for alias in aliases:
            if alias:
                alias_candidates.setdefault(alias, []).append(frame)

    unambiguous_aliases = {
        alias: frames[0]
        for alias, frames in alias_candidates.items()
        if len(frames) == 1
    }
    return exact_by_key, unambiguous_aliases


def validate_observations_against_manifest(
    observations: list[VisualObservation],
    manifest_frames: list[ExtractedFrameArtifact],
) -> list[VisualObservation]:
    """Validate that every observation references real manifest frames and uses their original timestamps.

    Model-generated timestamps are never allowed to override the original manifest timestamps.
    Harmless identifier variations (exact frame_id, unique filename, or slash/leading-slash normalization)
    are mapped strictly to supplied manifest frames; unknown, placeholder, or out-of-batch references
    are rejected. Duplicate references to the same manifest frame within one observation are deduplicated.
    """
    exact_by_key, unambiguous_aliases = _build_manifest_frame_lookup(manifest_frames)
    validated: list[VisualObservation] = []

    for obs in observations:
        if not obs.evidence_frames:
            raise ValueError(
                f"Observation '{obs.observation_id}' must reference at least one supplied evidence frame."
            )

        canonical_evidence: list[VisualEvidenceFrame] = []
        seen_keys: set[str] = set()
        for ev in obs.evidence_frames:
            matched = exact_by_key.get(ev.frame_key)
            if matched is None:
                normalized_ref = _normalize_frame_reference_key(ev.frame_key)
                matched = exact_by_key.get(normalized_ref) or unambiguous_aliases.get(
                    normalized_ref
                )
            if matched is None:
                raise ValueError(
                    f"Observation '{obs.observation_id}' references unknown frame_key '{ev.frame_key}'."
                )
            if matched.storage_key in seen_keys:
                continue
            seen_keys.add(matched.storage_key)
            # Enforce exact original-video timestamp from the manifest (never model-invented drift)
            canonical_evidence.append(
                VisualEvidenceFrame(
                    timestamp=matched.timestamp_seconds,
                    frame_key=matched.storage_key,
                )
            )

        canonical_evidence.sort(key=lambda item: (item.timestamp, item.frame_key))
        ev_start = canonical_evidence[0].timestamp
        ev_end = canonical_evidence[-1].timestamp

        validated.append(
            obs.model_copy(
                update={
                    "start_time": ev_start,
                    "end_time": ev_end,
                    "evidence_frames": canonical_evidence,
                }
            )
        )

    validated.sort(key=lambda item: (item.start_time, item.end_time, item.observation_id))
    return validated
