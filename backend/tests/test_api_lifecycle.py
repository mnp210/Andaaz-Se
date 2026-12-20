"""End-to-end API tests covering uploads, jobs, mock lifecycle, errors, and CORS."""

from collections.abc import Callable
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from app.config import Settings
from app.dependencies import ServiceContainer
from app.errors import DatabaseError
from app.main import create_app
from app.schemas.job import JobStage, JobStatus
from app.schemas.recipe import RecipeResponse
from app.worker.runner import build_worker_runner


def _assert_standard_error(response_json: dict[str, object], expected_code: str) -> None:
    assert set(response_json.keys()) == {"error"}
    error = response_json["error"]
    assert isinstance(error, dict)
    assert set(error.keys()) == {"code", "message"}
    assert error["code"] == expected_code
    assert isinstance(error["message"], str)
    assert len(error["message"]) > 0


def test_video_upload_mp4_and_mov_succeed_without_exposing_local_paths(
    test_app: object,
    test_client: TestClient,
) -> None:
    """POST /api/v1/videos accepts MP4 and MOV files, streams to local media, and hides disk paths."""
    mp4_res = test_client.post(
        "/api/v1/videos",
        files={"file": ("family_recipe.mp4", b"\x00\x00\x00\x18ftypmp42mockvideo", "video/mp4")},
    )
    assert mp4_res.status_code == 201
    mp4_body = mp4_res.json()
    assert set(mp4_body.keys()) == {"video_id", "filename", "status"}
    assert mp4_body["video_id"].startswith("vid_")
    assert mp4_body["filename"] == "family_recipe.mp4"
    assert mp4_body["status"] == "uploaded"

    mov_res = test_client.post(
        "/api/v1/videos",
        files={"file": ("../../tadka.MOV", b"\x00\x00\x00\x14ftypqt  mockmov", "video/quicktime")},
    )
    assert mov_res.status_code == 201
    mov_body = mov_res.json()
    assert mov_body["filename"] == "tadka.MOV"
    assert mov_body["status"] == "uploaded"

    container: ServiceContainer = test_app.state.container  # type: ignore[attr-defined]
    media_root = Path(container.settings.MEDIA_DIR).resolve()
    assert str(media_root) not in mp4_res.text
    assert str(media_root) not in mov_res.text

    stored_record = container.video_repo.get_by_id(mp4_body["video_id"])
    assert stored_record is not None
    assert (media_root / stored_record.storage_key).is_file()


@pytest.mark.parametrize(
    ("filename", "payload", "content_type"),
    [
        ("notes.txt", b"not a video", "text/plain"),
        ("disguised.txt", b"pretending to be mp4", "video/mp4"),
        ("wrong_mime.mp4", b"bad mime type", "application/pdf"),
        ("empty.mp4", b"", "video/mp4"),
    ],
)
def test_video_upload_rejects_invalid_file_types_and_empty_uploads(
    test_app: object,
    test_client: TestClient,
    filename: str,
    payload: bytes,
    content_type: str,
) -> None:
    """Invalid extensions, invalid content types, or 0-byte files return INVALID_VIDEO_FORMAT."""
    response = test_client.post(
        "/api/v1/videos",
        files={"file": (filename, payload, content_type)},
    )
    assert response.status_code == 415
    _assert_standard_error(response.json(), "INVALID_VIDEO_FORMAT")

    container: ServiceContainer = test_app.state.container  # type: ignore[attr-defined]
    media_root = Path(container.settings.MEDIA_DIR)
    if media_root.exists():
        assert list(media_root.rglob("*")) in ([], [media_root / "videos"])


def test_video_upload_requires_exact_multipart_field_name_file(
    test_client: TestClient,
) -> None:
    """Uploading under a multipart field other than 'file' fails with 422 VALIDATION_ERROR."""
    response = test_client.post(
        "/api/v1/videos",
        files={"video": ("recipe.mp4", b"valid-bytes", "video/mp4")},
    )
    assert response.status_code == 422
    _assert_standard_error(response.json(), "VALIDATION_ERROR")


def test_oversized_video_upload_is_rejected_and_partial_files_are_cleaned_up(
    make_settings: Callable[..., Settings],
) -> None:
    """Uploads exceeding MAX_VIDEO_MB return 413 VIDEO_TOO_LARGE and remove partial files."""
    app = create_app(make_settings(MAX_VIDEO_MB=1))
    client = TestClient(app)
    container: ServiceContainer = app.state.container

    oversized_bytes = b"x" * (1024 * 1024 + 2048)
    response = client.post(
        "/api/v1/videos",
        files={"file": ("huge_recipe.mp4", oversized_bytes, "video/mp4")},
    )
    assert response.status_code == 413
    _assert_standard_error(response.json(), "VIDEO_TOO_LARGE")

    media_root = Path(container.settings.MEDIA_DIR)
    part_or_final_files = [p for p in media_root.rglob("*") if p.is_file()] if media_root.exists() else []
    assert part_or_final_files == []


def test_complete_mock_processing_lifecycle_and_recipe_retrieval(
    test_app: object,
    test_client: TestClient,
) -> None:
    """Upload -> trigger process -> poll completed job -> retrieve schema-valid mock recipe."""
    upload_res = test_client.post(
        "/api/v1/videos",
        files={"file": ("jeera_aloo.mp4", b"\x00\x00\x00\x18ftypmp42content", "video/mp4")},
    )
    assert upload_res.status_code == 201
    video_id = upload_res.json()["video_id"]

    process_res = test_client.post(f"/api/v1/videos/{video_id}/process")
    assert process_res.status_code == 202
    process_body = process_res.json()
    assert set(process_body.keys()) == {"job_id", "video_id", "status"}
    assert process_body["video_id"] == video_id
    assert process_body["status"] == "queued"
    job_id = process_body["job_id"]

    # API strictly enqueues; job stays queued until the independent worker processes it
    queued_check = test_client.get(f"/api/v1/jobs/{job_id}")
    assert queued_check.status_code == 200
    assert queued_check.json()["status"] == "queued"

    container: ServiceContainer = test_app.state.container  # type: ignore[attr-defined]
    worker = build_worker_runner(container.settings)
    assert worker.run_once() is not None

    job_res = test_client.get(f"/api/v1/jobs/{job_id}")
    assert job_res.status_code == 200
    job_body = job_res.json()
    assert job_body["job_id"] == job_id
    assert job_body["status"] == "completed"
    assert job_body["stage"] == "completed"
    assert job_body["progress"] == 100
    assert job_body["error"] is None
    recipe_id = job_body["recipe_id"]
    assert isinstance(recipe_id, str) and recipe_id.startswith("rcp_")

    recipe_res = test_client.get(f"/api/v1/recipes/{recipe_id}")
    assert recipe_res.status_code == 200
    recipe_json = recipe_res.json()
    validated = RecipeResponse.model_validate(recipe_json)
    assert validated.recipe_id == recipe_id
    assert validated.video_url == f"http://testserver/api/v1/media/videos/{video_id}/video"
    assert len(validated.ingredients) >= 3
    assert len(validated.steps) >= 2
    assert any("MOCK_MODE_NOTICE" in warning for warning in validated.warnings)

    # Mock output must never fabricate confidence scores
    for ingredient in validated.ingredients:
        assert ingredient.confidence is None
    for step in validated.steps:
        assert step.speech_confidence is None
        assert step.visual_confidence is None
        assert step.alignment_confidence is None
        for frame in step.evidence_frames:
            assert frame.image_url is None


def test_duplicate_processing_requests_are_idempotent_in_worker_and_mock_modes(
    make_settings: Callable[..., Settings],
) -> None:
    """Repeated POST /process calls return the existing job without creating duplicate jobs."""
    # 1. While job remains queued (PIPELINE_MODE=worker)
    worker_app = create_app(make_settings(PIPELINE_MODE="worker"))
    worker_client = TestClient(worker_app)
    up = worker_client.post(
        "/api/v1/videos",
        files={"file": ("kheer.mp4", b"video-bytes", "video/mp4")},
    )
    vid_id = up.json()["video_id"]

    first = worker_client.post(f"/api/v1/videos/{vid_id}/process")
    second = worker_client.post(f"/api/v1/videos/{vid_id}/process")
    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["job_id"] == second.json()["job_id"]
    assert second.json()["status"] == "queued"

    worker_jobs = worker_app.state.container.job_repo.list_by_video_id(vid_id)
    assert len(worker_jobs) == 1

    # 2. After worker mock processing has completed (PIPELINE_MODE=mock)
    mock_app = create_app(make_settings(PIPELINE_MODE="mock"))
    mock_client = TestClient(mock_app)
    up_mock = mock_client.post(
        "/api/v1/videos",
        files={"file": ("poha.mp4", b"video-bytes", "video/mp4")},
    )
    mock_vid_id = up_mock.json()["video_id"]

    p1 = mock_client.post(f"/api/v1/videos/{mock_vid_id}/process")
    build_worker_runner(mock_app.state.container.settings).run_until_idle()
    p2 = mock_client.post(f"/api/v1/videos/{mock_vid_id}/process")
    assert p1.status_code == 202
    assert p2.status_code == 202
    assert p1.json()["job_id"] == p2.json()["job_id"]
    assert p2.json()["status"] == "completed"
    assert len(mock_app.state.container.job_repo.list_by_video_id(mock_vid_id)) == 1


def test_every_allowed_job_status_is_retrievable_from_jobs_endpoint(
    make_settings: Callable[..., Settings],
) -> None:
    """GET /api/v1/jobs/{job_id} accurately serializes queued, processing, completed, and failed jobs."""
    app = create_app(make_settings(PIPELINE_MODE="worker"))
    client = TestClient(app)
    container: ServiceContainer = app.state.container

    upload_res = client.post(
        "/api/v1/videos",
        files={"file": ("paratha.mp4", b"video-bytes", "video/mp4")},
    )
    video_id = upload_res.json()["video_id"]
    proc_res = client.post(f"/api/v1/videos/{video_id}/process")
    job_id = proc_res.json()["job_id"]

    # 1. queued
    queued_res = client.get(f"/api/v1/jobs/{job_id}")
    assert queued_res.status_code == 200
    assert queued_res.json() == {
        "job_id": job_id,
        "status": "queued",
        "stage": "uploading",
        "progress": 0,
        "recipe_id": None,
        "error": None,
    }

    # 2. processing
    container.job_repo.update_state(
        job_id,
        status=JobStatus.PROCESSING,
        stage=JobStage.VISUAL_ANALYSIS,
        progress=65,
    )
    processing_res = client.get(f"/api/v1/jobs/{job_id}")
    assert processing_res.status_code == 200
    assert processing_res.json() == {
        "job_id": job_id,
        "status": "processing",
        "stage": "visual_analysis",
        "progress": 65,
        "recipe_id": None,
        "error": None,
    }

    # 3. failed
    container.job_repo.mark_failed(
        job_id,
        error_message="Video processing failed.",
        stage=JobStage.VISUAL_ANALYSIS,
    )
    failed_res = client.get(f"/api/v1/jobs/{job_id}")
    assert failed_res.status_code == 200
    assert failed_res.json() == {
        "job_id": job_id,
        "status": "failed",
        "stage": "visual_analysis",
        "progress": 65,
        "recipe_id": None,
        "error": {
            "code": "PROCESSING_FAILED",
            "message": "Video processing failed.",
        },
    }

    # Retrying after failure creates a new job that can reach completed
    retry_res = client.post(f"/api/v1/videos/{video_id}/process")
    retry_job_id = retry_res.json()["job_id"]
    assert retry_job_id != job_id

    container.mock_processor.process_job(retry_job_id)

    # 4. completed
    completed_res = client.get(f"/api/v1/jobs/{retry_job_id}")
    assert completed_res.status_code == 200
    completed_body = completed_res.json()
    assert completed_body["status"] == "completed"
    assert completed_body["stage"] == "completed"
    assert completed_body["progress"] == 100
    assert completed_body["recipe_id"].startswith("rcp_")
    assert completed_body["error"] is None


def test_missing_video_job_and_recipe_return_standardized_404_errors(
    test_client: TestClient,
) -> None:
    """Missing video, job, and recipe endpoints return 404 with specific error codes."""
    missing_video = test_client.post("/api/v1/videos/vid_does_not_exist/process")
    assert missing_video.status_code == 404
    assert missing_video.json() == {
        "error": {
            "code": "VIDEO_NOT_FOUND",
            "message": "Video not found.",
        }
    }

    missing_job = test_client.get("/api/v1/jobs/job_does_not_exist")
    assert missing_job.status_code == 404
    assert missing_job.json() == {
        "error": {
            "code": "JOB_NOT_FOUND",
            "message": "Job not found.",
        }
    }

    missing_recipe = test_client.get("/api/v1/recipes/rcp_does_not_exist")
    assert missing_recipe.status_code == 404
    assert missing_recipe.json() == {
        "error": {
            "code": "RECIPE_NOT_FOUND",
            "message": "Recipe not found.",
        }
    }


def test_database_and_processing_errors_never_leak_stack_traces(
    make_settings: Callable[..., Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Database and processing errors return safe standardized 500 error payloads."""
    bad_mode_app = create_app(make_settings(PIPELINE_MODE="unsupported_mode"))
    bad_mode_client = TestClient(bad_mode_app)

    upload = bad_mode_client.post(
        "/api/v1/videos",
        files={"file": ("chai.mp4", b"video-bytes", "video/mp4")},
    )
    vid_id = upload.json()["video_id"]

    proc_err = bad_mode_client.post(f"/api/v1/videos/{vid_id}/process")
    assert proc_err.status_code == 500
    _assert_standard_error(proc_err.json(), "PROCESSING_FAILED")
    assert "Traceback" not in proc_err.text

    def _raise_db_error(_job_id: str) -> None:
        raise DatabaseError()

    monkeypatch.setattr(
        bad_mode_app.state.container.job_repo,
        "get_by_id",
        _raise_db_error,
    )
    db_err = bad_mode_client.get("/api/v1/jobs/job_any")
    assert db_err.status_code == 500
    _assert_standard_error(db_err.json(), "DATABASE_ERROR")
    assert "Traceback" not in db_err.text


def test_background_mock_failure_transitions_job_to_failed_safely(
    make_settings: Callable[..., Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Failures inside worker processing mark the job failed without leaking internal errors."""
    app = create_app(make_settings(PIPELINE_MODE="mock", WORKER_MAX_ATTEMPTS=2))
    client = TestClient(app)
    container: ServiceContainer = app.state.container

    upload = client.post(
        "/api/v1/videos",
        files={"file": ("halwa.mp4", b"video-bytes", "video/mp4")},
    )
    video_id = upload.json()["video_id"]

    worker = build_worker_runner(container.settings)

    def _fail_save(**_kwargs: object) -> None:
        raise RuntimeError("sensitive-internal-failure")

    monkeypatch.setattr(worker._pipeline._recipe_repo, "save_and_complete_job", _fail_save)

    proc = client.post(f"/api/v1/videos/{video_id}/process")
    assert proc.status_code == 202
    job_id = proc.json()["job_id"]

    attempts_run = worker.run_until_idle()
    assert attempts_run == 2

    status_res = client.get(f"/api/v1/jobs/{job_id}")
    assert status_res.status_code == 200
    body = status_res.json()
    assert body["status"] == "failed"
    assert body["stage"] == "validating"
    assert body["recipe_id"] is None
    assert body["error"] == {
        "code": "TRANSIENT_PROCESSING_ERROR",
        "message": "Video processing failed.",
    }
    assert "sensitive-internal-failure" not in status_res.text


def test_upload_cleans_up_stored_file_when_database_insert_fails(
    make_settings: Callable[..., Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If SQLite video metadata insert fails after streaming, stored media is deleted."""
    app = create_app(make_settings())
    client = TestClient(app)
    container: ServiceContainer = app.state.container

    def _fail_create(**_kwargs: object) -> None:
        raise DatabaseError()

    monkeypatch.setattr(container.video_repo, "create", _fail_create)

    res = client.post(
        "/api/v1/videos",
        files={"file": ("cleanup_check.mp4", b"streamed-video-bytes", "video/mp4")},
    )
    assert res.status_code == 500
    _assert_standard_error(res.json(), "DATABASE_ERROR")

    media_root = Path(container.settings.MEDIA_DIR)
    remaining_files = [p for p in media_root.rglob("*") if p.is_file()] if media_root.exists() else []
    assert remaining_files == []


def test_corrupted_recipe_json_in_sqlite_returns_safe_database_error(
    make_settings: Callable[..., Settings],
) -> None:
    """Invalid persisted recipe JSON returns 500 DATABASE_ERROR instead of raw ValidationError."""
    app = create_app(make_settings(PIPELINE_MODE="worker"))
    client = TestClient(app)
    container: ServiceContainer = app.state.container

    up = client.post(
        "/api/v1/videos",
        files={"file": ("upma.mp4", b"video-bytes", "video/mp4")},
    )
    vid_id = up.json()["video_id"]
    job_id = client.post(f"/api/v1/videos/{vid_id}/process").json()["job_id"]

    with container.database.connection() as conn:
        conn.execute(
            """
            INSERT INTO recipes (
                recipe_id, video_id, job_id, title, language, recipe_json, created_at, updated_at
            ) VALUES ('rcp_bad', ?, ?, 'Broken', NULL, '{"invalid": true}', 'now', 'now')
            """,
            (vid_id, job_id),
        )

    res = client.get("/api/v1/recipes/rcp_bad")
    assert res.status_code == 500
    _assert_standard_error(res.json(), "DATABASE_ERROR")
    assert "Traceback" not in res.text


def test_cors_preflight_allows_localhost_3000(test_client: TestClient) -> None:
    """CORS preflight OPTIONS from http://localhost:3000 succeeds with expected headers."""
    response = test_client.options(
        "/api/v1/videos",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == "http://localhost:3000"
    allow_methods = response.headers.get("access-control-allow-methods", "")
    assert "POST" in allow_methods
