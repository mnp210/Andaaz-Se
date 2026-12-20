"""Evidence-grounded recipe generation services: deterministic offline mock and Amazon Bedrock Converse."""

import json
import logging
import re
import threading
from typing import Any, Protocol

import boto3
from boto3.exceptions import Boto3Error
from botocore.config import Config
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    NoCredentialsError,
    ParamValidationError,
    PartialCredentialsError,
)
from pydantic import ValidationError

from app.schemas.alignment import AlignmentDocument
from app.schemas.recipe import PersistedRecipe
from app.schemas.recipe_generation import (
    APPROXIMATE_PHRASE_RE,
    GeneratedIngredientDraft,
    GeneratedRecipeDraft,
    GeneratedStepDraft,
    _compute_expected_speech_confidence,
    _compute_expected_visual_confidence,
    detect_evidence_contradictions,
    is_uncertain_visual_text,
    validate_and_build_recipe_response,
)
from app.schemas.transcript import TranscriptDocument, TranscriptSegment
from app.schemas.visual_analysis import VisualAnalysisDocument, VisualObservation

logger = logging.getLogger(__name__)

_AWS_ERRORS: tuple[type[BaseException], ...] = (
    ClientError,
    BotoCoreError,
    Boto3Error,
)

_RETRYABLE_BEDROCK_CODES = frozenset(
    {
        "ThrottlingException",
        "TooManyRequestsException",
        "ModelTimeoutException",
        "ServiceUnavailableException",
        "ServiceUnavailable",
        "InternalServerException",
        "InternalFailure",
        "InternalError",
        "RequestTimeout",
        "ExpiredTokenException",
        "ExpiredToken",
    }
)

_JSON_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)

RECIPE_GENERATION_SYSTEM_PROMPT = (
    "You are an evidence-grounded Indian home-cooking recipe synthesizer for 'Andaaz Se'.\n"
    "Synthesize a structured JSON recipe STRICTLY from the supplied transcript, visual_analysis, and alignment evidence.\n"
    "Mandatory rules:\n"
    "1. Preserve verbatim spoken text in each step's original_speech when source_segment_indices are referenced; set original_speech to null for visual-only steps.\n"
    "2. Write clear cooking instructions without altering meaning and NEVER invent quantities, timings, temperatures, or ingredients.\n"
    "3. Reference ONLY real segment_index values in source_segment_indices, real observation_id values in source_observation_ids, and real frame_key values belonging to those observations in evidence_frame_keys.\n"
    "4. Set step start_time and end_time to the exact bounding timestamps [min_start, max_end] of the referenced source segments/observations.\n"
    "5. Keep speech_confidence, visual_confidence, and alignment_confidence separate. ALWAYS set alignment_confidence to null (alignment_score is a heuristic, not calibrated confidence). Never invent confidence scores; keep missing confidence null.\n"
    "6. Treat approximate phrases ('andaaz se', 'thoda', 'thodi', 'swaad anusaar', 'swad anusar') and visual-only ingredients as unquantified: set quantity=null and use quantity_status in {'andaaz_se_unquantified', 'swaad_anusaar_unquantified', 'approximate_unquantified', 'visual_only_unquantified', 'unknown'}. Use 'spoken_explicit' ONLY when speech states an explicit measurement.\n"
    "7. NEVER promote an uncertain visual observation (e.g., 'likely', 'possibly', 'uncertain', '?') to a confirmed ingredient unless spoken evidence confirms it; note uncertain observations in warnings.\n"
    "8. Flag any contradictory speech and visual evidence in warnings (prefix 'CONTRADICTION_WARNING:') and set has_contradiction=true on affected steps.\n"
    "9. Return ONLY a valid JSON object conforming to GeneratedRecipeDraft (keys: title, language, summary, ingredients, steps, warnings)."
)

# Deterministic Hinglish spoken-ingredient extraction patterns for MockRecipeGenerationService
_KNOWN_SPOKEN_INGREDIENTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Ghee", ("ghee", "घी")),
    ("Cooking oil (tel)", ("tel", "oil", "तेल")),
    ("Cumin seeds (jeera)", ("jeera", "cumin", "जीरा")),
    ("Turmeric powder (haldi)", ("haldi", "turmeric", "हल्दी")),
    ("Salt (namak)", ("namak", "salt", "नमक")),
    ("Boiled potatoes (aloo)", ("aloo", "alu", "potato", "potatoes", "आलू")),
    ("Red chili powder (lal mirch)", ("mirch", "chili", "chilli", "मिर्च")),
    ("Fresh coriander leaves (dhaniya)", ("dhaniya", "coriander", "cilantro", "धनिया")),
    ("Onion (pyaaz)", ("pyaz", "pyaaz", "onion", "प्याज")),
    ("Tomato (tamatar)", ("tamatar", "tomato", "टमाटर")),
    ("Lentils (dal)", ("dal", "lentil", "lentils", "दाल")),
)

_NUMBER_WORDS: dict[str, float] = {
    "ek": 1.0,
    "one": 1.0,
    "एक": 1.0,
    "do": 2.0,
    "two": 2.0,
    "दो": 2.0,
    "teen": 3.0,
    "three": 3.0,
    "तीन": 3.0,
    "char": 4.0,
    "chaar": 4.0,
    "four": 4.0,
    "चार": 4.0,
    "paanch": 5.0,
    "panch": 5.0,
    "five": 5.0,
    "पांच": 5.0,
    "पाँच": 5.0,
    "aadha": 0.5,
    "adha": 0.5,
    "half": 0.5,
    "आधा": 0.5,
}

_UNIT_WORDS: dict[str, str] = {
    "chammach": "tsp",
    "चम्मच": "tsp",
    "tsp": "tsp",
    "tbsp": "tbsp",
    "cup": "cup",
    "katori": "cup",
    "कटोरी": "cup",
}


class RecipeGenerationError(Exception):
    """Structured base error for Task 10 recipe generation and validation failures."""

    def __init__(
        self,
        public_message: str,
        *,
        error_code: str,
        retryable: bool = False,
    ) -> None:
        super().__init__(public_message)
        self.public_message = public_message
        self.error_code = error_code
        self.retryable = retryable


class RecipeGenerationConfigurationError(RecipeGenerationError):
    """Raised on missing model ID, access denied, invalid credentials, or oversized input."""

    def __init__(
        self,
        public_message: str = "Recipe generation service is not configured correctly.",
        *,
        error_code: str = "RECIPE_GENERATION_CONFIGURATION_ERROR",
    ) -> None:
        super().__init__(public_message, error_code=error_code, retryable=False)


class RecipeGenerationUnavailableError(RecipeGenerationError):
    """Raised on Bedrock throttling, timeouts, network failures, or transient 5xx responses."""

    def __init__(
        self,
        public_message: str = "Recipe generation service is temporarily unavailable.",
        *,
        error_code: str = "RECIPE_GENERATION_UNAVAILABLE",
    ) -> None:
        super().__init__(public_message, error_code=error_code, retryable=True)


class RecipeGenerationTruncatedError(RecipeGenerationError):
    """Raised when the Bedrock model stops due to max_tokens truncation."""

    def __init__(self) -> None:
        super().__init__(
            "Recipe generation model response was truncated before completion.",
            error_code="RECIPE_GENERATION_TRUNCATED",
            retryable=False,
        )


class RecipeInsufficientEvidenceError(RecipeGenerationError):
    """Raised when neither transcript segments nor visual observations exist to ground a recipe."""

    def __init__(self) -> None:
        super().__init__(
            "Insufficient speech and visual evidence to generate a grounded recipe.",
            error_code="RECIPE_INSUFFICIENT_EVIDENCE",
            retryable=False,
        )


class RecipeValidationFailedError(RecipeGenerationError):
    """Raised when model output is malformed JSON or violates schema or source-evidence validation."""

    def __init__(
        self,
        public_message: str = "Generated recipe failed schema or source-evidence validation.",
        *,
        error_code: str = "RECIPE_VALIDATION_FAILED",
    ) -> None:
        super().__init__(public_message, error_code=error_code, retryable=False)


def translate_recipe_bedrock_error(exc: BaseException, operation: str) -> RecipeGenerationError:
    """Map boto3/botocore Bedrock exceptions to safe RecipeGenerationError without leaking secrets."""
    code = "unknown"
    http_status: int | None = None

    if isinstance(exc, ClientError):
        code = str(exc.response.get("Error", {}).get("Code", "unknown"))
        http_status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    elif isinstance(exc, (NoCredentialsError, PartialCredentialsError)):
        code = type(exc).__name__
        logger.warning("Bedrock recipe %s failed (aws_error_code=%s)", operation, code)
        return RecipeGenerationConfigurationError()

    logger.warning(
        "Bedrock recipe %s failed (aws_error_code=%s, http_status=%s, error_type=%s)",
        operation,
        code,
        http_status,
        type(exc).__name__,
    )

    if code in _RETRYABLE_BEDROCK_CODES or (http_status is not None and http_status >= 500):
        return RecipeGenerationUnavailableError()
    if isinstance(exc, ClientError):
        return RecipeGenerationConfigurationError()
    return RecipeGenerationUnavailableError()


def build_evidence_prompt_payload(
    *,
    transcript: TranscriptDocument,
    visual_analysis: VisualAnalysisDocument,
    alignment: AlignmentDocument,
) -> dict[str, Any]:
    """Construct a compact, evidence-complete JSON payload for Bedrock Converse."""
    seg_payloads = [
        {
            "segment_index": seg.segment_index,
            "start_time": seg.start_time,
            "end_time": seg.end_time,
            "text": seg.text,
            "speech_confidence": _compute_expected_speech_confidence([seg], transcript),
        }
        for seg in sorted(transcript.segments, key=lambda s: (s.start_time, s.segment_index))
    ]
    obs_payloads = [
        {
            "observation_id": obs.observation_id,
            "start_time": obs.start_time,
            "end_time": obs.end_time,
            "action": obs.action,
            "description": obs.description,
            "visible_ingredients": obs.visible_ingredients,
            "visible_utensils": obs.visible_utensils,
            "visual_confidence": obs.visual_confidence,
            "evidence_frames": [
                {"timestamp": ev.timestamp, "frame_key": ev.frame_key}
                for ev in obs.evidence_frames
            ],
        }
        for obs in sorted(visual_analysis.observations, key=lambda o: (o.start_time, o.observation_id))
    ]
    aligned_links = [
        {
            "segment_index": entry.segment_index,
            "observation_ids": [m.observation_id for m in entry.matched_observations],
            **(
                {
                    "is_uncertain": True,
                    "uncertainty_reasons": list(entry.uncertainty_reasons),
                }
                if entry.is_uncertain
                else {}
            ),
        }
        for entry in alignment.aligned_segments
    ]
    contradictions = detect_evidence_contradictions(transcript, visual_analysis, alignment)
    return {
        "video_id": transcript.video_id,
        "language_code": transcript.language_code,
        "is_silent": transcript.is_silent,
        "transcript_segments": seg_payloads,
        "visual_observations": obs_payloads,
        "aligned_segments": aligned_links,
        "unmatched_transcript_segments": [
            {"segment_index": u.segment_index, "reason": u.reason}
            for u in alignment.unmatched_transcript_segments
        ],
        "unmatched_visual_observations": [
            {"observation_id": u.observation_id, "reason": u.reason}
            for u in alignment.unmatched_visual_observations
        ],
        "alignment_warnings": alignment.warnings,
        "detected_contradictions": contradictions,
    }


def _parse_recipe_converse_response(
    response: dict[str, Any],
) -> GeneratedRecipeDraft:
    """Extract and parse a GeneratedRecipeDraft from a Bedrock Converse response."""
    if not isinstance(response, dict):
        raise RecipeValidationFailedError()

    stop_reason = str(response.get("stopReason") or "").strip().lower()
    if stop_reason == "max_tokens":
        raise RecipeGenerationTruncatedError()

    output = response.get("output")
    message = output.get("message") if isinstance(output, dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list) or not content:
        raise RecipeValidationFailedError(
            "Recipe generation response did not include content blocks."
        )

    text_parts = [
        str(block["text"]).strip()
        for block in content
        if isinstance(block, dict) and isinstance(block.get("text"), str) and block["text"].strip()
    ]
    if not text_parts:
        raise RecipeValidationFailedError(
            "Recipe generation response did not include a JSON text payload."
        )

    raw_text = "\n".join(text_parts).strip()
    cleaned_text = _JSON_FENCE_RE.sub("", raw_text).strip()

    try:
        parsed = json.loads(cleaned_text)
    except json.JSONDecodeError as exc:
        raise RecipeValidationFailedError(
            "Recipe generation model returned invalid JSON."
        ) from exc

    if not isinstance(parsed, dict):
        raise RecipeValidationFailedError(
            "Recipe generation payload must be a JSON object."
        )

    try:
        return GeneratedRecipeDraft.model_validate(parsed)
    except ValidationError as exc:
        raise RecipeValidationFailedError(
            "Recipe generation payload failed schema validation."
        ) from exc


class RecipeGenerationService(Protocol):
    """Pluggable interface for synthesizing and validating structured evidence-grounded recipes."""

    @property
    def provider_name(self) -> str:
        """Identifier of the recipe generation provider ('mock' or 'aws_bedrock')."""

    def generate(
        self,
        *,
        recipe_id: str,
        transcript: TranscriptDocument,
        visual_analysis: VisualAnalysisDocument,
        alignment: AlignmentDocument,
    ) -> PersistedRecipe:
        """Synthesize and strictly validate a PersistedRecipe grounded in source artifacts."""


def _extract_spoken_quantity_for_keyword(
    text: str,
    keyword_aliases: tuple[str, ...],
) -> tuple[float | None, str | None, str]:
    """Deterministically inspect a clause around a spoken ingredient for explicit vs approximate quantity."""
    lower = text.lower()
    alias_pos = -1
    for alias in keyword_aliases:
        idx = lower.find(alias.lower())
        if idx != -1:
            alias_pos = idx
            break

    # Inspect local clause window around the ingredient mention (avoid cross-clause bleeding)
    clauses = re.split(r"[,।.;]|\baur\b|\band\b|और", lower)
    target_clause = lower
    for clause in clauses:
        if any(alias.lower() in clause for alias in keyword_aliases):
            target_clause = clause
            break
    _ = alias_pos

    if re.search(r"swaad\s*anusaar|swad\s*anusar|swaad\s*anusar|स्वाद\s*अनुसार|स्वादानुसार|to\s+taste", target_clause):
        return (None, None, "swaad_anusaar_unquantified")
    if APPROXIMATE_PHRASE_RE.search(target_clause):
        return (None, None, "andaaz_se_unquantified")

    tokens = re.findall(r"[A-Za-z0-9\u0900-\u097F.]+", target_clause)
    found_qty: float | None = None
    found_unit: str | None = None
    for tok in tokens:
        if found_qty is None:
            if tok in _NUMBER_WORDS:
                found_qty = _NUMBER_WORDS[tok]
                continue
            try:
                val = float(tok)
                if val > 0.0:
                    found_qty = val
                    continue
            except ValueError:
                pass
        if tok in _UNIT_WORDS and found_unit is None:
            found_unit = _UNIT_WORDS[tok]

    if found_qty is not None:
        return (found_qty, found_unit, "spoken_explicit")
    return (None, None, "unknown")


class MockRecipeGenerationService:
    """Deterministic offline evidence-grounded recipe generator for local development and tests."""

    def __init__(
        self,
        *,
        simulate_failure: Exception | None = None,
    ) -> None:
        self._simulate_failure = simulate_failure

    @property
    def provider_name(self) -> str:
        return "mock"

    def generate(
        self,
        *,
        recipe_id: str,
        transcript: TranscriptDocument,
        visual_analysis: VisualAnalysisDocument,
        alignment: AlignmentDocument,
    ) -> PersistedRecipe:
        if self._simulate_failure is not None:
            raise self._simulate_failure

        if not transcript.segments and not visual_analysis.observations:
            raise RecipeInsufficientEvidenceError()

        seg_by_idx = {seg.segment_index: seg for seg in transcript.segments}
        obs_by_id = {obs.observation_id: obs for obs in visual_analysis.observations}
        contradictions = detect_evidence_contradictions(transcript, visual_analysis, alignment)
        contradiction_seg_indices: set[int] = set()
        for note in contradictions:
            m = re.search(r"Segment\s+(\d+)", note)
            if m:
                contradiction_seg_indices.add(int(m.group(1)))

        warnings: list[str] = [
            (
                "MOCK_RECIPE_GENERATION_NOTICE: Deterministic offline evidence-grounded recipe "
                "synthesized without contacting Amazon Bedrock."
            )
        ]
        warnings.extend(contradictions)

        if transcript.is_silent or not transcript.segments:
            warnings.append(
                "SILENT_OR_EMPTY_TRANSCRIPT: No spoken transcript segments were available; "
                "steps and ingredients are derived solely from visual observations with unquantified amounts."
            )
        if not visual_analysis.observations:
            warnings.append(
                "MISSING_VISUAL_EVIDENCE: No visual observations were available; "
                "steps and ingredients are derived solely from the speech transcript."
            )
        if alignment.unmatched_transcript_segments:
            warnings.append(
                f"UNMATCHED_SPEECH_NOTICE: {len(alignment.unmatched_transcript_segments)} spoken segment(s) "
                "had no matching visual observation."
            )
        if any(e.is_uncertain for e in alignment.aligned_segments):
            warnings.append(
                "ALIGNMENT_UNCERTAINTY_NOTICE: One or more steps rely on uncertain or proximity-based "
                "speech-to-visual alignment."
            )

        # 1. Build chronological step candidates from aligned segments, unmatched speech, or visual-only
        raw_steps: list[dict[str, Any]] = []

        if transcript.segments:
            for entry in alignment.aligned_segments:
                seg = seg_by_idx[entry.segment_index]
                overlapping_matches = [
                    m
                    for m in entry.matched_observations
                    if m.match_type != "temporal_proximity" and m.observation_id in obs_by_id
                ]
                chosen_matches = (
                    overlapping_matches
                    if overlapping_matches
                    else [
                        m
                        for m in entry.matched_observations[:1]
                        if m.observation_id in obs_by_id
                    ]
                )
                obs_ids = [m.observation_id for m in chosen_matches]
                ref_obs = [obs_by_id[oid] for oid in obs_ids]
                starts = [seg.start_time] + [o.start_time for o in ref_obs]
                ends = [seg.end_time] + [o.end_time for o in ref_obs]
                primary_obs = ref_obs[0] if ref_obs else None
                frame_keys = sorted(
                    {
                        ev.frame_key
                        for o in ref_obs
                        for ev in o.evidence_frames
                    }
                )

                q_status = (
                    "swaad_anusaar_unquantified"
                    if re.search(r"swaad\s*anusaar|swad\s*anusar|स्वाद\s*अनुसार", seg.text, re.IGNORECASE)
                    else (
                        "andaaz_se_unquantified"
                        if APPROXIMATE_PHRASE_RE.search(seg.text)
                        else "spoken_explicit"
                    )
                )
                action_hint = f" ({primary_obs.action.replace('_', ' ')})" if primary_obs else ""
                raw_steps.append(
                    {
                        "start_time": min(starts),
                        "end_time": max(ends),
                        "original_speech": seg.text,
                        "instruction": f"Follow spoken instruction{action_hint}: {seg.text}",
                        "visual_cue": primary_obs.description if primary_obs else None,
                        "quantity_status": q_status,
                        "speech_confidence": _compute_expected_speech_confidence([seg], transcript),
                        "visual_confidence": _compute_expected_visual_confidence(ref_obs) if ref_obs else None,
                        "source_segment_indices": [seg.segment_index],
                        "source_observation_ids": obs_ids,
                        "evidence_frame_keys": frame_keys,
                        "has_contradiction": seg.segment_index in contradiction_seg_indices,
                    }
                )

            for un_seg in alignment.unmatched_transcript_segments:
                seg = seg_by_idx[un_seg.segment_index]
                q_status = (
                    "swaad_anusaar_unquantified"
                    if re.search(r"swaad\s*anusaar|swad\s*anusar|स्वाद\s*अनुसार", seg.text, re.IGNORECASE)
                    else (
                        "andaaz_se_unquantified"
                        if APPROXIMATE_PHRASE_RE.search(seg.text)
                        else "unknown"
                    )
                )
                raw_steps.append(
                    {
                        "start_time": seg.start_time,
                        "end_time": seg.end_time,
                        "original_speech": seg.text,
                        "instruction": f"Follow spoken instruction: {seg.text}",
                        "visual_cue": None,
                        "quantity_status": q_status,
                        "speech_confidence": _compute_expected_speech_confidence([seg], transcript),
                        "visual_confidence": None,
                        "source_segment_indices": [seg.segment_index],
                        "source_observation_ids": [],
                        "evidence_frame_keys": [],
                        "has_contradiction": False,
                    }
                )
        else:
            # Silent video / empty transcript: synthesize steps strictly from visual observations
            for obs in sorted(
                visual_analysis.observations,
                key=lambda o: (o.start_time, o.end_time, o.observation_id),
            ):
                raw_steps.append(
                    {
                        "start_time": obs.start_time,
                        "end_time": obs.end_time,
                        "original_speech": None,
                        "instruction": f"Observed {obs.action.replace('_', ' ')}: {obs.description}",
                        "visual_cue": obs.description,
                        "quantity_status": "visual_only_unquantified",
                        "speech_confidence": None,
                        "visual_confidence": obs.visual_confidence,
                        "source_segment_indices": [],
                        "source_observation_ids": [obs.observation_id],
                        "evidence_frame_keys": [ev.frame_key for ev in obs.evidence_frames],
                        "has_contradiction": False,
                    }
                )

        raw_steps.sort(key=lambda item: (item["start_time"], item["end_time"]))
        step_drafts = [
            GeneratedStepDraft(
                step_number=idx,
                start_time=item["start_time"],
                end_time=item["end_time"],
                original_speech=item["original_speech"],
                instruction=item["instruction"],
                visual_cue=item["visual_cue"],
                quantity_status=item["quantity_status"],
                speech_confidence=item["speech_confidence"],
                visual_confidence=item["visual_confidence"],
                alignment_confidence=None,
                source_segment_indices=item["source_segment_indices"],
                source_observation_ids=item["source_observation_ids"],
                evidence_frame_keys=item["evidence_frame_keys"],
                has_contradiction=item["has_contradiction"],
            )
            for idx, item in enumerate(raw_steps, start=1)
        ]

        # 2. Extract grounded ingredients from spoken segments and confirmed visual observations
        ingredient_drafts: list[GeneratedIngredientDraft] = []
        seen_ing_keys: set[str] = set()

        for seg in sorted(transcript.segments, key=lambda s: s.segment_index):
            seg_lower = seg.text.lower()
            for canonical_name, aliases in _KNOWN_SPOKEN_INGREDIENTS:
                if canonical_name.lower() in seen_ing_keys:
                    continue
                if any(
                    re.search(rf"(?:^|\W){re.escape(alias.lower())}(?:$|\W)", seg_lower)
                    for alias in aliases
                ):
                    qty, unit, q_status = _extract_spoken_quantity_for_keyword(seg.text, aliases)
                    if q_status != "spoken_explicit":
                        warnings.append(
                            f"UNQUANTIFIED_INGREDIENT_NOTICE: '{canonical_name}' quantity left null ({q_status})."
                        )
                    seen_ing_keys.add(canonical_name.lower())
                    ingredient_drafts.append(
                        GeneratedIngredientDraft(
                            name=canonical_name,
                            quantity=qty,
                            unit=unit,
                            quantity_status=q_status,
                            confidence=_compute_expected_speech_confidence([seg], transcript),
                            source_segment_indices=[seg.segment_index],
                            source_observation_ids=[],
                        )
                    )

        for obs in sorted(visual_analysis.observations, key=lambda o: o.observation_id):
            for vis_ing in obs.visible_ingredients:
                cleaned = vis_ing.strip()
                if not cleaned:
                    continue
                if is_uncertain_visual_text(cleaned):
                    warnings.append(
                        f"UNCERTAIN_VISUAL_OBSERVATION: Excluded unconfirmed visual candidate '{cleaned}' "
                        f"in {obs.observation_id} from confirmed ingredients."
                    )
                    continue
                norm_key = cleaned.lower()
                # Skip if already covered by spoken ingredient
                if norm_key in seen_ing_keys or any(
                    tok in key for tok in norm_key.split() if len(tok) > 3 for key in seen_ing_keys
                ):
                    continue
                seen_ing_keys.add(norm_key)
                warnings.append(
                    f"VISUAL_ONLY_INGREDIENT_NOTICE: '{cleaned}' observed visually without spoken quantity; quantity left null."
                )
                ingredient_drafts.append(
                    GeneratedIngredientDraft(
                        name=cleaned.capitalize(),
                        quantity=None,
                        unit=None,
                        quantity_status="visual_only_unquantified",
                        confidence=obs.visual_confidence,
                        source_segment_indices=[],
                        source_observation_ids=[obs.observation_id],
                    )
                )

        # Deduplicate warnings while preserving deterministic order
        dedup_warnings: list[str] = []
        for w in warnings:
            if w not in dedup_warnings:
                dedup_warnings.append(w)

        draft = GeneratedRecipeDraft(
            title="Homestyle Indian Dish (Evidence-Grounded Mock Synthesis)",
            language=transcript.language_code,
            summary=(
                "Evidence-grounded recipe synthesized deterministically from aligned speech "
                "and visual observations in offline mock mode."
            ),
            ingredients=ingredient_drafts,
            steps=step_drafts,
            warnings=dedup_warnings,
        )

        try:
            return validate_and_build_recipe_response(
                draft,
                recipe_id=recipe_id,
                transcript=transcript,
                visual_analysis=visual_analysis,
                alignment=alignment,
            )
        except (ValidationError, ValueError) as exc:
            raise RecipeValidationFailedError(str(exc)) from exc


class BedrockRecipeGenerationService:
    """Amazon Bedrock Runtime Converse API adapter for evidence-grounded recipe synthesis."""

    def __init__(
        self,
        *,
        model_id: str,
        region: str,
        use_json_schema: bool = False,
        max_output_tokens: int = 4096,
        max_input_chars: int = 48_000,
        max_retries: int = 3,
        timeout_seconds: int = 60,
        bedrock_client: Any | None = None,
    ) -> None:
        if not model_id or not model_id.strip():
            raise ValueError(
                "BEDROCK_RECIPE_MODEL_ID or BEDROCK_MODEL_ID must be configured when "
                "RECIPE_GENERATION_PROVIDER=aws_bedrock."
            )
        self._model_id = model_id.strip()
        self._region = region
        self._use_json_schema = use_json_schema
        self._max_output_tokens = max(256, min(max_output_tokens, 8192))
        self._max_input_chars = max(2000, max_input_chars)
        self._max_retries = max(1, max_retries)
        self._timeout_seconds = max(5, timeout_seconds)
        self._bedrock_client = bedrock_client
        self._client_lock = threading.Lock()

    @property
    def provider_name(self) -> str:
        return "aws_bedrock"

    @property
    def model_id(self) -> str:
        return self._model_id

    def _client(self) -> Any:
        if self._bedrock_client is None:
            with self._client_lock:
                if self._bedrock_client is None:
                    session = boto3.session.Session()
                    self._bedrock_client = session.client(
                        "bedrock-runtime",
                        region_name=self._region,
                        config=Config(
                            retries={"max_attempts": self._max_retries, "mode": "standard"},
                            connect_timeout=min(10, self._timeout_seconds),
                            read_timeout=self._timeout_seconds,
                        ),
                    )
        return self._bedrock_client

    @staticmethod
    def _is_structured_output_unsupported(exc: BaseException) -> bool:
        if isinstance(exc, ParamValidationError):
            return True
        if isinstance(exc, ClientError):
            code = str(exc.response.get("Error", {}).get("Code", ""))
            msg = str(exc.response.get("Error", {}).get("Message", "")).lower()
            if code == "ValidationException" and any(
                marker in msg
                for marker in ("outputconfig", "textformat", "json_schema", "jsonschema", "structured output")
            ):
                return True
        return False

    def _invoke_converse(self, evidence_json: str) -> dict[str, Any]:
        user_prompt = (
            "Synthesize an evidence-grounded recipe JSON object from the following verified "
            "transcript, visual_analysis, and alignment payload:\n"
            f"{evidence_json}"
        )
        base_kwargs: dict[str, Any] = {
            "modelId": self._model_id,
            "system": [{"text": RECIPE_GENERATION_SYSTEM_PROMPT}],
            "messages": [{"role": "user", "content": [{"text": user_prompt}]}],
            "inferenceConfig": {
                "temperature": 0.0,
                "maxTokens": self._max_output_tokens,
            },
        }

        if self._use_json_schema:
            schema_kwargs = dict(base_kwargs)
            schema_kwargs["outputConfig"] = {
                "textFormat": {
                    "type": "json_schema",
                    "structure": {
                        "jsonSchema": {
                            "name": "andaaz_se_recipe_draft",
                            "description": "Evidence-grounded Andaaz Se recipe draft",
                            "schema": json.dumps(GeneratedRecipeDraft.model_json_schema()),
                        }
                    },
                }
            }
            try:
                return self._client().converse(**schema_kwargs)
            except (ParamValidationError, *_AWS_ERRORS) as exc:
                if self._is_structured_output_unsupported(exc):
                    logger.info(
                        "Configured Bedrock model/client does not support outputConfig JSON Schema; "
                        "falling back to controlled JSON response mode."
                    )
                else:
                    raise translate_recipe_bedrock_error(exc, "converse") from None

        try:
            return self._client().converse(**base_kwargs)
        except _AWS_ERRORS as exc:
            raise translate_recipe_bedrock_error(exc, "converse") from None

    def generate(
        self,
        *,
        recipe_id: str,
        transcript: TranscriptDocument,
        visual_analysis: VisualAnalysisDocument,
        alignment: AlignmentDocument,
    ) -> PersistedRecipe:
        if not transcript.segments and not visual_analysis.observations:
            raise RecipeInsufficientEvidenceError()

        payload = build_evidence_prompt_payload(
            transcript=transcript,
            visual_analysis=visual_analysis,
            alignment=alignment,
        )
        serialized_payload = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        if len(serialized_payload) > self._max_input_chars:
            raise RecipeGenerationConfigurationError(
                "Aligned evidence payload exceeds configured Bedrock recipe input limit.",
                error_code="RECIPE_PROMPT_TOO_LARGE",
            )

        response = self._invoke_converse(serialized_payload)
        draft = _parse_recipe_converse_response(response)

        try:
            return validate_and_build_recipe_response(
                draft,
                recipe_id=recipe_id,
                transcript=transcript,
                visual_analysis=visual_analysis,
                alignment=alignment,
            )
        except (ValidationError, ValueError) as exc:
            raise RecipeValidationFailedError(
                "Generated recipe failed strict source-evidence validation."
            ) from exc
