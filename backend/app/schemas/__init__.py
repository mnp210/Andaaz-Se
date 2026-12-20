"""Public exports for Pydantic v2 API schemas."""

from app.schemas.alignment import (
    AlignedSegmentEntry,
    AlignedVisualMatch,
    AlignmentDocument,
    AlignmentEvidenceFrame,
    AlignmentMetadata,
    UnmatchedTranscriptSegment,
    UnmatchedVisualObservation,
    validate_alignment_against_sources,
)
from app.schemas.common import ErrorDetail, ErrorResponse, HealthResponse
from app.schemas.job import (
    JobStage,
    JobStatus,
    JobStatusResponse,
    ProcessVideoResponse,
)
from app.schemas.media import (
    ExtractedAudioArtifact,
    ExtractedFrameArtifact,
    MediaArtifactManifest,
    ProbedVideoMetadata,
)
from app.schemas.recipe import (
    EvidenceFrame,
    Ingredient,
    PersistedEvidenceFrame,
    PersistedRecipe,
    PersistedRecipeStep,
    PublicQuantityStatus,
    Recipe,
    RecipeResponse,
    RecipeStep,
)
from app.schemas.recipe_generation import (
    INTERNAL_TO_PUBLIC_QUANTITY_STATUS,
    GeneratedIngredientDraft,
    GeneratedRecipeDraft,
    GeneratedStepDraft,
    detect_evidence_contradictions,
    map_internal_quantity_status,
    validate_and_build_recipe_response,
)
from app.schemas.transcript import (
    TranscriptDocument,
    TranscriptItem,
    TranscriptSegment,
    normalize_aws_transcribe_output,
)
from app.schemas.video import VideoUploadResponse
from app.schemas.visual_analysis import (
    VisualAnalysisDocument,
    VisualEvidenceFrame,
    VisualObservation,
    validate_observations_against_manifest,
)

__all__ = [
    "AlignedSegmentEntry",
    "AlignedVisualMatch",
    "AlignmentDocument",
    "AlignmentEvidenceFrame",
    "AlignmentMetadata",
    "ErrorDetail",
    "ErrorResponse",
    "EvidenceFrame",
    "ExtractedAudioArtifact",
    "ExtractedFrameArtifact",
    "GeneratedIngredientDraft",
    "GeneratedRecipeDraft",
    "GeneratedStepDraft",
    "HealthResponse",
    "INTERNAL_TO_PUBLIC_QUANTITY_STATUS",
    "Ingredient",
    "JobStage",
    "JobStatus",
    "JobStatusResponse",
    "MediaArtifactManifest",
    "PersistedEvidenceFrame",
    "PersistedRecipe",
    "PersistedRecipeStep",
    "ProbedVideoMetadata",
    "ProcessVideoResponse",
    "PublicQuantityStatus",
    "Recipe",
    "RecipeResponse",
    "RecipeStep",
    "TranscriptDocument",
    "TranscriptItem",
    "TranscriptSegment",
    "UnmatchedTranscriptSegment",
    "UnmatchedVisualObservation",
    "VideoUploadResponse",
    "VisualAnalysisDocument",
    "VisualEvidenceFrame",
    "VisualObservation",
    "detect_evidence_contradictions",
    "map_internal_quantity_status",
    "normalize_aws_transcribe_output",
    "validate_alignment_against_sources",
    "validate_and_build_recipe_response",
    "validate_observations_against_manifest",
]
