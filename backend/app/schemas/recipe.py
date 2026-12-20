"""Pydantic v2 schemas for persisted and public structured recipes."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ConfidenceScore = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]
TimestampSeconds = Annotated[float, Field(ge=0.0, allow_inf_nan=False)]

PublicQuantityStatus = Literal["observed", "spoken", "inferred", "not_observable"]


class PersistedEvidenceFrame(BaseModel):
    """Internal persisted visual evidence frame stored in SQLite (image_url always null per D-018)."""

    model_config = ConfigDict(extra="forbid")

    timestamp: TimestampSeconds
    image_url: str | None = None


class EvidenceFrame(BaseModel):
    """Public API visual evidence frame anchored to the original video timeline with a usable URL."""

    model_config = ConfigDict(extra="forbid")

    timestamp: TimestampSeconds
    image_url: str = Field(..., min_length=1)

    @field_validator("image_url")
    @classmethod
    def strip_image_url(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Public EvidenceFrame.image_url must not be blank.")
        return stripped


class Ingredient(BaseModel):
    """Structured recipe ingredient without fabricated quantities or confidence."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1)
    quantity: float | str | None = None
    unit: str | None = None
    quantity_status: PublicQuantityStatus = "not_observable"
    confidence: ConfidenceScore | None = None

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Ingredient name must not be blank.")
        return stripped


class PersistedRecipeStep(BaseModel):
    """Internal persisted cooking step preserving unsigned evidence frame timestamps in SQLite."""

    model_config = ConfigDict(extra="forbid")

    step_number: Annotated[int, Field(ge=1)]
    start_time: TimestampSeconds
    end_time: TimestampSeconds
    original_speech: str = ""
    instruction: str = Field(..., min_length=1)
    visual_cue: str | None = None
    quantity_status: PublicQuantityStatus = "not_observable"
    speech_confidence: ConfidenceScore | None = None
    visual_confidence: ConfidenceScore | None = None
    alignment_confidence: ConfidenceScore | None = None
    evidence_frames: list[PersistedEvidenceFrame] = Field(default_factory=list)

    @field_validator("instruction")
    @classmethod
    def strip_instruction(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Step instruction must not be blank.")
        return stripped

    @model_validator(mode="after")
    def validate_time_order(self) -> "PersistedRecipeStep":
        if self.end_time < self.start_time:
            raise ValueError("end_time must be greater than or equal to start_time.")
        return self


class RecipeStep(BaseModel):
    """Public API structured cooking step aligned with speech and visual cues."""

    model_config = ConfigDict(extra="forbid")

    step_number: Annotated[int, Field(ge=1)]
    start_time: TimestampSeconds
    end_time: TimestampSeconds
    original_speech: str = ""
    instruction: str = Field(..., min_length=1)
    visual_cue: str | None = None
    quantity_status: PublicQuantityStatus = "not_observable"
    speech_confidence: ConfidenceScore | None = None
    visual_confidence: ConfidenceScore | None = None
    alignment_confidence: ConfidenceScore | None = None
    evidence_frames: list[EvidenceFrame] = Field(default_factory=list)

    @field_validator("instruction")
    @classmethod
    def strip_instruction(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Step instruction must not be blank.")
        return stripped

    @model_validator(mode="after")
    def validate_time_order(self) -> "RecipeStep":
        if self.end_time < self.start_time:
            raise ValueError("end_time must be greater than or equal to start_time.")
        return self


class PersistedRecipe(BaseModel):
    """Internal persisted recipe stored in SQLite (no signed URLs persisted; frame timestamps retained)."""

    model_config = ConfigDict(extra="forbid")

    recipe_id: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    language: str = Field(default="und", min_length=1)
    summary: str = ""
    video_url: str | None = None
    ingredients: list[Ingredient] = Field(default_factory=list)
    steps: list[PersistedRecipeStep] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    @field_validator("recipe_id", "title", "language")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Required text field must not be blank.")
        return stripped


class RecipeResponse(BaseModel):
    """Complete public structured recipe API response contract."""

    model_config = ConfigDict(extra="forbid")

    recipe_id: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    language: str = Field(default="und", min_length=1)
    summary: str = ""
    video_url: str | None = None
    ingredients: list[Ingredient] = Field(default_factory=list)
    steps: list[RecipeStep] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    @field_validator("recipe_id", "title", "language")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Required text field must not be blank.")
        return stripped


Recipe = RecipeResponse
