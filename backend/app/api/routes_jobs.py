"""Processing job status retrieval endpoint."""

from typing import Annotated

from fastapi import APIRouter, Depends

from app.dependencies import get_job_service
from app.schemas.common import ErrorResponse
from app.schemas.job import JobStatusResponse
from app.services.job_service import JobService

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get(
    "/{job_id}",
    response_model=JobStatusResponse,
    responses={
        404: {"model": ErrorResponse, "description": "Job not found."},
        500: {"model": ErrorResponse, "description": "Database error."},
    },
)
async def get_job_status(
    job_id: str,
    job_service: Annotated[JobService, Depends(get_job_service)],
) -> JobStatusResponse:
    """Return current processing status, stage, and progress for a job."""
    return job_service.get_job(job_id)
