"""Tests for Strands Agents orchestration and hardened RecipeStep timestamp contracts."""

import math
from pathlib import Path

from pydantic import ValidationError
import pytest

from app.config import Settings
from app.processing.ffmpeg_service import FFmpegMediaService
from app.repositories.database import Database
from app.repositories.job_repository import JobRepository
from app.repositories.recipe_repository import RecipeRepository
from app.repositories.video_repository import VideoRepository
from app.schemas.job import JobStage, JobStatus
from app.schemas.media import ExtractedFrameArtifact, MediaArtifactManifest, ProbedVideoMetadata
from app.schemas.recipe import PersistedRecipeStep, RecipeStep
from app.services.storage import LocalVideoStorage
from app.services.storage_keys import frame_key, manifest_key, original_video_key
from app.services.strands_orchestrator import (
    DeterministicPipelineModel,
    StrandsRecipeOrchestrator,
)
from app.worker.pipeline import PermanentProcessingError
from app.worker.runner import build_worker_runner


def test_deterministic_pipeline_model_config_and_tool_order() -> None:
    model = DeterministicPipelineModel()
    cfg = model.get_config()
    assert cfg["model_id"] == "andaaz-deterministic-pipeline"
    assert cfg["tool_order"] == [
        "transcribe_audio",
        "analyze_visual_frames",
        "align_speech_and_visual",
        "generate_and_validate_recipe",
    ]
    model.update_config(custom_flag=True)
    assert model.get_config()["custom_flag"] is True


def test_orchestration_provider_settings_validation() -> None:
    assert Settings(ORCHESTRATION_PROVIDER="strands").ORCHESTRATION_PROVIDER == "strands"
    assert Settings(ORCHESTRATION_PROVIDER="direct").ORCHESTRATION_PROVIDER == "direct"
    with pytest.raises(ValidationError):
        Settings(ORCHESTRATION_PROVIDER="invalid_orchestrator")


def test_worker_standard_pipeline_uses_strands_orchestrator_end_to_end(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    db_path = tmp_path / "strands_worker.db"
    media_dir = tmp_path / "media"
    settings = Settings(
        DATABASE_URL=f"sqlite:///{db_path}",
        MEDIA_DIR=str(media_dir),
        STORAGE_BACKEND="local",
        PIPELINE_MODE="standard",
        ORCHESTRATION_PROVIDER="strands",
        TRANSCRIPTION_PROVIDER="mock",
        VISUAL_ANALYSIS_PROVIDER="mock",
        RECIPE_GENERATION_PROVIDER="mock",
    )

    db = Database(settings.DATABASE_URL)
    db.initialize()
    video_repo = VideoRepository(db)
    job_repo = JobRepository(db)
    recipe_repo = RecipeRepository(db)
    storage = LocalVideoStorage(media_dir)

    video_id = "vid_strands_001"
    job_id = "job_strands_001"
    video_file = tmp_path / "sample.mp4"
    video_file.write_bytes(b"fake-mp4-bytes")
    v_key = original_video_key(video_id, ".mp4")
    storage.put_file(v_key, video_file)

    frame_file = tmp_path / "frame.jpg"
    frame_file.write_bytes(b"\xff\xd8\xff\xe0fake-jpeg")
    f_key = frame_key(video_id, "frame_000002000")
    storage.put_file(f_key, frame_file)

    manifest = MediaArtifactManifest(
        video_id=video_id,
        storage_backend="local",
        original_video_key=v_key,
        source_metadata=ProbedVideoMetadata(
            container_format="mp4",
            duration_seconds=12.0,
            size_bytes=14,
            width=640,
            height=360,
            frame_rate=30.0,
            video_codec="h264",
            has_audio=False,
        ),
        audio=None,
        frames=[
            ExtractedFrameArtifact(
                frame_id="frame_000002000",
                timestamp_seconds=2.0,
                storage_key=f_key,
                size_bytes=frame_file.stat().st_size,
            )
        ],
        frame_sample_interval_seconds=2.0,
        created_at="2026-12-18T11:00:00Z",
    )
    m_path = tmp_path / "manifest.json"
    m_path.write_text(manifest.model_dump_json(), encoding="utf-8")
    storage.put_file(manifest_key(video_id), m_path)

    video_repo.create(
        video_id=video_id,
        filename="sample.mp4",
        content_type="video/mp4",
        size_bytes=14,
        storage_backend="local",
        storage_key=v_key,
    )
    job_repo.create_or_get_for_video(job_id=job_id, video_id=video_id)

    runner = build_worker_runner(
        settings,
        storage=storage,
        media_service=FFmpegMediaService.from_settings(settings),
    )

    with caplog.at_level("INFO"):
        outcome = runner.run_once()

    assert outcome is not None
    assert outcome.outcome == "completed"
    assert outcome.recipe_id is not None

    job_after = job_repo.get_by_id(job_id)
    assert job_after is not None
    assert job_after.status == JobStatus.COMPLETED
    assert job_after.stage == JobStage.COMPLETED
    assert job_after.progress == 100
    assert job_after.recipe_id == outcome.recipe_id

    saved_recipe = recipe_repo.get_by_id(outcome.recipe_id)
    assert saved_recipe is not None
    assert len(saved_recipe.steps) >= 1
    for step in saved_recipe.steps:
        assert isinstance(step.start_time, float)
        assert isinstance(step.end_time, float)
        assert step.end_time >= step.start_time

    assert "strands_orchestration_completed" in caplog.text


def test_strands_orchestrator_propagates_permanent_error() -> None:
    orchestrator = StrandsRecipeOrchestrator()
    manifest = MediaArtifactManifest(
        video_id="vid_err_001",
        storage_backend="local",
        original_video_key="videos/vid_err_001/original/test.mp4",
        source_metadata=ProbedVideoMetadata(
            container_format="mp4",
            duration_seconds=5.0,
            size_bytes=10,
            width=640,
            height=360,
            frame_rate=30.0,
            video_codec="h264",
            has_audio=False,
        ),
        audio=None,
        frames=[],
        frame_sample_interval_seconds=2.0,
        created_at="2026-12-18T11:00:00Z",
    )

    def _fail_transcribe():  # type: ignore[no-untyped-def]
        raise PermanentProcessingError("Invalid audio stream.", error_code="AUDIO_INVALID")

    with pytest.raises(PermanentProcessingError) as exc_info:
        orchestrator.run(
            video_id="vid_err_001",
            job_id="job_err_001",
            manifest=manifest,
            run_transcription=_fail_transcribe,
            run_visual_analysis=lambda: None,  # type: ignore[return-value,arg-type]
            run_alignment=lambda: None,  # type: ignore[return-value,arg-type]
            run_recipe_generation=lambda: None,  # type: ignore[return-value,arg-type]
        )

    assert exc_info.value.error_code == "AUDIO_INVALID"


@pytest.mark.parametrize("model_cls", [RecipeStep, PersistedRecipeStep])
def test_recipe_step_requires_finite_non_null_ordered_timestamps(model_cls: type) -> None:
    base = {
        "step_number": 1,
        "original_speech": "Ghee garam karo",
        "instruction": "Heat ghee in a pan.",
        "quantity_status": "not_observable",
    }

    with pytest.raises(ValidationError):
        model_cls.model_validate({**base, "start_time": None, "end_time": 5.0})

    with pytest.raises(ValidationError):
        model_cls.model_validate({**base, "start_time": 1.0, "end_time": None})

    with pytest.raises(ValidationError):
        model_cls.model_validate(base)

    with pytest.raises(ValidationError):
        model_cls.model_validate({**base, "start_time": math.nan, "end_time": 5.0})

    with pytest.raises(ValidationError):
        model_cls.model_validate({**base, "start_time": 10.0, "end_time": 5.0})

    valid = model_cls.model_validate({**base, "start_time": 2.5, "end_time": 5.0})
    assert valid.start_time == 2.5
    assert valid.end_time == 5.0
