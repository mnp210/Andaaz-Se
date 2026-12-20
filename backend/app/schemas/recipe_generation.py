"""Evidence-grounded internal schemas and strict validators for Task 10 recipe generation.

Public API recipe models in app.schemas.recipe remain completely untouched so
contracts/openapi.yaml and contracts/recipe.schema.json stay 100% synchronized.
"""

import math
import re
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.alignment import AlignmentDocument
from app.schemas.recipe import (
    Ingredient,
    PersistedEvidenceFrame,
    PersistedRecipe,
    PersistedRecipeStep,
    PublicQuantityStatus,
)
from app.schemas.transcript import TranscriptDocument, TranscriptSegment
from app.schemas.visual_analysis import VisualAnalysisDocument, VisualObservation

ConfidenceScore = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]
TimestampSeconds = Annotated[float, Field(ge=0.0, allow_inf_nan=False)]

UNQUANTIFIED_STATUSES: frozenset[str] = frozenset(
    {
        "andaaz_se_unquantified",
        "swaad_anusaar_unquantified",
        "approximate_unquantified",
        "visual_only_unquantified",
        "unknown",
    }
)

ALLOWED_QUANTITY_STATUSES: frozenset[str] = frozenset(
    {"spoken_explicit", *UNQUANTIFIED_STATUSES}
)

INTERNAL_TO_PUBLIC_QUANTITY_STATUS: dict[str, PublicQuantityStatus] = {
    "spoken_explicit": "spoken",
    "andaaz_se_unquantified": "not_observable",
    "swaad_anusaar_unquantified": "not_observable",
    "approximate_unquantified": "not_observable",
    "visual_only_unquantified": "not_observable",
    "unknown": "not_observable",
}

_UNQUANTIFIED_WARNING_DETAILS: dict[str, str] = {
    "andaaz_se_unquantified": "expressed by estimate ('andaaz se' / 'thoda')",
    "swaad_anusaar_unquantified": "expressed to taste ('swaad anusaar')",
    "approximate_unquantified": "expressed approximately without an exact measurement",
    "visual_only_unquantified": "observed visually only without spoken measurement",
    "unknown": "not clearly stated or measurable in the recording",
}


def map_internal_quantity_status(internal_status: str | None) -> PublicQuantityStatus:
    """Deterministically map granular internal quantity_status to the locked public 4-value enum."""
    if internal_status is None:
        return "not_observable"
    if internal_status in INTERNAL_TO_PUBLIC_QUANTITY_STATUS:
        return INTERNAL_TO_PUBLIC_QUANTITY_STATUS[internal_status]
    raise ValueError(f"Unsupported internal quantity_status: {internal_status!r}")


def _build_quantity_distinction_warning(
    *,
    subject: str,
    internal_status: str,
) -> str:
    detail = _UNQUANTIFIED_WARNING_DETAILS.get(
        internal_status,
        "not clearly measurable in the recording",
    )
    return f"QUANTITY_NOTICE ({internal_status}): {subject} quantity is {detail}; amount left null."

APPROXIMATE_PHRASE_RE = re.compile(
    r"\b(?:"
    r"andaaz\s*se|andaz\s*se|thoda(?:\s+sa)?|thodi(?:\s+si)?|"
    r"swaad\s*anusaar|swad\s*anusar|swaad\s*anusar|"
    r"to\s+taste|as\s+needed|by\s+estimate|pinch|chutki"
    r")\b"
    r"|अंदाज़\s*से|अंदाज\s*से|थोड़ा|थोड़ी|स्वाद\s*अनुसार|स्वादानुसार",
    re.IGNORECASE,
)

UNCERTAIN_VISUAL_LABEL_RE = re.compile(
    r"\b(?:likely|possibly|uncertain|maybe|perhaps|unknown|unidentified|guess)\b|\?",
    re.IGNORECASE,
)

_CONFLICTING_ACTION_GROUPS: tuple[tuple[frozenset[str], frozenset[str]], ...] = (
    (
        frozenset({"kaat", "kaato", "काट", "chop", "chopping", "dice", "dicing"}),
        frozenset({"frying", "fry", "boiling", "boil"}),
    ),
    (
        frozenset({"ubal", "ubalo", "उबाल", "boil", "boiling"}),
        frozenset({"chopping", "chop", "frying", "fry"}),
    ),
)

_SPEECH_UTENSIL_CONFLICTS: tuple[tuple[str, str], ...] = (
    ("tawa", "pressure cooker"),
    ("cooker", "tawa"),
    ("oven", "kadhai"),
)

_TOKEN_RE = re.compile(r"[A-Za-z0-9\u0900-\u097F]+")


def is_uncertain_visual_text(text: str) -> bool:
    """Return True when a visual label carries explicit uncertainty qualifiers."""
    return bool(UNCERTAIN_VISUAL_LABEL_RE.search(text))


def detect_evidence_contradictions(
    transcript: TranscriptDocument,
    visual_analysis: VisualAnalysisDocument,
    alignment: AlignmentDocument,
) -> list[str]:
    """Deterministically flag contradictory speech and visual evidence across aligned pairs."""
    seg_by_idx = {seg.segment_index: seg for seg in transcript.segments}
    obs_by_id = {obs.observation_id: obs for obs in visual_analysis.observations}
    contradictions: list[str] = []

    for entry in alignment.aligned_segments:
        seg = seg_by_idx.get(entry.segment_index)
        if seg is None or not entry.matched_observations:
            continue
        primary_match = entry.matched_observations[0]
        obs = obs_by_id.get(primary_match.observation_id)
        if obs is None:
            continue

        speech_tokens = {tok.lower() for tok in _TOKEN_RE.findall(seg.text)}
        visual_action_tokens = {
            tok.lower()
            for tok in _TOKEN_RE.findall(f"{obs.action.replace('_', ' ')} {obs.description}")
        }

        for speech_group, conflicting_visual_group in _CONFLICTING_ACTION_GROUPS:
            if (speech_tokens & speech_group) and (
                obs.action.lower() in conflicting_visual_group
                or (visual_action_tokens & conflicting_visual_group and not (visual_action_tokens & speech_group))
            ):
                contradictions.append(
                    f"CONTRADICTION_WARNING: Segment {seg.segment_index} ({seg.start_time}s-{seg.end_time}s) "
                    f"speech '{seg.text}' conflicts with visual action '{obs.action}' in {obs.observation_id}."
                )
                break

        utensils_lower = {u.lower() for u in obs.visible_utensils}
        for spoken_utensil, conflicting_utensil in _SPEECH_UTENSIL_CONFLICTS:
            if spoken_utensil in speech_tokens and conflicting_utensil in utensils_lower and spoken_utensil not in utensils_lower:
                contradictions.append(
                    f"CONTRADICTION_WARNING: Segment {seg.segment_index} mentions '{spoken_utensil}' "
                    f"but visual observation {obs.observation_id} shows '{conflicting_utensil}'."
                )

    return contradictions


class GeneratedIngredientDraft(BaseModel):
    """Evidence-referenced ingredient produced by a recipe generation provider."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1)
    quantity: float | str | None = None
    unit: str | None = None
    quantity_status: str | None = None
    confidence: ConfidenceScore | None = None
    source_segment_indices: list[Annotated[int, Field(ge=0)]] = Field(default_factory=list)
    source_observation_ids: list[str] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Ingredient name must not be blank.")
        return stripped

    @model_validator(mode="after")
    def validate_quantity_semantics(self) -> "GeneratedIngredientDraft":
        if self.quantity_status is not None and self.quantity_status not in ALLOWED_QUANTITY_STATUSES:
            raise ValueError(f"Unsupported ingredient quantity_status: {self.quantity_status!r}")

        if isinstance(self.quantity, float):
            if not math.isfinite(self.quantity) or self.quantity <= 0.0:
                raise ValueError("Numeric ingredient quantity must be finite and > 0.")
        elif isinstance(self.quantity, str):
            q_strip = self.quantity.strip()
            if not q_strip:
                raise ValueError("String ingredient quantity must not be blank; use null instead.")
            if APPROXIMATE_PHRASE_RE.search(q_strip):
                raise ValueError(
                    "Approximate phrases ('andaaz se', 'thoda', 'swad anusar') must keep quantity=null."
                )

        if self.quantity_status in UNQUANTIFIED_STATUSES and self.quantity is not None:
            raise ValueError(
                f"Ingredient '{self.name}' with status '{self.quantity_status}' must keep quantity=null."
            )

        if self.quantity is not None and self.quantity_status != "spoken_explicit":
            raise ValueError(
                f"Ingredient '{self.name}' specifies a quantity without quantity_status='spoken_explicit'."
            )

        if not self.source_segment_indices and self.quantity is not None:
            raise ValueError(
                f"Visual-only ingredient '{self.name}' must not invent a quantity without spoken evidence."
            )
        return self


class GeneratedStepDraft(BaseModel):
    """Evidence-referenced cooking step produced by a recipe generation provider."""

    model_config = ConfigDict(extra="forbid")

    step_number: Annotated[int, Field(ge=1)]
    start_time: TimestampSeconds
    end_time: TimestampSeconds
    original_speech: str | None = None
    instruction: str = Field(..., min_length=1)
    visual_cue: str | None = None
    quantity_status: str | None = None
    speech_confidence: ConfidenceScore | None = None
    visual_confidence: ConfidenceScore | None = None
    alignment_confidence: ConfidenceScore | None = None
    source_segment_indices: list[Annotated[int, Field(ge=0)]] = Field(default_factory=list)
    source_observation_ids: list[str] = Field(default_factory=list)
    evidence_frame_keys: list[str] = Field(default_factory=list)
    has_contradiction: bool = False

    @field_validator("instruction")
    @classmethod
    def strip_instruction(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Step instruction must not be blank.")
        return stripped

    @model_validator(mode="after")
    def validate_step_invariants(self) -> "GeneratedStepDraft":
        if self.end_time < self.start_time:
            raise ValueError("Step end_time must be >= start_time.")
        if self.alignment_confidence is not None:
            raise ValueError(
                "alignment_confidence must remain null (alignment_score is a heuristic, not calibrated confidence)."
            )
        if self.quantity_status is not None and self.quantity_status not in ALLOWED_QUANTITY_STATUSES:
            raise ValueError(f"Unsupported step quantity_status: {self.quantity_status!r}")
        if not self.source_segment_indices and not self.source_observation_ids:
            raise ValueError(
                f"Step {self.step_number} must cite at least one transcript segment or visual observation."
            )
        return self


class GeneratedRecipeDraft(BaseModel):
    """Structured output contract expected from Mock and Bedrock recipe generators."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(..., min_length=1)
    language: str | None = None
    summary: str | None = None
    ingredients: list[GeneratedIngredientDraft] = Field(default_factory=list)
    steps: list[GeneratedStepDraft] = Field(..., min_length=1)
    warnings: list[str] = Field(default_factory=list)

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Recipe title must not be blank.")
        return stripped


def _compute_expected_speech_confidence(
    segments: list[TranscriptSegment],
    transcript: TranscriptDocument,
) -> float | None:
    """Compute ground-truth mean pronunciation confidence across referenced segments."""
    vals: list[float] = []
    items = transcript.items
    for seg in segments:
        if (
            seg.item_start_index is not None
            and seg.item_end_index is not None
            and seg.item_start_index <= seg.item_end_index < len(items)
        ):
            seg_items = items[seg.item_start_index : seg.item_end_index + 1]
        else:
            seg_items = [
                it
                for it in items
                if it.item_type == "pronunciation"
                and it.start_time is not None
                and it.end_time is not None
                and it.start_time <= seg.end_time
                and it.end_time >= seg.start_time
            ]
        for it in seg_items:
            if it.item_type == "pronunciation" and it.confidence is not None:
                vals.append(it.confidence)
    if not vals:
        return None
    return round(sum(vals) / len(vals), 4)


def _compute_expected_visual_confidence(
    observations: list[VisualObservation],
) -> float | None:
    vals = [obs.visual_confidence for obs in observations if obs.visual_confidence is not None]
    if not vals:
        return None
    return round(sum(vals) / len(vals), 4)


def validate_and_build_recipe_response(
    draft: GeneratedRecipeDraft,
    *,
    recipe_id: str,
    transcript: TranscriptDocument,
    visual_analysis: VisualAnalysisDocument,
    alignment: AlignmentDocument,
) -> PersistedRecipe:
    """Strictly verify all draft references, timestamps, quantities, and confidences against source evidence.

    Never silently repairs fabricated timestamps, unknown references, invented quantities,
    or fabricated confidence values. Raises ValueError on any unsupported evidence.
    """
    if not transcript.segments and not visual_analysis.observations:
        raise ValueError(
            "Cannot generate an evidence-grounded recipe when both transcript and visual analysis are empty."
        )

    seg_by_idx = {seg.segment_index: seg for seg in transcript.segments}
    obs_by_id = {obs.observation_id: obs for obs in visual_analysis.observations}

    # Map frame_key -> (timestamp, obs_id) across all observations
    frame_lookup: dict[str, tuple[float, set[str]]] = {}
    for obs in visual_analysis.observations:
        for ev in obs.evidence_frames:
            ts, owners = frame_lookup.setdefault(ev.frame_key, (ev.timestamp, set()))
            owners.add(obs.observation_id)
            _ = ts

    # 1. Validate ingredients against actual transcript segments & visual observations
    built_ingredients: list[Ingredient] = []
    has_approximate_quantity = False
    distinction_warnings: list[str] = []

    for ing in draft.ingredients:
        if not ing.source_segment_indices and not ing.source_observation_ids:
            raise ValueError(
                f"Ingredient '{ing.name}' has no supporting transcript segment or visual observation."
            )

        ref_segs: list[TranscriptSegment] = []
        for s_idx in ing.source_segment_indices:
            if s_idx not in seg_by_idx:
                raise ValueError(
                    f"Ingredient '{ing.name}' references unknown transcript segment_index {s_idx}."
                )
            ref_segs.append(seg_by_idx[s_idx])

        ref_obs: list[VisualObservation] = []
        for o_id in ing.source_observation_ids:
            if o_id not in obs_by_id:
                raise ValueError(
                    f"Ingredient '{ing.name}' references unknown visual observation_id '{o_id}'."
                )
            ref_obs.append(obs_by_id[o_id])

        # Reject treating an uncertain-only visual observation as a confirmed ingredient
        if not ref_segs:
            if is_uncertain_visual_text(ing.name):
                raise ValueError(
                    f"Uncertain visual observation '{ing.name}' must not be listed as a confirmed ingredient."
                )
            # Check whether every matching visible_ingredient in ref_obs is uncertain
            ing_tokens = {t.lower() for t in _TOKEN_RE.findall(ing.name) if len(t) > 2}
            matched_clean_visual = False
            matched_uncertain_visual = False
            for obs in ref_obs:
                for vis_ing in obs.visible_ingredients:
                    vis_tokens = {t.lower() for t in _TOKEN_RE.findall(vis_ing) if len(t) > 2}
                    if ing_tokens and (ing_tokens & vis_tokens):
                        if is_uncertain_visual_text(vis_ing):
                            matched_uncertain_visual = True
                        else:
                            matched_clean_visual = True
            if matched_uncertain_visual and not matched_clean_visual:
                raise ValueError(
                    f"Visual observation backing ingredient '{ing.name}' is uncertain and lacked spoken confirmation."
                )

        # If referenced speech uses approximate phrases for this ingredient and no explicit number, forbid quantity
        if ref_segs and ing.quantity is not None:
            combined_speech = " ".join(s.text for s in ref_segs)
            # Check if speech has NO digits or explicit Hindi number words when approximate phrases appear
            has_explicit_number = bool(
                re.search(
                    r"\b(?:\d+|ek|do|teen|char|chaar|paanch|panch|aadha|adha|one|two|three|four|five|half)\b"
                    r"|[0-9०-९]+|एक|दो|तीन|चार|पांच|पाँच|आधा",
                    combined_speech,
                    re.IGNORECASE,
                )
            )
            if APPROXIMATE_PHRASE_RE.search(combined_speech) and not has_explicit_number:
                raise ValueError(
                    f"Ingredient '{ing.name}' comes from approximate speech ('{combined_speech}') and must keep quantity=null."
                )

        # Confidence anti-fabrication check on ingredient
        expected_ing_speech_conf = _compute_expected_speech_confidence(ref_segs, transcript) if ref_segs else None
        expected_ing_vis_conf = _compute_expected_visual_confidence(ref_obs) if ref_obs else None
        if ing.confidence is not None:
            valid_sources = [c for c in (expected_ing_speech_conf, expected_ing_vis_conf) if c is not None]
            if not valid_sources or not any(math.isclose(ing.confidence, src, abs_tol=1e-2) for src in valid_sources):
                raise ValueError(
                    f"Ingredient '{ing.name}' contains fabricated confidence {ing.confidence} not backed by source evidence."
                )

        if ing.quantity_status in UNQUANTIFIED_STATUSES or ing.quantity is None:
            has_approximate_quantity = True

        effective_ing_status = ing.quantity_status or (
            "spoken_explicit" if ing.quantity is not None else "unknown"
        )
        public_ing_status = map_internal_quantity_status(effective_ing_status)
        if public_ing_status == "not_observable":
            distinction_warnings.append(
                _build_quantity_distinction_warning(
                    subject=f"Ingredient '{ing.name}'",
                    internal_status=effective_ing_status,
                )
            )

        built_ingredients.append(
            Ingredient(
                name=ing.name,
                quantity=ing.quantity,
                unit=ing.unit.strip() if isinstance(ing.unit, str) and ing.unit.strip() else None,
                quantity_status=public_ing_status,
                confidence=ing.confidence,
            )
        )

    # 2. Validate steps: sequential numbering, original timeline, references, speech, frames, confidences
    expected_numbers = list(range(1, len(draft.steps) + 1))
    actual_numbers = [step.step_number for step in draft.steps]
    if actual_numbers != expected_numbers:
        raise ValueError(
            f"Recipe step numbers must be sequential 1..{len(draft.steps)}, got {actual_numbers}."
        )

    built_steps: list[PersistedRecipeStep] = []
    prev_start: float = -1.0
    any_step_contradiction = False

    for step in draft.steps:
        if step.start_time + 1e-4 < prev_start:
            raise ValueError(
                f"Step {step.step_number} start_time ({step.start_time}) violates chronological timeline order."
            )
        prev_start = step.start_time

        ref_segs = []
        for s_idx in step.source_segment_indices:
            if s_idx not in seg_by_idx:
                raise ValueError(
                    f"Step {step.step_number} references unknown transcript segment_index {s_idx}."
                )
            ref_segs.append(seg_by_idx[s_idx])

        ref_obs = []
        for o_id in step.source_observation_ids:
            if o_id not in obs_by_id:
                raise ValueError(
                    f"Step {step.step_number} references unknown visual observation_id '{o_id}'."
                )
            ref_obs.append(obs_by_id[o_id])

        # Verify timestamps match exact source evidence bounds (no invented timeline drift)
        source_starts = [s.start_time for s in ref_segs] + [o.start_time for o in ref_obs]
        source_ends = [s.end_time for s in ref_segs] + [o.end_time for o in ref_obs]
        expected_start = min(source_starts)
        expected_end = max(source_ends)
        if not (
            math.isclose(step.start_time, expected_start, abs_tol=1e-2)
            and math.isclose(step.end_time, expected_end, abs_tol=1e-2)
        ):
            raise ValueError(
                f"Step {step.step_number} timestamps ({step.start_time}..{step.end_time}) do not match "
                f"referenced source bounds ({expected_start}..{expected_end})."
            )

        # Verify original_speech fidelity
        if not ref_segs:
            if step.original_speech is not None and step.original_speech.strip():
                raise ValueError(
                    f"Step {step.step_number} has no transcript segments and must keep original_speech=null."
                )
            if step.speech_confidence is not None:
                raise ValueError(
                    f"Step {step.step_number} has no transcript segments and must keep speech_confidence=null."
                )
            canonical_speech = None
        else:
            if step.original_speech is None or not step.original_speech.strip():
                raise ValueError(
                    f"Step {step.step_number} references transcript segments and must preserve original_speech."
                )
            canonical_speech = step.original_speech.strip()
            for seg in ref_segs:
                if seg.text.strip() not in canonical_speech:
                    raise ValueError(
                        f"Step {step.step_number} original_speech omits or alters referenced transcript segment {seg.segment_index}."
                    )

        # Verify visual_cue & visual_confidence when no visual observations are referenced
        if not ref_obs:
            if step.visual_cue is not None and step.visual_cue.strip():
                raise ValueError(
                    f"Step {step.step_number} has no visual observations and must keep visual_cue=null."
                )
            if step.visual_confidence is not None:
                raise ValueError(
                    f"Step {step.step_number} has no visual observations and must keep visual_confidence=null."
                )
            if step.evidence_frame_keys:
                raise ValueError(
                    f"Step {step.step_number} has no visual observations and cannot reference evidence frames."
                )

        # Verify speech_confidence and visual_confidence are never fabricated or copied across modalities
        expected_speech_conf = _compute_expected_speech_confidence(ref_segs, transcript) if ref_segs else None
        if expected_speech_conf is None and step.speech_confidence is not None:
            raise ValueError(
                f"Step {step.step_number} fabricated speech_confidence={step.speech_confidence} when source has null."
            )
        if (
            expected_speech_conf is not None
            and step.speech_confidence is not None
            and not math.isclose(step.speech_confidence, expected_speech_conf, abs_tol=1e-2)
        ):
            raise ValueError(
                f"Step {step.step_number} speech_confidence={step.speech_confidence} does not match source {expected_speech_conf}."
            )

        expected_vis_conf = _compute_expected_visual_confidence(ref_obs) if ref_obs else None
        if expected_vis_conf is None and step.visual_confidence is not None:
            raise ValueError(
                f"Step {step.step_number} fabricated visual_confidence={step.visual_confidence} when source has null."
            )
        if (
            expected_vis_conf is not None
            and step.visual_confidence is not None
            and not math.isclose(step.visual_confidence, expected_vis_conf, abs_tol=1e-2)
        ):
            raise ValueError(
                f"Step {step.step_number} visual_confidence={step.visual_confidence} does not match source {expected_vis_conf}."
            )

        # Verify every evidence_frame_key exists and belongs to one of step.source_observation_ids
        ref_obs_id_set = {o.observation_id for o in ref_obs}
        step_frames: list[PersistedEvidenceFrame] = []
        seen_frame_keys: set[str] = set()
        for fkey in step.evidence_frame_keys:
            clean_key = fkey.strip()
            if clean_key not in frame_lookup:
                raise ValueError(
                    f"Step {step.step_number} references unknown evidence_frame_key '{clean_key}'."
                )
            frame_ts, owner_obs_ids = frame_lookup[clean_key]
            if not (owner_obs_ids & ref_obs_id_set):
                raise ValueError(
                    f"Step {step.step_number} evidence frame '{clean_key}' does not belong to its referenced observations."
                )
            if clean_key not in seen_frame_keys:
                seen_frame_keys.add(clean_key)
                # PersistedEvidenceFrame stores timestamp only; image_url is resolved dynamically at response time (D-018)
                step_frames.append(PersistedEvidenceFrame(timestamp=frame_ts, image_url=None))

        step_frames.sort(key=lambda ef: ef.timestamp)
        if step.has_contradiction:
            any_step_contradiction = True

        effective_step_status = step.quantity_status or "unknown"
        public_step_status = map_internal_quantity_status(effective_step_status)
        if public_step_status == "not_observable":
            distinction_warnings.append(
                _build_quantity_distinction_warning(
                    subject=f"Step {step.step_number}",
                    internal_status=effective_step_status,
                )
            )

        built_steps.append(
            PersistedRecipeStep(
                step_number=step.step_number,
                start_time=expected_start,
                end_time=expected_end,
                # Public contract requires string; silent/visual-only steps emit "" honestly while keeping speech_confidence=None
                original_speech=canonical_speech if canonical_speech is not None else "",
                instruction=step.instruction,
                visual_cue=step.visual_cue.strip() if isinstance(step.visual_cue, str) and step.visual_cue.strip() else None,
                quantity_status=public_step_status,
                speech_confidence=step.speech_confidence,
                visual_confidence=step.visual_confidence,
                alignment_confidence=None,
                evidence_frames=step_frames,
            )
        )

    # 3. Validate warnings cover detected contradictions, silent/missing modalities, and uncertainty
    cleaned_warnings = [w.strip() for w in draft.warnings if isinstance(w, str) and w.strip()]
    detected_contradictions = detect_evidence_contradictions(transcript, visual_analysis, alignment)

    if (any_step_contradiction or detected_contradictions) and not any(
        "contradict" in w.lower() or "conflict" in w.lower() for w in cleaned_warnings
    ):
        raise ValueError(
            "Contradictory speech and visual evidence was detected, but warnings do not flag the contradiction."
        )

    requires_warning = bool(
        not transcript.segments
        or transcript.is_silent
        or not visual_analysis.observations
        or has_approximate_quantity
        or alignment.unmatched_transcript_segments
        or any(e.is_uncertain for e in alignment.aligned_segments)
    )
    if requires_warning and not cleaned_warnings:
        raise ValueError(
            "Recipe contains unquantified, missing-modality, or uncertain evidence and must include warnings."
        )

    for dw in distinction_warnings:
        if dw not in cleaned_warnings:
            cleaned_warnings.append(dw)

    resolved_language = (
        draft.language.strip()
        if isinstance(draft.language, str) and draft.language.strip()
        else (
            transcript.language_code.strip()
            if isinstance(transcript.language_code, str) and transcript.language_code.strip()
            else "und"
        )
    )
    resolved_summary = (
        draft.summary.strip()
        if isinstance(draft.summary, str) and draft.summary.strip()
        else ""
    )

    return PersistedRecipe(
        recipe_id=recipe_id,
        title=draft.title,
        language=resolved_language,
        summary=resolved_summary,
        video_url=None,
        ingredients=built_ingredients,
        steps=built_steps,
        warnings=cleaned_warnings,
    )
