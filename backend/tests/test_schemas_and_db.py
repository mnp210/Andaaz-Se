"""Tests for Pydantic v2 schema validation and SQLite persistence invariants."""

from collections.abc import Callable
import sqlite3

from pydantic import ValidationError
import pytest

from app.config import Settings
from app.dependencies import build_service_container
from app.errors import VideoNotFoundError
from app.schemas.job import JobStage, JobStatus, JobStatusResponse
from app.schemas.recipe import EvidenceFrame, Ingredient, RecipeResponse, RecipeStep


def test_job_status_schema_validates_all_allowed_statuses_and_stages() -> None:
    """Every allowed JobStatus and JobStage combination validates cleanly."""
    expected_statuses = {"queued", "processing", "completed", "failed"}
    expected_stages = {
        "uploading",
        "transcribing",
        "extracting_frames",
        "visual_analysis",
        "aligning",
        "generating_recipe",
        "validating",
        "completed",
    }
    assert {s.value for s in JobStatus} == expected_statuses
    assert {st.value for st in JobStage} == expected_stages

    for status in expected_statuses:
        for stage in expected_stages:
            model = JobStatusResponse(
                job_id="job_123",
                status=status,  # type: ignore[arg-type]
                stage=stage,  # type: ignore[arg-type]
                progress=50,
                recipe_id=None,
                error=None,
            )
            assert model.status.value == status
            assert model.stage.value == stage


@pytest.mark.parametrize("bad_progress", [-1, 101, -50, 999])
def test_job_status_rejects_out_of_range_progress(bad_progress: int) -> None:
    """Progress must remain strictly within [0, 100]."""
    with pytest.raises(ValidationError):
        JobStatusResponse(
            job_id="job_123",
            status=JobStatus.PROCESSING,
            stage=JobStage.ALIGNING,
            progress=bad_progress,
        )


def test_job_status_rejects_invalid_status_or_stage() -> None:
    """Disallowed status or stage values fail Pydantic validation."""
    with pytest.raises(ValidationError):
        JobStatusResponse(
            job_id="job_123",
            status="running",  # type: ignore[arg-type]
            stage=JobStage.ALIGNING,
            progress=10,
        )

    with pytest.raises(ValidationError):
        JobStatusResponse(
            job_id="job_123",
            status=JobStatus.PROCESSING,
            stage="summarizing",  # type: ignore[arg-type]
            progress=10,
        )


def test_recipe_schema_accepts_nullable_fields_and_valid_confidence() -> None:
    """RecipeResponse allows null for unavailable quantities, video_url, and confidences while enforcing public contract."""
    recipe = RecipeResponse(
        recipe_id="rcp_001",
        title="Aloo Gobhi",
        language="und",
        summary="",
        video_url=None,
        ingredients=[
            Ingredient(
                name="Salt",
                quantity=None,
                unit=None,
                quantity_status="not_observable",
                confidence=None,
            ),
            Ingredient(
                name="Turmeric",
                quantity=0.5,
                unit="tsp",
                quantity_status="spoken",
                confidence=0.92,
            ),
        ],
        steps=[
            RecipeStep(
                step_number=1,
                start_time=0.0,
                end_time=14.2,
                original_speech="",
                instruction="Warm oil in a pan.",
                visual_cue=None,
                quantity_status="not_observable",
                speech_confidence=0.0,
                visual_confidence=1.0,
                alignment_confidence=None,
                evidence_frames=[
                    EvidenceFrame(
                        timestamp=5.5,
                        image_url="https://example.invalid/frames/frame_000005500.jpg",
                    )
                ],
            )
        ],
        warnings=[],
    )
    assert recipe.ingredients[0].quantity is None
    assert recipe.ingredients[0].confidence is None
    assert recipe.ingredients[1].confidence == 0.92


@pytest.mark.parametrize("invalid_confidence", [-0.01, 1.01, 2.5, -1.0])
def test_recipe_schema_rejects_invalid_confidence_values(
    invalid_confidence: float,
) -> None:
    """Confidence scores outside [0, 1] are rejected on ingredients and steps."""
    with pytest.raises(ValidationError):
        Ingredient(name="Jeera", confidence=invalid_confidence)

    with pytest.raises(ValidationError):
        RecipeStep(
            step_number=1,
            instruction="Stir spices.",
            speech_confidence=invalid_confidence,
        )

    with pytest.raises(ValidationError):
        RecipeStep(
            step_number=1,
            instruction="Stir spices.",
            visual_confidence=invalid_confidence,
        )

    with pytest.raises(ValidationError):
        RecipeStep(
            step_number=1,
            instruction="Stir spices.",
            alignment_confidence=invalid_confidence,
        )


def test_recipe_schema_enforces_timeline_seconds_ordering() -> None:
    """Negative timestamps or end_time < start_time are rejected."""
    with pytest.raises(ValidationError):
        EvidenceFrame(timestamp=-0.1, image_url=None)

    with pytest.raises(ValidationError):
        RecipeStep(
            step_number=1,
            start_time=20.0,
            end_time=10.0,
            instruction="Simmer curry.",
        )


def test_sqlite_enables_wal_foreign_keys_and_duplicate_job_protection(
    make_settings: Callable[..., Settings],
) -> None:
    """SQLite persistence initializes WAL mode, foreign keys, and prevents duplicate active jobs."""
    container = build_service_container(make_settings())
    container.database.initialize()

    with container.database.connection() as conn:
        fk_enabled = conn.execute("PRAGMA foreign_keys;").fetchone()[0]
        journal_mode = str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower()
        assert fk_enabled == 1
        assert journal_mode == "wal"

        # Foreign key violation when inserting job for unknown video
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO jobs (
                    job_id, video_id, status, stage, progress, created_at, updated_at
                ) VALUES ('job_orphan', 'vid_missing', 'queued', 'uploading', 0, 'now', 'now')
                """
            )

    with pytest.raises(VideoNotFoundError):
        container.job_repo.create_or_get_for_video(
            job_id="job_no_video",
            video_id="vid_missing",
        )

    container.video_repo.create(
        video_id="vid_01",
        filename="dal.mp4",
        content_type="video/mp4",
        size_bytes=1024,
        storage_backend="local",
        storage_key="videos/vid_01/original.mp4",
    )

    first_job, created_first = container.job_repo.create_or_get_for_video(
        job_id="job_first",
        video_id="vid_01",
    )
    second_job, created_second = container.job_repo.create_or_get_for_video(
        job_id="job_second",
        video_id="vid_01",
    )
    assert created_first is True
    assert created_second is False
    assert second_job.job_id == first_job.job_id
