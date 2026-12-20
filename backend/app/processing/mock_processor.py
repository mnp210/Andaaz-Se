"""Deterministic local mock pipeline for PIPELINE_MODE=mock."""

from collections.abc import Callable
import logging
from pathlib import Path

from app.ids import generate_recipe_id
from app.repositories.job_repository import JobRepository
from app.repositories.recipe_repository import RecipeRepository
from app.repositories.video_repository import VideoRepository
from app.schemas.job import JobStage, JobStatus
from app.schemas.recipe import (
    Ingredient,
    PersistedEvidenceFrame,
    PersistedRecipe,
    PersistedRecipeStep,
)

logger = logging.getLogger(__name__)

StageCallback = Callable[[JobStage, int], None]

MOCK_PIPELINE_STAGES: tuple[tuple[JobStage, int], ...] = (
    (JobStage.TRANSCRIBING, 15),
    (JobStage.EXTRACTING_FRAMES, 35),
    (JobStage.VISUAL_ANALYSIS, 60),
    (JobStage.ALIGNING, 75),
    (JobStage.GENERATING_RECIPE, 90),
    (JobStage.VALIDATING, 95),
)


def build_mock_recipe(
    *,
    recipe_id: str,
    extracted_frame_timestamps: list[float] | None = None,
) -> PersistedRecipe:
    """Build a schema-validated mock recipe fixture without fabricated AI confidence or quantities."""
    default_ts = [12.0, 34.0, 68.5]
    if extracted_frame_timestamps:
        chosen_ts = [
            extracted_frame_timestamps[min(i, len(extracted_frame_timestamps) - 1)]
            for i in range(3)
        ]
    else:
        chosen_ts = default_ts

    return PersistedRecipe(
        recipe_id=recipe_id,
        title="Homestyle Jeera Aloo (Mock Demo Fixture)",
        language="hi-IN",
        summary=(
            "Deterministic mock recipe fixture for local API integration in PIPELINE_MODE=mock. "
            "No AI speech transcription, frame extraction, or multimodal analysis was executed."
        ),
        video_url=None,
        ingredients=[
            Ingredient(
                name="Boiled potatoes (uble hue aloo)",
                quantity=4.0,
                unit="medium",
                quantity_status="spoken",
                confidence=None,
            ),
            Ingredient(
                name="Ghee",
                quantity=2.0,
                unit="tbsp",
                quantity_status="spoken",
                confidence=None,
            ),
            Ingredient(
                name="Cumin seeds (jeera)",
                quantity=1.0,
                unit="tsp",
                quantity_status="spoken",
                confidence=None,
            ),
            Ingredient(
                name="Turmeric powder (haldi)",
                quantity=None,
                unit=None,
                quantity_status="not_observable",
                confidence=None,
            ),
            Ingredient(
                name="Salt (namak)",
                quantity=None,
                unit=None,
                quantity_status="not_observable",
                confidence=None,
            ),
            Ingredient(
                name="Fresh coriander leaves (hara dhaniya)",
                quantity=None,
                unit=None,
                quantity_status="not_observable",
                confidence=None,
            ),
        ],
        steps=[
            PersistedRecipeStep(
                step_number=1,
                start_time=0.0,
                end_time=18.5,
                original_speech=(
                    "Kadhai mein do bade chammach ghee garam karo aur ek chota chammach jeera chatakne do."
                ),
                instruction=(
                    "Heat 2 tbsp of ghee in a kadhai and let 1 tsp of cumin seeds crackle."
                ),
                visual_cue="Mock fixture cue: cumin seeds tempering in warm ghee.",
                quantity_status="spoken",
                speech_confidence=None,
                visual_confidence=None,
                alignment_confidence=None,
                evidence_frames=[
                    PersistedEvidenceFrame(timestamp=chosen_ts[0], image_url=None),
                ],
            ),
            PersistedRecipeStep(
                step_number=2,
                start_time=18.5,
                end_time=46.0,
                original_speech=(
                    "Ab thodi si haldi aur char uble hue aloo kaat ke daalo, namak swaad anusaar."
                ),
                instruction=(
                    "Add turmeric powder by estimate, fold in 4 cubed boiled potatoes, and season with salt to taste."
                ),
                visual_cue="Mock fixture cue: cubed potatoes tossed until evenly yellow.",
                quantity_status="not_observable",
                speech_confidence=None,
                visual_confidence=None,
                alignment_confidence=None,
                evidence_frames=[
                    PersistedEvidenceFrame(timestamp=chosen_ts[1], image_url=None),
                ],
            ),
            PersistedRecipeStep(
                step_number=3,
                start_time=46.0,
                end_time=75.0,
                original_speech=(
                    "Dheemi aanch par paanch minute bhuno aur upar se andaaz se hara dhaniya daal do."
                ),
                instruction=(
                    "Roast gently on low heat for 5 minutes until lightly crisp, then finish with fresh coriander leaves."
                ),
                visual_cue="Mock fixture cue: golden potatoes garnished with chopped coriander.",
                quantity_status="not_observable",
                speech_confidence=None,
                visual_confidence=None,
                alignment_confidence=None,
                evidence_frames=[
                    PersistedEvidenceFrame(timestamp=chosen_ts[2], image_url=None),
                ],
            ),
        ],
        warnings=[
            (
                "MOCK_MODE_NOTICE: Generated by the local mock pipeline for frontend integration; "
                "this output does not represent real AI analysis of the uploaded video."
            ),
            (
                "QUANTITY_NOTICE (andaaz_se_unquantified): Ingredient 'Turmeric powder (haldi)' "
                "quantity is expressed by estimate ('andaaz se' / 'thoda'); amount left null."
            ),
            (
                "QUANTITY_NOTICE (swaad_anusaar_unquantified): Ingredient 'Salt (namak)' "
                "quantity is expressed to taste ('swaad anusaar'); amount left null."
            ),
            (
                "QUANTITY_NOTICE (andaaz_se_unquantified): Ingredient 'Fresh coriander leaves (hara dhaniya)' "
                "quantity is expressed by estimate ('andaaz se' / 'thoda'); amount left null."
            ),
            (
                "QUANTITY_NOTICE (andaaz_se_unquantified): Step 2 and Step 3 include unquantified "
                "estimates ('andaaz se' / 'swaad anusaar'); confidence fields are null in mock mode."
            ),
        ],
    )


class MockRecipeProcessor:
    """Executes the local mock processing stages and builds a validated recipe fixture."""

    def __init__(
        self,
        *,
        video_repo: VideoRepository,
        job_repo: JobRepository,
        recipe_repo: RecipeRepository,
    ) -> None:
        self._video_repo = video_repo
        self._job_repo = job_repo
        self._recipe_repo = recipe_repo

    def run_stages_and_generate_recipe(
        self,
        *,
        on_stage: StageCallback | None = None,
        video_path: Path | None = None,
        extracted_frame_timestamps: list[float] | None = None,
        skip_extraction_stages: bool = False,
    ) -> PersistedRecipe:
        """Advance through mock stages via callback without holding DB transactions open.

        video_path is the local file prepared by the worker (regardless of the storage
        backend). The mock pipeline does not read it; real pipelines will.
        """
        if video_path is not None:
            logger.debug("Mock pipeline received a local video file.")
        for stage, progress in MOCK_PIPELINE_STAGES:
            if skip_extraction_stages and stage in (
                JobStage.TRANSCRIBING,
                JobStage.EXTRACTING_FRAMES,
            ):
                continue
            if on_stage is not None:
                on_stage(stage, progress)
        return build_mock_recipe(
            recipe_id=generate_recipe_id(),
            extracted_frame_timestamps=extracted_frame_timestamps,
        )

    def process_job(self, job_id: str) -> None:
        """Direct helper to advance a job through mock stages and persist the resulting recipe."""
        job = self._job_repo.get_by_id(job_id)
        if job is None:
            logger.warning("Mock processor invoked for non-existent job_id=%s", job_id)
            return
        if job.status in (JobStatus.COMPLETED, JobStatus.FAILED):
            return

        current_stage = job.stage
        try:
            video = self._video_repo.get_by_id(job.video_id)
            if video is None:
                self._job_repo.mark_failed(
                    job_id,
                    error_message="Associated video record could not be found.",
                    error_code="VIDEO_NOT_FOUND",
                    stage=current_stage,
                )
                return

            def _update_stage(stage: JobStage, progress: int) -> None:
                nonlocal current_stage
                current_stage = stage
                self._job_repo.update_state(
                    job_id,
                    status=JobStatus.PROCESSING,
                    stage=stage,
                    progress=progress,
                )

            recipe = self.run_stages_and_generate_recipe(on_stage=_update_stage)
            self._recipe_repo.save_and_complete_job(
                video_id=video.video_id,
                job_id=job_id,
                recipe=recipe,
            )
        except Exception:
            logger.exception("Mock processing failed for job_id=%s", job_id)
            try:
                self._job_repo.mark_failed(
                    job_id,
                    error_message="Video processing failed.",
                    stage=current_stage,
                )
            except Exception:
                logger.exception("Failed to record failed job state for job_id=%s", job_id)
