"""Comprehensive tests for the independent SQLite background worker."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
import json
import logging
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time

from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest

from app.config import Settings
from app.dependencies import build_service_container
from app.main import create_app
from app.processing.mock_processor import build_mock_recipe
from app.repositories.database import Database
from app.schemas.job import JobStage, JobStatus
from app.schemas.recipe import RecipeStep
from app.worker.main import main as worker_cli_main
from app.worker.pipeline import (
    PermanentProcessingError,
    RecoverableProcessingError,
)
from app.worker.runner import build_worker_runner

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _seed_video_and_queued_job(
    settings: Settings,
    *,
    video_id: str = "vid_seed_01",
    job_id: str = "job_seed_01",
    filename: str = "masala_chai.mp4",
) -> tuple[str, str]:
    container = build_service_container(settings)
    container.video_repo.create(
        video_id=video_id,
        filename=filename,
        content_type="video/mp4",
        size_bytes=4096,
        storage_backend="local",
        storage_key=f"videos/{video_id}/original.mp4",
    )
    # The worker fetches the real file through the storage adapter, so create it.
    media_file = Path(settings.MEDIA_DIR) / f"videos/{video_id}/original.mp4"
    media_file.parent.mkdir(parents=True, exist_ok=True)
    media_file.write_bytes(b"\x00\x00\x00\x18ftypmp42seed")
    job, created = container.job_repo.create_or_get_for_video(
        job_id=job_id,
        video_id=video_id,
    )
    assert created is True
    assert job.status == JobStatus.QUEUED
    return video_id, job.job_id


def test_backward_compatible_migration_preserves_task03_sqlite_data(
    tmp_path: Path,
) -> None:
    """Initializing Database on a Task 03 SQLite file preserves data and adds worker columns."""
    legacy_db_path = tmp_path / "legacy_task03.db"
    conn = sqlite3.connect(legacy_db_path)
    conn.executescript(
        """
        CREATE TABLE videos (
            video_id TEXT PRIMARY KEY,
            filename TEXT NOT NULL,
            content_type TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            storage_backend TEXT NOT NULL,
            storage_key TEXT NOT NULL UNIQUE,
            status TEXT NOT NULL DEFAULT 'uploaded',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE jobs (
            job_id TEXT PRIMARY KEY,
            video_id TEXT NOT NULL REFERENCES videos(video_id) ON DELETE CASCADE,
            status TEXT NOT NULL,
            stage TEXT NOT NULL,
            progress INTEGER NOT NULL DEFAULT 0,
            recipe_id TEXT,
            error TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE recipes (
            recipe_id TEXT PRIMARY KEY,
            video_id TEXT NOT NULL REFERENCES videos(video_id) ON DELETE CASCADE,
            job_id TEXT NOT NULL UNIQUE REFERENCES jobs(job_id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            language TEXT,
            recipe_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        INSERT INTO videos VALUES (
            'vid_legacy', 'legacy.mp4', 'video/mp4', 2048, 'local',
            'videos/vid_legacy/original.mp4', 'uploaded', '2026-12-17T00:00:00Z', '2026-12-17T00:00:00Z'
        );
        INSERT INTO jobs VALUES (
            'job_legacy', 'vid_legacy', 'queued', 'uploading', 0, NULL, NULL,
            '2026-12-17T00:00:00Z', '2026-12-17T00:00:00Z'
        );
        """
    )
    conn.commit()
    conn.close()

    settings = Settings(
        _env_file=None,
        DATABASE_URL=f"sqlite:///{legacy_db_path.as_posix()}",
        MEDIA_DIR=(tmp_path / "media").as_posix(),
    )
    db = Database(settings.DATABASE_URL)
    db.initialize()

    with db.connection() as check_conn:
        cols = {str(r["name"]) for r in check_conn.execute("PRAGMA table_info(jobs);").fetchall()}
        assert {
            "attempt_count",
            "worker_id",
            "started_at",
            "heartbeat_at",
            "completed_at",
            "error_code",
        }.issubset(cols)

    runner = build_worker_runner(settings, worker_id="wrk_migrator")
    legacy_file = Path(settings.MEDIA_DIR) / "videos/vid_legacy/original.mp4"
    legacy_file.parent.mkdir(parents=True, exist_ok=True)
    legacy_file.write_bytes(b"legacy-video-bytes")
    result = runner.run_once()
    assert result is not None
    assert result.outcome == "completed"
    assert result.job_id == "job_legacy"


def test_worker_claims_queued_job_and_ignores_already_claimed_jobs(
    make_settings: Callable[..., Settings],
) -> None:
    """Atomic claiming transitions queued -> processing once and blocks competing workers."""
    settings = make_settings()
    _seed_video_and_queued_job(settings, video_id="vid_claim", job_id="job_claim")
    container = build_service_container(settings)

    claimed = container.job_repo.claim_next_queued_job(
        worker_id="wrk_alpha",
        max_attempts=3,
    )
    assert claimed is not None
    assert claimed.job_id == "job_claim"
    assert claimed.status == JobStatus.PROCESSING
    assert claimed.worker_id == "wrk_alpha"
    assert claimed.attempt_count == 1
    assert claimed.started_at is not None
    assert claimed.heartbeat_at is not None

    # Second worker attempting to claim gets None because no queued jobs remain
    second_claim = container.job_repo.claim_next_queued_job(
        worker_id="wrk_beta",
        max_attempts=3,
    )
    assert second_claim is None


def test_concurrent_workers_never_double_claim_same_job(
    make_settings: Callable[..., Settings],
) -> None:
    """Multiple concurrent threads racing to claim queued jobs never claim the same job twice."""
    settings = make_settings()
    for idx in range(4):
        _seed_video_and_queued_job(
            settings,
            video_id=f"vid_race_{idx}",
            job_id=f"job_race_{idx}",
        )

    barrier = threading.Barrier(6)
    claimed_ids: list[str] = []
    errors: list[Exception] = []
    lock = threading.Lock()

    def _claim_loop(worker_num: int) -> None:
        local_db = Database(settings.DATABASE_URL)
        repo = build_service_container(settings).job_repo
        _ = local_db
        barrier.wait(timeout=5.0)
        while True:
            try:
                job = repo.claim_next_queued_job(
                    worker_id=f"wrk_thread_{worker_num}",
                    max_attempts=3,
                )
            except Exception as exc:  # pragma: no cover - defensive assertion capture
                with lock:
                    errors.append(exc)
                return
            if job is None:
                return
            with lock:
                claimed_ids.append(job.job_id)

    threads = [
        threading.Thread(target=_claim_loop, args=(i,))
        for i in range(6)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10.0)

    assert errors == []
    assert len(claimed_ids) == 4
    assert len(set(claimed_ids)) == 4


def test_worker_completes_mock_job_persists_recipe_and_emits_structured_logs(
    make_settings: Callable[..., Settings],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Worker updates stage progress sequentially, persists recipe, marks job completed, and logs JSON."""
    settings = make_settings()
    _seed_video_and_queued_job(settings, video_id="vid_ok", job_id="job_ok")

    runner = build_worker_runner(settings, worker_id="wrk_mock_1")
    with caplog.at_level(logging.INFO):
        outcome = runner.run_once()

    assert outcome is not None
    assert outcome.outcome == "completed"
    assert outcome.attempt_count == 1
    assert outcome.recipe_id is not None and outcome.recipe_id.startswith("rcp_")

    container = build_service_container(settings)
    job = container.job_repo.get_by_id("job_ok")
    assert job is not None
    assert job.status == JobStatus.COMPLETED
    assert job.stage == JobStage.COMPLETED
    assert job.progress == 100
    assert job.recipe_id == outcome.recipe_id
    assert job.worker_id is None
    assert job.completed_at is not None
    assert job.error is None

    recipe = container.recipe_repo.get_by_id(outcome.recipe_id)
    assert recipe is not None
    assert recipe.recipe_id == outcome.recipe_id
    assert container.recipe_repo.count_by_video_id("vid_ok") == 1

    structured_events = [
        json.loads(rec.message)["event"]
        for rec in caplog.records
        if rec.message.startswith("{")
    ]
    assert "job_claimed" in structured_events
    assert structured_events.count("job_stage_updated") == 6
    assert "job_completed" in structured_events


def test_recoverable_failures_retry_up_to_limit_and_permanent_errors_do_not_retry(
    make_settings: Callable[..., Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Transient errors retry up to WORKER_MAX_ATTEMPTS; permanent validation errors fail immediately."""
    settings = make_settings(WORKER_MAX_ATTEMPTS=3)
    container = build_service_container(settings)

    # Case 1: Transient failure on attempt 1, succeeds on attempt 2
    _seed_video_and_queued_job(settings, video_id="vid_transient", job_id="job_transient")
    runner = build_worker_runner(settings, worker_id="wrk_retry")
    original_run_stages = runner._pipeline._mock_processor.run_stages_and_generate_recipe
    call_counter = {"count": 0}

    def _flaky_once(**kwargs: object):  # type: ignore[no-untyped-def]
        call_counter["count"] += 1
        if call_counter["count"] == 1:
            raise RecoverableProcessingError("Temporary downstream hiccup.")
        return original_run_stages(**kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(
        runner._pipeline._mock_processor,
        "run_stages_and_generate_recipe",
        _flaky_once,
    )

    first_attempt = runner.run_once()
    assert first_attempt is not None
    assert first_attempt.outcome == "requeued"
    requeued_job = container.job_repo.get_by_id("job_transient")
    assert requeued_job is not None
    assert requeued_job.status == JobStatus.QUEUED
    assert requeued_job.attempt_count == 1

    second_attempt = runner.run_once()
    assert second_attempt is not None
    assert second_attempt.outcome == "completed"
    completed_job = container.job_repo.get_by_id("job_transient")
    assert completed_job is not None
    assert completed_job.status == JobStatus.COMPLETED
    assert completed_job.attempt_count == 2

    # Case 2: Persistent recoverable failure stops strictly at WORKER_MAX_ATTEMPTS (3)
    _seed_video_and_queued_job(settings, video_id="vid_exhaust", job_id="job_exhaust")

    def _always_transient(**_kwargs: object) -> None:
        raise RecoverableProcessingError("Temporary storage timeout.")

    monkeypatch.setattr(
        runner._pipeline._mock_processor,
        "run_stages_and_generate_recipe",
        _always_transient,
    )
    total_attempts = runner.run_until_idle()
    assert total_attempts == 3
    exhausted_job = container.job_repo.get_by_id("job_exhaust")
    assert exhausted_job is not None
    assert exhausted_job.status == JobStatus.FAILED
    assert exhausted_job.attempt_count == 3
    assert exhausted_job.error == "Temporary storage timeout."
    assert runner.run_once() is None

    # Case 3: Permanent validation error fails immediately on attempt 1 without retrying
    _seed_video_and_queued_job(settings, video_id="vid_perm", job_id="job_perm")

    def _invalid_recipe_output(**_kwargs: object) -> None:
        # Trigger a real Pydantic ValidationError (end_time < start_time)
        RecipeStep(step_number=1, start_time=30.0, end_time=10.0, instruction="Invalid timeline")

    monkeypatch.setattr(
        runner._pipeline._mock_processor,
        "run_stages_and_generate_recipe",
        _invalid_recipe_output,
    )
    perm_attempts = runner.run_until_idle()
    assert perm_attempts == 1
    perm_job = container.job_repo.get_by_id("job_perm")
    assert perm_job is not None
    assert perm_job.status == JobStatus.FAILED
    assert perm_job.attempt_count == 1
    assert perm_job.error_code == "RECIPE_VALIDATION_ERROR"

    # Case 4: Explicit PermanentProcessingError also fails on attempt 1
    _seed_video_and_queued_job(settings, video_id="vid_perm2", job_id="job_perm2")

    def _domain_perm_error(**_kwargs: object) -> None:
        raise PermanentProcessingError(
            "Corrupted video stream header.",
            error_code="CORRUPTED_VIDEO",
        )

    monkeypatch.setattr(
        runner._pipeline._mock_processor,
        "run_stages_and_generate_recipe",
        _domain_perm_error,
    )
    assert runner.run_until_idle() == 1
    perm_job2 = container.job_repo.get_by_id("job_perm2")
    assert perm_job2 is not None
    assert perm_job2.status == JobStatus.FAILED
    assert perm_job2.attempt_count == 1
    assert perm_job2.error == "Corrupted video stream header."


def test_abandoned_job_recovery_and_briefly_delayed_heartbeat_protection(
    make_settings: Callable[..., Settings],
) -> None:
    """Stale crashed jobs are recovered, while active jobs with briefly delayed heartbeats are untouched."""
    settings = make_settings(
        WORKER_HEARTBEAT_INTERVAL=5.0,
        WORKER_MAX_ATTEMPTS=2,
    )
    container = build_service_container(settings)
    runner = build_worker_runner(
        settings,
        worker_id="wrk_recovery",
        abandoned_timeout=30.0,
    )
    now = datetime.now(UTC)

    # 1. Active job whose heartbeat is briefly delayed (10s old > 5s heartbeat, but < 30s stale cutoff)
    _seed_video_and_queued_job(settings, video_id="vid_delayed", job_id="job_delayed")
    briefly_delayed_iso = (now - timedelta(seconds=10)).isoformat()
    container.job_repo.claim_next_queued_job(
        worker_id="wrk_busy",
        max_attempts=2,
        now_iso=briefly_delayed_iso,
    )

    # 2. Abandoned job with remaining attempts (45s old > 30s stale cutoff, attempt_count=1 < 2)
    _seed_video_and_queued_job(settings, video_id="vid_abandoned_retry", job_id="job_abandoned_retry")
    stale_iso = (now - timedelta(seconds=45)).isoformat()
    container.job_repo.claim_next_queued_job(
        worker_id="wrk_crashed_1",
        max_attempts=2,
        now_iso=stale_iso,
    )

    # 3. Abandoned job already at max_attempts (attempt_count=2 >= 2)
    _seed_video_and_queued_job(settings, video_id="vid_abandoned_max", job_id="job_abandoned_max")
    container.job_repo.claim_next_queued_job(
        worker_id="wrk_crashed_2",
        max_attempts=2,
        now_iso=stale_iso,
    )
    with container.database.connection() as conn:
        conn.execute(
            "UPDATE jobs SET attempt_count = 2 WHERE job_id = 'job_abandoned_max'"
        )

    recovered = runner.recover_abandoned_jobs(reference_time=now)
    recovered_map = {item.job.job_id: item.action for item in recovered}
    assert recovered_map == {
        "job_abandoned_retry": "requeued",
        "job_abandoned_max": "failed",
    }

    # Briefly delayed job MUST still be processing under wrk_busy!
    still_active = container.job_repo.get_by_id("job_delayed")
    assert still_active is not None
    assert still_active.status == JobStatus.PROCESSING
    assert still_active.worker_id == "wrk_busy"

    # Exhausted abandoned job is marked failed
    failed_abandoned = container.job_repo.get_by_id("job_abandoned_max")
    assert failed_abandoned is not None
    assert failed_abandoned.status == JobStatus.FAILED
    assert failed_abandoned.error_code == "ABANDONED_MAX_ATTEMPTS"

    # Re-queued abandoned job can now be claimed (attempt 2) and completed
    outcome = runner.run_once()
    assert outcome is not None
    assert outcome.job_id == "job_abandoned_retry"
    assert outcome.outcome == "completed"
    assert outcome.attempt_count == 2


def test_fresh_queued_job_is_prioritized_over_old_abandoned_retries_and_backlog(
    make_settings: Callable[..., Settings],
) -> None:
    """New uploads are claimed immediately instead of stalling behind old abandoned/queued jobs."""
    settings = make_settings()
    container = build_service_container(settings)

    # 1. Older abandoned retry (attempt_count=1, requeued)
    _seed_video_and_queued_job(settings, video_id="vid_old_retry", job_id="job_old_retry")
    container.job_repo.claim_next_queued_job(
        worker_id="wrk_dead",
        max_attempts=3,
        now_iso="2026-12-20T10:00:00+00:00",
    )
    container.job_repo.recover_abandoned_jobs(
        stale_before_iso="2026-12-20T10:05:00+00:00",
        max_attempts=3,
        now_iso="2026-12-20T10:06:00+00:00",
    )

    # 2. Older queued upload and newest fresh upload
    _seed_video_and_queued_job(settings, video_id="vid_older_q", job_id="job_older_q")
    _seed_video_and_queued_job(settings, video_id="vid_fresh_new", job_id="job_fresh_new")
    with container.database.connection() as conn:
        conn.execute(
            "UPDATE jobs SET created_at = '2026-12-20T10:01:00+00:00' WHERE job_id = 'job_old_retry'"
        )
        conn.execute(
            "UPDATE jobs SET created_at = '2026-12-20T10:02:00+00:00' WHERE job_id = 'job_older_q'"
        )
        conn.execute(
            "UPDATE jobs SET created_at = '2026-12-20T10:10:00+00:00' WHERE job_id = 'job_fresh_new'"
        )

    first = container.job_repo.claim_next_queued_job(worker_id="wrk_1", max_attempts=3)
    second = container.job_repo.claim_next_queued_job(worker_id="wrk_2", max_attempts=3)
    third = container.job_repo.claim_next_queued_job(worker_id="wrk_3", max_attempts=3)

    assert first is not None and first.job_id == "job_fresh_new"
    assert second is not None and second.job_id == "job_older_q"
    assert third is not None and third.job_id == "job_old_retry"


def test_duplicate_recipe_prevention_on_repeated_completion_or_recovery(
    make_settings: Callable[..., Settings],
) -> None:
    """Persisting recipes multiple times for a job/video is idempotent and never duplicates rows."""
    settings = make_settings()
    _seed_video_and_queued_job(settings, video_id="vid_dedup", job_id="job_dedup")
    container = build_service_container(settings)
    claimed = container.job_repo.claim_next_queued_job(
        worker_id="wrk_dedup",
        max_attempts=3,
    )
    assert claimed is not None

    first_recipe = build_mock_recipe(recipe_id="rcp_first")
    second_recipe = build_mock_recipe(recipe_id="rcp_second_duplicate")

    rec1 = container.recipe_repo.save_and_complete_job(
        video_id="vid_dedup",
        job_id="job_dedup",
        recipe=first_recipe,
        worker_id="wrk_dedup",
    )
    rec2 = container.recipe_repo.save_and_complete_job(
        video_id="vid_dedup",
        job_id="job_dedup",
        recipe=second_recipe,
    )
    assert rec1.recipe_id == "rcp_first"
    assert rec2.recipe_id == "rcp_first"
    assert container.recipe_repo.count_by_video_id("vid_dedup") == 1


def test_active_job_heartbeat_refreshes_periodically_during_slow_stage(
    make_settings: Callable[..., Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Background heartbeat monitor refreshes heartbeat_at while a stage takes longer than WORKER_HEARTBEAT_INTERVAL."""
    settings = make_settings(WORKER_HEARTBEAT_INTERVAL=0.06)
    _seed_video_and_queued_job(settings, video_id="vid_hb", job_id="job_hb")
    container = build_service_container(settings)
    runner = build_worker_runner(settings, worker_id="wrk_hb")

    original_run_stages = runner._pipeline._mock_processor.run_stages_and_generate_recipe
    observed_heartbeats: list[str] = []

    def _slow_stages(**kwargs: object):  # type: ignore[no-untyped-def]
        first = container.job_repo.get_by_id("job_hb")
        assert first is not None and first.heartbeat_at is not None
        observed_heartbeats.append(first.heartbeat_at)
        time.sleep(0.18)
        second = container.job_repo.get_by_id("job_hb")
        assert second is not None and second.heartbeat_at is not None
        observed_heartbeats.append(second.heartbeat_at)
        return original_run_stages(**kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(
        runner._pipeline._mock_processor,
        "run_stages_and_generate_recipe",
        _slow_stages,
    )

    res = runner.run_once()
    assert res is not None and res.outcome == "completed"
    assert len(observed_heartbeats) == 2
    assert observed_heartbeats[1] > observed_heartbeats[0]


def test_api_enqueues_while_worker_runs_separately_and_shuts_down_gracefully(
    make_settings: Callable[..., Settings],
) -> None:
    """FastAPI enqueues jobs while a separate background worker thread polls, completes, and shuts down cleanly."""
    settings = make_settings(
        WORKER_POLL_INTERVAL=0.05,
        WORKER_HEARTBEAT_INTERVAL=0.05,
    )
    app = create_app(settings)
    client = TestClient(app)

    # Enqueue before starting worker to verify API only enqueues
    upload_res = client.post(
        "/api/v1/videos",
        files={"file": ("biryani.mp4", b"\x00\x00\x00\x18ftypmp42biryani", "video/mp4")},
    )
    assert upload_res.status_code == 201
    video_id = upload_res.json()["video_id"]

    proc_res = client.post(f"/api/v1/videos/{video_id}/process")
    assert proc_res.status_code == 202
    job_id = proc_res.json()["job_id"]
    assert client.get(f"/api/v1/jobs/{job_id}").json()["status"] == "queued"

    # Start worker in separate thread sharing the same SQLite DATABASE_URL
    runner = build_worker_runner(settings, worker_id="wrk_bg_thread")
    worker_thread = threading.Thread(target=runner.run_forever, daemon=True)
    worker_thread.start()

    try:
        # Poll API until worker completes the first job
        deadline = time.monotonic() + 5.0
        recipe_id: str | None = None
        while time.monotonic() < deadline:
            status_payload = client.get(f"/api/v1/jobs/{job_id}").json()
            if status_payload["status"] == "completed":
                recipe_id = status_payload["recipe_id"]
                break
            time.sleep(0.03)

        assert recipe_id is not None

        # Also enqueue a second video while the worker is actively polling
        upload2 = client.post(
            "/api/v1/videos",
            files={"file": ("raita.mov", b"\x00\x00\x00\x14ftypqt  raita", "video/quicktime")},
        )
        vid2 = upload2.json()["video_id"]
        job2 = client.post(f"/api/v1/videos/{vid2}/process").json()["job_id"]

        recipe2_id: str | None = None
        deadline2 = time.monotonic() + 5.0
        while time.monotonic() < deadline2:
            payload2 = client.get(f"/api/v1/jobs/{job2}").json()
            if payload2["status"] == "completed":
                recipe2_id = payload2["recipe_id"]
                break
            time.sleep(0.03)

        assert recipe2_id is not None
        assert client.get(f"/api/v1/recipes/{recipe_id}").status_code == 200
        assert client.get(f"/api/v1/recipes/{recipe2_id}").status_code == 200
    finally:
        shutdown_start = time.monotonic()
        runner.request_shutdown()
        worker_thread.join(timeout=3.0)
        shutdown_elapsed = time.monotonic() - shutdown_start

    assert not worker_thread.is_alive()
    assert shutdown_elapsed < 1.5


def test_standalone_worker_cli_process_shares_sqlite_database_with_api(
    make_settings: Callable[..., Settings],
) -> None:
    """Executing `python -m app.worker.main --once` in a separate OS process completes API-queued jobs."""
    settings = make_settings()
    app = create_app(settings)
    client = TestClient(app)

    upload = client.post(
        "/api/v1/videos",
        files={"file": ("samosa.mp4", b"\x00\x00\x00\x18ftypmp42samosa", "video/mp4")},
    )
    video_id = upload.json()["video_id"]
    job_id = client.post(f"/api/v1/videos/{video_id}/process").json()["job_id"]
    assert client.get(f"/api/v1/jobs/{job_id}").json()["status"] == "queued"

    env = os.environ.copy()
    env["DATABASE_URL"] = settings.DATABASE_URL
    env["MEDIA_DIR"] = settings.MEDIA_DIR
    env["PIPELINE_MODE"] = "mock"
    env["PYTHONPATH"] = str(BACKEND_DIR)

    proc = subprocess.run(
        [sys.executable, "-m", "app.worker.main", "--once"],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr

    job_payload = client.get(f"/api/v1/jobs/{job_id}").json()
    assert job_payload["status"] == "completed"
    assert job_payload["progress"] == 100
    recipe_id = job_payload["recipe_id"]
    assert isinstance(recipe_id, str) and recipe_id.startswith("rcp_")

    recipe_res = client.get(f"/api/v1/recipes/{recipe_id}")
    assert recipe_res.status_code == 200
    assert recipe_res.json()["recipe_id"] == recipe_id

    # Also verify CLI entrypoint main(["--once"], settings=...) returns 0 cleanly
    assert worker_cli_main(["--once"], settings=settings) == 0
