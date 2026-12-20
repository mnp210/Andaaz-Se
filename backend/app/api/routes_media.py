"""Safe, read-only local media endpoints for persisted cooking videos and extracted evidence frames."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse

from app.dependencies import ServiceContainer, get_container
from app.errors import StorageObjectNotFoundError
from app.services.storage_keys import InvalidStorageKeyError, frame_key, validate_identifier

router = APIRouter(prefix="/media/videos", tags=["media"])


def _require_local_storage(container: ServiceContainer) -> None:
    if container.storage.backend_name != "local":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Local media serving is disabled in the active storage backend.",
        )


@router.get(
    "/{video_id}/frames/{frame_id}.jpg",
    responses={
        200: {"content": {"image/jpeg": {}}, "description": "Extracted evidence frame JPEG."},
        404: {"description": "Frame not found or unavailable in active storage mode."},
    },
)
async def get_evidence_frame(
    video_id: str,
    frame_id: str,
    container: Annotated[ServiceContainer, Depends(get_container)],
) -> FileResponse:
    """Serve a validated extracted evidence frame JPEG from local storage without exposing disk paths."""
    _require_local_storage(container)
    try:
        key = frame_key(video_id, frame_id)
    except InvalidStorageKeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Evidence frame not found.",
        ) from exc

    try:
        with container.storage.local_copy(key) as frame_path:
            if not frame_path.is_file():
                raise StorageObjectNotFoundError()
            return FileResponse(
                path=frame_path,
                media_type="image/jpeg",
                headers={
                    "X-Content-Type-Options": "nosniff",
                    "Cache-Control": "private, max-age=3600",
                },
            )
    except (StorageObjectNotFoundError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Evidence frame not found.",
        ) from exc


@router.get(
    "/{video_id}/video",
    responses={
        200: {"description": "Original uploaded cooking video stream."},
        206: {"description": "Partial byte range video stream."},
        404: {"description": "Video not found or unavailable in active storage mode."},
    },
)
async def get_original_video(
    video_id: str,
    container: Annotated[ServiceContainer, Depends(get_container)],
) -> FileResponse:
    """Serve an uploaded video by video_id from local storage with Range-request support."""
    _require_local_storage(container)
    try:
        valid_video_id = validate_identifier(video_id, label="video id")
    except InvalidStorageKeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Video not found.",
        ) from exc

    record = container.video_repo.get_by_id(valid_video_id)
    if record is None or record.storage_backend != "local":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Video not found.",
        )

    try:
        with container.storage.local_copy(record.storage_key) as video_path:
            if not video_path.is_file():
                raise StorageObjectNotFoundError()
            return FileResponse(
                path=video_path,
                media_type=record.content_type or "video/mp4",
                headers={
                    "X-Content-Type-Options": "nosniff",
                    "Cache-Control": "private, max-age=3600",
                },
            )
    except (StorageObjectNotFoundError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Video not found.",
        ) from exc
