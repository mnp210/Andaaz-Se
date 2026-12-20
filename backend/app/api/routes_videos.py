"""Video upload and processing trigger endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, File, UploadFile, status

from app.dependencies import get_job_service, get_video_service
from app.schemas.common import ErrorResponse
from app.schemas.job import ProcessVideoResponse
from app.schemas.video import VideoUploadResponse
from app.services.job_service import JobService
from app.services.video_service import VideoService

router = APIRouter(prefix="/videos", tags=["videos"])


@router.post(
    "",
    response_model=VideoUploadResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        413: {"model": ErrorResponse, "description": "Uploaded video exceeds MAX_VIDEO_MB."},
        415: {"model": ErrorResponse, "description": "Unsupported or invalid video format."},
        500: {"model": ErrorResponse, "description": "Storage or database error."},
        503: {"model": ErrorResponse, "description": "Storage service temporarily unavailable."},
    },
)
async def upload_video(
    file: Annotated[
        UploadFile,
        File(..., description="Cooking video file (multipart field must be 'file')."),
    ],
    video_service: Annotated[VideoService, Depends(get_video_service)],
) -> VideoUploadResponse:
    """Accept a multipart video upload, stream it to storage, and persist metadata."""
    return await video_service.upload_video(file)


@router.post(
    "/{video_id}/process",
    response_model=ProcessVideoResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        404: {"model": ErrorResponse, "description": "Video not found."},
        500: {"model": ErrorResponse, "description": "Database or processing error."},
    },
)
async def process_video(
    video_id: str,
    job_service: Annotated[JobService, Depends(get_job_service)],
) -> ProcessVideoResponse:
    """Enqueue or return an existing processing job for an uploaded video."""
    return job_service.start_processing(video_id=video_id)
