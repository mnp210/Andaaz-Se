"""Domain service for retrieving validated public recipes with dynamically signed asset URLs."""

import logging

from app.errors import RecipeNotFoundError, StorageError
from app.repositories.recipe_repository import RecipeRepository
from app.repositories.video_repository import VideoRecord, VideoRepository
from app.schemas.recipe import (
    EvidenceFrame,
    PersistedRecipe,
    RecipeResponse,
    RecipeStep,
)
from app.services.storage import VideoStorage
from app.services.storage_keys import InvalidStorageKeyError, frame_id_for_timestamp, frame_key

logger = logging.getLogger(__name__)

EVIDENCE_FRAMES_UNAVAILABLE_WARNING = (
    "EVIDENCE_FRAMES_UNAVAILABLE: Visual evidence frame timestamps are preserved internally, "
    "but public image URLs are unavailable in the current storage mode."
)


class RecipeService:
    """Retrieves persisted recipes and builds public RecipeResponse payloads with usable URLs.

    Persisted recipe JSON in SQLite stores PersistedEvidenceFrame(timestamp, image_url=None)
    and video_url=None (D-018). Public API responses only include EvidenceFrame entries with
    genuine, non-empty URLs — never fabricating fake URLs or returning image_url=null.
    """

    def __init__(
        self,
        *,
        recipe_repo: RecipeRepository,
        video_repo: VideoRepository | None = None,
        storage: VideoStorage | None = None,
        presigned_expires_seconds: int = 900,
    ) -> None:
        self._recipe_repo = recipe_repo
        self._video_repo = video_repo
        self._storage = storage
        self._expires = presigned_expires_seconds

    def get_recipe(
        self,
        recipe_id: str,
        *,
        local_media_base_url: str | None = None,
    ) -> RecipeResponse:
        """Return a schema-validated public recipe or raise RecipeNotFoundError."""
        record = self._recipe_repo.get_record_by_id(recipe_id)
        if record is None:
            raise RecipeNotFoundError()

        persisted = PersistedRecipe.model_validate(record.recipe.model_dump(mode="python"))

        video: VideoRecord | None = None
        use_local_media = (
            self._storage is not None
            and self._video_repo is not None
            and self._storage.backend_name == "local"
            and bool(local_media_base_url)
        )
        can_sign = (
            self._storage is not None
            and self._video_repo is not None
            and self._storage.supports_presigned_urls
        )
        if can_sign or use_local_media:
            assert self._video_repo is not None and self._storage is not None
            candidate = self._video_repo.get_by_id(record.video_id)
            if candidate is not None and candidate.storage_backend == self._storage.backend_name:
                video = candidate

        return self._to_public_response(
            persisted,
            video,
            local_media_base_url=local_media_base_url.rstrip("/") if local_media_base_url else None,
        )

    def _asset_url(
        self,
        storage_key: str,
        *,
        local_url: str | None = None,
    ) -> str | None:
        """Return a real presigned URL (S3) or validated local media API URL when the asset exists."""
        assert self._storage is not None
        try:
            if not self._storage.exists(storage_key):
                return None
            if self._storage.backend_name == "local":
                return local_url
            url = self._storage.generate_presigned_url(storage_key, expires_in=self._expires)
            return url.strip() if isinstance(url, str) and url.strip() else None
        except StorageError:
            return None

    def _to_public_response(
        self,
        persisted: PersistedRecipe,
        video: VideoRecord | None,
        *,
        local_media_base_url: str | None = None,
    ) -> RecipeResponse:
        video_local_url = (
            f"{local_media_base_url}/media/videos/{video.video_id}/video"
            if video is not None and local_media_base_url
            else None
        )
        video_url = (
            self._asset_url(video.storage_key, local_url=video_local_url)
            if video is not None
            else None
        )

        public_steps: list[RecipeStep] = []
        omitted_any_frame = False

        for step in persisted.steps:
            public_frames: list[EvidenceFrame] = []
            for frame in step.evidence_frames:
                url: str | None = None
                if video is not None:
                    frame_id = frame_id_for_timestamp(frame.timestamp)
                    try:
                        key = frame_key(video.video_id, frame_id)
                    except InvalidStorageKeyError:
                        key = None
                    if key is not None:
                        frame_local_url = (
                            f"{local_media_base_url}/media/videos/{video.video_id}/frames/{frame_id}.jpg"
                            if local_media_base_url
                            else None
                        )
                        url = self._asset_url(key, local_url=frame_local_url)

                if url is not None:
                    public_frames.append(EvidenceFrame(timestamp=frame.timestamp, image_url=url))
                else:
                    omitted_any_frame = True

            public_steps.append(
                RecipeStep(
                    step_number=step.step_number,
                    start_time=step.start_time,
                    end_time=step.end_time,
                    original_speech=step.original_speech,
                    instruction=step.instruction,
                    visual_cue=step.visual_cue,
                    quantity_status=step.quantity_status,
                    speech_confidence=step.speech_confidence,
                    visual_confidence=step.visual_confidence,
                    alignment_confidence=step.alignment_confidence,
                    evidence_frames=public_frames,
                )
            )

        warnings = list(persisted.warnings)
        if omitted_any_frame and EVIDENCE_FRAMES_UNAVAILABLE_WARNING not in warnings:
            warnings.append(EVIDENCE_FRAMES_UNAVAILABLE_WARNING)

        return RecipeResponse(
            recipe_id=persisted.recipe_id,
            title=persisted.title,
            language=persisted.language,
            summary=persisted.summary,
            video_url=video_url,
            ingredients=list(persisted.ingredients),
            steps=public_steps,
            warnings=warnings,
        )
