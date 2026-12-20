"""Focused tests for Task 08: visual-analysis schemas, mock & Bedrock Converse adapters, storage, and worker D-023."""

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
from app.schemas.job import JobStatus
from app.schemas.media import (
    ExtractedFrameArtifact,
    MediaArtifactManifest,
    ProbedVideoMetadata,
)
from app.schemas.visual_analysis import (
    VisualAnalysisDocument,
    VisualEvidenceFrame,
    VisualObservation,
    validate_observations_against_manifest,
)
from app.services.s3_storage import S3VideoStorage
from app.services.storage import LocalVideoStorage
from app.services.storage_keys import (
    frame_id_for_timestamp,
    frame_key,
    visual_analysis_key,
)
from app.services.transcription import load_transcript
from app.services.visual_analysis import (
    AWSBedrockVisualAnalysisService,
    MockVisualAnalysisService,
    VisualAnalysisConfigurationError,
    VisualAnalysisMalformedOutputError,
    VisualAnalysisTruncatedError,
    VisualAnalysisUnavailableError,
    VisualFrameMissingError,
    load_visual_analysis,
    store_and_verify_visual_analysis,
)
from app.services.visual_analysis_factory import build_visual_analysis_service
from app.worker.runner import build_worker_runner
from tests.test_ffmpeg_media import SAMPLE_VIDEO_BYTES, _install_mock_ffmpeg

BUCKET = "andaaz-visual-test-bucket"
REGION = "ap-south-1"
SAMPLE_MODEL_ID = "example.vision-model-v1:0"


def _make_manifest_and_frames(
    storage: LocalVideoStorage | S3VideoStorage,
    tmp_path: Path,
    *,
    video_id: str = "vid_vis01",
    timestamps: tuple[float, ...] = (0.0, 2.033, 5.5),
    write_frame_files: bool = True,
) -> MediaArtifactManifest:
    frames: list[ExtractedFrameArtifact] = []
    for idx, ts in enumerate(timestamps):
        fid = frame_id_for_timestamp(ts)
        key = frame_key(video_id, fid)
        payload = b"\xff\xd8\xff\xe0" + f"jpeg-frame-{idx}".encode()
        if write_frame_files:
            local_jpg = tmp_path / f"{fid}.jpg"
            local_jpg.write_bytes(payload)
            storage.put_file(key, local_jpg, content_type="image/jpeg")
        frames.append(
            ExtractedFrameArtifact(
                frame_id=fid,
                timestamp_seconds=ts,
                storage_key=key,
                size_bytes=len(payload),
            )
        )

    return MediaArtifactManifest(
        video_id=video_id,
        storage_backend=storage.backend_name,
        original_video_key=f"videos/{video_id}/original.mp4",
        source_metadata=ProbedVideoMetadata(
            duration_seconds=10.0,
            size_bytes=4096,
            container_format="mp4",
            width=1280,
            height=720,
            frame_rate=30.0,
            video_codec="h264",
            has_audio=True,
        ),
        audio=None,
        frames=frames,
        frame_sample_interval_seconds=2.0,
        created_at="2026-12-17T00:00:00+00:00",
    )


def _bedrock_client_error(
    code: str,
    message: str = "secret-bedrock-internal-detail",
    status: int = 400,
) -> ClientError:
    return ClientError(
        {
            "Error": {"Code": code, "Message": message},
            "ResponseMetadata": {"HTTPStatusCode": status},
        },
        "Converse",
    )


class _FakeBedrockRuntimeClient:
    """In-memory programmable stand-in for boto3's bedrock-runtime Converse client."""

    def __init__(
        self,
        *,
        responder: Callable[[dict[str, Any], int], dict[str, Any]] | None = None,
        error: Exception | None = None,
        fail_times: int = 0,
    ) -> None:
        self._responder = responder
        self._error = error
        self._fail_times = fail_times
        self.calls: list[dict[str, Any]] = []

    def converse(self, **kwargs: Any) -> dict[str, Any]:
        call_index = len(self.calls)
        self.calls.append(kwargs)
        if self._error is not None and (self._fail_times == 0 or call_index < self._fail_times):
            raise self._error
        if self._responder is not None:
            return self._responder(kwargs, call_index)
        raise AssertionError("No responder configured for _FakeBedrockRuntimeClient")


def _converse_json_reply(payload: dict[str, Any] | str, *, stop_reason: str = "end_turn") -> dict[str, Any]:
    text = payload if isinstance(payload, str) else json.dumps(payload)
    return {
        "stopReason": stop_reason,
        "output": {
            "message": {
                "role": "assistant",
                "content": [{"text": text}],
            }
        },
    }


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


# ----------------------------------------- Schema & normalization ---------------------


def test_visual_analysis_schema_validation_and_manifest_alignment(tmp_path: Path) -> None:
    storage = LocalVideoStorage(tmp_path / "media")
    manifest = _make_manifest_and_frames(storage, tmp_path, timestamps=(1.25, 4.75))

    # Valid observation with null confidence and drifted timestamps -> snapped to exact manifest timestamps
    obs = VisualObservation(
        observation_id="obs_001",
        start_time=99.0,  # model drift should be overridden by manifest evidence frames
        end_time=100.0,
        action="stirring",
        description="Stirring spices in a kadhai.",
        visible_ingredients=["cumin seeds", "Cumin Seeds"],  # deduplicated case-insensitively
        visible_utensils=["kadhai", "spatula"],
        visual_confidence=None,
        evidence_frames=[
            VisualEvidenceFrame(timestamp=0.0, frame_key=manifest.frames[0].storage_key),
            VisualEvidenceFrame(timestamp=0.0, frame_key=manifest.frames[1].storage_key),
        ],
    )
    validated = validate_observations_against_manifest([obs], manifest.frames)
    assert validated[0].start_time == 1.25
    assert validated[0].end_time == 4.75
    assert [f.timestamp for f in validated[0].evidence_frames] == [1.25, 4.75]
    assert validated[0].visible_ingredients == ["cumin seeds"]
    assert validated[0].visual_confidence is None

    # Empty observations allowed on VisualAnalysisDocument
    empty_doc = VisualAnalysisDocument(
        video_id="vid_vis01",
        provider="mock",
        model_id=None,
        created_at="2026-12-17T00:00:00+00:00",
        observations=[],
        warnings=["No visible actions detected."],
    )
    assert empty_doc.observations == []

    # Invalid timestamps & invalid confidence rejected
    with pytest.raises(ValidationError):
        VisualObservation(
            observation_id="obs_bad",
            start_time=5.0,
            end_time=2.0,
            action="frying",
            description="Invalid order",
        )
    with pytest.raises(ValidationError):
        VisualObservation(
            observation_id="obs_neg_start",
            start_time=-1.0,
            end_time=1.0,
            action="frying",
            description="Negative start time",
        )
    with pytest.raises(ValidationError):
        VisualObservation(
            observation_id="obs_inf_time",
            start_time=0.0,
            end_time=float("inf"),
            action="frying",
            description="Infinite end time",
        )
    with pytest.raises(ValidationError):
        VisualObservation(
            observation_id="obs_bad_conf",
            start_time=0.0,
            end_time=1.0,
            action="frying",
            description="Bad confidence",
            visual_confidence=1.5,
        )
    with pytest.raises(ValidationError):
        VisualObservation(
            observation_id="obs_neg_conf",
            start_time=0.0,
            end_time=1.0,
            action="frying",
            description="Negative confidence",
            visual_confidence=-0.1,
        )
    with pytest.raises(ValidationError):
        VisualEvidenceFrame(timestamp=-0.5, frame_key=manifest.frames[0].storage_key)

    # Observation without evidence frames rejected against manifest
    no_ev_obs = VisualObservation(
        observation_id="obs_no_evidence",
        start_time=0.0,
        end_time=1.0,
        action="chopping",
        description="Missing evidence frames.",
        evidence_frames=[],
    )
    with pytest.raises(ValueError, match="at least one supplied evidence frame"):
        validate_observations_against_manifest([no_ev_obs], manifest.frames)

    # Unknown frame_key rejected against manifest
    unknown_obs = VisualObservation(
        observation_id="obs_unknown",
        start_time=0.0,
        end_time=1.0,
        action="chopping",
        description="References nonexistent frame.",
        evidence_frames=[
            VisualEvidenceFrame(
                timestamp=0.0,
                frame_key="videos/vid_vis01/frames/frame_999999999.jpg",
            )
        ],
    )
    with pytest.raises(ValueError, match="unknown frame_key"):
        validate_observations_against_manifest([unknown_obs], manifest.frames)


# ----------------------------------------- Mock provider ------------------------------


def test_mock_visual_analysis_is_deterministic_offline_and_honors_manifest_timestamps(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _forbid_boto3(*_a: object, **_k: object) -> None:
        raise AssertionError("Mock visual analysis must never contact AWS/boto3")

    monkeypatch.delenv("AWS_ACCESS_KEY_ID", raising=False)
    monkeypatch.delenv("AWS_SECRET_ACCESS_KEY", raising=False)
    monkeypatch.delenv("AWS_SESSION_TOKEN", raising=False)
    monkeypatch.setattr(boto3, "client", _forbid_boto3)
    monkeypatch.setattr(boto3.session.Session, "client", _forbid_boto3)

    storage = LocalVideoStorage(tmp_path / "media")
    manifest = _make_manifest_and_frames(
        storage,
        tmp_path,
        timestamps=(0.5, 3.125, 7.8, 12.4, 18.0),
    )

    svc = MockVisualAnalysisService()
    doc1 = svc.analyze(manifest=manifest, storage=storage)
    doc2 = svc.analyze(manifest=manifest, storage=storage)

    assert doc1.provider == "mock"
    assert doc1.model_id is None
    assert doc1.observations == doc2.observations
    assert [o.start_time for o in doc1.observations] == [0.5, 3.125, 7.8, 12.4, 18.0]
    assert [ev.frame_key for o in doc1.observations for ev in o.evidence_frames] == [
        f.storage_key for f in manifest.frames
    ]
    assert [ev.timestamp for o in doc1.observations for ev in o.evidence_frames] == [
        f.timestamp_seconds for f in manifest.frames
    ]
    assert {o.action for o in doc1.observations} == {
        "chopping",
        "adding_ingredients",
        "stirring",
        "frying",
        "cooking",
    }
    assert all(o.visual_confidence is None for o in doc1.observations)
    assert any("MOCK_VISUAL_ANALYSIS_NOTICE" in w for w in doc1.warnings)

    # Empty manifest frames handled explicitly
    empty_manifest = _make_manifest_and_frames(storage, tmp_path, video_id="vid_empty", timestamps=())
    empty_doc = svc.analyze(manifest=empty_manifest, storage=storage)
    assert empty_doc.observations == []
    assert any("NO_EXTRACTED_FRAMES" in w for w in empty_doc.warnings)

    # Missing frame file is never silently ignored
    missing_manifest = _make_manifest_and_frames(
        storage,
        tmp_path,
        video_id="vid_missing_frame",
        timestamps=(0.0,),
        write_frame_files=False,
    )
    with pytest.raises(VisualFrameMissingError):
        svc.analyze(manifest=missing_manifest, storage=storage)

    # Simulated failure
    failing = MockVisualAnalysisService(
        simulate_failure=VisualAnalysisUnavailableError("Simulated mock outage.")
    )
    with pytest.raises(VisualAnalysisUnavailableError):
        failing.analyze(manifest=manifest, storage=storage)


# ----------------------------------------- Bedrock Converse adapter -------------------


def test_bedrock_converse_batches_frames_parses_structured_json_and_preserves_timestamps(
    tmp_path: Path,
) -> None:
    storage = LocalVideoStorage(tmp_path / "media")
    manifest = _make_manifest_and_frames(
        storage,
        tmp_path,
        timestamps=(0.0, 2.0, 4.5, 7.25, 10.0),
    )

    expected_payloads = {
        frame.storage_key: (tmp_path / f"{frame.frame_id}.jpg").read_bytes()
        for frame in manifest.frames
    }

    def _responder(kwargs: dict[str, Any], batch_idx: int) -> dict[str, Any]:
        # Extract frame keys and verify exact JPEG image block structure and bytes
        content = kwargs["messages"][0]["content"]
        image_blocks = [b for b in content if "image" in b]
        assert 1 <= len(image_blocks) <= 2
        text_blocks = [b["text"] for b in content if "text" in b and "frame_key=" in b["text"]]
        assert len(image_blocks) == len(text_blocks)
        for text_line, img_block in zip(text_blocks, image_blocks, strict=True):
            line_key = text_line.split("frame_key=")[1].split(",")[0].strip()
            assert img_block["image"]["format"] == "jpeg"
            assert img_block["image"]["source"]["bytes"] == expected_payloads[line_key]
        first_line = text_blocks[0]
        fkey = first_line.split("frame_key=")[1].split(",")[0].strip()
        ts = float(first_line.split("timestamp=")[1].rstrip("s").strip())

        payload = {
            "observations": [
                {
                    "observation_id": f"batch_{batch_idx}",
                    "start_time": ts,
                    "end_time": ts,
                    "action": "stirring",
                    "description": f"Visible stirring in batch {batch_idx}.",
                    "visible_ingredients": ["potatoes"],
                    "visible_utensils": ["kadhai"],
                    "visual_confidence": 0.88 if batch_idx == 0 else None,
                    "evidence_frames": [{"timestamp": ts, "frame_key": fkey}],
                }
            ],
            "warnings": ["Uncertain spice type."],
        }
        # Wrap batch 1 in markdown JSON fence to verify fence stripping
        if batch_idx == 1:
            return _converse_json_reply(f"```json\n{json.dumps(payload)}\n```")
        return _converse_json_reply(payload)

    fake_bedrock = _FakeBedrockRuntimeClient(responder=_responder)
    svc = AWSBedrockVisualAnalysisService(
        model_id=SAMPLE_MODEL_ID,
        region=REGION,
        max_frames_per_request=2,  # 5 frames -> 3 sequential batches (2, 2, 1)
        bedrock_client=fake_bedrock,
    )

    doc = svc.analyze(manifest=manifest, storage=storage)
    assert len(fake_bedrock.calls) == 3
    assert all(call["modelId"] == SAMPLE_MODEL_ID for call in fake_bedrock.calls)
    assert doc.provider == "aws_bedrock"
    assert doc.model_id == SAMPLE_MODEL_ID
    assert [o.observation_id for o in doc.observations] == ["obs_001", "obs_002", "obs_003"]
    assert [o.start_time for o in doc.observations] == [0.0, 4.5, 10.0]
    assert doc.observations[0].visual_confidence == 0.88
    assert doc.observations[1].visual_confidence is None
    assert doc.warnings == ["Uncertain spice type."]


def test_bedrock_handles_malformed_truncated_throttling_access_denied_and_invalid_model(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    storage = LocalVideoStorage(tmp_path / "media")
    manifest = _make_manifest_and_frames(storage, tmp_path, timestamps=(0.0,))

    # 1. Invalid / missing model ID rejected by constructor and factory
    with pytest.raises(ValueError):
        AWSBedrockVisualAnalysisService(model_id="", region=REGION)
    with pytest.raises(ValueError):
        build_visual_analysis_service(
            Settings(_env_file=None, VISUAL_ANALYSIS_PROVIDER="aws_bedrock", BEDROCK_MODEL_ID="")
        )

    # 2. Malformed JSON
    svc_bad_json = AWSBedrockVisualAnalysisService(
        model_id=SAMPLE_MODEL_ID,
        region=REGION,
        bedrock_client=_FakeBedrockRuntimeClient(
            responder=lambda _kw, _i: _converse_json_reply("{broken-json")
        ),
    )
    with pytest.raises(VisualAnalysisMalformedOutputError) as bad_json_exc:
        svc_bad_json.analyze(manifest=manifest, storage=storage)
    assert bad_json_exc.value.retryable is False

    # 3. Missing required 'observations' field
    svc_missing_field = AWSBedrockVisualAnalysisService(
        model_id=SAMPLE_MODEL_ID,
        region=REGION,
        bedrock_client=_FakeBedrockRuntimeClient(
            responder=lambda _kw, _i: _converse_json_reply({"warnings": []})
        ),
    )
    with pytest.raises(VisualAnalysisMalformedOutputError):
        svc_missing_field.analyze(manifest=manifest, storage=storage)

    # 4. Response truncation (stopReason == max_tokens)
    svc_truncated = AWSBedrockVisualAnalysisService(
        model_id=SAMPLE_MODEL_ID,
        region=REGION,
        bedrock_client=_FakeBedrockRuntimeClient(
            responder=lambda _kw, _i: _converse_json_reply('{"observations": [', stop_reason="max_tokens")
        ),
    )
    with pytest.raises(VisualAnalysisTruncatedError) as trunc_exc:
        svc_truncated.analyze(manifest=manifest, storage=storage)
    assert trunc_exc.value.retryable is False

    # 5. Throttling -> retryable VisualAnalysisUnavailableError
    svc_throttle = AWSBedrockVisualAnalysisService(
        model_id=SAMPLE_MODEL_ID,
        region=REGION,
        bedrock_client=_FakeBedrockRuntimeClient(
            error=_bedrock_client_error("ThrottlingException", "Rate exceeded", 429)
        ),
    )
    with pytest.raises(VisualAnalysisUnavailableError) as thr_exc:
        svc_throttle.analyze(manifest=manifest, storage=storage)
    assert thr_exc.value.retryable is True

    # 6. AccessDenied -> permanent VisualAnalysisConfigurationError without leaking raw AWS message
    svc_denied = AWSBedrockVisualAnalysisService(
        model_id=SAMPLE_MODEL_ID,
        region=REGION,
        bedrock_client=_FakeBedrockRuntimeClient(
            error=_bedrock_client_error("AccessDeniedException", "secret-account-arn-999", 403)
        ),
    )
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(VisualAnalysisConfigurationError) as den_exc:
            svc_denied.analyze(manifest=manifest, storage=storage)
    assert den_exc.value.retryable is False
    assert "secret-account-arn-999" not in den_exc.value.public_message
    assert "secret-account-arn-999" not in caplog.text

    # 7. NoCredentialsError -> permanent VisualAnalysisConfigurationError
    svc_nocreds = AWSBedrockVisualAnalysisService(
        model_id=SAMPLE_MODEL_ID,
        region=REGION,
        bedrock_client=_FakeBedrockRuntimeClient(error=NoCredentialsError()),
    )
    with pytest.raises(VisualAnalysisConfigurationError):
        svc_nocreds.analyze(manifest=manifest, storage=storage)


# ----------------------------------------- Storage (local & Moto S3) ------------------


def test_visual_analysis_artifact_storage_local_and_moto_s3(
    tmp_path: Path,
    moto_s3: Any,
) -> None:
    local_storage = LocalVideoStorage(tmp_path / "media")
    manifest_local = _make_manifest_and_frames(local_storage, tmp_path, video_id="vid_loc")
    doc_local = MockVisualAnalysisService().analyze(manifest=manifest_local, storage=local_storage)

    assert load_visual_analysis(local_storage, "vid_loc") is None
    saved_key = store_and_verify_visual_analysis(local_storage, doc_local, temp_dir=tmp_path)
    assert saved_key == visual_analysis_key("vid_loc")
    assert load_visual_analysis(local_storage, "vid_loc") == doc_local

    # Corrupted stored artifact raises VisualAnalysisMalformedOutputError
    corrupt_file = tmp_path / "bad.json"
    corrupt_file.write_text('{"corrupt": true}', encoding="utf-8")
    local_storage.put_file(saved_key, corrupt_file, content_type="application/json")
    with pytest.raises(VisualAnalysisMalformedOutputError):
        load_visual_analysis(local_storage, "vid_loc")

    # Moto S3 persistence & retrieval
    s3_storage = S3VideoStorage(bucket=BUCKET, region=REGION, temp_dir=tmp_path)
    manifest_s3 = _make_manifest_and_frames(s3_storage, tmp_path, video_id="vid_s3")
    doc_s3 = MockVisualAnalysisService().analyze(manifest=manifest_s3, storage=s3_storage)
    assert load_visual_analysis(s3_storage, "vid_s3") is None
    s3_key = store_and_verify_visual_analysis(s3_storage, doc_s3, temp_dir=tmp_path)
    assert s3_key == "videos/vid_s3/visual_analysis.json"
    assert load_visual_analysis(s3_storage, "vid_s3") == doc_s3


# ----------------------------------------- Worker integration & D-023 -----------------


def test_worker_standard_pipeline_advances_to_aligning_and_reuses_artifacts_on_restart(
    make_settings: Callable[..., Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Standard pipeline runs media -> transcription -> visual_analysis -> aligning, never marking completed."""
    _install_mock_ffmpeg(monkeypatch, frame_timestamps=(0.0, 2.5, 5.0))
    settings = make_settings(
        STORAGE_BACKEND="local",
        PIPELINE_MODE="standard",
        TRANSCRIPTION_PROVIDER="mock",
        VISUAL_ANALYSIS_PROVIDER="mock",
    )
    app = create_app(settings)
    client = TestClient(app)
    container: ServiceContainer = app.state.container

    vid = client.post(
        "/api/v1/videos",
        files={"file": ("bhindi.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
    ).json()["video_id"]
    jid = client.post(f"/api/v1/videos/{vid}/process").json()["job_id"]

    result = build_worker_runner(settings, recipe_generation_service=None).run_once()
    assert result is not None
    assert result.outcome == "stage_advanced"
    assert result.recipe_id is None
    assert result.visual_analysis is not None
    assert len(result.visual_analysis.observations) == 3

    # D-023: when recipe generation has not run, job remains processing at stage='generating_recipe' with recipe_id=None
    api_status = client.get(f"/api/v1/jobs/{jid}").json()
    assert api_status == {
        "job_id": jid,
        "status": "processing",
        "stage": "generating_recipe",
        "progress": 92,
        "recipe_id": None,
        "error": None,
    }
    assert load_transcript(container.storage, vid) is not None
    assert load_visual_analysis(container.storage, vid) is not None

    # Simulate worker restart re-running the job -> existing visual_analysis.json is reused with 0 model calls!
    container.job_repo.requeue_for_retry(jid, worker_id=None)

    class _ExplodingVisualService:
        provider_name = "mock"

        def analyze(self, **_kwargs: Any) -> VisualAnalysisDocument:
            raise AssertionError("Should have reused existing visual_analysis.json without calling provider")

    rerun = build_worker_runner(
        settings,
        visual_analysis_service=_ExplodingVisualService(),  # type: ignore[arg-type]
    ).run_once()
    assert rerun is not None and rerun.outcome == "completed"
    assert rerun.recipe_id is not None
    assert rerun.visual_analysis is not None


def test_worker_visual_analysis_retry_and_permanent_failure_classification(
    make_settings: Callable[..., Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_mock_ffmpeg(monkeypatch, frame_timestamps=(0.0, 2.0))
    settings = make_settings(
        STORAGE_BACKEND="local",
        PIPELINE_MODE="standard",
        TRANSCRIPTION_PROVIDER="mock",
        VISUAL_ANALYSIS_PROVIDER="mock",
        WORKER_MAX_ATTEMPTS=2,
    )
    app = create_app(settings)
    client = TestClient(app)
    container: ServiceContainer = app.state.container

    # 1. Retryable visual-analysis outage retries up to WORKER_MAX_ATTEMPTS (2)
    v1 = client.post(
        "/api/v1/videos",
        files={"file": ("retry_vis.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
    ).json()["video_id"]
    j1 = client.post(f"/api/v1/videos/{v1}/process").json()["job_id"]

    flaky_runner = build_worker_runner(
        settings,
        visual_analysis_service=MockVisualAnalysisService(
            simulate_failure=VisualAnalysisUnavailableError("Bedrock throttled.")
        ),
    )
    r1 = flaky_runner.run_once()
    assert r1 is not None and r1.outcome == "requeued"
    r2 = flaky_runner.run_once()
    assert r2 is not None and r2.outcome == "failed"
    job1 = container.job_repo.get_by_id(j1)
    assert job1 is not None
    assert job1.status == JobStatus.FAILED
    assert job1.attempt_count == 2
    assert job1.error_code == "VISUAL_ANALYSIS_UNAVAILABLE"

    # 2. Permanent visual-analysis error fails immediately on attempt 1
    v2 = client.post(
        "/api/v1/videos",
        files={"file": ("perm_vis.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
    ).json()["video_id"]
    j2 = client.post(f"/api/v1/videos/{v2}/process").json()["job_id"]

    perm_runner = build_worker_runner(
        settings,
        visual_analysis_service=MockVisualAnalysisService(
            simulate_failure=VisualAnalysisConfigurationError("Access denied.")
        ),
    )
    assert perm_runner.run_until_idle() == 1
    job2 = container.job_repo.get_by_id(j2)
    assert job2 is not None
    assert job2.status == JobStatus.FAILED
    assert job2.attempt_count == 1
    assert job2.error_code == "VISUAL_ANALYSIS_CONFIGURATION_ERROR"


# ----------------------------------------- Task 08.1 audit coverage additions ---------


def test_bedrock_factory_empty_manifest_unknown_frame_and_invalid_model_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify configurable factory selection, empty-frame short-circuit, unknown frame rejection, and runtime invalid model."""
    def _forbid_boto3(*_a: object, **_k: object) -> None:
        raise AssertionError("No live boto3/AWS client calls may occur during tests")

    monkeypatch.setattr(boto3, "client", _forbid_boto3)
    monkeypatch.setattr(boto3.session.Session, "client", _forbid_boto3)

    # Factory configures AWSBedrockVisualAnalysisService lazily with custom model ID
    configured = build_visual_analysis_service(
        Settings(
            _env_file=None,
            VISUAL_ANALYSIS_PROVIDER="aws_bedrock",
            BEDROCK_MODEL_ID="custom.multimodal-model-v2:0",
            BEDROCK_MAX_FRAMES_PER_REQUEST=4,
            BEDROCK_TIMEOUT_SECONDS=45,
        )
    )
    assert isinstance(configured, AWSBedrockVisualAnalysisService)
    assert configured.provider_name == "aws_bedrock"
    assert configured.model_id == "custom.multimodal-model-v2:0"

    storage = LocalVideoStorage(tmp_path / "media")

    # Empty frame manifest returns explicit empty document with 0 Bedrock API calls
    empty_manifest = _make_manifest_and_frames(storage, tmp_path, video_id="vid_b_empty", timestamps=())
    fake_unused = _FakeBedrockRuntimeClient()
    svc_empty = AWSBedrockVisualAnalysisService(
        model_id=SAMPLE_MODEL_ID,
        region=REGION,
        bedrock_client=fake_unused,
    )
    empty_doc = svc_empty.analyze(manifest=empty_manifest, storage=storage)
    assert empty_doc.provider == "aws_bedrock"
    assert empty_doc.model_id == SAMPLE_MODEL_ID
    assert empty_doc.observations == []
    assert any("NO_EXTRACTED_FRAMES" in w for w in empty_doc.warnings)
    assert len(fake_unused.calls) == 0

    manifest = _make_manifest_and_frames(storage, tmp_path, video_id="vid_b_err", timestamps=(0.0,))

    # Unknown frame_key in Bedrock response -> permanent VisualAnalysisMalformedOutputError
    bad_frame_payload = {
        "observations": [
            {
                "observation_id": "obs_001",
                "start_time": 0.0,
                "end_time": 0.0,
                "action": "stirring",
                "description": "Hallucinated frame reference.",
                "evidence_frames": [
                    {"timestamp": 0.0, "frame_key": "videos/vid_b_err/frames/frame_999999999.jpg"}
                ],
            }
        ],
        "warnings": [],
    }
    svc_bad_frame = AWSBedrockVisualAnalysisService(
        model_id=SAMPLE_MODEL_ID,
        region=REGION,
        bedrock_client=_FakeBedrockRuntimeClient(
            responder=lambda _kw, _i: _converse_json_reply(bad_frame_payload)
        ),
    )
    with pytest.raises(VisualAnalysisMalformedOutputError) as bad_frame_exc:
        svc_bad_frame.analyze(manifest=manifest, storage=storage)
    assert bad_frame_exc.value.retryable is False

    # Runtime ValidationException (e.g., invalid/unsupported model ID) -> permanent VisualAnalysisConfigurationError
    svc_invalid_model = AWSBedrockVisualAnalysisService(
        model_id="invalid.model-id",
        region=REGION,
        bedrock_client=_FakeBedrockRuntimeClient(
            error=_bedrock_client_error("ValidationException", "The provided model identifier is invalid.", 400)
        ),
    )
    with pytest.raises(VisualAnalysisConfigurationError) as inv_exc:
        svc_invalid_model.analyze(manifest=manifest, storage=storage)
    assert inv_exc.value.retryable is False


def test_visual_analysis_storage_readback_failure_cleanup_and_corrupt_binary_bytes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify readback failure cleans up unverified artifact and binary corruption raises VisualAnalysisMalformedOutputError."""
    storage = LocalVideoStorage(tmp_path / "media")
    manifest = _make_manifest_and_frames(storage, tmp_path, video_id="vid_rb", timestamps=(0.0,))
    doc = MockVisualAnalysisService().analyze(manifest=manifest, storage=storage)
    target_key = visual_analysis_key("vid_rb")

    # Corrupted non-UTF-8 binary bytes -> VisualAnalysisMalformedOutputError (not uncaught UnicodeDecodeError)
    bad_bytes_file = tmp_path / "corrupt.bin"
    bad_bytes_file.write_bytes(b"\xff\xfe\x00\x80invalid-utf8")
    storage.put_file(target_key, bad_bytes_file, content_type="application/json")
    with pytest.raises(VisualAnalysisMalformedOutputError):
        load_visual_analysis(storage, "vid_rb")
    storage.delete(target_key)

    # Simulated readback verification returning None triggers cleanup of the uploaded artifact
    monkeypatch.setattr("app.services.visual_analysis.load_visual_analysis", lambda *_a, **_k: None)
    with pytest.raises(VisualAnalysisMalformedOutputError, match="could not be verified"):
        store_and_verify_visual_analysis(storage, doc, temp_dir=tmp_path)
    assert not storage.exists(target_key)


def test_worker_restart_prevents_duplicate_bedrock_call_when_valid_artifact_exists(
    make_settings: Callable[..., Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Worker restart with AWSBedrockVisualAnalysisService makes 0 duplicate Bedrock calls once artifact exists."""
    _install_mock_ffmpeg(monkeypatch, frame_timestamps=(0.0, 2.0))
    settings = make_settings(
        STORAGE_BACKEND="local",
        PIPELINE_MODE="standard",
        TRANSCRIPTION_PROVIDER="mock",
        VISUAL_ANALYSIS_PROVIDER="mock",
    )
    app = create_app(settings)
    client = TestClient(app)
    container: ServiceContainer = app.state.container

    vid = client.post(
        "/api/v1/videos",
        files={"file": ("dal.mp4", SAMPLE_VIDEO_BYTES, "video/mp4")},
    ).json()["video_id"]
    jid = client.post(f"/api/v1/videos/{vid}/process").json()["job_id"]

    def _bedrock_reply(kwargs: dict[str, Any], _idx: int) -> dict[str, Any]:
        content = kwargs["messages"][0]["content"]
        first_line = next(b["text"] for b in content if "text" in b and "frame_key=" in b["text"])
        fkey = first_line.split("frame_key=")[1].split(",")[0].strip()
        ts = float(first_line.split("timestamp=")[1].rstrip("s").strip())
        return _converse_json_reply(
            {
                "observations": [
                    {
                        "observation_id": "obs_001",
                        "start_time": ts,
                        "end_time": ts,
                        "action": "cooking",
                        "description": "Simmering dal in a pot.",
                        "visible_ingredients": ["lentils"],
                        "visible_utensils": ["pot"],
                        "visual_confidence": None,
                        "evidence_frames": [{"timestamp": ts, "frame_key": fkey}],
                    }
                ],
                "warnings": [],
            }
        )

    fake_bedrock = _FakeBedrockRuntimeClient(responder=_bedrock_reply)
    bedrock_svc = AWSBedrockVisualAnalysisService(
        model_id=SAMPLE_MODEL_ID,
        region=REGION,
        bedrock_client=fake_bedrock,
    )

    first = build_worker_runner(
        settings,
        visual_analysis_service=bedrock_svc,
        recipe_generation_service=None,
    ).run_once()
    assert first is not None and first.outcome == "stage_advanced"
    assert len(fake_bedrock.calls) == 1

    # Simulate worker crash/restart re-queuing the job after visual_analysis.json was persisted
    container.job_repo.requeue_for_retry(jid, worker_id=None)
    second = build_worker_runner(
        settings,
        visual_analysis_service=bedrock_svc,
    ).run_once()
    assert second is not None and second.outcome == "completed"
    assert second.recipe_id is not None
    assert len(fake_bedrock.calls) == 1  # Zero duplicate Bedrock calls on restart!

    api_status = client.get(f"/api/v1/jobs/{jid}").json()
    assert api_status["status"] == "completed"
    assert api_status["stage"] == "completed"
    assert api_status["recipe_id"] == second.recipe_id
