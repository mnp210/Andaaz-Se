"""Worker pipeline execution, media extraction, transcription, validation, and logging."""

from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime
import inspect
import json
import logging
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.errors import DatabaseError, InvalidVideoFormatError, StorageError, VideoNotFoundError
from app.ids import generate_recipe_id
from app.processing.ffmpeg_service import FFmpegMediaService, MediaProcessingError
from app.processing.mock_processor import MockRecipeProcessor
from app.repositories.job_repository import JobRecord, JobRepository
from app.repositories.recipe_repository import RecipeRepository
from app.repositories.video_repository import VideoRecord, VideoRepository
from app.schemas.alignment import AlignmentDocument, validate_alignment_against_sources
from app.schemas.job import JobStage
from app.schemas.media import MediaArtifactManifest
from app.schemas.recipe import PersistedRecipe
from app.schemas.transcript import TranscriptDocument
from app.schemas.visual_analysis import VisualAnalysisDocument
from app.services.alignment import (
    AlignmentError,
    AlignmentInputMissingError,
    AlignmentMalformedOutputError,
    SpeechVisualAlignmentService,
    load_alignment,
    store_and_verify_alignment,
)
from app.services.recipe_generation import (
    RecipeGenerationError,
    RecipeGenerationService,
)
from app.services.storage import VideoStorage
from app.services.strands_orchestrator import StrandsRecipeOrchestrator
from app.services.storage_keys import InvalidStorageKeyError, manifest_key
from app.services.transcription import (
    TranscriptionError,
    TranscriptionService,
    build_silent_transcript,
    load_transcript,
    store_and_verify_transcript,
)
from app.services.visual_analysis import (
    VisualAnalysisError,
    VisualAnalysisService,
    load_visual_analysis,
    store_and_verify_visual_analysis,
)

logger = logging.getLogger(__name__)

SUPPORTED_WORKER_PIPELINE_MODES: frozenset[str] = frozenset(
    {"mock", "worker", "media", "standard"}
)


def log_worker_event(
    log: logging.Logger,
    level: int,
    event: str,
    **fields: Any,
) -> None:
    """Emit a single-line structured JSON log event for worker observability."""
    payload: dict[str, Any] = {
        "timestamp": datetime.now(UTC).isoformat(),
        "service": "andaaz-se-worker",
        "event": event,
    }
    payload.update(fields)
    log.log(level, json.dumps(payload, default=str, sort_keys=False))


def load_media_manifest(
    storage: VideoStorage,
    video_id: str,
) -> MediaArtifactManifest | None:
    """Read and validate the stored MediaArtifactManifest for video_id, if present."""
    try:
        key = manifest_key(video_id)
    except InvalidStorageKeyError:
        return None

    if not storage.exists(key):
        return None

    with storage.local_copy(key) as local_manifest_path:
        raw_json = local_manifest_path.read_text(encoding="utf-8")
    return MediaArtifactManifest.model_validate_json(raw_json)


class PermanentProcessingError(Exception):
    """Non-retryable validation or domain failure during job processing."""

    def __init__(
        self,
        public_message: str,
        *,
        error_code: str = "PERMANENT_PROCESSING_ERROR",
    ) -> None:
        super().__init__(public_message)
        self.public_message = public_message
        self.error_code = error_code


class RecoverableProcessingError(Exception):
    """Transient failure eligible for retry while attempt_count < WORKER_MAX_ATTEMPTS."""

    def __init__(
        self,
        public_message: str = "Temporary processing error occurred.",
        *,
        error_code: str = "RECOVERABLE_PROCESSING_ERROR",
    ) -> None:
        super().__init__(public_message)
        self.public_message = public_message
        self.error_code = error_code


class _JobLeaseLostError(Exception):
    """Internal signal raised if another worker superseded ownership of the job."""


@dataclass(frozen=True, slots=True)
class PipelineExecutionResult:
    """Outcome of executing a single claimed job attempt."""

    job_id: str
    video_id: str
    outcome: str  # 'completed' | 'stage_advanced' | 'requeued' | 'failed' | 'lease_lost'
    attempt_count: int
    recipe_id: str | None = None
    error_code: str | None = None
    manifest: MediaArtifactManifest | None = None
    transcript: TranscriptDocument | None = None
    visual_analysis: VisualAnalysisDocument | None = None
    alignment: AlignmentDocument | None = None
    recipe: PersistedRecipe | None = None


class WorkerPipeline:
    """Executes claimed jobs outside DB transactions using storage, media, and transcription services."""

    def __init__(
        self,
        *,
        video_repo: VideoRepository,
        job_repo: JobRepository,
        recipe_repo: RecipeRepository,
        mock_processor: MockRecipeProcessor,
        storage: VideoStorage,
        pipeline_mode: str,
        max_attempts: int,
        media_service: FFmpegMediaService | None = None,
        media_extraction_enabled: bool = False,
        transcription_service: TranscriptionService | None = None,
        visual_analysis_service: VisualAnalysisService | None = None,
        alignment_service: SpeechVisualAlignmentService | None = None,
        recipe_generation_service: RecipeGenerationService | None = None,
        strands_orchestrator: StrandsRecipeOrchestrator | None = None,
        language_code: str = "hi-IN",
        temp_dir: str | Path | None = None,
    ) -> None:
        self._video_repo = video_repo
        self._job_repo = job_repo
        self._recipe_repo = recipe_repo
        self._mock_processor = mock_processor
        self._storage = storage
        self._pipeline_mode = pipeline_mode.strip().lower()
        self._max_attempts = max_attempts
        self._media_service = media_service
        self._media_extraction_enabled = media_extraction_enabled or (
            self._pipeline_mode in {"media", "standard"}
        )
        self._transcription_service = transcription_service
        self._visual_analysis_service = visual_analysis_service
        self._alignment_service = alignment_service
        self._recipe_generation_service = recipe_generation_service
        self._strands_orchestrator = strands_orchestrator
        self._language_code = language_code
        self._temp_dir = str(temp_dir) if temp_dir else None

    @property
    def resumable_stages(self) -> tuple[JobStage, ...]:
        """Unleased processing stages that this worker pipeline can atomically resume."""
        if self._pipeline_mode == "standard":
            base = (
                JobStage.UPLOADING,
                JobStage.EXTRACTING_FRAMES,
                JobStage.TRANSCRIBING,
                JobStage.VISUAL_ANALYSIS,
                JobStage.ALIGNING,
            )
            if self._recipe_generation_service is not None:
                return (*base, JobStage.GENERATING_RECIPE, JobStage.VALIDATING)
            return base
        return ()

    def _load_and_validate_video(self, job: JobRecord) -> VideoRecord:
        video = self._video_repo.get_by_id(job.video_id)
        if video is None:
            raise PermanentProcessingError(
                "Associated video record could not be found.",
                error_code="VIDEO_NOT_FOUND",
            )
        if video.video_id != job.video_id:
            raise PermanentProcessingError(
                "Job and video relationship validation failed.",
                error_code="VIDEO_RELATIONSHIP_MISMATCH",
            )
        if (
            video.size_bytes <= 0
            or not video.filename.strip()
            or not video.storage_key.strip()
        ):
            raise PermanentProcessingError(
                "Stored video metadata is invalid.",
                error_code="INVALID_VIDEO_METADATA",
            )
        return video

    @staticmethod
    def _translate_storage_error(storage_exc: StorageError) -> Exception:
        if storage_exc.retryable:
            return RecoverableProcessingError(
                storage_exc.message, error_code=storage_exc.code
            )
        return PermanentProcessingError(
            storage_exc.message, error_code=storage_exc.code
        )

    @staticmethod
    def _translate_media_error(media_exc: MediaProcessingError) -> Exception:
        if media_exc.retryable:
            return RecoverableProcessingError(
                media_exc.public_message, error_code=media_exc.error_code
            )
        return PermanentProcessingError(
            media_exc.public_message, error_code=media_exc.error_code
        )

    @staticmethod
    def _translate_transcription_error(trans_exc: TranscriptionError) -> Exception:
        if trans_exc.retryable:
            return RecoverableProcessingError(
                trans_exc.public_message, error_code=trans_exc.error_code
            )
        return PermanentProcessingError(
            trans_exc.public_message, error_code=trans_exc.error_code
        )

    @staticmethod
    def _translate_visual_error(visual_exc: VisualAnalysisError) -> Exception:
        if visual_exc.retryable:
            return RecoverableProcessingError(
                visual_exc.public_message, error_code=visual_exc.error_code
            )
        return PermanentProcessingError(
            visual_exc.public_message, error_code=visual_exc.error_code
        )

    @staticmethod
    def _translate_alignment_error(align_exc: AlignmentError) -> Exception:
        if align_exc.retryable:
            return RecoverableProcessingError(
                align_exc.public_message, error_code=align_exc.error_code
            )
        return PermanentProcessingError(
            align_exc.public_message, error_code=align_exc.error_code
        )

    @staticmethod
    def _translate_recipe_generation_error(gen_exc: RecipeGenerationError) -> Exception:
        if gen_exc.retryable:
            return RecoverableProcessingError(
                gen_exc.public_message, error_code=gen_exc.error_code
            )
        return PermanentProcessingError(
            gen_exc.public_message, error_code=gen_exc.error_code
        )

    def _run_recipe_generation_and_persist_stage(
        self,
        *,
        job: JobRecord,
        video: VideoRecord,
        worker_id: str,
        on_stage: Any,
    ) -> PersistedRecipe:
        """Execute Task 10 recipe generation, strict validation, idempotent persistence, and readback verification."""
        on_stage(JobStage.GENERATING_RECIPE, 92)

        # Avoid duplicate paid generation if a recipe was already persisted for this job or video
        existing_record = self._recipe_repo.get_record_by_job_id(
            job.job_id
        ) or self._recipe_repo.get_record_by_video_id(video.video_id)
        if existing_record is not None:
            on_stage(JobStage.VALIDATING, 96)
            verified_existing = self._recipe_repo.get_by_id(existing_record.recipe_id)
            if verified_existing is None or verified_existing.recipe_id != existing_record.recipe_id:
                raise PermanentProcessingError(
                    "Persisted recipe could not be verified on readback.",
                    error_code="RECIPE_PERSISTENCE_VERIFICATION_FAILED",
                )
            log_worker_event(
                logger,
                logging.INFO,
                "recipe_reused_existing",
                worker_id=worker_id,
                job_id=job.job_id,
                video_id=video.video_id,
                recipe_id=verified_existing.recipe_id,
                attempt=job.attempt_count,
            )
            return verified_existing

        if self._recipe_generation_service is None:
            raise PermanentProcessingError(
                "Recipe generation service is not configured.",
                error_code="RECIPE_GENERATION_SERVICE_UNCONFIGURED",
            )

        # 1-3. Load transcript.json, visual_analysis.json, and alignment.json from VideoStorage
        try:
            stored_transcript = load_transcript(self._storage, video.video_id)
            stored_visual = load_visual_analysis(self._storage, video.video_id)
            stored_alignment = load_alignment(self._storage, video.video_id)
        except StorageError as storage_exc:
            raise self._translate_storage_error(storage_exc) from None
        except TranscriptionError as trans_exc:
            raise self._translate_transcription_error(trans_exc) from None
        except VisualAnalysisError as visual_exc:
            raise self._translate_visual_error(visual_exc) from None
        except AlignmentError as align_exc:
            raise self._translate_alignment_error(align_exc) from None

        if stored_transcript is None or stored_visual is None or stored_alignment is None:
            raise PermanentProcessingError(
                "Required transcript, visual analysis, or alignment artifact is missing for recipe generation.",
                error_code="RECIPE_INPUT_ARTIFACT_MISSING",
            )

        try:
            validate_alignment_against_sources(
                stored_alignment,
                stored_transcript,
                stored_visual,
            )
        except ValueError as val_exc:
            raise PermanentProcessingError(
                "Alignment artifact is inconsistent with transcript or visual analysis.",
                error_code="ALIGNMENT_MALFORMED_OUTPUT",
            ) from val_exc

        # 4-7. Generate and validate recipe against source evidence
        candidate_recipe_id = generate_recipe_id()
        try:
            generated_recipe = self._recipe_generation_service.generate(
                recipe_id=candidate_recipe_id,
                transcript=stored_transcript,
                visual_analysis=stored_visual,
                alignment=stored_alignment,
            )
        except RecipeGenerationError as gen_exc:
            raise self._translate_recipe_generation_error(gen_exc) from None

        on_stage(JobStage.VALIDATING, 96)
        validated_recipe = PersistedRecipe.model_validate(
            generated_recipe.model_dump(mode="python")
        )
        if not validated_recipe.recipe_id.strip():
            raise PermanentProcessingError(
                "Generated recipe is missing a valid recipe_id.",
                error_code="RECIPE_VALIDATION_FAILED",
            )

        # 8. Persist the recipe idempotently (without completing the job yet)
        try:
            saved_record = self._recipe_repo.save_recipe(
                video_id=video.video_id,
                job_id=job.job_id,
                recipe=validated_recipe,
                worker_id=worker_id,
            )
        except DatabaseError as db_exc:
            raise RecoverableProcessingError(
                "Temporary database error while persisting recipe.",
                error_code=db_exc.code,
            ) from None

        # 9. Verify persistence by reading the recipe back
        verified_recipe = self._recipe_repo.get_by_id(saved_record.recipe_id)
        if verified_recipe is None or verified_recipe.recipe_id != saved_record.recipe_id:
            raise PermanentProcessingError(
                "Persisted recipe could not be verified on readback.",
                error_code="RECIPE_PERSISTENCE_VERIFICATION_FAILED",
            )

        log_worker_event(
            logger,
            logging.INFO,
            "recipe_generated_and_verified",
            worker_id=worker_id,
            job_id=job.job_id,
            video_id=video.video_id,
            recipe_id=verified_recipe.recipe_id,
            provider=self._recipe_generation_service.provider_name,
            ingredient_count=len(verified_recipe.ingredients),
            step_count=len(verified_recipe.steps),
            warning_count=len(verified_recipe.warnings),
            attempt=job.attempt_count,
        )
        return verified_recipe

    def _run_alignment_stage(
        self,
        *,
        job: JobRecord,
        video: VideoRecord,
        worker_id: str,
        on_stage: Any,
    ) -> AlignmentDocument:
        """Execute Task 09 deterministic alignment, persisting videos/{video_id}/alignment.json."""
        on_stage(JobStage.ALIGNING, 85)

        try:
            stored_transcript = load_transcript(self._storage, video.video_id)
            stored_visual = load_visual_analysis(self._storage, video.video_id)
        except StorageError as storage_exc:
            raise self._translate_storage_error(storage_exc) from None
        except TranscriptionError as trans_exc:
            raise self._translate_transcription_error(trans_exc) from None
        except VisualAnalysisError as visual_exc:
            raise self._translate_visual_error(visual_exc) from None

        if stored_transcript is None or stored_visual is None:
            raise self._translate_alignment_error(AlignmentInputMissingError())

        # Reuse an already persisted, valid alignment artifact on worker retries/restarts
        try:
            existing_alignment = load_alignment(self._storage, video.video_id)
            if existing_alignment is not None:
                validate_alignment_against_sources(
                    existing_alignment,
                    stored_transcript,
                    stored_visual,
                )
        except StorageError as storage_exc:
            raise self._translate_storage_error(storage_exc) from None
        except AlignmentError as align_exc:
            raise self._translate_alignment_error(align_exc) from None
        except ValueError as val_exc:
            raise self._translate_alignment_error(
                AlignmentMalformedOutputError(
                    "Stored alignment artifact references invalid transcript or visual data."
                )
            ) from val_exc

        if existing_alignment is not None:
            log_worker_event(
                logger,
                logging.INFO,
                "alignment_reused_existing",
                worker_id=worker_id,
                job_id=job.job_id,
                video_id=video.video_id,
                matched_segments=existing_alignment.metadata.matched_segment_count,
                attempt=job.attempt_count,
            )
            return existing_alignment

        if self._alignment_service is None:
            raise PermanentProcessingError(
                "Alignment service is not configured.",
                error_code="ALIGNMENT_SERVICE_UNCONFIGURED",
            )

        try:
            alignment_doc = self._alignment_service.align(
                transcript=stored_transcript,
                visual_analysis=stored_visual,
            )
            store_and_verify_alignment(
                self._storage,
                alignment_doc,
                temp_dir=self._temp_dir,
            )
        except AlignmentError as align_exc:
            raise self._translate_alignment_error(align_exc) from None
        except StorageError as storage_exc:
            raise self._translate_storage_error(storage_exc) from None

        log_worker_event(
            logger,
            logging.INFO,
            "alignment_completed",
            worker_id=worker_id,
            job_id=job.job_id,
            video_id=video.video_id,
            matched_segments=alignment_doc.metadata.matched_segment_count,
            unmatched_segments=alignment_doc.metadata.unmatched_segment_count,
            unmatched_observations=alignment_doc.metadata.unmatched_observation_count,
            warning_count=len(alignment_doc.warnings),
            attempt=job.attempt_count,
        )
        return alignment_doc

    def _run_visual_analysis_stage(
        self,
        *,
        job: JobRecord,
        video: VideoRecord,
        manifest: MediaArtifactManifest,
        worker_id: str,
        on_stage: Any,
    ) -> VisualAnalysisDocument:
        """Execute Task 08 visual analysis, storing and verifying videos/{video_id}/visual_analysis.json."""
        on_stage(JobStage.VISUAL_ANALYSIS, 70)

        # Reuse an already persisted, valid visual-analysis artifact on worker retries/restarts
        try:
            existing_visual = load_visual_analysis(self._storage, video.video_id)
        except StorageError as storage_exc:
            raise self._translate_storage_error(storage_exc) from None
        except VisualAnalysisError as visual_exc:
            raise self._translate_visual_error(visual_exc) from None

        if existing_visual is not None:
            log_worker_event(
                logger,
                logging.INFO,
                "visual_analysis_reused_existing",
                worker_id=worker_id,
                job_id=job.job_id,
                video_id=video.video_id,
                provider=existing_visual.provider,
                observation_count=len(existing_visual.observations),
                attempt=job.attempt_count,
            )
            return existing_visual

        if self._visual_analysis_service is None:
            raise PermanentProcessingError(
                "Visual analysis service is not configured.",
                error_code="VISUAL_ANALYSIS_SERVICE_UNCONFIGURED",
            )

        def _on_visual_batch_progress(completed: int, total: int) -> None:
            if total <= 0:
                return
            # Advance smoothly across [70, 79] during multi-batch vision inference (80 emitted at stage end)
            pct = min(79, max(70, 70 + int((completed / total) * 10)))
            on_stage(JobStage.VISUAL_ANALYSIS, pct)

        try:
            analyze_params = inspect.signature(
                self._visual_analysis_service.analyze
            ).parameters
            if "on_batch_progress" in analyze_params:
                visual_doc = self._visual_analysis_service.analyze(
                    manifest=manifest,
                    storage=self._storage,
                    on_batch_progress=_on_visual_batch_progress,
                )
            else:
                visual_doc = self._visual_analysis_service.analyze(
                    manifest=manifest,
                    storage=self._storage,
                )
            store_and_verify_visual_analysis(
                self._storage,
                visual_doc,
                temp_dir=self._temp_dir,
            )
        except VisualAnalysisError as visual_exc:
            raise self._translate_visual_error(visual_exc) from None
        except StorageError as storage_exc:
            raise self._translate_storage_error(storage_exc) from None

        log_worker_event(
            logger,
            logging.INFO,
            "visual_analysis_completed",
            worker_id=worker_id,
            job_id=job.job_id,
            video_id=video.video_id,
            provider=visual_doc.provider,
            model_id=visual_doc.model_id,
            observation_count=len(visual_doc.observations),
            warning_count=len(visual_doc.warnings),
            attempt=job.attempt_count,
        )
        return visual_doc

    def _run_transcription_stage(
        self,
        *,
        job: JobRecord,
        video: VideoRecord,
        manifest: MediaArtifactManifest,
        worker_id: str,
        on_stage: Any,
    ) -> TranscriptDocument:
        """Execute Task 07 transcription stage, storing and verifying videos/{video_id}/transcript.json."""
        on_stage(JobStage.TRANSCRIBING, 55)

        # If a valid transcript was already persisted prior to a worker restart, reuse it
        try:
            existing_transcript = load_transcript(self._storage, video.video_id)
        except StorageError as storage_exc:
            raise self._translate_storage_error(storage_exc) from None
        except TranscriptionError as trans_exc:
            raise self._translate_transcription_error(trans_exc) from None

        if existing_transcript is not None:
            log_worker_event(
                logger,
                logging.INFO,
                "transcript_reused_existing",
                worker_id=worker_id,
                job_id=job.job_id,
                video_id=video.video_id,
                provider=existing_transcript.provider,
                attempt=job.attempt_count,
            )
            return existing_transcript

        # Silent video handling: manifest has no audio artifact
        if manifest.audio is None:
            silent_doc = build_silent_transcript(
                video_id=video.video_id,
                language_code=self._language_code,
            )
            try:
                stored_key = store_and_verify_transcript(
                    self._storage,
                    silent_doc,
                    temp_dir=self._temp_dir,
                )
            except StorageError as storage_exc:
                raise self._translate_storage_error(storage_exc) from None
            except TranscriptionError as trans_exc:
                raise self._translate_transcription_error(trans_exc) from None

            self._job_repo.update_transcription_metadata(
                job.job_id,
                worker_id=worker_id,
                transcription_provider="none",
                transcription_status="skipped_silent",
                transcript_key=stored_key,
            )
            log_worker_event(
                logger,
                logging.INFO,
                "transcription_skipped_silent_video",
                worker_id=worker_id,
                job_id=job.job_id,
                video_id=video.video_id,
                attempt=job.attempt_count,
            )
            return silent_doc

        # Validate extracted audio exists before calling transcription provider
        try:
            audio_exists = self._storage.exists(manifest.audio.storage_key)
        except StorageError as storage_exc:
            raise self._translate_storage_error(storage_exc) from None
        if not audio_exists:
            raise PermanentProcessingError(
                "Extracted audio artifact could not be found.",
                error_code="AUDIO_ARTIFACT_MISSING",
            )

        if self._transcription_service is None:
            raise PermanentProcessingError(
                "Transcription service is not configured.",
                error_code="TRANSCRIPTION_SERVICE_UNCONFIGURED",
            )

        def _on_job_registered(external_job_name: str) -> None:
            self._job_repo.update_transcription_metadata(
                job.job_id,
                worker_id=worker_id,
                transcription_job_name=external_job_name,
                transcription_provider=self._transcription_service.provider_name,  # type: ignore[union-attr]
                transcription_status="submitted",
            )

        def _on_status_update(status_text: str) -> None:
            self._job_repo.update_transcription_metadata(
                job.job_id,
                worker_id=worker_id,
                transcription_status=status_text,
            )

        try:
            transcript = self._transcription_service.transcribe(
                video_id=video.video_id,
                job_id=job.job_id,
                audio_storage_key=manifest.audio.storage_key,
                existing_job_name=job.transcription_job_name,
                on_job_registered=_on_job_registered,
                on_status_update=_on_status_update,
            )
            stored_key = store_and_verify_transcript(
                self._storage,
                transcript,
                temp_dir=self._temp_dir,
            )
        except TranscriptionError as trans_exc:
            raise self._translate_transcription_error(trans_exc) from None
        except StorageError as storage_exc:
            raise self._translate_storage_error(storage_exc) from None

        self._job_repo.update_transcription_metadata(
            job.job_id,
            worker_id=worker_id,
            transcription_job_name=transcript.transcription_job_name,
            transcription_provider=transcript.provider,
            transcription_status="completed",
            transcript_key=stored_key,
        )
        log_worker_event(
            logger,
            logging.INFO,
            "transcription_completed",
            worker_id=worker_id,
            job_id=job.job_id,
            video_id=video.video_id,
            provider=transcript.provider,
            language_code=transcript.language_code,
            item_count=len(transcript.items),
            segment_count=len(transcript.segments),
            attempt=job.attempt_count,
        )
        return transcript

    def execute_claimed_job(
        self,
        job: JobRecord,
        *,
        worker_id: str,
    ) -> PipelineExecutionResult:
        """Run pipeline stages for a claimed job and persist artifacts, recipe, or failure state."""
        current_stage = job.stage

        try:
            # 1. Idempotency / duplicate-recipe check before running stages
            if self._pipeline_mode != "media":
                existing_recipe = self._recipe_repo.get_record_by_job_id(
                    job.job_id
                ) or self._recipe_repo.get_record_by_video_id(job.video_id)
                if existing_recipe is not None:
                    verified_existing = self._recipe_repo.get_by_id(existing_recipe.recipe_id)
                    if verified_existing is None:
                        raise PermanentProcessingError(
                            "Persisted recipe could not be verified on readback.",
                            error_code="RECIPE_PERSISTENCE_VERIFICATION_FAILED",
                        )
                    self._recipe_repo.complete_job_with_verified_recipe(
                        job_id=job.job_id,
                        recipe_id=verified_existing.recipe_id,
                        worker_id=worker_id,
                    )
                    log_worker_event(
                        logger,
                        logging.INFO,
                        "job_completed_existing_recipe",
                        worker_id=worker_id,
                        job_id=job.job_id,
                        video_id=job.video_id,
                        recipe_id=verified_existing.recipe_id,
                        attempt=job.attempt_count,
                    )
                    return PipelineExecutionResult(
                        job_id=job.job_id,
                        video_id=job.video_id,
                        outcome="completed",
                        attempt_count=job.attempt_count,
                        recipe_id=verified_existing.recipe_id,
                        recipe=verified_existing,
                    )

            # 2. Validate pipeline configuration and job -> video relationship
            if self._pipeline_mode not in SUPPORTED_WORKER_PIPELINE_MODES:
                raise PermanentProcessingError(
                    "Configured processing pipeline mode is unavailable.",
                    error_code="UNSUPPORTED_PIPELINE_MODE",
                )

            video = self._load_and_validate_video(job)

            if video.storage_backend != self._storage.backend_name:
                raise PermanentProcessingError(
                    "Stored video belongs to a different storage backend.",
                    error_code="STORAGE_BACKEND_MISMATCH",
                )

            def _on_stage(stage: JobStage, progress: int) -> None:
                nonlocal current_stage
                current_stage = stage
                updated = self._job_repo.update_processing_stage(
                    job.job_id,
                    worker_id=worker_id,
                    stage=stage,
                    progress=progress,
                )
                if updated is None:
                    raise _JobLeaseLostError()
                log_worker_event(
                    logger,
                    logging.INFO,
                    "job_stage_updated",
                    worker_id=worker_id,
                    job_id=job.job_id,
                    video_id=job.video_id,
                    stage=stage.value,
                    progress=progress,
                    attempt=job.attempt_count,
                )

            manifest: MediaArtifactManifest | None = None
            transcript: TranscriptDocument | None = None

            # 3. Integrated production pipeline (Task 06 media extraction -> Task 07 transcription)
            if self._pipeline_mode == "standard":
                try:
                    manifest = load_media_manifest(self._storage, video.video_id)
                except StorageError as storage_exc:
                    raise self._translate_storage_error(storage_exc) from None

                if manifest is None:
                    with ExitStack() as stack:
                        try:
                            local_video_path = stack.enter_context(
                                self._storage.local_copy(video.storage_key)
                            )
                        except StorageError as storage_exc:
                            raise self._translate_storage_error(storage_exc) from None

                        if not local_video_path.is_file():
                            raise PermanentProcessingError(
                                "Stored video file is unavailable.",
                                error_code="VIDEO_FILE_MISSING",
                            )

                        if self._media_service is None:
                            raise PermanentProcessingError(
                                "Media extraction service is not configured.",
                                error_code="MEDIA_SERVICE_UNCONFIGURED",
                            )

                        substage_progress: dict[str, int] = {
                            "probing": 10,
                            "extracting_audio": 20,
                            "extracting_frames": 35,
                            "uploading_artifacts": 50,
                        }

                        def _on_std_media_substage(substage: str) -> None:
                            _on_stage(
                                JobStage.EXTRACTING_FRAMES,
                                substage_progress.get(substage, 35),
                            )

                        try:
                            manifest = self._media_service.process_and_store(
                                video_id=video.video_id,
                                original_video_key=video.storage_key,
                                video_path=local_video_path,
                                storage=self._storage,
                                on_substage=_on_std_media_substage,
                            )
                        except MediaProcessingError as media_exc:
                            raise self._translate_media_error(media_exc) from None
                        except StorageError as storage_exc:
                            raise self._translate_storage_error(storage_exc) from None

                        log_worker_event(
                            logger,
                            logging.INFO,
                            "media_artifacts_extracted",
                            worker_id=worker_id,
                            job_id=job.job_id,
                            video_id=video.video_id,
                            duration_seconds=manifest.source_metadata.duration_seconds,
                            has_audio=manifest.source_metadata.has_audio,
                            audio_extracted=manifest.audio is not None,
                            frame_count=len(manifest.frames),
                            attempt=job.attempt_count,
                        )

                if self._recipe_generation_service is not None and self._strands_orchestrator is not None:
                    def _run_transcribe_tool() -> TranscriptDocument:
                        doc = self._run_transcription_stage(
                            job=job,
                            video=video,
                            manifest=manifest,
                            worker_id=worker_id,
                            on_stage=_on_stage,
                        )
                        _on_stage(JobStage.TRANSCRIBING, 65)
                        return doc

                    def _run_visual_tool() -> VisualAnalysisDocument:
                        doc = self._run_visual_analysis_stage(
                            job=job,
                            video=video,
                            manifest=manifest,
                            worker_id=worker_id,
                            on_stage=_on_stage,
                        )
                        _on_stage(JobStage.VISUAL_ANALYSIS, 80)
                        return doc

                    def _run_align_tool() -> AlignmentDocument:
                        doc = self._run_alignment_stage(
                            job=job,
                            video=video,
                            worker_id=worker_id,
                            on_stage=_on_stage,
                        )
                        _on_stage(JobStage.ALIGNING, 90)
                        return doc

                    def _run_recipe_tool() -> PersistedRecipe:
                        return self._run_recipe_generation_and_persist_stage(
                            job=job,
                            video=video,
                            worker_id=worker_id,
                            on_stage=_on_stage,
                        )

                    orchestrated = self._strands_orchestrator.run(
                        video_id=video.video_id,
                        job_id=job.job_id,
                        manifest=manifest,
                        run_transcription=_run_transcribe_tool,
                        run_visual_analysis=_run_visual_tool,
                        run_alignment=_run_align_tool,
                        run_recipe_generation=_run_recipe_tool,
                    )
                    transcript = orchestrated.transcript
                    visual_doc = orchestrated.visual_analysis
                    alignment_doc = orchestrated.alignment
                    verified_recipe = orchestrated.recipe
                    log_worker_event(
                        logger,
                        logging.INFO,
                        "strands_orchestration_completed",
                        worker_id=worker_id,
                        job_id=job.job_id,
                        video_id=video.video_id,
                        recipe_id=verified_recipe.recipe_id,
                        model_provider=orchestrated.model_provider,
                        tools_invoked=list(orchestrated.tools_invoked),
                        attempt=job.attempt_count,
                    )
                else:
                    transcript = self._run_transcription_stage(
                        job=job,
                        video=video,
                        manifest=manifest,
                        worker_id=worker_id,
                        on_stage=_on_stage,
                    )
                    _on_stage(JobStage.TRANSCRIBING, 65)

                    visual_doc = self._run_visual_analysis_stage(
                        job=job,
                        video=video,
                        manifest=manifest,
                        worker_id=worker_id,
                        on_stage=_on_stage,
                    )
                    _on_stage(JobStage.VISUAL_ANALYSIS, 80)

                    alignment_doc = self._run_alignment_stage(
                        job=job,
                        video=video,
                        worker_id=worker_id,
                        on_stage=_on_stage,
                    )
                    _on_stage(JobStage.ALIGNING, 90)

                    # If recipe generation is explicitly unconfigured (e.g. isolated handoff tests),
                    # park safely at stage='generating_recipe' without completing the job (D-023).
                    if self._recipe_generation_service is None:
                        advanced = self._job_repo.advance_stage_and_release_lease(
                            job.job_id,
                            worker_id=worker_id,
                            next_stage=JobStage.GENERATING_RECIPE,
                            progress=92,
                        )
                        if advanced is None:
                            raise _JobLeaseLostError()

                        log_worker_event(
                            logger,
                            logging.INFO,
                            "job_stage_advanced",
                            worker_id=worker_id,
                            job_id=job.job_id,
                            video_id=video.video_id,
                            next_stage=JobStage.GENERATING_RECIPE.value,
                            progress=92,
                            attempt=job.attempt_count,
                        )
                        return PipelineExecutionResult(
                            job_id=job.job_id,
                            video_id=video.video_id,
                            outcome="stage_advanced",
                            attempt_count=job.attempt_count,
                            recipe_id=None,
                            manifest=manifest,
                            transcript=transcript,
                            visual_analysis=visual_doc,
                            alignment=alignment_doc,
                        )

                    # Task 10: Generate, strictly validate, persist idempotently, verify readback,
                    # and ONLY THEN mark the job completed with a non-null recipe_id (D-023).
                    verified_recipe = self._run_recipe_generation_and_persist_stage(
                        job=job,
                        video=video,
                        worker_id=worker_id,
                        on_stage=_on_stage,
                    )
                try:
                    self._recipe_repo.complete_job_with_verified_recipe(
                        job_id=job.job_id,
                        recipe_id=verified_recipe.recipe_id,
                        worker_id=worker_id,
                    )
                except DatabaseError:
                    raise _JobLeaseLostError() from None

                log_worker_event(
                    logger,
                    logging.INFO,
                    "job_completed",
                    worker_id=worker_id,
                    job_id=job.job_id,
                    video_id=video.video_id,
                    recipe_id=verified_recipe.recipe_id,
                    attempt=job.attempt_count,
                )
                return PipelineExecutionResult(
                    job_id=job.job_id,
                    video_id=video.video_id,
                    outcome="completed",
                    attempt_count=job.attempt_count,
                    recipe_id=verified_recipe.recipe_id,
                    manifest=manifest,
                    transcript=transcript,
                    visual_analysis=visual_doc,
                    alignment=alignment_doc,
                    recipe=verified_recipe,
                )

            # 4. Isolated media dev mode (Task 06) or mock mode (Tasks 03-06)
            with ExitStack() as stack:
                try:
                    local_video_path = stack.enter_context(
                        self._storage.local_copy(video.storage_key)
                    )
                except StorageError as storage_exc:
                    raise self._translate_storage_error(storage_exc) from None

                if not local_video_path.is_file():
                    raise PermanentProcessingError(
                        "Stored video file is unavailable.",
                        error_code="VIDEO_FILE_MISSING",
                    )

                if self._media_extraction_enabled:
                    if self._media_service is None:
                        raise PermanentProcessingError(
                            "Media extraction service is not configured.",
                            error_code="MEDIA_SERVICE_UNCONFIGURED",
                        )

                    substage_progress_map: dict[str, int] = {
                        "probing": 10,
                        "extracting_audio": 20,
                        "extracting_frames": 35,
                        "uploading_artifacts": 50,
                    }

                    def _on_media_substage(substage: str) -> None:
                        _on_stage(
                            JobStage.EXTRACTING_FRAMES,
                            substage_progress_map.get(substage, 35),
                        )

                    try:
                        manifest = self._media_service.process_and_store(
                            video_id=video.video_id,
                            original_video_key=video.storage_key,
                            video_path=local_video_path,
                            storage=self._storage,
                            on_substage=_on_media_substage,
                        )
                    except MediaProcessingError as media_exc:
                        raise self._translate_media_error(media_exc) from None
                    except StorageError as storage_exc:
                        raise self._translate_storage_error(storage_exc) from None

                    log_worker_event(
                        logger,
                        logging.INFO,
                        "media_artifacts_extracted",
                        worker_id=worker_id,
                        job_id=job.job_id,
                        video_id=video.video_id,
                        duration_seconds=manifest.source_metadata.duration_seconds,
                        has_audio=manifest.source_metadata.has_audio,
                        audio_extracted=manifest.audio is not None,
                        frame_count=len(manifest.frames),
                        attempt=job.attempt_count,
                    )

                # Isolated media-extraction development mode only (see D-023)
                if self._pipeline_mode == "media":
                    _on_stage(JobStage.VALIDATING, 95)
                    assert manifest is not None
                    try:
                        verified = load_media_manifest(self._storage, video.video_id)
                    except StorageError as storage_exc:
                        raise self._translate_storage_error(storage_exc) from None
                    if verified is None:
                        raise PermanentProcessingError(
                            "Persisted media artifact manifest could not be verified.",
                            error_code="MANIFEST_VERIFICATION_FAILED",
                        )

                    self._job_repo.mark_completed_without_recipe(
                        job.job_id,
                        worker_id=worker_id,
                    )
                    log_worker_event(
                        logger,
                        logging.INFO,
                        "job_completed",
                        worker_id=worker_id,
                        job_id=job.job_id,
                        video_id=video.video_id,
                        recipe_id=None,
                        frame_count=len(manifest.frames),
                        attempt=job.attempt_count,
                    )
                    return PipelineExecutionResult(
                        job_id=job.job_id,
                        video_id=video.video_id,
                        outcome="completed",
                        attempt_count=job.attempt_count,
                        recipe_id=None,
                        manifest=manifest,
                    )

                extracted_ts = (
                    [f.timestamp_seconds for f in manifest.frames]
                    if manifest is not None
                    else None
                )
                recipe = self._mock_processor.run_stages_and_generate_recipe(
                    on_stage=_on_stage,
                    video_path=local_video_path,
                    extracted_frame_timestamps=extracted_ts,
                    skip_extraction_stages=manifest is not None,
                )

            # 5. Persist validated recipe and transition job to completed atomically
            persisted = self._recipe_repo.save_and_complete_job(
                video_id=video.video_id,
                job_id=job.job_id,
                recipe=recipe,
                worker_id=worker_id,
            )
            log_worker_event(
                logger,
                logging.INFO,
                "job_completed",
                worker_id=worker_id,
                job_id=job.job_id,
                video_id=video.video_id,
                recipe_id=persisted.recipe_id,
                attempt=job.attempt_count,
            )
            return PipelineExecutionResult(
                job_id=job.job_id,
                video_id=video.video_id,
                outcome="completed",
                attempt_count=job.attempt_count,
                recipe_id=persisted.recipe_id,
                manifest=manifest,
            )

        except _JobLeaseLostError:
            log_worker_event(
                logger,
                logging.WARNING,
                "job_lease_lost",
                worker_id=worker_id,
                job_id=job.job_id,
                video_id=job.video_id,
                stage=current_stage.value,
                attempt=job.attempt_count,
            )
            return PipelineExecutionResult(
                job_id=job.job_id,
                video_id=job.video_id,
                outcome="lease_lost",
                attempt_count=job.attempt_count,
            )

        except (
            PermanentProcessingError,
            ValidationError,
            InvalidVideoFormatError,
            VideoNotFoundError,
        ) as exc:
            if isinstance(exc, PermanentProcessingError):
                safe_message = exc.public_message
                error_code = exc.error_code
            elif isinstance(exc, ValidationError):
                safe_message = "Generated recipe failed schema validation."
                error_code = "RECIPE_VALIDATION_ERROR"
            else:
                safe_message = exc.message
                error_code = exc.code

            self._job_repo.mark_failed(
                job.job_id,
                error_message=safe_message,
                error_code=error_code,
                stage=current_stage,
                worker_id=worker_id,
            )
            log_worker_event(
                logger,
                logging.ERROR,
                "job_failed_permanent",
                worker_id=worker_id,
                job_id=job.job_id,
                video_id=job.video_id,
                stage=current_stage.value,
                attempt=job.attempt_count,
                error_code=error_code,
            )
            return PipelineExecutionResult(
                job_id=job.job_id,
                video_id=job.video_id,
                outcome="failed",
                attempt_count=job.attempt_count,
                error_code=error_code,
            )

        except Exception as exc:
            if isinstance(exc, RecoverableProcessingError):
                safe_message = exc.public_message
                error_code = exc.error_code
            else:
                safe_message = "Video processing failed."
                error_code = "TRANSIENT_PROCESSING_ERROR"

            logger.exception(
                "Processing attempt %s/%s failed for job_id=%s",
                job.attempt_count,
                self._max_attempts,
                job.job_id,
            )

            if job.attempt_count < self._max_attempts:
                self._job_repo.requeue_for_retry(
                    job.job_id,
                    worker_id=worker_id,
                    error_code=error_code,
                )
                log_worker_event(
                    logger,
                    logging.WARNING,
                    "job_retry_scheduled",
                    worker_id=worker_id,
                    job_id=job.job_id,
                    video_id=job.video_id,
                    stage=current_stage.value,
                    attempt=job.attempt_count,
                    max_attempts=self._max_attempts,
                    error_code=error_code,
                )
                return PipelineExecutionResult(
                    job_id=job.job_id,
                    video_id=job.video_id,
                    outcome="requeued",
                    attempt_count=job.attempt_count,
                    error_code=error_code,
                )

            self._job_repo.mark_failed(
                job.job_id,
                error_message=safe_message,
                error_code=error_code,
                stage=current_stage,
                worker_id=worker_id,
            )
            log_worker_event(
                logger,
                logging.ERROR,
                "job_failed_max_attempts",
                worker_id=worker_id,
                job_id=job.job_id,
                video_id=job.video_id,
                stage=current_stage.value,
                attempt=job.attempt_count,
                max_attempts=self._max_attempts,
                error_code=error_code,
            )
            return PipelineExecutionResult(
                job_id=job.job_id,
                video_id=job.video_id,
                outcome="failed",
                attempt_count=job.attempt_count,
                error_code=error_code,
            )
