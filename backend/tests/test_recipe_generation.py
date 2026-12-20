"""Comprehensive tests for Task 10: evidence-grounded recipe generation, strict validation, and worker D-023 completion."""

from collections.abc import Callable, Iterator
import json
import logging
from pathlib import Path
from typing import Any

import boto3
from botocore.exceptions import ClientError, NoCredentialsError
from fastapi.testclient import TestClient
from moto import mock_aws
from pydantic import ValidationError
import pytest

from app.config import Settings
from app.dependencies import ServiceContainer
from app.main import create_app
from app.schemas.alignment import AlignmentDocument
from app.schemas.job import JobStage, JobStatus
from app.schemas.recipe_generation import (
    GeneratedIngredientDraft,
    GeneratedRecipeDraft,
    GeneratedStepDraft,
    detect_evidence_contradictions,
    validate_and_build_recipe_response,
)
from app.schemas.transcript import TranscriptDocument, TranscriptItem, TranscriptSegment
from app.schemas.visual_analysis import (
    VisualAnalysisDocument,
    VisualEvidenceFrame,
    VisualObservation,
)
from app.services.alignment import DeterministicAlignmentService, load_alignment
from app.services.recipe_generation import (
    BedrockRecipeGenerationService,
    MockRecipeGenerationService,
    RecipeGenerationConfigurationError,
    RecipeGenerationTruncatedError,
    RecipeGenerationUnavailableError,
    RecipeInsufficientEvidenceError,
    RecipeValidationFailedError,
)
from app.services.recipe_generation_factory import build_recipe_generation_service
from app.services.storage_keys import frame_id_for_timestamp, frame_key
from app.services.transcription import load_transcript
from app.services.visual_analysis import load_visual_analysis
from app.worker.runner import build_worker_runner
from tests.test_ffmpeg_media import SAMPLE_VIDEO_BYTES, _ffprobe_json, _install_mock_ffmpeg

BUCKET = "andaaz-recipe-gen-test-bucket"
REGION = "ap-south-1"
SAMPLE_MODEL_ID = "example.recipe-model-v1:0"


def _bedrock_error(code: str, message: str = "secret-aws-detail", status: int = 400) -> ClientError:
    return ClientError(
        {
            "Error": {"Code": code, "Message": message},
            "ResponseMetadata": {"HTTPStatusCode": status},
        },
        "Converse",
    )


class _FakeBedrockRecipeClient:
    """In-memory programmable stand-in for boto3's bedrock-runtime Converse client."""

    def __init__(
        self,
        *,
        responder: Callable[[dict[str, Any], int], dict[str, Any]] | None = None,
        error: Exception | None = None,
    ) -> None:
        self._responder = responder
        self._error = error
        self.calls: list[dict[str, Any]] = []

    def converse(self, **kwargs: Any) -> dict[str, Any]:
        idx = len(self.calls)
        self.calls.append(kwargs)
        if self._error is not None:
            raise self._error
        if self._responder is not None:
            return self._responder(kwargs, idx)
        raise AssertionError("No responder configured for _FakeBedrockRecipeClient")


def _converse_reply(payload: dict[str, Any] | str, *, stop_reason: str = "end_turn") -> dict[str, Any]:
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    return {
        "stopReason": stop_reason,
        "output": {
            "message": {
                "role": "assistant",
                "content": [{"text": text}],
            }
        },
    }


def _build_fixture_bundle(
    *,
    video_id: str = "vid_rcp01",
    is_silent: bool = False,
    empty_transcript: bool = False,
    empty_visual: bool = False,
    contradictory: bool = False,
) -> tuple[TranscriptDocument, VisualAnalysisDocument, AlignmentDocument]:
    if is_silent or empty_transcript:
        items: list[TranscriptItem] = []
        segments: list[TranscriptSegment] = []
    elif contradictory:
        items = [
            TranscriptItem(
                item_type="pronunciation",
                content="Aloo",
                start_time=1.0,
                end_time=1.5,
                confidence=0.92,
            ),
            TranscriptItem(
                item_type="pronunciation",
                content="kaato",
                start_time=1.5,
                end_time=2.5,
                confidence=0.88,
            ),
        ]
        segments = [
            TranscriptSegment(
                segment_index=0,
                text="Tawa par aloo kaato",
                start_time=1.0,
                end_time=2.5,
                item_start_index=0,
                item_end_index=1,
            )
        ]
    else:
        items = [
            TranscriptItem(
                item_type="pronunciation",
                content="Do",
                start_time=0.5,
                end_time=0.9,
                confidence=0.94,
            ),
            TranscriptItem(
                item_type="pronunciation",
                content="chammach",
                start_time=0.9,
                end_time=1.4,
                confidence=0.90,
            ),
            TranscriptItem(
                item_type="pronunciation",
                content="ghee",
                start_time=1.4,
                end_time=2.0,
                confidence=0.92,
            ),
            TranscriptItem(
                item_type="pronunciation",
                content="Thodi",
                start_time=4.0,
                end_time=4.5,
                confidence=None,
            ),
            TranscriptItem(
                item_type="pronunciation",
                content="haldi",
                start_time=4.5,
                end_time=5.0,
                confidence=None,
            ),
        ]
        segments = [
            TranscriptSegment(
                segment_index=0,
                text="Kadhai mein do chammach ghee garam karo",
                start_time=0.5,
                end_time=2.5,
                item_start_index=0,
                item_end_index=2,
            ),
            TranscriptSegment(
                segment_index=1,
                text="Ab thodi haldi andaaz se aur namak swaad anusaar daalo",
                start_time=4.0,
                end_time=6.5,
                item_start_index=3,
                item_end_index=4,
            ),
        ]

    transcript = TranscriptDocument(
        video_id=video_id,
        language_code="hi-IN",
        transcript_text=" ".join(s.text for s in segments),
        is_silent=is_silent,
        items=items,
        segments=segments,
        provider="none" if is_silent else "mock",
        completed_at="2026-12-17T00:00:00+00:00",
    )

    if empty_visual:
        observations: list[VisualObservation] = []
    elif contradictory:
        observations = [
            VisualObservation(
                observation_id="obs_001",
                start_time=1.0,
                end_time=2.5,
                action="boiling",
                description="Boiling lentils inside a closed pressure cooker.",
                visible_ingredients=["lentils"],
                visible_utensils=["pressure cooker"],
                visual_confidence=0.81,
                evidence_frames=[
                    VisualEvidenceFrame(
                        timestamp=1.5,
                        frame_key=frame_key(video_id, frame_id_for_timestamp(1.5)),
                    )
                ],
            )
        ]
    else:
        observations = [
            VisualObservation(
                observation_id="obs_001",
                start_time=1.0,
                end_time=2.0,
                action="adding_ingredients",
                description="Heating ghee in a kadhai.",
                visible_ingredients=["ghee", "yellow spice powder (likely fenugreek?)"],
                visible_utensils=["kadhai"],
                visual_confidence=0.78,
                evidence_frames=[
                    VisualEvidenceFrame(
                        timestamp=1.0,
                        frame_key=frame_key(video_id, frame_id_for_timestamp(1.0)),
                    )
                ],
            ),
            VisualObservation(
                observation_id="obs_002",
                start_time=4.5,
                end_time=6.0,
                action="stirring",
                description="Stirring spices and fresh coriander in kadhai.",
                visible_ingredients=["fresh coriander"],
                visible_utensils=["kadhai", "spatula"],
                visual_confidence=None,
                evidence_frames=[
                    VisualEvidenceFrame(
                        timestamp=5.0,
                        frame_key=frame_key(video_id, frame_id_for_timestamp(5.0)),
                    )
                ],
            ),
        ]

    visual = VisualAnalysisDocument(
        video_id=video_id,
        provider="mock",
        model_id=None,
        created_at="2026-12-17T00:00:00+00:00",
        observations=observations,
        warnings=[],
    )
    alignment = DeterministicAlignmentService().align(
        transcript=transcript,
        visual_analysis=visual,
    )
    return transcript, visual, alignment


@pytest.fixture
def moto_s3(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing-key")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing-secret")
    monkeypatch.setenv("AWS_DEFAULT_REGION", REGION)
    with mock_aws():
        s3 = boto3.client("s3", region_name=REGION)
        s3.create_bucket(
            Bucket=BUCKET,
            CreateBucketConfiguration={"LocationConstraint": REGION},
        )
        yield s3


# ----------------------------------------- Mock recipe generation ---------------------


def test_mock_recipe_generation_preserves_evidence_null_quantities_and_separate_confidences(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _forbid_boto3(*_a: object, **_k: object) -> None:
        raise AssertionError("Mock recipe generation must never call boto3/AWS")

    monkeypatch.setattr(boto3, "client", _forbid_boto3)
    monkeypatch.setattr(boto3.session.Session, "client", _forbid_boto3)

    transcript, visual, alignment = _build_fixture_bundle()
    svc = MockRecipeGenerationService()
    r1 = svc.generate(
        recipe_id="rcp_mock01",
        transcript=transcript,
        visual_analysis=visual,
        alignment=alignment,
    )
    r2 = svc.generate(
        recipe_id="rcp_mock01",
        transcript=transcript,
        visual_analysis=visual,
        alignment=alignment,
    )
    assert r1 == r2
    assert r1.recipe_id == "rcp_mock01"
    assert len(r1.steps) == 2

    # Step 1: explicit spoken quantity + separate speech (0.92) & visual (0.78) confidences, alignment_confidence=None
    s1 = r1.steps[0]
    assert s1.step_number == 1
    assert s1.start_time == 0.5 and s1.end_time == 2.5
    assert s1.original_speech == "Kadhai mein do chammach ghee garam karo"
    assert s1.speech_confidence == 0.92
    assert s1.visual_confidence == 0.78
    assert s1.alignment_confidence is None
    assert [ef.timestamp for ef in s1.evidence_frames] == [1.0]

    # Step 2: missing speech & visual confidence stay None; alignment_confidence stays None
    s2 = r1.steps[1]
    assert s2.step_number == 2
    assert s2.start_time == 4.0 and s2.end_time == 6.5
    assert s2.speech_confidence is None
    assert s2.visual_confidence is None
    assert s2.alignment_confidence is None

    # Ingredients: explicit ghee (2.0 tsp), approximate haldi & namak keep quantity=None,
    # uncertain visual candidate ('likely fenugreek?') is excluded from confirmed ingredients and warned!
    ing_by_name = {ing.name: ing for ing in r1.ingredients}
    assert ing_by_name["Ghee"].quantity == 2.0
    assert ing_by_name["Ghee"].unit == "tsp"
    assert ing_by_name["Ghee"].quantity_status == "spoken"
    assert ing_by_name["Turmeric powder (haldi)"].quantity is None
    assert ing_by_name["Turmeric powder (haldi)"].quantity_status == "not_observable"
    assert ing_by_name["Salt (namak)"].quantity is None
    assert ing_by_name["Salt (namak)"].quantity_status == "not_observable"
    assert any("andaaz_se_unquantified" in w and "Turmeric" in w for w in r1.warnings)
    assert any("swaad_anusaar_unquantified" in w and "Salt" in w for w in r1.warnings)
    assert not any("fenugreek" in name.lower() for name in ing_by_name)
    assert any("UNCERTAIN_VISUAL_OBSERVATION" in w for w in r1.warnings)


def test_recipe_generation_silent_video_empty_transcript_missing_visual_and_contradictions() -> None:
    svc = MockRecipeGenerationService()

    # 1. Silent video -> visual-only steps & unquantified ingredients
    t_silent, v_silent, a_silent = _build_fixture_bundle(is_silent=True)
    r_silent = svc.generate(
        recipe_id="rcp_silent",
        transcript=t_silent,
        visual_analysis=v_silent,
        alignment=a_silent,
    )
    assert len(r_silent.steps) == 2
    assert all(s.original_speech == "" and s.speech_confidence is None for s in r_silent.steps)
    assert all(ing.quantity is None for ing in r_silent.ingredients)
    assert any("SILENT_OR_EMPTY_TRANSCRIPT" in w for w in r_silent.warnings)

    # 2. Empty transcript (is_silent=False, segments=[]) -> visual-only
    t_empty, v_empty, a_empty = _build_fixture_bundle(empty_transcript=True)
    r_empty_t = svc.generate(
        recipe_id="rcp_empty_t",
        transcript=t_empty,
        visual_analysis=v_empty,
        alignment=a_empty,
    )
    assert len(r_empty_t.steps) == 2
    assert any("SILENT_OR_EMPTY_TRANSCRIPT" in w for w in r_empty_t.warnings)

    # 3. Missing visual evidence -> speech-only steps
    t_novis, v_novis, a_novis = _build_fixture_bundle(empty_visual=True)
    r_novis = svc.generate(
        recipe_id="rcp_novis",
        transcript=t_novis,
        visual_analysis=v_novis,
        alignment=a_novis,
    )
    assert len(r_novis.steps) == 2
    assert all(s.visual_cue is None and s.visual_confidence is None and s.evidence_frames == [] for s in r_novis.steps)
    assert any("MISSING_VISUAL_EVIDENCE" in w for w in r_novis.warnings)

    # 4. Both transcript AND visual empty -> permanent RecipeInsufficientEvidenceError
    t_none, v_none, a_none = _build_fixture_bundle(empty_transcript=True, empty_visual=True)
    with pytest.raises(RecipeInsufficientEvidenceError) as no_ev_exc:
        svc.generate(
            recipe_id="rcp_none",
            transcript=t_none,
            visual_analysis=v_none,
            alignment=a_none,
        )
    assert no_ev_exc.value.retryable is False

    # 5. Contradictory speech ('Tawa par aloo kaato') vs visual ('boiling' in 'pressure cooker')
    t_con, v_con, a_con = _build_fixture_bundle(contradictory=True)
    detected = detect_evidence_contradictions(t_con, v_con, a_con)
    assert len(detected) >= 1
    r_con = svc.generate(
        recipe_id="rcp_con",
        transcript=t_con,
        visual_analysis=v_con,
        alignment=a_con,
    )
    assert any("CONTRADICTION_WARNING" in w for w in r_con.warnings)


# ----------------------------------------- Strict validator rejections ----------------


def test_strict_validator_rejects_fabricated_references_quantities_confidences_and_hidden_contradictions() -> None:
    transcript, visual, alignment = _build_fixture_bundle()
    valid_fkey = visual.observations[0].evidence_frames[0].frame_key

    def _base_valid_draft() -> GeneratedRecipeDraft:
        return GeneratedRecipeDraft(
            title="Grounded Jeera Ghee Tadka",
            language="hi-IN",
            summary="Grounded summary.",
            ingredients=[
                GeneratedIngredientDraft(
                    name="Ghee",
                    quantity=2.0,
                    unit="tsp",
                    quantity_status="spoken_explicit",
                    confidence=0.92,
                    source_segment_indices=[0],
                    source_observation_ids=["obs_001"],
                ),
                GeneratedIngredientDraft(
                    name="Turmeric powder (haldi)",
                    quantity=None,
                    unit=None,
                    quantity_status="andaaz_se_unquantified",
                    confidence=None,
                    source_segment_indices=[1],
                    source_observation_ids=[],
                ),
            ],
            steps=[
                GeneratedStepDraft(
                    step_number=1,
                    start_time=0.5,
                    end_time=2.5,
                    original_speech="Kadhai mein do chammach ghee garam karo",
                    instruction="Heat 2 tsp ghee in a kadhai.",
                    visual_cue="Heating ghee in a kadhai.",
                    quantity_status="spoken_explicit",
                    speech_confidence=0.92,
                    visual_confidence=0.78,
                    alignment_confidence=None,
                    source_segment_indices=[0],
                    source_observation_ids=["obs_001"],
                    evidence_frame_keys=[valid_fkey],
                ),
                GeneratedStepDraft(
                    step_number=2,
                    start_time=4.0,
                    end_time=6.5,
                    original_speech="Ab thodi haldi andaaz se aur namak swaad anusaar daalo",
                    instruction="Add turmeric by estimate and salt to taste.",
                    visual_cue="Stirring spices and fresh coriander in kadhai.",
                    quantity_status="andaaz_se_unquantified",
                    speech_confidence=None,
                    visual_confidence=None,
                    alignment_confidence=None,
                    source_segment_indices=[1],
                    source_observation_ids=["obs_002"],
                    evidence_frame_keys=[],
                ),
            ],
            warnings=["Turmeric and salt quantities are unquantified ('andaaz se' / 'swaad anusaar')."],
        )

    base = _base_valid_draft()
    built = validate_and_build_recipe_response(
        base,
        recipe_id="rcp_ok",
        transcript=transcript,
        visual_analysis=visual,
        alignment=alignment,
    )
    assert built.recipe_id == "rcp_ok"

    # 1. Non-null alignment_confidence rejected by Pydantic schema
    with pytest.raises(ValidationError, match="alignment_confidence must remain null"):
        base.steps[0].model_copy()
        GeneratedStepDraft(
            step_number=1,
            start_time=0.5,
            end_time=2.5,
            original_speech="Kadhai mein do chammach ghee garam karo",
            instruction="Heat ghee.",
            alignment_confidence=0.85,
            source_segment_indices=[0],
        )

    # 2. Approximate status or 'andaaz se' string with non-null quantity rejected
    with pytest.raises(ValidationError, match="must keep quantity=null"):
        GeneratedIngredientDraft(
            name="Haldi",
            quantity=1.0,
            unit="tsp",
            quantity_status="andaaz_se_unquantified",
            source_segment_indices=[1],
        )
    with pytest.raises(ValidationError, match="must keep quantity=null"):
        GeneratedIngredientDraft(
            name="Haldi",
            quantity="andaaz se",
            quantity_status="spoken_explicit",
            source_segment_indices=[1],
        )

    # 3. Visual-only ingredient with invented quantity rejected
    with pytest.raises(ValidationError, match="Visual-only ingredient"):
        GeneratedIngredientDraft(
            name="Fresh coriander",
            quantity=2.0,
            unit="tbsp",
            quantity_status="spoken_explicit",
            source_segment_indices=[],
            source_observation_ids=["obs_002"],
        )

    # 4. Unknown transcript segment_index, observation_id, or evidence_frame_key rejected (never repaired!)
    bad_seg = base.model_copy(
        update={
            "steps": [
                base.steps[0].model_copy(update={"source_segment_indices": [99]}),
                base.steps[1],
            ]
        }
    )
    with pytest.raises(ValueError, match="unknown transcript segment_index"):
        validate_and_build_recipe_response(
            bad_seg, recipe_id="rcp_x", transcript=transcript, visual_analysis=visual, alignment=alignment
        )

    bad_obs = base.model_copy(
        update={
            "steps": [
                base.steps[0].model_copy(update={"source_observation_ids": ["obs_999"]}),
                base.steps[1],
            ]
        }
    )
    with pytest.raises(ValueError, match="unknown visual observation_id"):
        validate_and_build_recipe_response(
            bad_obs, recipe_id="rcp_x", transcript=transcript, visual_analysis=visual, alignment=alignment
        )

    bad_frame = base.model_copy(
        update={
            "steps": [
                base.steps[0].model_copy(
                    update={"evidence_frame_keys": ["videos/vid_rcp01/frames/frame_999999999.jpg"]}
                ),
                base.steps[1],
            ]
        }
    )
    with pytest.raises(ValueError, match="unknown evidence_frame_key"):
        validate_and_build_recipe_response(
            bad_frame, recipe_id="rcp_x", transcript=transcript, visual_analysis=visual, alignment=alignment
        )

    # 5. Fabricated timestamps not matching source evidence rejected
    bad_time = base.model_copy(
        update={
            "steps": [
                base.steps[0].model_copy(update={"start_time": 0.0, "end_time": 15.0}),
                base.steps[1].model_copy(update={"start_time": 16.0, "end_time": 20.0}),
            ]
        }
    )
    with pytest.raises(ValueError, match="do not match referenced source bounds"):
        validate_and_build_recipe_response(
            bad_time, recipe_id="rcp_x", transcript=transcript, visual_analysis=visual, alignment=alignment
        )

    # 6. Fabricated confidence when source has null rejected
    bad_conf = base.model_copy(
        update={
            "steps": [
                base.steps[0],
                base.steps[1].model_copy(update={"speech_confidence": 0.99}),
            ]
        }
    )
    with pytest.raises(ValueError, match="fabricated speech_confidence"):
        validate_and_build_recipe_response(
            bad_conf, recipe_id="rcp_x", transcript=transcript, visual_analysis=visual, alignment=alignment
        )

    # 7. Uncertain visual candidate promoted to confirmed ingredient without speech rejected
    bad_uncertain_ing = base.model_copy(
        update={
            "ingredients": [
                *base.ingredients,
                GeneratedIngredientDraft(
                    name="Fenugreek",
                    quantity=None,
                    quantity_status="visual_only_unquantified",
                    source_segment_indices=[],
                    source_observation_ids=["obs_001"],
                ),
            ]
        }
    )
    with pytest.raises(ValueError, match="uncertain and lacked spoken confirmation"):
        validate_and_build_recipe_response(
            bad_uncertain_ing,
            recipe_id="rcp_x",
            transcript=transcript,
            visual_analysis=visual,
            alignment=alignment,
        )

    # 8. Contradictory evidence without contradiction warning rejected
    t_con, v_con, a_con = _build_fixture_bundle(contradictory=True)
    con_draft = GeneratedRecipeDraft(
        title="Conflicting Dish",
        ingredients=[],
        steps=[
            GeneratedStepDraft(
                step_number=1,
                start_time=1.0,
                end_time=2.5,
                original_speech="Tawa par aloo kaato",
                instruction="Chop potatoes.",
                visual_cue="Boiling lentils inside a closed pressure cooker.",
                speech_confidence=0.90,
                visual_confidence=0.81,
                source_segment_indices=[0],
                source_observation_ids=["obs_001"],
                evidence_frame_keys=[],
            )
        ],
        warnings=["Generic cooking note without mentioning any issue."],
    )
    with pytest.raises(ValueError, match="warnings do not flag the contradiction"):
        validate_and_build_recipe_response(
            con_draft,
            recipe_id="rcp_con_fail",
            transcript=t_con,
            visual_analysis=v_con,
            alignment=a_con,
        )


# ----------------------------------------- Bedrock Converse adapter -------------------


def test_bedrock_recipe_provider_converse_json_schema_fallback_and_error_classification(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def _forbid_boto3(*_a: object, **_k: object) -> None:
        raise AssertionError("Tests must never invoke live boto3 Bedrock clients")

    monkeypatch.setattr(boto3, "client", _forbid_boto3)
    monkeypatch.setattr(boto3.session.Session, "client", _forbid_boto3)

    transcript, visual, alignment = _build_fixture_bundle()
    valid_fkey = visual.observations[0].evidence_frames[0].frame_key
    valid_payload = {
        "title": "Jeera Ghee Tadka",
        "language": "hi-IN",
        "summary": "Evidence-grounded recipe.",
        "ingredients": [
            {
                "name": "Ghee",
                "quantity": 2.0,
                "unit": "tsp",
                "quantity_status": "spoken_explicit",
                "confidence": 0.92,
                "source_segment_indices": [0],
                "source_observation_ids": ["obs_001"],
            }
        ],
        "steps": [
            {
                "step_number": 1,
                "start_time": 0.5,
                "end_time": 2.5,
                "original_speech": "Kadhai mein do chammach ghee garam karo",
                "instruction": "Heat 2 tsp ghee in a kadhai.",
                "visual_cue": "Heating ghee in a kadhai.",
                "quantity_status": "spoken_explicit",
                "speech_confidence": 0.92,
                "visual_confidence": 0.78,
                "alignment_confidence": None,
                "source_segment_indices": [0],
                "source_observation_ids": ["obs_001"],
                "evidence_frame_keys": [valid_fkey],
                "has_contradiction": False,
            },
            {
                "step_number": 2,
                "start_time": 4.0,
                "end_time": 6.5,
                "original_speech": "Ab thodi haldi andaaz se aur namak swaad anusaar daalo",
                "instruction": "Add turmeric by estimate and salt to taste.",
                "visual_cue": "Stirring spices and fresh coriander in kadhai.",
                "quantity_status": "andaaz_se_unquantified",
                "speech_confidence": None,
                "visual_confidence": None,
                "alignment_confidence": None,
                "source_segment_indices": [1],
                "source_observation_ids": ["obs_002"],
                "evidence_frame_keys": [],
                "has_contradiction": False,
            },
        ],
        "warnings": ["Turmeric and salt quantities are unquantified ('andaaz se' / 'swaad anusaar')."],
    }

    # 1. Factory requires explicit BEDROCK_RECIPE_MODEL_ID or BEDROCK_MODEL_ID
    with pytest.raises(ValueError):
        build_recipe_generation_service(
            Settings(_env_file=None, RECIPE_GENERATION_PROVIDER="aws_bedrock")
        )
    configured = build_recipe_generation_service(
        Settings(
            _env_file=None,
            RECIPE_GENERATION_PROVIDER="aws_bedrock",
            BEDROCK_RECIPE_MODEL_ID=SAMPLE_MODEL_ID,
        )
    )
    assert isinstance(configured, BedrockRecipeGenerationService)
    assert configured.model_id == SAMPLE_MODEL_ID

    # 2. Structured output (use_json_schema=True) falls back cleanly if model rejects outputConfig
    def _schema_fallback_responder(kwargs: dict[str, Any], call_idx: int) -> dict[str, Any]:
        if call_idx == 0:
            assert "outputConfig" in kwargs
            raise _bedrock_error("ValidationException", "outputConfig textFormat json_schema is not supported", 400)
        assert "outputConfig" not in kwargs
        return _converse_reply(f"```json\n{json.dumps(valid_payload)}\n```")

    fake_fallback = _FakeBedrockRecipeClient(responder=_schema_fallback_responder)
    svc_fallback = BedrockRecipeGenerationService(
        model_id=SAMPLE_MODEL_ID,
        region=REGION,
        use_json_schema=True,
        bedrock_client=fake_fallback,
    )
    recipe = svc_fallback.generate(
        recipe_id="rcp_bedrock01",
        transcript=transcript,
        visual_analysis=visual,
        alignment=alignment,
    )
    assert len(fake_fallback.calls) == 2
    assert recipe.recipe_id == "rcp_bedrock01"
    assert recipe.steps[0].speech_confidence == 0.92
    assert recipe.steps[0].alignment_confidence is None

    # 3. Invalid JSON & Pydantic failure -> permanent RecipeValidationFailedError
    for bad_reply in ("{broken-json", json.dumps({"title": "Missing steps"})):
        svc_bad = BedrockRecipeGenerationService(
            model_id=SAMPLE_MODEL_ID,
            region=REGION,
            bedrock_client=_FakeBedrockRecipeClient(responder=lambda _kw, _i, r=bad_reply: _converse_reply(r)),
        )
        with pytest.raises(RecipeValidationFailedError) as bad_exc:
            svc_bad.generate(
                recipe_id="rcp_bad",
                transcript=transcript,
                visual_analysis=visual,
                alignment=alignment,
            )
        assert bad_exc.value.retryable is False

    # 4. Truncated response (max_tokens) -> permanent RecipeGenerationTruncatedError
    svc_trunc = BedrockRecipeGenerationService(
        model_id=SAMPLE_MODEL_ID,
        region=REGION,
        bedrock_client=_FakeBedrockRecipeClient(
            responder=lambda _kw, _i: _converse_reply('{"title":', stop_reason="max_tokens")
        ),
    )
    with pytest.raises(RecipeGenerationTruncatedError) as tr_exc:
        svc_trunc.generate(
            recipe_id="rcp_tr",
            transcript=transcript,
            visual_analysis=visual,
            alignment=alignment,
        )
    assert tr_exc.value.retryable is False

    # 5. Throttling -> retryable RecipeGenerationUnavailableError
    svc_thr = BedrockRecipeGenerationService(
        model_id=SAMPLE_MODEL_ID,
        region=REGION,
        bedrock_client=_FakeBedrockRecipeClient(
            error=_bedrock_error("ThrottlingException", "Rate exceeded", 429)
        ),
    )
    with pytest.raises(RecipeGenerationUnavailableError) as thr_exc:
        svc_thr.generate(
            recipe_id="rcp_thr",
            transcript=transcript,
            visual_analysis=visual,
            alignment=alignment,
        )
    assert thr_exc.value.retryable is True

    # 6. AccessDenied & NoCredentials -> permanent RecipeGenerationConfigurationError without leaking raw details
    svc_den = BedrockRecipeGenerationService(
        model_id=SAMPLE_MODEL_ID,
        region=REGION,
        bedrock_client=_FakeBedrockRecipeClient(
            error=_bedrock_error("AccessDeniedException", "secret-arn-token-777", 403)
        ),
    )
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(RecipeGenerationConfigurationError) as den_exc:
            svc_den.generate(
                recipe_id="rcp_den",
                transcript=transcript,
                visual_analysis=visual,
                alignment=alignment,
            )
    assert den_exc.value.retryable is False
    assert "secret-arn-token-777" not in den_exc.value.public_message
    assert "secret-arn-token-777" not in caplog.text

    svc_nocred = BedrockRecipeGenerationService(
        model_id=SAMPLE_MODEL_ID,
        region=REGION,
        bedrock_client=_FakeBedrockRecipeClient(error=NoCredentialsError()),
    )
    with pytest.raises(RecipeGenerationConfigurationError):
        svc_nocred.generate(
            recipe_id="rcp_nc",
            transcript=transcript,
            visual_analysis=visual,
            alignment=alignment,
        )


# ----------------------------------------- Worker end-to-end & D-023 ------------------


def test_worker_standard_pipeline_completes_with_verified_recipe_and_presigned_s3_urls(
    make_settings: Callable[..., Settings],
    moto_s3: Any,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """End-to-end PIPELINE_MODE=standard generates, validates, verifies persistence, and completes with non-null recipe_id."""
    _install_mock_ffmpeg(monkeypatch, frame_timestamps=(0.0, 2.5, 5.0))
    work_tmp = tmp_path / "wt"
    work_tmp.mkdir()
    settings = make_settings(
        STORAGE_BACKEND="s3",
        S3_BUCKET=BUCKET,
        AWS_REGION=REGION,
        PIPELINE_MODE="standard",
        TRANSCRIPTION_PROVIDER="mock",
        VISUAL_ANALYSIS_PROVIDER="mock",
        RECIPE_GENERATION_PROVIDER="mock",
        WORKER_TEMP_DIR=work_tmp.as_posix(),
    )
    app = create_app(settings)
    client = TestClient(app)
    container: ServiceContainer = app.state.container

    vid = client.post(
        "/api/v1/videos",
        files={"file": ("jeera_aloo.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
    ).json()["video_id"]
    jid = client.post(f"/api/v1/videos/{vid}/process").json()["job_id"]

    result = build_worker_runner(settings).run_once()
    assert result is not None
    assert result.outcome == "completed"
    assert result.recipe_id is not None and result.recipe_id.startswith("rcp_")

    job_payload = client.get(f"/api/v1/jobs/{jid}").json()
    assert job_payload == {
        "job_id": jid,
        "status": "completed",
        "stage": "completed",
        "progress": 100,
        "recipe_id": result.recipe_id,
        "error": None,
    }

    # Upstream artifacts persisted in S3
    assert load_transcript(container.storage, vid) is not None
    assert load_visual_analysis(container.storage, vid) is not None
    assert load_alignment(container.storage, vid) is not None

    # GET /api/v1/recipes/{recipe_id} returns validated recipe with dynamic presigned URLs
    recipe_res = client.get(f"/api/v1/recipes/{result.recipe_id}")
    assert recipe_res.status_code == 200
    body = recipe_res.json()
    assert body["recipe_id"] == result.recipe_id
    assert isinstance(body["video_url"], str) and BUCKET in body["video_url"]
    assert all(step["alignment_confidence"] is None for step in body["steps"])
    frame_urls = [
        ef["image_url"]
        for step in body["steps"]
        for ef in step["evidence_frames"]
        if ef["image_url"] is not None
    ]
    assert len(frame_urls) >= 1


def test_worker_recipe_generation_failure_never_completes_job_and_restart_reuses_all_artifacts(
    make_settings: Callable[..., Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify D-023, stage resume from generating_recipe, idempotent persistence, and 0 duplicate Bedrock calls."""
    _install_mock_ffmpeg(monkeypatch, frame_timestamps=(0.0, 2.0))
    settings = make_settings(
        STORAGE_BACKEND="local",
        PIPELINE_MODE="standard",
        TRANSCRIPTION_PROVIDER="mock",
        VISUAL_ANALYSIS_PROVIDER="mock",
        RECIPE_GENERATION_PROVIDER="mock",
        WORKER_MAX_ATTEMPTS=2,
    )
    app = create_app(settings)
    client = TestClient(app)
    container: ServiceContainer = app.state.container

    # 1. Failed validation NEVER marks job completed (D-023)
    v_fail = client.post(
        "/api/v1/videos",
        files={"file": ("bad_gen.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
    ).json()["video_id"]
    j_fail = client.post(f"/api/v1/videos/{v_fail}/process").json()["job_id"]

    fail_runner = build_worker_runner(
        settings,
        recipe_generation_service=MockRecipeGenerationService(
            simulate_failure=RecipeValidationFailedError("Fabricated ingredient rejected.")
        ),
    )
    assert fail_runner.run_until_idle() == 1
    failed_job = container.job_repo.get_by_id(j_fail)
    assert failed_job is not None
    assert failed_job.status == JobStatus.FAILED
    assert failed_job.recipe_id is None
    assert failed_job.attempt_count == 1
    assert failed_job.error_code == "RECIPE_VALIDATION_FAILED"
    assert container.recipe_repo.count_by_video_id(v_fail) == 0

    # 2. Job parked at stage='generating_recipe' is atomically resumed by a Task 10 worker,
    #    reusing manifest/transcript/visual/alignment without recomputing upstream stages,
    #    and re-running after persistence makes 0 duplicate Bedrock calls!
    v_resume = client.post(
        "/api/v1/videos",
        files={"file": ("resume_gen.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
    ).json()["video_id"]
    j_resume = client.post(f"/api/v1/videos/{v_resume}/process").json()["job_id"]

    # First park at generating_recipe (simulating a pre-Task-10 worker handoff)
    pre_runner = build_worker_runner(settings, recipe_generation_service=None)
    parked = pre_runner.run_once()
    assert parked is not None and parked.outcome == "stage_advanced"
    assert client.get(f"/api/v1/jobs/{j_resume}").json()["stage"] == "generating_recipe"

    class _ExplodingUpstream:
        provider_name = "mock"

        def transcribe(self, **_kw: Any) -> Any:
            raise AssertionError("Must reuse existing transcript.json")

        def analyze(self, **_kw: Any) -> Any:
            raise AssertionError("Must reuse existing visual_analysis.json")

        def align(self, **_kw: Any) -> Any:
            raise AssertionError("Must reuse existing alignment.json")

    gen_calls = {"count": 0}
    real_mock_gen = MockRecipeGenerationService()

    class _CountingRecipeGen:
        provider_name = "mock"

        def generate(self, **kwargs: Any) -> Any:
            gen_calls["count"] += 1
            return real_mock_gen.generate(**kwargs)

    exploding = _ExplodingUpstream()
    task10_runner = build_worker_runner(
        settings,
        transcription_service=exploding,  # type: ignore[arg-type]
        visual_analysis_service=exploding,  # type: ignore[arg-type]
        alignment_service=exploding,  # type: ignore[arg-type]
        recipe_generation_service=_CountingRecipeGen(),  # type: ignore[arg-type]
    )
    completed = task10_runner.run_once()
    assert completed is not None and completed.outcome == "completed"
    assert completed.recipe_id is not None
    assert gen_calls["count"] == 1
    assert container.recipe_repo.count_by_video_id(v_resume) == 1

    # Simulate worker crash/restart re-queuing the job AFTER recipe persistence ->
    # existing persisted recipe is verified and reused with 0 duplicate generation calls!
    container.job_repo.requeue_for_retry(j_resume, worker_id=None)
    re_completed = task10_runner.run_once()
    assert re_completed is not None and re_completed.outcome == "completed"
    assert re_completed.recipe_id == completed.recipe_id
    assert gen_calls["count"] == 1  # Zero duplicate model calls!
    assert container.recipe_repo.count_by_video_id(v_resume) == 1

    # 3. Silent video in PIPELINE_MODE=standard completes with valid recipe_id and warning
    _install_mock_ffmpeg(
        monkeypatch,
        probe_stdout=_ffprobe_json(include_audio=False),
        frame_timestamps=(0.0, 2.0),
    )
    v_sil = client.post(
        "/api/v1/videos",
        files={"file": ("silent_std.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
    ).json()["video_id"]
    j_sil = client.post(f"/api/v1/videos/{v_sil}/process").json()["job_id"]
    sil_res = build_worker_runner(settings).run_once()
    assert sil_res is not None and sil_res.outcome == "completed"
    assert sil_res.recipe_id is not None
    sil_job = client.get(f"/api/v1/jobs/{j_sil}").json()
    assert sil_job["status"] == "completed" and sil_job["stage"] == JobStage.COMPLETED.value


def test_bedrock_payload_limit_structured_output_success_and_persistence_readback_guard(
    make_settings: Callable[..., Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify prompt size bounds, direct outputConfig JSON Schema success, and readback verification before completion."""
    transcript, visual, alignment = _build_fixture_bundle()
    valid_fkey = visual.observations[0].evidence_frames[0].frame_key
    valid_payload = {
        "title": "Grounded Tadka",
        "language": "hi-IN",
        "summary": "Summary.",
        "ingredients": [],
        "steps": [
            {
                "step_number": 1,
                "start_time": 0.5,
                "end_time": 2.5,
                "original_speech": "Kadhai mein do chammach ghee garam karo",
                "instruction": "Heat 2 tsp ghee in a kadhai.",
                "visual_cue": "Heating ghee in a kadhai.",
                "quantity_status": "spoken_explicit",
                "speech_confidence": 0.92,
                "visual_confidence": 0.78,
                "alignment_confidence": None,
                "source_segment_indices": [0],
                "source_observation_ids": ["obs_001"],
                "evidence_frame_keys": [valid_fkey],
                "has_contradiction": False,
            },
            {
                "step_number": 2,
                "start_time": 4.0,
                "end_time": 6.5,
                "original_speech": "Ab thodi haldi andaaz se aur namak swaad anusaar daalo",
                "instruction": "Add turmeric by estimate and salt to taste.",
                "visual_cue": "Stirring spices and fresh coriander in kadhai.",
                "quantity_status": "andaaz_se_unquantified",
                "speech_confidence": None,
                "visual_confidence": None,
                "alignment_confidence": None,
                "source_segment_indices": [1],
                "source_observation_ids": ["obs_002"],
                "evidence_frame_keys": [],
                "has_contradiction": False,
            },
        ],
        "warnings": ["Approximate quantities left null."],
    }

    # 1. Direct JSON Schema outputConfig success on first Converse call
    fake_schema_ok = _FakeBedrockRecipeClient(
        responder=lambda kw, _i: (
            _converse_reply(valid_payload)
            if "outputConfig" in kw
            else (_ for _ in ()).throw(AssertionError("Expected outputConfig on call"))
        )
    )
    svc_schema_ok = BedrockRecipeGenerationService(
        model_id=SAMPLE_MODEL_ID,
        region=REGION,
        use_json_schema=True,
        bedrock_client=fake_schema_ok,
    )
    res_ok = svc_schema_ok.generate(
        recipe_id="rcp_schema_ok",
        transcript=transcript,
        visual_analysis=visual,
        alignment=alignment,
    )
    assert res_ok.recipe_id == "rcp_schema_ok"
    assert len(fake_schema_ok.calls) == 1

    # 2. Oversized prompt rejected before calling Bedrock
    fake_never_called = _FakeBedrockRecipeClient()
    svc_small_cap = BedrockRecipeGenerationService(
        model_id=SAMPLE_MODEL_ID,
        region=REGION,
        max_input_chars=2000,
        bedrock_client=fake_never_called,
    )
    padded_transcript = transcript.model_copy(
        update={
            "segments": [
                transcript.segments[0].model_copy(update={"text": "Kadhai " * 400}),
                transcript.segments[1],
            ]
        }
    )
    with pytest.raises(RecipeGenerationConfigurationError) as cap_exc:
        svc_small_cap.generate(
            recipe_id="rcp_big",
            transcript=padded_transcript,
            visual_analysis=visual,
            alignment=alignment,
        )
    assert cap_exc.value.error_code == "RECIPE_PROMPT_TOO_LARGE"
    assert len(fake_never_called.calls) == 0

    # 3. Readback verification failure prevents marking job completed (D-023)
    _install_mock_ffmpeg(monkeypatch, frame_timestamps=(0.0, 2.0))
    settings = make_settings(
        STORAGE_BACKEND="local",
        PIPELINE_MODE="standard",
        TRANSCRIPTION_PROVIDER="mock",
        VISUAL_ANALYSIS_PROVIDER="mock",
        RECIPE_GENERATION_PROVIDER="mock",
    )
    app = create_app(settings)
    client = TestClient(app)
    container: ServiceContainer = app.state.container

    vid = client.post(
        "/api/v1/videos",
        files={"file": ("rb_fail.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
    ).json()["video_id"]
    jid = client.post(f"/api/v1/videos/{vid}/process").json()["job_id"]

    runner = build_worker_runner(settings)
    monkeypatch.setattr(runner._pipeline._recipe_repo, "get_by_id", lambda _rid: None)
    rb_res = runner.run_once()
    assert rb_res is not None and rb_res.outcome == "failed"
    assert rb_res.error_code == "RECIPE_PERSISTENCE_VERIFICATION_FAILED"
    failed = container.job_repo.get_by_id(jid)
    assert failed is not None
    assert failed.status == JobStatus.FAILED
    assert failed.recipe_id is None
