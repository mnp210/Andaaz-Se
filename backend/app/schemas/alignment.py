"""Pydantic v2 schemas for deterministic speech-to-visual alignment artifacts."""

import math
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.transcript import TranscriptDocument
from app.schemas.visual_analysis import VisualAnalysisDocument

ConfidenceScore = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]
HeuristicScore = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]
TimestampSeconds = Annotated[float, Field(ge=0.0, allow_inf_nan=False)]
NonNegativeSeconds = Annotated[float, Field(ge=0.0, allow_inf_nan=False)]


class AlignmentEvidenceFrame(BaseModel):
    """Reference to an original-timeline video frame supporting an aligned visual match."""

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


class AlignedVisualMatch(BaseModel):
    """Candidate visual observation matched to a transcript segment."""

    model_config = ConfigDict(extra="forbid")

    observation_id: str = Field(..., min_length=1)
    observation_start_time: TimestampSeconds
    observation_end_time: TimestampSeconds
    match_type: Literal["exact_overlap", "partial_overlap", "temporal_proximity"]
    overlap_seconds: NonNegativeSeconds
    temporal_gap_seconds: NonNegativeSeconds
    temporal_score: HeuristicScore
    semantic_score: HeuristicScore
    combined_score: HeuristicScore
    visual_confidence: ConfidenceScore | None = None
    evidence_frames: list[AlignmentEvidenceFrame] = Field(default_factory=list)
    is_uncertain: bool = False
    uncertainty_reasons: list[str] = Field(default_factory=list)

    @field_validator("observation_id")
    @classmethod
    def strip_observation_id(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("observation_id must not be blank.")
        return stripped

    @model_validator(mode="after")
    def validate_bounds(self) -> "AlignedVisualMatch":
        if self.observation_end_time < self.observation_start_time:
            raise ValueError("observation_end_time must be >= observation_start_time.")
        if self.overlap_seconds > 0.0 and self.temporal_gap_seconds > 0.0:
            raise ValueError(
                "An overlapping match cannot also have a positive temporal_gap_seconds."
            )
        if self.match_type == "temporal_proximity" and self.overlap_seconds > 0.0:
            raise ValueError(
                "temporal_proximity match must have overlap_seconds == 0.0."
            )
        return self


class AlignedSegmentEntry(BaseModel):
    """Spoken transcript segment paired with ranked visual observations, heuristic score, and distinct confidences."""

    model_config = ConfigDict(extra="forbid")

    alignment_id: str = Field(..., min_length=1)
    segment_index: Annotated[int, Field(ge=0)]
    start_time: TimestampSeconds
    end_time: TimestampSeconds
    alignment_score: HeuristicScore | None = None
    speech_confidence: ConfidenceScore | None = None
    visual_confidence: ConfidenceScore | None = None
    alignment_confidence: ConfidenceScore | None = None
    matched_observations: list[AlignedVisualMatch] = Field(default_factory=list)
    evidence_frames: list[AlignmentEvidenceFrame] = Field(default_factory=list)
    is_uncertain: bool = False
    uncertainty_reasons: list[str] = Field(default_factory=list)

    @field_validator("alignment_id")
    @classmethod
    def strip_alignment_id(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("alignment_id must not be blank.")
        return stripped

    @model_validator(mode="after")
    def validate_bounds(self) -> "AlignedSegmentEntry":
        if self.end_time < self.start_time:
            raise ValueError("Aligned segment end_time must be >= start_time.")
        if not self.matched_observations and (
            self.alignment_score is not None or self.alignment_confidence is not None
        ):
            raise ValueError(
                "alignment_score and alignment_confidence must be null when no visual observations matched."
            )
        return self


class UnmatchedTranscriptSegment(BaseModel):
    """Transcript segment retained when no visual observation met the alignment threshold."""

    model_config = ConfigDict(extra="forbid")

    segment_index: Annotated[int, Field(ge=0)]
    start_time: TimestampSeconds
    end_time: TimestampSeconds
    speech_confidence: ConfidenceScore | None = None
    reason: str = Field(..., min_length=1)

    @model_validator(mode="after")
    def validate_bounds(self) -> "UnmatchedTranscriptSegment":
        if self.end_time < self.start_time:
            raise ValueError("Unmatched segment end_time must be >= start_time.")
        return self


class UnmatchedVisualObservation(BaseModel):
    """Visual observation retained when no transcript segment aligned with it."""

    model_config = ConfigDict(extra="forbid")

    observation_id: str = Field(..., min_length=1)
    start_time: TimestampSeconds
    end_time: TimestampSeconds
    visual_confidence: ConfidenceScore | None = None
    evidence_frames: list[AlignmentEvidenceFrame] = Field(default_factory=list)
    reason: str = Field(..., min_length=1)

    @model_validator(mode="after")
    def validate_bounds(self) -> "UnmatchedVisualObservation":
        if self.end_time < self.start_time:
            raise ValueError("Unmatched observation end_time must be >= start_time.")
        return self


class AlignmentMetadata(BaseModel):
    """Deterministic configuration and summary counts for an alignment run."""

    model_config = ConfigDict(extra="forbid")

    algorithm_version: str = Field(default="1.0", min_length=1)
    proximity_window_seconds: NonNegativeSeconds
    temporal_weight: HeuristicScore
    semantic_weight: HeuristicScore
    min_alignment_score: HeuristicScore
    uncertainty_threshold: HeuristicScore
    max_matches_per_segment: Annotated[int, Field(ge=1)]
    transcript_segment_count: Annotated[int, Field(ge=0)]
    visual_observation_count: Annotated[int, Field(ge=0)]
    matched_segment_count: Annotated[int, Field(ge=0)]
    unmatched_segment_count: Annotated[int, Field(ge=0)]
    unmatched_observation_count: Annotated[int, Field(ge=0)]


class AlignmentDocument(BaseModel):
    """Normalized speech-to-visual alignment artifact stored at videos/{video_id}/alignment.json."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
    video_id: str = Field(..., min_length=1)
    transcript_key: str = Field(..., min_length=1)
    visual_analysis_key: str = Field(..., min_length=1)
    created_at: str = Field(..., min_length=1)
    metadata: AlignmentMetadata
    aligned_segments: list[AlignedSegmentEntry] = Field(default_factory=list)
    unmatched_transcript_segments: list[UnmatchedTranscriptSegment] = Field(
        default_factory=list
    )
    unmatched_visual_observations: list[UnmatchedVisualObservation] = Field(
        default_factory=list
    )
    warnings: list[str] = Field(default_factory=list)

    @field_validator("video_id", "transcript_key", "visual_analysis_key", "created_at")
    @classmethod
    def strip_required(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Required alignment field must not be blank.")
        return stripped


def _timestamps_match(left: float, right: float, *, tol: float = 1e-4) -> bool:
    return math.isclose(left, right, rel_tol=0.0, abs_tol=tol)


def validate_alignment_against_sources(
    document: AlignmentDocument,
    transcript: TranscriptDocument,
    visual_analysis: VisualAnalysisDocument,
) -> AlignmentDocument:
    """Validate that every segment, observation, and frame reference exists in the source artifacts."""
    if document.video_id != transcript.video_id or document.video_id != visual_analysis.video_id:
        raise ValueError("Alignment document video_id does not match source artifacts.")

    seg_by_index = {seg.segment_index: seg for seg in transcript.segments}
    obs_by_id = {obs.observation_id: obs for obs in visual_analysis.observations}

    def _validate_obs_frames(obs_id: str, frames: list[AlignmentEvidenceFrame]) -> None:
        source_obs = obs_by_id[obs_id]
        allowed = {
            ev.frame_key: ev.timestamp for ev in source_obs.evidence_frames
        }
        for frame in frames:
            if frame.frame_key not in allowed:
                raise ValueError(
                    f"Alignment references unknown frame_key '{frame.frame_key}' for observation '{obs_id}'."
                )
            if not _timestamps_match(frame.timestamp, allowed[frame.frame_key]):
                raise ValueError(
                    f"Alignment frame timestamp {frame.timestamp} does not match source timestamp "
                    f"{allowed[frame.frame_key]} for '{frame.frame_key}'."
                )

    for entry in document.aligned_segments:
        source_seg = seg_by_index.get(entry.segment_index)
        if source_seg is None:
            raise ValueError(
                f"Aligned segment references unknown segment_index {entry.segment_index}."
            )
        if not (
            _timestamps_match(entry.start_time, source_seg.start_time)
            and _timestamps_match(entry.end_time, source_seg.end_time)
        ):
            raise ValueError(
                f"Aligned segment {entry.segment_index} timestamps do not match transcript timeline."
            )

        allowed_segment_frames: dict[str, float] = {}
        for match in entry.matched_observations:
            source_obs = obs_by_id.get(match.observation_id)
            if source_obs is None:
                raise ValueError(
                    f"Aligned segment {entry.segment_index} references unknown observation_id '{match.observation_id}'."
                )
            if not (
                _timestamps_match(match.observation_start_time, source_obs.start_time)
                and _timestamps_match(match.observation_end_time, source_obs.end_time)
            ):
                raise ValueError(
                    f"Matched observation '{match.observation_id}' timestamps do not match visual analysis."
                )
            _validate_obs_frames(match.observation_id, match.evidence_frames)
            for frame in match.evidence_frames:
                allowed_segment_frames[frame.frame_key] = frame.timestamp

        for frame in entry.evidence_frames:
            if frame.frame_key not in allowed_segment_frames or not _timestamps_match(
                frame.timestamp, allowed_segment_frames[frame.frame_key]
            ):
                raise ValueError(
                    f"Aligned segment {entry.segment_index} references invalid evidence frame '{frame.frame_key}'."
                )

    for unmatched_seg in document.unmatched_transcript_segments:
        source_seg = seg_by_index.get(unmatched_seg.segment_index)
        if source_seg is None:
            raise ValueError(
                f"Unmatched transcript segment references unknown segment_index {unmatched_seg.segment_index}."
            )
        if not (
            _timestamps_match(unmatched_seg.start_time, source_seg.start_time)
            and _timestamps_match(unmatched_seg.end_time, source_seg.end_time)
        ):
            raise ValueError(
                f"Unmatched segment {unmatched_seg.segment_index} timestamps do not match transcript."
            )

    for unmatched_obs in document.unmatched_visual_observations:
        source_obs = obs_by_id.get(unmatched_obs.observation_id)
        if source_obs is None:
            raise ValueError(
                f"Unmatched visual observation references unknown observation_id '{unmatched_obs.observation_id}'."
            )
        if not (
            _timestamps_match(unmatched_obs.start_time, source_obs.start_time)
            and _timestamps_match(unmatched_obs.end_time, source_obs.end_time)
        ):
            raise ValueError(
                f"Unmatched observation '{unmatched_obs.observation_id}' timestamps do not match visual analysis."
            )
        _validate_obs_frames(unmatched_obs.observation_id, unmatched_obs.evidence_frames)

    return document
