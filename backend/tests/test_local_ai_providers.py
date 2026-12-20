"""Unit and worker integration tests for Stage 2 local-first AI providers (faster-whisper & Ollama)."""

from dataclasses import dataclass
from datetime import UTC, datetime
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.config import Settings, validate_ai_provider_policy
from app.processing.mock_processor import MockRecipeProcessor
from app.repositories import Database, JobRepository, RecipeRepository, VideoRepository
from app.schemas.job import JobStage, JobStatus
from app.schemas.media import (
    ExtractedAudioArtifact,
    ExtractedFrameArtifact,
    MediaArtifactManifest,
    ProbedVideoMetadata,
)
from app.schemas.transcript import TranscriptDocument
from app.schemas.visual_analysis import VisualAnalysisDocument
from app.services.alignment import DeterministicAlignmentService
from app.services.local_whisper import LocalWhisperTranscriptionService
from app.services.ollama_ai import (
    OllamaRecipeGenerationService,
    OllamaVisualAnalysisService,
)
from app.services.recipe_generation import (
    RecipeGenerationConfigurationError,
    RecipeGenerationTruncatedError,
    RecipeGenerationUnavailableError,
    RecipeValidationFailedError,
)
from app.services.recipe_generation_factory import build_recipe_generation_service
from app.services.storage import LocalVideoStorage
from app.services.storage_keys import audio_key, frame_key
from app.services.transcription import (
    TranscriptionConfigurationError,
    TranscriptionUnavailableError,
)
from app.services.transcription_factory import build_transcription_service
from app.services.visual_analysis import (
    VisualAnalysisConfigurationError,
    VisualAnalysisMalformedOutputError,
    VisualAnalysisTruncatedError,
    VisualAnalysisUnavailableError,
)
from app.services.visual_analysis_factory import build_visual_analysis_service
from app.worker.pipeline import WorkerPipeline
from app.worker.runner import WorkerRunner


@dataclass
class _FakeWord:
    word: str
    start: float | None
    end: float | None
    probability: float | None


@dataclass
class _FakeSegment:
    text: str
    start: float
    end: float
    words: list[_FakeWord]


@dataclass
class _FakeInfo:
    language: str
    language_probability: float | None
    duration: float


def _build_manifest_with_frames(
    storage: LocalVideoStorage, tmp_path: Path, video_id: str = "vid_local01"
) -> MediaArtifactManifest:
    audio_file = tmp_path / "audio.flac"
    audio_file.write_bytes(b"fLaC\x00\x00\x00\x22" + b"\x00" * 64)
    a_key = audio_key(video_id)
    storage.put_file(a_key, audio_file, content_type="audio/flac")

    frames: list[ExtractedFrameArtifact] = []
    for idx, ts in enumerate((0.5, 2.5, 4.5)):
        jpg = tmp_path / f"frame_{idx}.jpg"
        jpg.write_bytes(b"\xff\xd8\xff\xe0" + bytes([idx + 1]) * 32 + b"\xff\xd9")
        f_key = frame_key(video_id, f"frame_{int(ts * 1000):09d}")
        storage.put_file(f_key, jpg, content_type="image/jpeg")
        frames.append(
            ExtractedFrameArtifact(
                frame_id=f"frame_{int(ts * 1000):09d}",
                timestamp_seconds=ts,
                storage_key=f_key,
                size_bytes=jpg.stat().st_size,
            )
        )

    return MediaArtifactManifest(
        video_id=video_id,
        storage_backend="local",
        original_video_key=f"videos/{video_id}/original.mp4",
        source_metadata=ProbedVideoMetadata(
            duration_seconds=6.0,
            size_bytes=2048,
            container_format="mp4",
            width=640,
            height=360,
            frame_rate=25.0,
            video_codec="h264",
            has_audio=True,
        ),
        audio=ExtractedAudioArtifact(
            storage_key=a_key,
            sample_rate=16000,
            channels=1,
            size_bytes=audio_file.stat().st_size,
        ),
        frames=frames,
        frame_sample_interval_seconds=2.0,
        created_at=datetime.now(UTC).isoformat(),
    )


def test_local_whisper_transcription_preserves_hinglish_timestamps_and_null_confidence(
    tmp_path: Path,
) -> None:
    storage = LocalVideoStorage(tmp_path / "media")
    manifest = _build_manifest_with_frames(storage, tmp_path, "vid_whisp01")
    recorded_kwargs: dict[str, Any] = {}

    class FakeWhisperModel:
        def transcribe(self, audio_path: str, **kwargs: Any):
            recorded_kwargs.update(kwargs)
            assert Path(audio_path).exists()
            segs = [
                _FakeSegment(
                    text="Kadhai mein do chammach tel, namak swaad anusaar daalein.",
                    start=0.4,
                    end=3.8,
                    words=[
                        _FakeWord("Kadhai", 0.4, 0.9, 0.94),
                        _FakeWord("mein", 0.9, 1.2, None),  # unavailable confidence -> null
                        _FakeWord("do", 1.2, 1.5, 0.91),
                        _FakeWord("chammach", 1.5, 2.0, 0.89),
                        _FakeWord("tel,", 2.0, 2.4, 0.92),
                        _FakeWord("namak", 2.4, 2.8, 0.95),
                        _FakeWord("swaad", 2.8, 3.2, 0.88),
                        _FakeWord("anusaar", 3.2, 3.5, 0.87),
                        _FakeWord("daalein.", 3.5, 3.8, 0.90),
                    ],
                )
            ]
            return iter(segs), _FakeInfo(language="hi", language_probability=0.97, duration=6.0)

    service = LocalWhisperTranscriptionService(
        model_size_or_path="small",
        device="cpu",
        compute_type="int8",
        storage=storage,
        model_factory=lambda *args, **kwargs: FakeWhisperModel(),
    )
    doc = service.transcribe(
        video_id="vid_whisp01",
        job_id="job_whisp01",
        audio_storage_key=manifest.audio.storage_key,  # type: ignore[union-attr]
    )

    assert recorded_kwargs["task"] == "transcribe"
    assert recorded_kwargs["word_timestamps"] is True
    assert recorded_kwargs["vad_filter"] is True
    assert recorded_kwargs["condition_on_previous_text"] is False
    assert doc.provider == "local_whisper"
    assert doc.language_code == "hi-IN"
    assert doc.is_silent is False
    assert doc.metadata["model_id"] == "small"
    assert doc.metadata["device"] == "cpu"
    assert doc.metadata["compute_type"] == "int8"
    assert "audio_duration_after_vad_seconds" in doc.metadata
    assert doc.segments[0].text == "Kadhai mein do chammach tel, namak swaad anusaar daalein."
    assert doc.segments[0].start_time == 0.4
    assert doc.segments[0].end_time == 3.8

    # Punctuation kept separate with null timestamps/confidence; missing word confidence stays null
    pron_items = [i for i in doc.items if i.item_type == "pronunciation"]
    punct_items = [i for i in doc.items if i.item_type == "punctuation"]
    assert [p.content for p in punct_items] == [",", "."]
    assert all(p.start_time is None and p.confidence is None for p in punct_items)
    mein_item = next(i for i in pron_items if i.content == "mein")
    assert mein_item.confidence is None


def test_local_whisper_silence_and_error_classification(tmp_path: Path) -> None:
    storage = LocalVideoStorage(tmp_path / "media")
    manifest = _build_manifest_with_frames(storage, tmp_path, "vid_whisp02")
    a_key = manifest.audio.storage_key  # type: ignore[union-attr]

    # Silent audio returns schema-valid is_silent=True transcript
    class SilentWhisperModel:
        def transcribe(self, audio_path: str, **kwargs: Any):
            return iter([]), _FakeInfo(language="hi", language_probability=None, duration=6.0)

    silent_svc = LocalWhisperTranscriptionService(
        storage=storage,
        model_factory=lambda *a, **kw: SilentWhisperModel(),
    )
    silent_doc = silent_svc.transcribe(
        video_id="vid_whisp02", job_id="job_s1", audio_storage_key=a_key
    )
    assert silent_doc.is_silent is True
    assert silent_doc.transcript_text == ""
    assert silent_doc.segments == []
    assert silent_doc.provider == "local_whisper"
    assert silent_doc.metadata["silence_detected"] is True
    assert "audio_duration_after_vad_seconds" in silent_doc.metadata

    # Missing local model -> permanent TranscriptionConfigurationError
    missing_model_svc = LocalWhisperTranscriptionService(
        model_size_or_path="small",
        local_files_only=True,
        storage=storage,
        model_factory=lambda *a, **kw: (_ for _ in ()).throw(
            FileNotFoundError("model.bin not found")
        ),
    )
    with pytest.raises(TranscriptionConfigurationError) as exc_info:
        missing_model_svc.transcribe(
            video_id="vid_whisp02", job_id="job_s2", audio_storage_key=a_key
        )
    assert exc_info.value.retryable is False
    assert exc_info.value.error_code == "LOCAL_WHISPER_MODEL_UNAVAILABLE"

    # Transient network download error -> retryable TranscriptionUnavailableError
    download_err_svc = LocalWhisperTranscriptionService(
        model_size_or_path="small",
        local_files_only=False,
        storage=storage,
        model_factory=lambda *a, **kw: (_ for _ in ()).throw(
            RuntimeError("Connection reset while downloading weights")
        ),
    )
    with pytest.raises(TranscriptionUnavailableError) as dl_exc:
        download_err_svc.transcribe(
            video_id="vid_whisp02", job_id="job_s3", audio_storage_key=a_key
        )
    assert dl_exc.value.retryable is True
    assert dl_exc.value.error_code == "LOCAL_WHISPER_DOWNLOAD_FAILED"


def test_ollama_visual_analysis_batching_validation_and_errors(tmp_path: Path) -> None:
    storage = LocalVideoStorage(tmp_path / "media")
    manifest = _build_manifest_with_frames(storage, tmp_path, "vid_vis01")
    captured_requests: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_requests.append(body)
        # Extract first frame_key from user prompt for this batch
        prompt = body["messages"][1]["content"]
        first_line = [ln for ln in prompt.splitlines() if "frame_key=" in ln][0]
        frame_key = first_line.split("frame_key=")[1].split(" |")[0].strip()
        payload = {
            "done_reason": "stop",
            "message": {
                "role": "assistant",
                "content": json.dumps(
                    {
                        "observations": [
                            {
                                "observation_id": "obs_tmp",
                                "start_time": 99.0,  # deliberately drifted -> must anchor to manifest!
                                "end_time": 100.0,
                                "action": "stirring",
                                "description": "Stirring yellow spice in kadhai (likely turmeric).",
                                "visible_ingredients": ["yellow spice (likely turmeric)"],
                                "visible_utensils": ["kadhai"],
                                "visual_confidence": None,
                                "evidence_frames": [
                                    {"timestamp": 99.0, "frame_key": frame_key}
                                ],
                            }
                        ],
                        "warnings": [],
                    }
                ),
            },
        }
        return httpx.Response(200, json=payload)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    svc = OllamaVisualAnalysisService(
        base_url="http://localhost:11434",
        model_id="qwen2.5vl:3b",
        max_frames_per_request=2,  # 3 frames -> 2 batches
        http_client=client,
    )
    doc = svc.analyze(manifest=manifest, storage=storage)
    assert len(captured_requests) == 2
    assert captured_requests[0]["model"] == "qwen2.5vl:3b"
    assert len(captured_requests[0]["messages"][1]["images"]) == 2
    assert len(captured_requests[1]["messages"][1]["images"]) == 1
    assert doc.provider == "ollama"
    assert doc.model_id == "qwen2.5vl:3b"
    assert len(doc.observations) == 2
    # Timestamps anchored strictly to manifest (0.5 and 4.5), not model-invented 99.0
    assert doc.observations[0].start_time == 0.5
    assert doc.observations[0].evidence_frames[0].timestamp == 0.5
    assert doc.observations[1].start_time == 4.5

    # Unknown frame_key -> permanent VisualAnalysisMalformedOutputError
    bad_frame_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                json={
                    "done_reason": "stop",
                    "message": {
                        "content": json.dumps(
                            {
                                "observations": [
                                    {
                                        "observation_id": "obs_1",
                                        "start_time": 0.5,
                                        "end_time": 0.5,
                                        "action": "stirring",
                                        "description": "Stirring",
                                        "evidence_frames": [
                                            {
                                                "timestamp": 0.5,
                                                "frame_key": "videos/vid_vis01/frames/frame_999999999.jpg",
                                            }
                                        ],
                                    }
                                ]
                            }
                        )
                    },
                },
            )
        )
    )
    with pytest.raises(VisualAnalysisMalformedOutputError):
        OllamaVisualAnalysisService(http_client=bad_frame_client).analyze(
            manifest=manifest, storage=storage
        )

    # Malformed JSON -> permanent VisualAnalysisMalformedOutputError
    bad_json_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200, json={"done_reason": "stop", "message": {"content": "not json {"}}
            )
        )
    )
    with pytest.raises(VisualAnalysisMalformedOutputError):
        OllamaVisualAnalysisService(http_client=bad_json_client).analyze(
            manifest=manifest, storage=storage
        )

    # Truncated response -> VisualAnalysisTruncatedError
    trunc_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200, json={"done_reason": "length", "message": {"content": "{}"}}
            )
        )
    )
    with pytest.raises(VisualAnalysisTruncatedError):
        OllamaVisualAnalysisService(http_client=trunc_client).analyze(
            manifest=manifest, storage=storage
        )

    # Model missing (HTTP 404) -> permanent VisualAnalysisConfigurationError
    not_found_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                404, json={"error": "model 'qwen2.5vl:3b' not found"}
            )
        )
    )
    with pytest.raises(VisualAnalysisConfigurationError) as nf_exc:
        OllamaVisualAnalysisService(http_client=not_found_client).analyze(
            manifest=manifest, storage=storage
        )
    assert nf_exc.value.retryable is False
    assert nf_exc.value.error_code == "OLLAMA_MODEL_NOT_FOUND"

    # Server unreachable -> retryable VisualAnalysisUnavailableError
    def connect_err(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused")

    down_client = httpx.Client(transport=httpx.MockTransport(connect_err))
    with pytest.raises(VisualAnalysisUnavailableError) as down_exc:
        OllamaVisualAnalysisService(max_retries=1, http_client=down_client).analyze(
            manifest=manifest, storage=storage
        )
    assert down_exc.value.retryable is True
    assert down_exc.value.error_code == "OLLAMA_UNAVAILABLE"


def test_ollama_visual_batch_schema_constrains_frame_keys_and_corrective_retry_recovers(
    tmp_path: Path,
) -> None:
    """Reproduces the qwen2.5vl:3b placeholder/unknown frame failure and verifies bounded corrective retry."""
    storage = LocalVideoStorage(tmp_path / "media")
    manifest = _build_manifest_with_frames(storage, tmp_path, "vid_retry01")
    f0, f1, f2 = manifest.frames
    captured_requests: list[dict[str, Any]] = []
    call_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        body = json.loads(request.content.decode("utf-8"))
        captured_requests.append(body)

        if call_count == 1:
            # Exact failure reproduced from qwen2.5vl:3b on Batch 9: literal template placeholders
            content = json.dumps(
                {
                    "observations": [
                        {
                            "observation_id": "obs_001",
                            "start_time": 0.5,
                            "end_time": 2.5,
                            "action": "stirring",
                            "description": "...",
                            "visible_ingredients": ["..."],
                            "visible_utensils": ["..."],
                            "visual_confidence": None,
                            "evidence_frames": [
                                {
                                    "timestamp": 0.5,
                                    "frame_key": "videos/.../frames/frame_....jpg",
                                }
                            ],
                        }
                    ],
                    "warnings": ["..."],
                }
            )
            return httpx.Response(200, json={"done_reason": "stop", "message": {"content": content}})

        # Corrective retry returns valid frame references (including duplicate + frame_id alias)
        content = json.dumps(
            {
                "observations": [
                    {
                        "observation_id": "obs_001",
                        "start_time": 99.0,  # deliberately drifted -> must anchor to manifest
                        "end_time": 100.0,
                        "action": "pouring",
                        "description": "Pouring milk into a glass bowl.",
                        "visible_ingredients": ["milk"],
                        "visible_utensils": ["glass bowl"],
                        "visual_confidence": None,
                        "evidence_frames": [
                            {"timestamp": 99.0, "frame_key": f0.frame_id},
                            {"timestamp": 99.5, "frame_key": f0.storage_key},  # duplicate -> deduplicated
                            {"timestamp": 100.0, "frame_key": f"/{f1.storage_key}"},  # leading slash -> normalized
                        ],
                    }
                ],
                "warnings": [],
            }
        )
        return httpx.Response(200, json={"done_reason": "stop", "message": {"content": content}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    svc = OllamaVisualAnalysisService(
        max_frames_per_request=3,
        http_client=client,
    )
    doc = svc.analyze(manifest=manifest, storage=storage)

    assert call_count == 2  # initial attempt + 1 bounded corrective retry
    # Strict batch JSON schema constrains frame_key enum to exact supplied storage_keys
    schema = captured_requests[0]["format"]
    assert isinstance(schema, dict)
    frame_key_enum = (
        schema["properties"]["observations"]["items"]["properties"]["evidence_frames"]["items"]
        ["properties"]["frame_key"]["enum"]
    )
    assert frame_key_enum == [f0.storage_key, f1.storage_key, f2.storage_key]

    # Retry prompt explicitly includes validation feedback and authoritative batch frame keys
    retry_prompt = captured_requests[1]["messages"][1]["content"]
    assert f0.storage_key in retry_prompt
    assert f1.storage_key in retry_prompt
    assert f2.storage_key in retry_prompt
    assert "failed strict manifest validation" in retry_prompt

    # Normalized, deduplicated, and anchored to exact original manifest timestamps
    assert len(doc.observations) == 1
    obs = doc.observations[0]
    assert obs.start_time == f0.timestamp_seconds
    assert obs.end_time == f1.timestamp_seconds
    assert [(ef.frame_key, ef.timestamp) for ef in obs.evidence_frames] == [
        (f0.storage_key, f0.timestamp_seconds),
        (f1.storage_key, f1.timestamp_seconds),
    ]


def test_ollama_visual_rejects_cross_batch_missing_placeholder_and_accepts_empty_observations(
    tmp_path: Path,
) -> None:
    """Verifies strict rejection of cross-batch/missing/placeholder frames and valid empty observations."""
    storage = LocalVideoStorage(tmp_path / "media")
    manifest = _build_manifest_with_frames(storage, tmp_path, "vid_strict01")
    f0, _f1, _f2 = manifest.frames

    # 1. Cross-batch frame reference (batch 2 cites f0 from batch 1) -> strictly rejected
    batch_num = 0

    def cross_batch_handler(request: httpx.Request) -> httpx.Response:
        nonlocal batch_num
        batch_num += 1
        # Batch 1 succeeds with f0; Batch 2 (attempts 1 & retry) cites f0 which is NOT in batch 2
        content = json.dumps(
            {
                "observations": [
                    {
                        "observation_id": "obs_001",
                        "start_time": 0.5,
                        "end_time": 0.5,
                        "action": "stirring",
                        "description": "Stirring mixture in pan.",
                        "visible_ingredients": [],
                        "visible_utensils": ["pan"],
                        "visual_confidence": None,
                        "evidence_frames": [{"timestamp": 0.5, "frame_key": f0.storage_key}],
                    }
                ],
                "warnings": [],
            }
        )
        return httpx.Response(200, json={"done_reason": "stop", "message": {"content": content}})

    with pytest.raises(VisualAnalysisMalformedOutputError):
        OllamaVisualAnalysisService(
            max_frames_per_request=2,  # batch 1 = [f0, f1], batch 2 = [f2]
            http_client=httpx.Client(transport=httpx.MockTransport(cross_batch_handler)),
        ).analyze(manifest=manifest, storage=storage)
    assert batch_num == 3  # batch 1 ok (1) + batch 2 initial (2) + batch 2 bounded retry (3)

    # 2. Missing evidence_frames -> rejected after bounded corrective retry
    missing_ev_calls = 0

    def missing_ev_handler(_req: httpx.Request) -> httpx.Response:
        nonlocal missing_ev_calls
        missing_ev_calls += 1
        return httpx.Response(
            200,
            json={
                "done_reason": "stop",
                "message": {
                    "content": json.dumps(
                        {
                            "observations": [
                                {
                                    "observation_id": "obs_001",
                                    "start_time": 0.5,
                                    "end_time": 0.5,
                                    "action": "stirring",
                                    "description": "Stirring in pan.",
                                    "evidence_frames": [],
                                }
                            ],
                            "warnings": [],
                        }
                    )
                },
            },
        )

    with pytest.raises(VisualAnalysisMalformedOutputError):
        OllamaVisualAnalysisService(
            max_frames_per_request=3,
            http_client=httpx.Client(transport=httpx.MockTransport(missing_ev_handler)),
        ).analyze(manifest=manifest, storage=storage)
    assert missing_ev_calls == 2

    # 3. Placeholder description ("...") even with valid frame_key -> rejected
    placeholder_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(
                200,
                json={
                    "done_reason": "stop",
                    "message": {
                        "content": json.dumps(
                            {
                                "observations": [
                                    {
                                        "observation_id": "obs_001",
                                        "start_time": 0.5,
                                        "end_time": 0.5,
                                        "action": "stirring",
                                        "description": "...",
                                        "evidence_frames": [
                                            {"timestamp": 0.5, "frame_key": f0.storage_key}
                                        ],
                                    }
                                ],
                                "warnings": [],
                            }
                        )
                    },
                },
            )
        )
    )
    with pytest.raises(VisualAnalysisMalformedOutputError):
        OllamaVisualAnalysisService(
            max_frames_per_request=3,
            http_client=placeholder_client,
        ).analyze(manifest=manifest, storage=storage)

    # 4. Valid empty observations (e.g. title card / no visible cooking action) -> accepted
    empty_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(
                200,
                json={
                    "done_reason": "stop",
                    "message": {
                        "content": json.dumps(
                            {
                                "observations": [],
                                "warnings": ["No cooking action visible in these frames."],
                            }
                        )
                    },
                },
            )
        )
    )
    empty_doc = OllamaVisualAnalysisService(
        max_frames_per_request=3,
        http_client=empty_client,
    ).analyze(manifest=manifest, storage=storage)
    assert empty_doc.observations == []
    assert empty_doc.warnings == ["No cooking action visible in these frames."]


def test_ollama_recipe_generation_strict_validation_and_rejection(tmp_path: Path) -> None:
    storage = LocalVideoStorage(tmp_path / "media")
    manifest = _build_manifest_with_frames(storage, tmp_path, "vid_rec01")
    f0 = manifest.frames[0]

    transcript = TranscriptDocument(
        video_id="vid_rec01",
        language_code="hi-IN",
        transcript_text="Do chammach tel aur namak andaaz se daalein.",
        is_silent=False,
        items=[],
        segments=[
            {
                "segment_index": 0,
                "text": "Do chammach tel aur namak andaaz se daalein.",
                "start_time": 0.5,
                "end_time": 2.5,
            }
        ],
        provider="local_whisper",
        completed_at=datetime.now(UTC).isoformat(),
    )
    visual = VisualAnalysisDocument(
        video_id="vid_rec01",
        provider="ollama",
        model_id="qwen2.5vl:3b",
        created_at=datetime.now(UTC).isoformat(),
        observations=[
            {
                "observation_id": "obs_001",
                "start_time": 0.5,
                "end_time": 0.5,
                "action": "adding_ingredients",
                "description": "Pouring oil into kadhai with yellow powder (likely turmeric).",
                "visible_ingredients": ["oil", "yellow powder (likely turmeric)"],
                "visible_utensils": ["kadhai"],
                "visual_confidence": None,
                "evidence_frames": [
                    {"timestamp": f0.timestamp_seconds, "frame_key": f0.storage_key}
                ],
            }
        ],
    )
    alignment = DeterministicAlignmentService().align(
        transcript=transcript, visual_analysis=visual
    )

    valid_draft = {
        "title": "Simple Tadka Base",
        "language": "hi-IN",
        "summary": "Heating oil and adding salt by feel.",
        "ingredients": [
            {
                "name": "Cooking oil (tel)",
                "quantity": 2.0,
                "unit": "tsp",
                "quantity_status": "spoken_explicit",
                "confidence": None,
                "source_segment_indices": [0],
                "source_observation_ids": ["obs_001"],
            },
            {
                "name": "Salt (namak)",
                "quantity": None,
                "unit": None,
                "quantity_status": "andaaz_se_unquantified",
                "confidence": None,
                "source_segment_indices": [0],
                "source_observation_ids": [],
            },
        ],
        "steps": [
            {
                "step_number": 1,
                "start_time": 0.5,
                "end_time": 2.5,
                "original_speech": "Do chammach tel aur namak andaaz se daalein.",
                "instruction": "Add 2 tsp oil and salt by feel (andaaz se).",
                "visual_cue": "Pouring oil into kadhai with yellow powder (likely turmeric).",
                "quantity_status": "andaaz_se_unquantified",
                "speech_confidence": None,
                "visual_confidence": None,
                "alignment_confidence": None,
                "source_segment_indices": [0],
                "source_observation_ids": ["obs_001"],
                "evidence_frame_keys": [f0.storage_key],
                "has_contradiction": False,
            }
        ],
        "warnings": [
            "UNCERTAIN_INGREDIENT: Yellow powder (likely turmeric) was visually uncertain and not confirmed in speech.",
            "UNQUANTIFIED_INGREDIENT: Salt quantity was spoken 'andaaz se' and kept null.",
        ],
    }

    ok_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                json={"done_reason": "stop", "message": {"content": json.dumps(valid_draft)}},
            )
        )
    )
    recipe = OllamaRecipeGenerationService(http_client=ok_client).generate(
        recipe_id="rcp_local01",
        transcript=transcript,
        visual_analysis=visual,
        alignment=alignment,
    )
    assert recipe.title == "Simple Tadka Base"
    assert recipe.steps[0].alignment_confidence is None
    assert recipe.ingredients[1].quantity is None
    assert recipe.ingredients[1].quantity_status == "not_observable"

    # Reject fabricated quantity on andaaz_se_unquantified (validator must NOT silently repair)
    bad_qty_draft = json.loads(json.dumps(valid_draft))
    bad_qty_draft["ingredients"][1]["quantity"] = 1.5
    bad_qty_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                json={"done_reason": "stop", "message": {"content": json.dumps(bad_qty_draft)}},
            )
        )
    )
    with pytest.raises(RecipeValidationFailedError):
        OllamaRecipeGenerationService(http_client=bad_qty_client).generate(
            recipe_id="rcp_local02",
            transcript=transcript,
            visual_analysis=visual,
            alignment=alignment,
        )

    # Reject promoting uncertain visual ingredient to confirmed ingredient
    bad_uncertain_draft = json.loads(json.dumps(valid_draft))
    bad_uncertain_draft["ingredients"].append(
        {
            "name": "yellow powder (likely turmeric)",
            "quantity": None,
            "unit": None,
            "quantity_status": "visual_only_unquantified",
            "confidence": None,
            "source_segment_indices": [],
            "source_observation_ids": ["obs_001"],
        }
    )
    bad_uncertain_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                json={
                    "done_reason": "stop",
                    "message": {"content": json.dumps(bad_uncertain_draft)},
                },
            )
        )
    )
    with pytest.raises(RecipeValidationFailedError):
        OllamaRecipeGenerationService(http_client=bad_uncertain_client).generate(
            recipe_id="rcp_local03",
            transcript=transcript,
            visual_analysis=visual,
            alignment=alignment,
        )

    # Truncated & 404 model missing & server down error classification
    trunc_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200, json={"done_reason": "length", "message": {"content": "{}"}}
            )
        )
    )
    with pytest.raises(RecipeGenerationTruncatedError):
        OllamaRecipeGenerationService(http_client=trunc_client).generate(
            recipe_id="rcp_local04",
            transcript=transcript,
            visual_analysis=visual,
            alignment=alignment,
        )

    nf_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(404, json={"error": "model 'qwen2.5:3b' not found"})
        )
    )
    with pytest.raises(RecipeGenerationConfigurationError) as nf_err:
        OllamaRecipeGenerationService(http_client=nf_client).generate(
            recipe_id="rcp_local05",
            transcript=transcript,
            visual_analysis=visual,
            alignment=alignment,
        )
    assert nf_err.value.retryable is False
    assert nf_err.value.error_code == "OLLAMA_MODEL_NOT_FOUND"

    def down(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused")

    down_client = httpx.Client(transport=httpx.MockTransport(down))
    with pytest.raises(RecipeGenerationUnavailableError) as down_err:
        OllamaRecipeGenerationService(max_retries=1, http_client=down_client).generate(
            recipe_id="rcp_local06",
            transcript=transcript,
            visual_analysis=visual,
            alignment=alignment,
        )
    assert down_err.value.retryable is True


def test_factories_and_cloud_paid_policy_guardrails(tmp_path: Path) -> None:
    storage = LocalVideoStorage(tmp_path / "media")

    # Defaults remain mock & cloud/paid disabled
    default_cfg = Settings(_env_file=None)
    assert default_cfg.TRANSCRIPTION_PROVIDER == "mock"
    assert default_cfg.VISUAL_ANALYSIS_PROVIDER == "mock"
    assert default_cfg.RECIPE_GENERATION_PROVIDER == "mock"
    assert default_cfg.CLOUD_AI_ENABLED is False
    assert default_cfg.PAID_AI_ENABLED is False
    assert default_cfg.ALLOW_CLOUD_FALLBACK is False
    validate_ai_provider_policy(default_cfg)

    # Local-first Stage 2 config passes policy with cloud/paid disabled
    local_cfg = Settings(
        _env_file=None,
        TRANSCRIPTION_PROVIDER="local_whisper",
        VISUAL_ANALYSIS_PROVIDER="ollama",
        RECIPE_GENERATION_PROVIDER="ollama",
    )
    validate_ai_provider_policy(local_cfg)
    assert isinstance(
        build_transcription_service(local_cfg, storage=storage),
        LocalWhisperTranscriptionService,
    )
    assert isinstance(
        build_visual_analysis_service(local_cfg), OllamaVisualAnalysisService
    )
    assert isinstance(
        build_recipe_generation_service(local_cfg), OllamaRecipeGenerationService
    )

    # Cloud/paid providers blocked unless BOTH CLOUD_AI_ENABLED and PAID_AI_ENABLED are True
    blocked_cloud_cfg = Settings(
        _env_file=None,
        TRANSCRIPTION_PROVIDER="aws_transcribe",
        STORAGE_BACKEND="s3",
        S3_BUCKET="demo-bucket",
    )
    with pytest.raises(ValueError, match="blocked by policy"):
        validate_ai_provider_policy(blocked_cloud_cfg)

    blocked_fallback_cfg = Settings(
        _env_file=None,
        ALLOW_CLOUD_FALLBACK=True,
        CLOUD_AI_ENABLED=False,
    )
    with pytest.raises(ValueError, match="ALLOW_CLOUD_FALLBACK"):
        validate_ai_provider_policy(blocked_fallback_cfg)

    approved_cloud_cfg = Settings(
        _env_file=None,
        TRANSCRIPTION_PROVIDER="aws_transcribe",
        STORAGE_BACKEND="s3",
        S3_BUCKET="demo-bucket",
        CLOUD_AI_ENABLED=True,
        PAID_AI_ENABLED=True,
    )
    validate_ai_provider_policy(approved_cloud_cfg)


def test_worker_no_silent_fallback_retry_and_artifact_reuse_with_local_providers(
    tmp_path: Path,
) -> None:
    db = Database(f"sqlite:///{tmp_path / 'local_ai.db'}")
    db.initialize()
    video_repo = VideoRepository(db)
    job_repo = JobRepository(db)
    recipe_repo = RecipeRepository(db)
    storage = LocalVideoStorage(tmp_path / "media")

    vid = "vid_wrk01"
    raw_mp4 = tmp_path / "orig.mp4"
    raw_mp4.write_bytes(b"fake-mp4-bytes")
    storage.put_file(f"videos/{vid}/original.mp4", raw_mp4, content_type="video/mp4")
    video_repo.create(
        video_id=vid,
        filename="orig.mp4",
        content_type="video/mp4",
        size_bytes=raw_mp4.stat().st_size,
        storage_key=f"videos/{vid}/original.mp4",
        storage_backend="local",
    )
    manifest = _build_manifest_with_frames(storage, tmp_path, vid)
    manifest_tmp = tmp_path / "manifest.json"
    manifest_tmp.write_text(manifest.model_dump_json(), encoding="utf-8")
    storage.put_file(
        f"videos/{vid}/manifest.json", manifest_tmp, content_type="application/json"
    )
    job, _ = job_repo.create_or_get_for_video(job_id="job_wrk01", video_id=vid)

    whisper_calls = 0

    class CountingWhisperModel:
        def transcribe(self, audio_path: str, **kwargs: Any):
            nonlocal whisper_calls
            whisper_calls += 1
            return (
                iter(
                    [
                        _FakeSegment(
                            text="Do chammach tel daalein.",
                            start=0.5,
                            end=2.5,
                            words=[_FakeWord("Do", 0.5, 0.9, 0.95)],
                        )
                    ]
                ),
                _FakeInfo(language="hi", language_probability=0.98, duration=6.0),
            )

    # First attempt: Ollama visual server is unreachable -> must retry (NOT fall back to mock!)
    down_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _r: (_ for _ in ()).throw(httpx.ConnectError("refused"))
        )
    )
    mock_proc = MockRecipeProcessor(
        video_repo=video_repo, job_repo=job_repo, recipe_repo=recipe_repo
    )
    pipeline_down = WorkerPipeline(
        video_repo=video_repo,
        job_repo=job_repo,
        recipe_repo=recipe_repo,
        mock_processor=mock_proc,
        storage=storage,
        pipeline_mode="standard",
        max_attempts=3,
        transcription_service=LocalWhisperTranscriptionService(
            storage=storage,
            model_factory=lambda *a, **kw: CountingWhisperModel(),
        ),
        visual_analysis_service=OllamaVisualAnalysisService(
            max_retries=1, http_client=down_client
        ),
        alignment_service=DeterministicAlignmentService(),
        recipe_generation_service=OllamaRecipeGenerationService(
            max_retries=1, http_client=down_client
        ),
    )
    runner_down = WorkerRunner(
        database=db,
        job_repo=job_repo,
        pipeline=pipeline_down,
        poll_interval=0.05,
        heartbeat_interval=0.5,
        max_attempts=3,
        worker_id="w1",
    )
    result_down = runner_down.run_once()
    assert result_down is not None
    assert result_down.outcome == "requeued"
    assert result_down.error_code == "OLLAMA_UNAVAILABLE"

    after_fail = job_repo.get_by_id(job.job_id)
    assert after_fail is not None
    assert after_fail.status == JobStatus.QUEUED  # re-queued for retry, never mock fallback
    assert after_fail.recipe_id is None
    assert after_fail.error_code == "OLLAMA_UNAVAILABLE"
    assert whisper_calls == 1

    # Second attempt: Ollama is now healthy -> transcript reused (whisper_calls stays 1!) and job completes
    f0 = manifest.frames[0]

    def ok_visual_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "done_reason": "stop",
                "message": {
                    "content": json.dumps(
                        {
                            "observations": [
                                {
                                    "observation_id": "obs_001",
                                    "start_time": f0.timestamp_seconds,
                                    "end_time": f0.timestamp_seconds,
                                    "action": "adding_ingredients",
                                    "description": "Adding oil to kadhai.",
                                    "visible_ingredients": ["oil"],
                                    "visible_utensils": ["kadhai"],
                                    "visual_confidence": None,
                                    "evidence_frames": [
                                        {
                                            "timestamp": f0.timestamp_seconds,
                                            "frame_key": f0.storage_key,
                                        }
                                    ],
                                }
                            ],
                            "warnings": [],
                        }
                    )
                },
            },
        )

    def ok_recipe_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "done_reason": "stop",
                "message": {
                    "content": json.dumps(
                        {
                            "title": "Tadka Oil Base",
                            "language": "hi-IN",
                            "summary": "Heating two teaspoons of oil.",
                            "ingredients": [
                                {
                                    "name": "Cooking oil (tel)",
                                    "quantity": 2.0,
                                    "unit": "tsp",
                                    "quantity_status": "spoken_explicit",
                                    "confidence": None,
                                    "source_segment_indices": [0],
                                    "source_observation_ids": ["obs_001"],
                                }
                            ],
                            "steps": [
                                {
                                    "step_number": 1,
                                    "start_time": 0.5,
                                    "end_time": 2.5,
                                    "original_speech": "Do chammach tel daalein.",
                                    "instruction": "Add 2 tsp oil into the kadhai.",
                                    "visual_cue": "Adding oil to kadhai.",
                                    "quantity_status": "spoken_explicit",
                                    "speech_confidence": None,
                                    "visual_confidence": None,
                                    "alignment_confidence": None,
                                    "source_segment_indices": [0],
                                    "source_observation_ids": ["obs_001"],
                                    "evidence_frame_keys": [f0.storage_key],
                                    "has_contradiction": False,
                                }
                            ],
                            "warnings": [],
                        }
                    )
                },
            },
        )

    pipeline_ok = WorkerPipeline(
        video_repo=video_repo,
        job_repo=job_repo,
        recipe_repo=recipe_repo,
        mock_processor=mock_proc,
        storage=storage,
        pipeline_mode="standard",
        max_attempts=3,
        transcription_service=LocalWhisperTranscriptionService(
            storage=storage,
            model_factory=lambda *a, **kw: CountingWhisperModel(),
        ),
        visual_analysis_service=OllamaVisualAnalysisService(
            max_frames_per_request=4,
            http_client=httpx.Client(transport=httpx.MockTransport(ok_visual_handler)),
        ),
        alignment_service=DeterministicAlignmentService(),
        recipe_generation_service=OllamaRecipeGenerationService(
            http_client=httpx.Client(transport=httpx.MockTransport(ok_recipe_handler)),
        ),
    )
    runner_ok = WorkerRunner(
        database=db,
        job_repo=job_repo,
        pipeline=pipeline_ok,
        poll_interval=0.05,
        heartbeat_interval=0.5,
        max_attempts=3,
        worker_id="w2",
    )
    result_ok = runner_ok.run_once()
    assert result_ok is not None
    assert result_ok.outcome == "completed"
    assert result_ok.recipe_id is not None

    final_job = job_repo.get_by_id(job.job_id)
    assert final_job is not None
    assert final_job.status == JobStatus.COMPLETED
    assert final_job.stage == JobStage.COMPLETED
    assert final_job.recipe_id is not None
    # Persisted transcript.json was reused on retry (zero duplicate Whisper work)
    assert whisper_calls == 1


def test_ollama_visual_batch_progress_and_recipe_context_overflow_recovery(
    tmp_path: Path,
) -> None:
    """Verifies incremental visual batch progress reporting and dynamic num_ctx overflow recovery."""
    storage = LocalVideoStorage(tmp_path / "media")
    manifest = _build_manifest_with_frames(storage, tmp_path, "vid_ctx01")
    f0 = manifest.frames[0]

    # 1. Visual batch progress callback fires after each batch (3 frames, batch size 2 -> 2 callbacks)
    progress_events: list[tuple[int, int]] = []

    def vis_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        prompt = body["messages"][1]["content"]
        first_line = [ln for ln in prompt.splitlines() if "frame_key=" in ln][0]
        frame_key = first_line.split("frame_key=")[1].split(" |")[0].strip()
        return httpx.Response(
            200,
            json={
                "done_reason": "stop",
                "message": {
                    "content": json.dumps(
                        {
                            "observations": [
                                {
                                    "observation_id": "obs_1",
                                    "start_time": 0.5,
                                    "end_time": 0.5,
                                    "action": "stirring",
                                    "description": "Stirring milk in pan.",
                                    "visible_ingredients": ["milk"],
                                    "visible_utensils": ["pan"],
                                    "visual_confidence": None,
                                    "evidence_frames": [{"timestamp": 0.5, "frame_key": frame_key}],
                                }
                            ],
                            "warnings": [],
                        }
                    )
                },
            },
        )

    vis_svc = OllamaVisualAnalysisService(
        max_frames_per_request=2,
        http_client=httpx.Client(transport=httpx.MockTransport(vis_handler)),
    )
    visual = vis_svc.analyze(
        manifest=manifest,
        storage=storage,
        on_batch_progress=lambda done, total: progress_events.append((done, total)),
    )
    assert progress_events == [(1, 2), (2, 2)]

    # 2. Recipe generation dynamically sizes num_ctx and recovers from HTTP 400 context overflow
    transcript = TranscriptDocument(
        video_id="vid_ctx01",
        language_code="hi-IN",
        transcript_text="",
        is_silent=True,
        items=[],
        segments=[],
        provider="local_whisper",
        completed_at=datetime.now(UTC).isoformat(),
    )
    alignment = DeterministicAlignmentService().align(
        transcript=transcript,
        visual_analysis=visual,
    )
    seen_num_ctx: list[int] = []

    def ctx_overflow_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_num_ctx.append(int(body["options"]["num_ctx"]))
        if len(seen_num_ctx) == 1:
            return httpx.Response(
                400,
                json={
                    "error": "request (10260 tokens) exceeds the available context size (8192 tokens), try increasing it"
                },
            )
        return httpx.Response(
            200,
            json={
                "done_reason": "stop",
                "message": {
                    "content": json.dumps(
                        {
                            "title": "Simple Milk Dessert",
                            "summary": "Visual-only milk preparation.",
                            "ingredients": [
                                {
                                    "name": "milk",
                                    "quantity": None,
                                    "unit": None,
                                    "quantity_status": "visual_only_unquantified",
                                    "confidence": None,
                                    "source_segment_indices": [],
                                    "source_observation_ids": ["obs_001"],
                                }
                            ],
                            "steps": [
                                {
                                    "step_number": 1,
                                    "instruction": "Stir milk in the pan.",
                                    "start_time": f0.timestamp_seconds,
                                    "end_time": f0.timestamp_seconds,
                                    "original_speech": None,
                                    "visual_cue": "Stirring milk in pan.",
                                    "speech_confidence": None,
                                    "visual_confidence": None,
                                    "alignment_confidence": None,
                                    "source_segment_indices": [],
                                    "source_observation_ids": ["obs_001"],
                                    "evidence_frame_keys": [f0.storage_key],
                                    "has_contradiction": False,
                                }
                            ],
                            "warnings": [
                                "No spoken audio detected; ingredient quantities could not be observed visually."
                            ],
                        }
                    )
                },
            },
        )

    rec_svc = OllamaRecipeGenerationService(
        num_ctx=8192,
        max_retries=2,
        http_client=httpx.Client(transport=httpx.MockTransport(ctx_overflow_handler)),
    )
    recipe = rec_svc.generate(
        recipe_id="rcp_ctx01",
        transcript=transcript,
        visual_analysis=visual,
        alignment=alignment,
    )
    assert recipe.recipe_id == "rcp_ctx01"
    assert len(seen_num_ctx) == 2
    assert seen_num_ctx[0] == 8192
    assert seen_num_ctx[1] >= 12288  # automatically expanded to fit 10260 + 2048 headroom


def test_ollama_recipe_safe_source_grounding_prose_unwrap_and_strict_rejections(
    tmp_path: Path,
) -> None:
    """Reproduces the exact vid_791d2af06ed744b2 digit-drop end_time slip while keeping anti-fabrication strict."""
    storage = LocalVideoStorage(tmp_path / "media")
    manifest = _build_manifest_with_frames(storage, tmp_path, "vid_ground01")
    f0, f1, f2 = manifest.frames
    now = datetime.now(UTC).isoformat()

    transcript = TranscriptDocument(
        video_id="vid_ground01",
        language_code="en-IN",
        transcript_text="",
        is_silent=True,
        items=[],
        segments=[],
        provider="local_whisper",
        completed_at=now,
    )
    visual = VisualAnalysisDocument(
        video_id="vid_ground01",
        provider="ollama",
        model_id="qwen2.5vl:3b",
        created_at=now,
        observations=[
            {
                "observation_id": "obs_001",
                "start_time": f0.timestamp_seconds,
                "end_time": f1.timestamp_seconds,
                "action": "pouring",
                "description": "Pouring milk into pan.",
                "visible_ingredients": ["milk"],
                "visible_utensils": ["pan"],
                "visual_confidence": 0.9,
                "evidence_frames": [
                    {"timestamp": f0.timestamp_seconds, "frame_key": f0.storage_key},
                    {"timestamp": f1.timestamp_seconds, "frame_key": f1.storage_key},
                ],
            },
            {
                "observation_id": "obs_002",
                "start_time": f2.timestamp_seconds,
                "end_time": f2.timestamp_seconds,
                "action": "garnishing",
                "description": "Sprinkling roasted peanuts on dessert.",
                "visible_ingredients": ["roasted peanuts"],
                "visible_utensils": ["glass"],
                "visual_confidence": None,
                "evidence_frames": [
                    {"timestamp": f2.timestamp_seconds, "frame_key": f2.storage_key},
                ],
            },
        ],
    )
    alignment = DeterministicAlignmentService().align(
        transcript=transcript,
        visual_analysis=visual,
    )

    # 1. Digit-drop end_time (< start_time) + confidence averaging slip + surrounding prose -> safely grounded
    drifted_but_cited = {
        "title": "Simple Milk Dessert",
        "language": "en-IN",
        "summary": "Pour milk and garnish with peanuts.",
        "ingredients": [
            {
                "name": "milk",
                "quantity": None,
                "unit": None,
                "quantity_status": "visual_only_unquantified",
                "confidence": 1.0,  # source obs_001 has real 0.9 -> snaps to 0.9
                "source_segment_indices": [],
                "source_observation_ids": ["obs_001"],
            }
        ],
        "steps": [
            {
                "step_number": 1,
                "start_time": f1.timestamp_seconds,
                "end_time": 0.1,  # digit-drop typo (< start_time) on verified obs_001
                "original_speech": None,
                "instruction": "Pour milk into the pan.",
                "visual_cue": "Pouring milk into pan.",
                "quantity_status": "visual_only_unquantified",
                "speech_confidence": None,
                "visual_confidence": 1.0,  # source obs_001 has real 0.9 -> snaps to 0.9
                "alignment_confidence": None,
                "source_segment_indices": [],
                "source_observation_ids": ["obs_001"],
                "evidence_frame_keys": [f2.storage_key],  # valid manifest frame from obs_002 -> realigns to obs_001
                "has_contradiction": False,
            }
        ],
        "warnings": ["No spoken audio detected; quantities are unobservable."],
    }
    prose_wrapped = "Here is the structured recipe JSON:\n" + json.dumps(drifted_but_cited) + "\nDone."
    ok_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(
                200,
                json={"done_reason": "stop", "message": {"content": prose_wrapped}},
            )
        )
    )
    recipe = OllamaRecipeGenerationService(http_client=ok_client).generate(
        recipe_id="rcp_ground01",
        transcript=transcript,
        visual_analysis=visual,
        alignment=alignment,
    )
    assert recipe.steps[0].start_time == f0.timestamp_seconds
    assert recipe.steps[0].end_time == f1.timestamp_seconds
    assert recipe.steps[0].visual_confidence == 0.9
    assert [ef.timestamp for ef in recipe.steps[0].evidence_frames] == [
        f0.timestamp_seconds,
        f1.timestamp_seconds,
    ]

    # 1b. Empty evidence_frame_keys + compact prompt -> hydrates verified frames from cited obs
    captured_recipe_bodies: list[dict[str, Any]] = []
    empty_fk_draft = json.loads(json.dumps(drifted_but_cited))
    empty_fk_draft["steps"][0]["evidence_frame_keys"] = []

    def empty_fk_handler(request: httpx.Request) -> httpx.Response:
        captured_recipe_bodies.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={"done_reason": "stop", "message": {"content": json.dumps(empty_fk_draft)}},
        )

    hydrated_recipe = OllamaRecipeGenerationService(
        http_client=httpx.Client(transport=httpx.MockTransport(empty_fk_handler))
    ).generate(
        recipe_id="rcp_ground01b",
        transcript=transcript,
        visual_analysis=visual,
        alignment=alignment,
    )
    assert [ef.timestamp for ef in hydrated_recipe.steps[0].evidence_frames] == [
        f0.timestamp_seconds,
        f1.timestamp_seconds,
    ]
    assert captured_recipe_bodies[0].get("think") is False
    assert '"evidence_frames":' not in captured_recipe_bodies[0]["messages"][1]["content"]

    # 2. Fabricated confidence when source visual_confidence is None MUST still be rejected!
    fab_conf = json.loads(json.dumps(drifted_but_cited))
    fab_conf["steps"][0]["source_observation_ids"] = ["obs_002"]
    fab_conf["steps"][0]["visual_confidence"] = 0.95  # obs_002 has visual_confidence=None!
    fab_conf["steps"][0]["evidence_frame_keys"] = [f2.storage_key]
    with pytest.raises(RecipeValidationFailedError):
        OllamaRecipeGenerationService(
            http_client=httpx.Client(
                transport=httpx.MockTransport(
                    lambda _req: httpx.Response(
                        200,
                        json={"done_reason": "stop", "message": {"content": json.dumps(fab_conf)}},
                    )
                )
            )
        ).generate(
            recipe_id="rcp_ground02",
            transcript=transcript,
            visual_analysis=visual,
            alignment=alignment,
        )

    # 3. Unknown/fabricated evidence_frame_key MUST still be rejected!
    bad_fk = json.loads(json.dumps(drifted_but_cited))
    bad_fk["steps"][0]["evidence_frame_keys"] = ["videos/vid_ground01/frames/frame_999999999.jpg"]
    with pytest.raises(RecipeValidationFailedError):
        OllamaRecipeGenerationService(
            http_client=httpx.Client(
                transport=httpx.MockTransport(
                    lambda _req: httpx.Response(
                        200,
                        json={"done_reason": "stop", "message": {"content": json.dumps(bad_fk)}},
                    )
                )
            )
        ).generate(
            recipe_id="rcp_ground03",
            transcript=transcript,
            visual_analysis=visual,
            alignment=alignment,
        )


def test_build_evidence_prompt_payload_compacts_aligned_segments_without_losing_evidence(
    tmp_path: Path,
) -> None:
    """70 aligned segments with repeated frame metadata stay compact (<48k chars) with zero dropped evidence."""
    from app.services.recipe_generation import build_evidence_prompt_payload

    now = datetime.now(UTC).isoformat()
    storage = LocalVideoStorage(tmp_path / "media")
    manifest = _build_manifest_with_frames(storage, tmp_path, "vid_compact01")
    f0, f1, f2 = manifest.frames

    segments = [
        {
            "segment_index": idx,
            "text": f"Ab kadhai mein gajar aur doodh milakar achhe se chalayein step {idx}.",
            "start_time": float(idx * 2),
            "end_time": float(idx * 2 + 2),
        }
        for idx in range(70)
    ]
    transcript = TranscriptDocument(
        video_id="vid_compact01",
        language_code="hi-IN",
        transcript_text=" ".join(s["text"] for s in segments),
        is_silent=False,
        items=[],
        segments=segments,
        provider="local_whisper",
        completed_at=now,
    )
    observations = [
        {
            "observation_id": f"obs_{idx + 1:03d}",
            "start_time": float(idx * 6),
            "end_time": float(idx * 6 + 6),
            "action": "stirring",
            "description": f"Stirring grated carrot and milk in kadhai ({idx + 1}).",
            "visible_ingredients": ["carrot", "milk"],
            "visible_utensils": ["kadhai"],
            "visual_confidence": 0.9,
            "evidence_frames": [
                {"timestamp": f0.timestamp_seconds, "frame_key": f0.storage_key},
                {"timestamp": f1.timestamp_seconds, "frame_key": f1.storage_key},
                {"timestamp": f2.timestamp_seconds, "frame_key": f2.storage_key},
            ],
        }
        for idx in range(20)
    ]
    visual = VisualAnalysisDocument(
        video_id="vid_compact01",
        provider="ollama",
        model_id="qwen2.5vl:3b",
        created_at=now,
        observations=observations,
    )
    alignment = DeterministicAlignmentService().align(
        transcript=transcript,
        visual_analysis=visual,
    )
    payload = build_evidence_prompt_payload(
        transcript=transcript,
        visual_analysis=visual,
        alignment=alignment,
    )
    serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    assert len(serialized) < 48_000
    assert len(payload["transcript_segments"]) == 70
    assert len(payload["visual_observations"]) == 20
    # Every aligned link retains only compact segment_index -> observation_ids mapping (no duplicated frame paths)
    for link in payload["aligned_segments"]:
        assert "segment_index" in link
        assert "observation_ids" in link
        assert "evidence_frames" not in link
        assert "matched_observations" not in link
