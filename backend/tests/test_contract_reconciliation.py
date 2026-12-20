"""Regression tests for the 5 approved API Contract Reconciliations (backend <-> frontend)."""

from collections.abc import Callable, Iterator
import json
from pathlib import Path
from typing import Any

import boto3
from fastapi.testclient import TestClient
from moto import mock_aws
from pydantic import ValidationError
import pytest

from app.config import Settings
from app.contracts import DEFAULT_CONTRACTS_DIR
from app.dependencies import ServiceContainer
from app.main import create_app
from app.schemas.job import JobStage, JobStatus
from app.schemas.recipe import (
    EvidenceFrame,
    PersistedEvidenceFrame,
    PersistedRecipe,
    PersistedRecipeStep,
    RecipeResponse,
)
from app.schemas.recipe_generation import (
    INTERNAL_TO_PUBLIC_QUANTITY_STATUS,
    GeneratedIngredientDraft,
    GeneratedRecipeDraft,
    GeneratedStepDraft,
    map_internal_quantity_status,
    validate_and_build_recipe_response,
)
from app.schemas.transcript import TranscriptDocument, TranscriptSegment
from app.schemas.visual_analysis import (
    VisualAnalysisDocument,
    VisualEvidenceFrame,
    VisualObservation,
)
from app.services.alignment import DeterministicAlignmentService
from app.services.recipe_service import EVIDENCE_FRAMES_UNAVAILABLE_WARNING
from app.services.storage_keys import frame_id_for_timestamp, frame_key
from app.worker.runner import build_worker_runner
from tests.test_ffmpeg_media import SAMPLE_VIDEO_BYTES, _ffprobe_json, _install_mock_ffmpeg

BUCKET = "andaaz-reconcile-test-bucket"
REGION = "ap-south-1"

FRONTEND_QUANTITY_STATUSES = {"observed", "spoken", "inferred", "not_observable"}
FRONTEND_JOB_STATUSES = {"queued", "processing", "completed", "failed"}
FRONTEND_JOB_STAGES = {
    "uploading",
    "transcribing",
    "extracting_frames",
    "visual_analysis",
    "aligning",
    "generating_recipe",
    "validating",
    "completed",
}


def _assert_matches_frontend_job_validator(payload: dict[str, Any]) -> None:
    """Exact mirror of frontend/src/lib/api-client.ts validateJobResponse()."""
    assert isinstance(payload["job_id"], str) and payload["job_id"]
    assert payload["status"] in FRONTEND_JOB_STATUSES
    assert payload["stage"] in FRONTEND_JOB_STAGES
    assert isinstance(payload["progress"], (int, float)) and 0 <= payload["progress"] <= 100
    assert payload["recipe_id"] is None or isinstance(payload["recipe_id"], str)
    if payload["status"] == "completed":
        assert isinstance(payload["recipe_id"], str) and payload["recipe_id"]
    err = payload["error"]
    if err is not None:
        assert isinstance(err, dict)
        assert isinstance(err.get("code"), str) and err["code"]
        assert isinstance(err.get("message"), str) and err["message"]


def _assert_matches_frontend_recipe_validator(payload: dict[str, Any]) -> None:
    """Exact mirror of frontend/src/lib/api-client.ts validateRecipe()."""
    assert isinstance(payload["recipe_id"], str) and payload["recipe_id"]
    assert isinstance(payload["title"], str) and payload["title"]
    assert isinstance(payload["language"], str) and payload["language"]
    assert isinstance(payload["summary"], str)
    assert payload.get("video_url") is None or isinstance(payload["video_url"], str)
    assert isinstance(payload["warnings"], list) and all(isinstance(w, str) for w in payload["warnings"])
    for ing in payload["ingredients"]:
        assert isinstance(ing["name"], str) and ing["name"]
        assert ing["quantity"] is None or isinstance(ing["quantity"], (int, float, str))
        assert ing["unit"] is None or isinstance(ing["unit"], str)
        assert ing["quantity_status"] in FRONTEND_QUANTITY_STATUSES
        assert ing["confidence"] is None or isinstance(ing["confidence"], (int, float))
    for step in payload["steps"]:
        assert isinstance(step["step_number"], (int, float))
        assert isinstance(step["start_time"], (int, float))
        assert isinstance(step["end_time"], (int, float))
        assert isinstance(step["original_speech"], str)
        assert isinstance(step["instruction"], str) and step["instruction"]
        assert step["visual_cue"] is None or isinstance(step["visual_cue"], str)
        assert step["quantity_status"] in FRONTEND_QUANTITY_STATUSES
        assert step["speech_confidence"] is None or isinstance(step["speech_confidence"], (int, float))
        assert step["visual_confidence"] is None or isinstance(step["visual_confidence"], (int, float))
        assert step["alignment_confidence"] is None or isinstance(step["alignment_confidence"], (int, float))
        assert isinstance(step["evidence_frames"], list)
        for frame in step["evidence_frames"]:
            assert isinstance(frame["timestamp"], (int, float))
            assert isinstance(frame["image_url"], str) and frame["image_url"]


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


def test_every_internal_quantity_status_maps_deterministically_with_specific_warnings() -> None:
    """All 6 internal statuses map cleanly to the 4-value public enum while preserving semantic warnings."""
    assert INTERNAL_TO_PUBLIC_QUANTITY_STATUS == {
        "spoken_explicit": "spoken",
        "andaaz_se_unquantified": "not_observable",
        "swaad_anusaar_unquantified": "not_observable",
        "approximate_unquantified": "not_observable",
        "visual_only_unquantified": "not_observable",
        "unknown": "not_observable",
    }
    for internal, expected_public in INTERNAL_TO_PUBLIC_QUANTITY_STATUS.items():
        assert map_internal_quantity_status(internal) == expected_public

    video_id = "vid_qmap"
    transcript = TranscriptDocument(
        video_id=video_id,
        language_code="hi-IN",
        transcript_text="Do chammach ghee, thodi haldi, namak swaad anusaar, lagbhag jeera, dhaniya.",
        is_silent=False,
        items=[],
        segments=[
            TranscriptSegment(
                segment_index=0,
                text="Do chammach ghee, thodi haldi, namak swaad anusaar, lagbhag jeera, dhaniya.",
                start_time=0.0,
                end_time=5.0,
            )
        ],
        provider="mock",
        completed_at="2026-12-18T00:00:00+00:00",
    )
    obs_frame = frame_key(video_id, frame_id_for_timestamp(2.0))
    visual = VisualAnalysisDocument(
        video_id=video_id,
        provider="mock",
        model_id=None,
        created_at="2026-12-18T00:00:00+00:00",
        observations=[
            VisualObservation(
                observation_id="obs_001",
                start_time=1.0,
                end_time=3.0,
                action="adding_ingredients",
                description="Adding spices and green chili.",
                visible_ingredients=["green chili"],
                visible_utensils=["kadhai"],
                visual_confidence=None,
                evidence_frames=[VisualEvidenceFrame(timestamp=2.0, frame_key=obs_frame)],
            )
        ],
        warnings=[],
    )
    alignment = DeterministicAlignmentService().align(transcript=transcript, visual_analysis=visual)

    draft = GeneratedRecipeDraft(
        title="Quantity Mapping Test",
        language="hi-IN",
        summary="Tests all six internal quantity statuses.",
        ingredients=[
            GeneratedIngredientDraft(
                name="Ghee",
                quantity=2.0,
                unit="tsp",
                quantity_status="spoken_explicit",
                source_segment_indices=[0],
            ),
            GeneratedIngredientDraft(
                name="Haldi",
                quantity=None,
                quantity_status="andaaz_se_unquantified",
                source_segment_indices=[0],
            ),
            GeneratedIngredientDraft(
                name="Namak",
                quantity=None,
                quantity_status="swaad_anusaar_unquantified",
                source_segment_indices=[0],
            ),
            GeneratedIngredientDraft(
                name="Jeera",
                quantity=None,
                quantity_status="approximate_unquantified",
                source_segment_indices=[0],
            ),
            GeneratedIngredientDraft(
                name="Green chili",
                quantity=None,
                quantity_status="visual_only_unquantified",
                source_observation_ids=["obs_001"],
            ),
            GeneratedIngredientDraft(
                name="Dhaniya",
                quantity=None,
                quantity_status="unknown",
                source_segment_indices=[0],
            ),
        ],
        steps=[
            GeneratedStepDraft(
                step_number=1,
                start_time=0.0,
                end_time=5.0,
                original_speech="Do chammach ghee, thodi haldi, namak swaad anusaar, lagbhag jeera, dhaniya.",
                instruction="Add ghee and spices.",
                visual_cue="Adding spices and green chili.",
                quantity_status="andaaz_se_unquantified",
                source_segment_indices=[0],
                source_observation_ids=["obs_001"],
                evidence_frame_keys=[obs_frame],
            )
        ],
        warnings=["Unquantified ingredients present."],
    )

    built = validate_and_build_recipe_response(
        draft,
        recipe_id="rcp_qmap",
        transcript=transcript,
        visual_analysis=visual,
        alignment=alignment,
    )
    by_name = {i.name: i for i in built.ingredients}
    assert by_name["Ghee"].quantity_status == "spoken"
    for name in ("Haldi", "Namak", "Jeera", "Green chili", "Dhaniya"):
        assert by_name[name].quantity is None
        assert by_name[name].quantity_status == "not_observable"

    # Warnings explicitly preserve every granular internal distinction and subject
    joined = "\n".join(built.warnings)
    assert "QUANTITY_NOTICE (andaaz_se_unquantified): Ingredient 'Haldi'" in joined
    assert "QUANTITY_NOTICE (swaad_anusaar_unquantified): Ingredient 'Namak'" in joined
    assert "QUANTITY_NOTICE (approximate_unquantified): Ingredient 'Jeera'" in joined
    assert "QUANTITY_NOTICE (visual_only_unquantified): Ingredient 'Green chili'" in joined
    assert "QUANTITY_NOTICE (unknown): Ingredient 'Dhaniya'" in joined
    assert "QUANTITY_NOTICE (andaaz_se_unquantified): Step 1" in joined


def test_persisted_vs_public_evidence_frames_local_omission_and_s3_presigned_urls(
    make_settings: Callable[..., Settings],
    moto_s3: Any,
    tmp_path: Path,
) -> None:
    """Public EvidenceFrame rejects null/blank URLs; local omits unsigned frames; S3 signs existing & omits missing."""
    with pytest.raises(ValidationError):
        EvidenceFrame(timestamp=2.0, image_url=None)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        EvidenceFrame(timestamp=2.0, image_url="   ")

    # 1. Local storage: internal timestamps preserved in SQLite, public API omits unsigned frames + adds warning
    local_settings = make_settings(STORAGE_BACKEND="local", PIPELINE_MODE="mock")
    app_loc = create_app(local_settings)
    client_loc = TestClient(app_loc)
    container_loc: ServiceContainer = app_loc.state.container

    vid_loc = client_loc.post(
        "/api/v1/videos",
        files={"file": ("loc.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
    ).json()["video_id"]
    jid_loc = client_loc.post(f"/api/v1/videos/{vid_loc}/process").json()["job_id"]
    res_loc = build_worker_runner(local_settings).run_once()
    assert res_loc is not None and res_loc.recipe_id is not None

    # Persisted SQLite record STILL retains all 3 timestamps with image_url=None
    persisted_loc = container_loc.recipe_repo.get_by_id(res_loc.recipe_id)
    assert persisted_loc is not None
    assert [s.evidence_frames[0].timestamp for s in persisted_loc.steps] == [12.0, 34.0, 68.5]
    assert all(f.image_url is None for s in persisted_loc.steps for f in s.evidence_frames)

    # Public API omits unsigned frames (no fake URLs, no image_url: null) and passes frontend validator
    pub_loc = client_loc.get(f"/api/v1/recipes/{res_loc.recipe_id}").json()
    _assert_matches_frontend_recipe_validator(pub_loc)
    assert all(step["evidence_frames"] == [] for step in pub_loc["steps"])
    assert EVIDENCE_FRAMES_UNAVAILABLE_WARNING in pub_loc["warnings"]

    # 2. Moto S3: existing frame gets real presigned URL; missing S3 frame is omitted cleanly
    work_tmp = tmp_path / "wt"
    work_tmp.mkdir()
    s3_settings = make_settings(
        STORAGE_BACKEND="s3",
        S3_BUCKET=BUCKET,
        AWS_REGION=REGION,
        PIPELINE_MODE="mock",
        WORKER_TEMP_DIR=work_tmp.as_posix(),
    )
    app_s3 = create_app(s3_settings)
    client_s3 = TestClient(app_s3)
    container_s3: ServiceContainer = app_s3.state.container

    vid_s3 = client_s3.post(
        "/api/v1/videos",
        files={"file": ("s3.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
    ).json()["video_id"]
    client_s3.post(f"/api/v1/videos/{vid_s3}/process")
    res_s3 = build_worker_runner(s3_settings).run_once()
    assert res_s3 is not None and res_s3.recipe_id is not None

    jpg = tmp_path / "frame12.jpg"
    jpg.write_bytes(b"\xff\xd8\xff\xe0real-jpeg")
    container_s3.storage.put_file(
        frame_key(vid_s3, frame_id_for_timestamp(12.0)), jpg, content_type="image/jpeg"
    )
    pub_s3 = client_s3.get(f"/api/v1/recipes/{res_s3.recipe_id}").json()
    _assert_matches_frontend_recipe_validator(pub_s3)
    assert len(pub_s3["steps"][0]["evidence_frames"]) == 1
    assert "X-Amz-Signature" in pub_s3["steps"][0]["evidence_frames"][0]["image_url"]
    assert pub_s3["steps"][1]["evidence_frames"] == []
    assert pub_s3["steps"][2]["evidence_frames"] == []


def test_failed_job_error_object_uses_persisted_code_and_fallback_safely(
    make_settings: Callable[..., Settings],
) -> None:
    """Failed job returns {code, message} using persisted error_code or VIDEO_PROCESSING_FAILED fallback."""
    settings = make_settings(PIPELINE_MODE="worker")
    app = create_app(settings)
    client = TestClient(app)
    container: ServiceContainer = app.state.container

    vid = client.post(
        "/api/v1/videos",
        files={"file": ("fail_err.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
    ).json()["video_id"]
    jid = client.post(f"/api/v1/videos/{vid}/process").json()["job_id"]

    # 1. Explicit persisted error_code
    container.job_repo.mark_failed(
        jid,
        error_message="Uploaded video has an unsupported codec.",
        error_code="INVALID_VIDEO_CODEC",
        stage=JobStage.EXTRACTING_FRAMES,
    )
    r1 = client.get(f"/api/v1/jobs/{jid}").json()
    _assert_matches_frontend_job_validator(r1)
    assert r1["error"] == {
        "code": "INVALID_VIDEO_CODEC",
        "message": "Uploaded video has an unsupported codec.",
    }

    # 2. Missing error_code in DB -> falls back to VIDEO_PROCESSING_FAILED
    with container.database.connection() as conn:
        conn.execute("UPDATE jobs SET error_code = NULL WHERE job_id = ?", (jid,))
    r2 = client.get(f"/api/v1/jobs/{jid}").json()
    _assert_matches_frontend_job_validator(r2)
    assert r2["error"] == {
        "code": "VIDEO_PROCESSING_FAILED",
        "message": "Uploaded video has an unsupported codec.",
    }


def test_silent_video_language_und_and_empty_summary_satisfy_frontend_validators(
    make_settings: Callable[..., Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify silent video original_speech='', known vs 'und' language, empty summary, and schema sync."""
    # 1. Silent video end-to-end in PIPELINE_MODE=standard
    _install_mock_ffmpeg(
        monkeypatch,
        probe_stdout=_ffprobe_json(include_audio=False),
        frame_timestamps=(0.0, 2.0),
    )
    settings = make_settings(
        STORAGE_BACKEND="local",
        PIPELINE_MODE="standard",
        TRANSCRIPTION_PROVIDER="mock",
        VISUAL_ANALYSIS_PROVIDER="mock",
        RECIPE_GENERATION_PROVIDER="mock",
    )
    app = create_app(settings)
    client = TestClient(app)

    vid = client.post(
        "/api/v1/videos",
        files={"file": ("silent_rec.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
    ).json()["video_id"]
    jid = client.post(f"/api/v1/videos/{vid}/process").json()["job_id"]
    res = build_worker_runner(settings).run_once()
    assert res is not None and res.outcome == "completed" and res.recipe_id is not None

    job_json = client.get(f"/api/v1/jobs/{jid}").json()
    _assert_matches_frontend_job_validator(job_json)

    recipe_json = client.get(f"/api/v1/recipes/{res.recipe_id}").json()
    _assert_matches_frontend_recipe_validator(recipe_json)
    assert all(s["original_speech"] == "" and s["speech_confidence"] is None for s in recipe_json["steps"])
    assert any("SILENT_OR_EMPTY_TRANSCRIPT" in w for w in recipe_json["warnings"])
    assert recipe_json["language"] == "hi-IN"

    # 2. Missing language -> 'und' fallback; missing summary -> '' (never fabricated)
    transcript_und = TranscriptDocument(
        video_id="vid_und",
        language_code="und",
        transcript_text="",
        is_silent=True,
        items=[],
        segments=[],
        provider="none",
        completed_at="2026-12-18T00:00:00+00:00",
    )
    obs = VisualObservation(
        observation_id="obs_001",
        start_time=0.0,
        end_time=2.0,
        action="stirring",
        description="Stirring pan.",
        visible_ingredients=[],
        visible_utensils=["pan"],
        visual_confidence=None,
        evidence_frames=[],
    )
    visual_und = VisualAnalysisDocument(
        video_id="vid_und",
        provider="mock",
        model_id=None,
        created_at="2026-12-18T00:00:00+00:00",
        observations=[obs],
        warnings=[],
    )
    align_und = DeterministicAlignmentService().align(
        transcript=transcript_und,
        visual_analysis=visual_und,
    )
    draft_und = GeneratedRecipeDraft(
        title="Visual Stirring Clip",
        language=None,
        summary=None,
        ingredients=[],
        steps=[
            GeneratedStepDraft(
                step_number=1,
                start_time=0.0,
                end_time=2.0,
                original_speech=None,
                instruction="Stir contents in pan.",
                visual_cue="Stirring pan.",
                quantity_status="visual_only_unquantified",
                source_observation_ids=["obs_001"],
            )
        ],
        warnings=["SILENT_OR_EMPTY_TRANSCRIPT: No speech detected."],
    )
    built_und = validate_and_build_recipe_response(
        draft_und,
        recipe_id="rcp_und",
        transcript=transcript_und,
        visual_analysis=visual_und,
        alignment=align_und,
    )
    assert built_und.language == "und"
    assert built_und.summary == ""
    assert built_und.steps[0].original_speech == ""
    _assert_matches_frontend_recipe_validator(built_und.model_dump(mode="json"))

    # 3. Exported contracts/recipe.schema.json reflects tightened public contract
    schema = json.loads((DEFAULT_CONTRACTS_DIR / "recipe.schema.json").read_text(encoding="utf-8"))
    ev_def = schema["$defs"]["EvidenceFrame"]
    assert ev_def["properties"]["image_url"]["type"] == "string"
    assert "image_url" in ev_def["required"]
    ing_def = schema["$defs"]["Ingredient"]
    assert set(ing_def["properties"]["quantity_status"]["enum"]) == FRONTEND_QUANTITY_STATUSES
