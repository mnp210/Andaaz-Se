"""Select the VisualAnalysisService implementation from application settings."""

from app.config import Settings
from app.services.ollama_ai import OllamaVisualAnalysisService
from app.services.visual_analysis import (
    AWSBedrockVisualAnalysisService,
    MockVisualAnalysisService,
    VisualAnalysisService,
)


def build_visual_analysis_service(settings: Settings) -> VisualAnalysisService:
    """Return MockVisualAnalysisService, OllamaVisualAnalysisService, or AWSBedrockVisualAnalysisService.

    'mock' never touches AWS or local Ollama and requires no credentials.
    'ollama' runs local offline vision inference against OLLAMA_BASE_URL.
    'aws_bedrock' requires an explicit BEDROCK_MODEL_ID (never hardcoded; see D-008)
    and creates the bedrock-runtime client lazily via boto3's default credential chain.
    """
    if settings.VISUAL_ANALYSIS_PROVIDER == "ollama":
        if not settings.OLLAMA_VISION_MODEL.strip():
            raise ValueError(
                "OLLAMA_VISION_MODEL must be set when VISUAL_ANALYSIS_PROVIDER=ollama."
            )
        return OllamaVisualAnalysisService(
            base_url=settings.OLLAMA_BASE_URL,
            model_id=settings.OLLAMA_VISION_MODEL.strip(),
            max_frames_per_request=settings.OLLAMA_MAX_FRAMES_PER_REQUEST,
            max_image_bytes=settings.OLLAMA_MAX_IMAGE_BYTES,
            timeout_seconds=settings.OLLAMA_TIMEOUT_SECONDS,
            max_retries=settings.OLLAMA_MAX_RETRIES,
            keep_alive=settings.OLLAMA_KEEP_ALIVE,
            num_ctx=settings.OLLAMA_NUM_CTX,
        )

    if settings.VISUAL_ANALYSIS_PROVIDER == "aws_bedrock":
        if not settings.BEDROCK_MODEL_ID.strip():
            raise ValueError(
                "BEDROCK_MODEL_ID must be set when VISUAL_ANALYSIS_PROVIDER=aws_bedrock."
            )
        return AWSBedrockVisualAnalysisService(
            model_id=settings.BEDROCK_MODEL_ID.strip(),
            region=settings.AWS_REGION,
            max_frames_per_request=settings.BEDROCK_MAX_FRAMES_PER_REQUEST,
            max_image_bytes=settings.BEDROCK_MAX_IMAGE_BYTES,
            max_retries=settings.BEDROCK_MAX_RETRIES,
            timeout_seconds=settings.BEDROCK_TIMEOUT_SECONDS,
        )

    return MockVisualAnalysisService()
