"""Polling worker runner with heartbeats, abandoned-job recovery, and graceful shutdown."""

from datetime import UTC, datetime, timedelta
import logging
import os
import socket
import threading
import uuid

from app.config import Settings
from app.processing.ffmpeg_service import FFmpegMediaService
from app.processing.mock_processor import MockRecipeProcessor
from app.repositories.database import Database
from app.repositories.job_repository import JobRepository, RecoveredJobInfo
from app.repositories.recipe_repository import RecipeRepository
from app.repositories.video_repository import VideoRepository
from app.worker.pipeline import PipelineExecutionResult, WorkerPipeline, log_worker_event
from app.services.alignment import DeterministicAlignmentService, SpeechVisualAlignmentService
from app.services.recipe_generation import RecipeGenerationService
from app.services.recipe_generation_factory import build_recipe_generation_service
from app.services.storage import VideoStorage
from app.services.storage_factory import build_storage
from app.services.strands_orchestrator import StrandsRecipeOrchestrator
from app.services.transcription import TranscriptionService
from app.services.transcription_factory import build_transcription_service
from app.services.visual_analysis import VisualAnalysisService
from app.services.visual_analysis_factory import build_visual_analysis_service

logger = logging.getLogger(__name__)

MIN_HEARTBEAT_STALE_MULTIPLIER = 3.0
_DEFAULT_SERVICE = object()


def generate_worker_id() -> str:
    """Build a unique worker identifier carrying hostname, PID, and random suffix."""
    host = socket.gethostname().split(".")[0] or "local"
    return f"wrk_{host}_{os.getpid()}_{uuid.uuid4().hex[:8]}"


class _JobHeartbeatMonitor:
    """Periodic background heartbeat updater while a claimed job is actively processing."""

    def __init__(
        self,
        *,
        job_repo: JobRepository,
        job_id: str,
        worker_id: str,
        interval_seconds: float,
    ) -> None:
        self._job_repo = job_repo
        self._job_id = job_id
        self._worker_id = worker_id
        self._interval = max(interval_seconds, 0.05)
        self._stop_event = threading.Event()
        self._thread = threading.Thread(
            target=self._loop,
            name=f"heartbeat-{job_id}",
            daemon=True,
        )

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._thread.join(timeout=max(2.0, self._interval * 2))

    def _loop(self) -> None:
        while not self._stop_event.wait(self._interval):
            try:
                still_owned = self._job_repo.touch_heartbeat(
                    self._job_id,
                    worker_id=self._worker_id,
                )
                if not still_owned:
                    return
            except Exception:
                logger.warning(
                    "Transient error refreshing heartbeat for job_id=%s",
                    self._job_id,
                    exc_info=True,
                )


class WorkerRunner:
    """Polls SQLite for queued jobs, recovers abandoned leases, and executes WorkerPipeline."""

    def __init__(
        self,
        *,
        database: Database,
        job_repo: JobRepository,
        pipeline: WorkerPipeline,
        poll_interval: float,
        heartbeat_interval: float,
        max_attempts: int,
        abandoned_timeout: float | None = None,
        worker_id: str | None = None,
    ) -> None:
        self._database = database
        self._job_repo = job_repo
        self._pipeline = pipeline
        self._poll_interval = max(poll_interval, 0.01)
        self._heartbeat_interval = max(heartbeat_interval, 0.05)
        self._max_attempts = max(max_attempts, 1)

        # Guard against falsely declaring a briefly delayed heartbeat abandoned:
        # stale threshold is always at least 3x WORKER_HEARTBEAT_INTERVAL.
        min_safe_timeout = self._heartbeat_interval * MIN_HEARTBEAT_STALE_MULTIPLIER
        configured_timeout = (
            abandoned_timeout
            if abandoned_timeout is not None
            else max(30.0, self._heartbeat_interval * 6.0)
        )
        self._stale_timeout_seconds = max(configured_timeout, min_safe_timeout)

        self._worker_id = worker_id or generate_worker_id()
        self._stop_event = threading.Event()

    @property
    def worker_id(self) -> str:
        return self._worker_id

    @property
    def stale_timeout_seconds(self) -> float:
        return self._stale_timeout_seconds

    @property
    def is_stopping(self) -> bool:
        return self._stop_event.is_set()

    def request_shutdown(self) -> None:
        """Signal the polling loop to exit cleanly after finishing any active job."""
        if not self._stop_event.is_set():
            log_worker_event(
                logger,
                logging.INFO,
                "worker_shutdown_requested",
                worker_id=self._worker_id,
            )
            self._stop_event.set()

    def recover_abandoned_jobs(
        self,
        *,
        reference_time: datetime | None = None,
    ) -> list[RecoveredJobInfo]:
        """Recover jobs stuck in processing longer than stale_timeout_seconds."""
        now = reference_time or datetime.now(UTC)
        stale_cutoff = (now - timedelta(seconds=self._stale_timeout_seconds)).isoformat()
        recovered = self._job_repo.recover_abandoned_jobs(
            stale_before_iso=stale_cutoff,
            max_attempts=self._max_attempts,
            now_iso=now.isoformat(),
        )
        for item in recovered:
            log_worker_event(
                logger,
                logging.WARNING,
                "job_abandoned_recovered",
                worker_id=self._worker_id,
                job_id=item.job.job_id,
                video_id=item.job.video_id,
                recovery_action=item.action,
                attempt=item.job.attempt_count,
            )
        return recovered

    def run_once(self) -> PipelineExecutionResult | None:
        """Run one recovery pass and claim/process at most one queued job."""
        self._database.initialize()
        self.recover_abandoned_jobs()

        claimed = self._job_repo.claim_next_queued_job(
            worker_id=self._worker_id,
            max_attempts=self._max_attempts,
            resumable_stages=self._pipeline.resumable_stages,
        )
        if claimed is None:
            return None

        log_worker_event(
            logger,
            logging.INFO,
            "job_claimed",
            worker_id=self._worker_id,
            job_id=claimed.job_id,
            video_id=claimed.video_id,
            attempt=claimed.attempt_count,
            max_attempts=self._max_attempts,
        )

        heartbeat = _JobHeartbeatMonitor(
            job_repo=self._job_repo,
            job_id=claimed.job_id,
            worker_id=self._worker_id,
            interval_seconds=self._heartbeat_interval,
        )
        heartbeat.start()
        try:
            return self._pipeline.execute_claimed_job(
                claimed,
                worker_id=self._worker_id,
            )
        finally:
            heartbeat.stop()

    def run_until_idle(self, *, max_iterations: int = 100) -> int:
        """Process all claimable queued jobs until the queue is empty or shutdown is requested."""
        processed = 0
        for _ in range(max_iterations):
            if self._stop_event.is_set():
                break
            result = self.run_once()
            if result is None:
                break
            processed += 1
        return processed

    def run_forever(self, *, stop_event: threading.Event | None = None) -> None:
        """Continuously poll SQLite for queued jobs until shutdown is signaled."""
        self._database.initialize()
        log_worker_event(
            logger,
            logging.INFO,
            "worker_started",
            worker_id=self._worker_id,
            poll_interval=self._poll_interval,
            heartbeat_interval=self._heartbeat_interval,
            stale_timeout=self._stale_timeout_seconds,
            max_attempts=self._max_attempts,
        )

        try:
            while not self._should_stop(stop_event):
                try:
                    result = self.run_once()
                except Exception:
                    logger.exception("Unhandled error in worker poll iteration.")
                    result = None

                if self._should_stop(stop_event):
                    break

                if result is None:
                    self._wait_for_next_poll(stop_event)
        finally:
            log_worker_event(
                logger,
                logging.INFO,
                "worker_stopped",
                worker_id=self._worker_id,
            )

    def _should_stop(self, external_event: threading.Event | None) -> bool:
        return self._stop_event.is_set() or (
            external_event is not None and external_event.is_set()
        )

    def _wait_for_next_poll(self, external_event: threading.Event | None) -> None:
        if external_event is None:
            self._stop_event.wait(self._poll_interval)
            return

        # Poll in small slices when an external stop_event is also provided so either event wakes quickly
        slice_seconds = min(self._poll_interval, 0.05)
        elapsed = 0.0
        while elapsed < self._poll_interval:
            if self._should_stop(external_event):
                return
            wait_time = min(slice_seconds, self._poll_interval - elapsed)
            self._stop_event.wait(wait_time)
            elapsed += wait_time


def build_worker_runner(
    settings: Settings,
    *,
    worker_id: str | None = None,
    abandoned_timeout: float | None = None,
    storage: VideoStorage | None = None,
    media_service: FFmpegMediaService | None = None,
    transcription_service: TranscriptionService | None = None,
    visual_analysis_service: VisualAnalysisService | None = None,
    alignment_service: SpeechVisualAlignmentService | None = None,
    recipe_generation_service: RecipeGenerationService | None | object = _DEFAULT_SERVICE,
) -> WorkerRunner:
    """Assemble a standalone WorkerRunner sharing the application's SQLite repositories."""
    database = Database(settings.DATABASE_URL)
    video_repo = VideoRepository(database)
    job_repo = JobRepository(database)
    recipe_repo = RecipeRepository(database)
    resolved_storage = storage or build_storage(settings)
    mock_processor = MockRecipeProcessor(
        video_repo=video_repo,
        job_repo=job_repo,
        recipe_repo=recipe_repo,
    )
    pipeline = WorkerPipeline(
        video_repo=video_repo,
        job_repo=job_repo,
        recipe_repo=recipe_repo,
        mock_processor=mock_processor,
        storage=resolved_storage,
        pipeline_mode=settings.PIPELINE_MODE,
        max_attempts=settings.WORKER_MAX_ATTEMPTS,
        media_service=media_service or FFmpegMediaService.from_settings(settings),
        media_extraction_enabled=settings.MEDIA_EXTRACTION_ENABLED,
        transcription_service=(
            transcription_service
            if transcription_service is not None
            else build_transcription_service(settings, storage=resolved_storage)
        ),
        visual_analysis_service=(
            visual_analysis_service
            if visual_analysis_service is not None
            else build_visual_analysis_service(settings)
        ),
        alignment_service=(
            alignment_service
            if alignment_service is not None
            else DeterministicAlignmentService.from_settings(settings)
        ),
        recipe_generation_service=(
            build_recipe_generation_service(settings)
            if recipe_generation_service is _DEFAULT_SERVICE
            else recipe_generation_service  # type: ignore[arg-type]
        ),
        strands_orchestrator=(
            StrandsRecipeOrchestrator()
            if settings.ORCHESTRATION_PROVIDER == "strands"
            else None
        ),
        language_code=settings.TRANSCRIBE_LANGUAGE_CODE,
        temp_dir=settings.WORKER_TEMP_DIR.strip() or None,
    )
    return WorkerRunner(
        database=database,
        job_repo=job_repo,
        pipeline=pipeline,
        poll_interval=settings.WORKER_POLL_INTERVAL,
        heartbeat_interval=settings.WORKER_HEARTBEAT_INTERVAL,
        max_attempts=settings.WORKER_MAX_ATTEMPTS,
        abandoned_timeout=abandoned_timeout,
        worker_id=worker_id,
    )
