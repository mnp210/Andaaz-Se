"""Application configuration powered by pydantic-settings."""

from functools import lru_cache
import json
from pathlib import Path
from typing import Annotated, Any

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_BACKEND_ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


class Settings(BaseSettings):
    """Environment-based application settings."""

    APP_ENV: str = "development"
    APP_NAME: str = "Andaaz Se API"
    APP_VERSION: str = "0.1.0"
    API_V1_PREFIX: str = "/api/v1"

    AWS_REGION: str = "ap-south-1"
    S3_BUCKET: str = ""
    S3_SSE: str = "AES256"
    S3_KMS_KEY_ID: str = ""
    PRESIGNED_URL_EXPIRES_SECONDS: Annotated[int, Field(ge=1, le=3600)] = 900
    STORAGE_BACKEND: str = "local"
    VISUAL_ANALYSIS_PROVIDER: str = "mock"
    BEDROCK_MODEL_ID: str = ""
    BEDROCK_MAX_FRAMES_PER_REQUEST: Annotated[int, Field(ge=1, le=20)] = 8
    BEDROCK_MAX_IMAGE_BYTES: Annotated[int, Field(ge=1024, le=10_000_000)] = 3_500_000
    BEDROCK_MAX_RETRIES: Annotated[int, Field(ge=1, le=10)] = 3
    BEDROCK_TIMEOUT_SECONDS: Annotated[int, Field(ge=5, le=300)] = 60
    RECIPE_GENERATION_PROVIDER: str = "mock"
    BEDROCK_RECIPE_MODEL_ID: str = ""
    BEDROCK_RECIPE_USE_JSON_SCHEMA: bool = False
    BEDROCK_RECIPE_MAX_OUTPUT_TOKENS: Annotated[int, Field(ge=256, le=8192)] = 4096
    BEDROCK_RECIPE_MAX_INPUT_CHARS: Annotated[int, Field(ge=2000, le=200_000)] = 48_000
    ALIGNMENT_PROXIMITY_WINDOW_SECONDS: Annotated[float, Field(ge=0.0, le=60.0)] = 5.0
    ALIGNMENT_TEMPORAL_WEIGHT: Annotated[float, Field(ge=0.0, le=1.0)] = 0.70
    ALIGNMENT_SEMANTIC_WEIGHT: Annotated[float, Field(ge=0.0, le=1.0)] = 0.30
    ALIGNMENT_MIN_SCORE: Annotated[float, Field(ge=0.0, le=1.0)] = 0.20
    ALIGNMENT_UNCERTAINTY_THRESHOLD: Annotated[float, Field(ge=0.0, le=1.0)] = 0.55
    ALIGNMENT_MAX_MATCHES_PER_SEGMENT: Annotated[int, Field(ge=1, le=10)] = 3
    TRANSCRIBE_LANGUAGE_CODE: str = "hi-IN"
    TRANSCRIPTION_PROVIDER: str = "mock"
    TRANSCRIBE_POLL_INTERVAL_SECONDS: Annotated[float, Field(gt=0.0, le=60.0)] = 5.0
    TRANSCRIBE_MAX_WAIT_SECONDS: Annotated[int, Field(ge=1, le=3600)] = 300
    TRANSCRIBE_JOB_NAME_PREFIX: str = "andaaz-se"
    TRANSCRIBE_MAX_RETRIES: Annotated[int, Field(ge=1, le=10)] = 3

    # Stage 2 Local-First AI Providers (zero cost, offline)
    LOCAL_WHISPER_MODEL: str = "small"
    LOCAL_WHISPER_DEVICE: str = "auto"
    LOCAL_WHISPER_COMPUTE_TYPE: str = "int8"
    LOCAL_WHISPER_DOWNLOAD_ROOT: str = ""
    LOCAL_WHISPER_LOCAL_FILES_ONLY: bool = False

    OLLAMA_BASE_URL: str = "http://localhost:11434"
    OLLAMA_VISION_MODEL: str = "qwen2.5vl:3b"
    OLLAMA_TEXT_MODEL: str = "qwen3:4b-instruct"
    OLLAMA_MAX_FRAMES_PER_REQUEST: Annotated[int, Field(ge=1, le=16)] = 4
    OLLAMA_MAX_IMAGE_BYTES: Annotated[int, Field(ge=1024, le=10_000_000)] = 3_500_000
    OLLAMA_TIMEOUT_SECONDS: Annotated[int, Field(ge=5, le=600)] = 480
    OLLAMA_MAX_RETRIES: Annotated[int, Field(ge=1, le=5)] = 2
    OLLAMA_KEEP_ALIVE: str = "0s"
    OLLAMA_NUM_CTX: Annotated[int, Field(ge=2048, le=32768)] = 8192

    # Explicit Cloud & Paid AI Policy Guardrails (all disabled by default)
    CLOUD_AI_ENABLED: bool = False
    PAID_AI_ENABLED: bool = False
    ALLOW_CLOUD_FALLBACK: bool = False

    MAX_VIDEO_MB: int = 200
    MAX_VIDEO_SECONDS: int = 600
    MEDIA_DIR: str = "./media"
    DATABASE_URL: str = "sqlite:///./andaaz_se.db"
    CORS_ORIGINS: Annotated[list[str], NoDecode] = ["http://localhost:3000"]
    PIPELINE_MODE: str = "mock"
    ORCHESTRATION_PROVIDER: str = "strands"

    WORKER_POLL_INTERVAL: Annotated[float, Field(gt=0.0)] = 1.0
    WORKER_MAX_ATTEMPTS: Annotated[int, Field(ge=1)] = 3
    WORKER_HEARTBEAT_INTERVAL: Annotated[float, Field(gt=0.0)] = 5.0
    WORKER_TEMP_DIR: str = ""

    # FFmpeg / ffprobe media extraction
    MEDIA_EXTRACTION_ENABLED: bool = False
    FFMPEG_PATH: str = "ffmpeg"
    FFPROBE_PATH: str = "ffprobe"
    FFPROBE_TIMEOUT_SECONDS: Annotated[int, Field(ge=1, le=300)] = 30
    FFMPEG_TIMEOUT_SECONDS: Annotated[int, Field(ge=5, le=1800)] = 300
    AUDIO_SAMPLE_RATE: Annotated[int, Field(ge=8000, le=48000)] = 16000
    AUDIO_CHANNELS: Annotated[int, Field(ge=1, le=2)] = 1
    REQUIRE_AUDIO_STREAM: bool = False
    FRAME_SAMPLE_INTERVAL_SECONDS: Annotated[float, Field(gt=0.0, le=60.0)] = 2.0
    MAX_EXTRACTED_FRAMES: Annotated[int, Field(ge=1, le=300)] = 60
    FRAME_MAX_DIMENSION: Annotated[int, Field(ge=128, le=3840)] = 1280
    FRAME_JPEG_QUALITY: Annotated[int, Field(ge=2, le=31)] = 3

    model_config = SettingsConfigDict(
        env_file=_BACKEND_ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @field_validator("STORAGE_BACKEND", mode="before")
    @classmethod
    def validate_storage_backend(cls, value: Any) -> str:
        """Only 'local' and 's3' storage backends are supported."""
        normalized = str(value).strip().lower()
        if normalized not in {"local", "s3"}:
            raise ValueError("STORAGE_BACKEND must be 'local' or 's3'.")
        return normalized

    @field_validator("TRANSCRIPTION_PROVIDER", mode="before")
    @classmethod
    def validate_transcription_provider(cls, value: Any) -> str:
        """Only 'mock', 'local_whisper', and 'aws_transcribe' transcription providers are supported."""
        normalized = str(value).strip().lower()
        if normalized not in {"mock", "local_whisper", "aws_transcribe"}:
            raise ValueError(
                "TRANSCRIPTION_PROVIDER must be 'mock', 'local_whisper', or 'aws_transcribe'."
            )
        return normalized

    @field_validator("VISUAL_ANALYSIS_PROVIDER", mode="before")
    @classmethod
    def validate_visual_analysis_provider(cls, value: Any) -> str:
        """Only 'mock', 'ollama', and 'aws_bedrock' visual analysis providers are supported."""
        normalized = str(value).strip().lower()
        if normalized not in {"mock", "ollama", "aws_bedrock"}:
            raise ValueError(
                "VISUAL_ANALYSIS_PROVIDER must be 'mock', 'ollama', or 'aws_bedrock'."
            )
        return normalized

    @field_validator("RECIPE_GENERATION_PROVIDER", mode="before")
    @classmethod
    def validate_recipe_generation_provider(cls, value: Any) -> str:
        """Only 'mock', 'ollama', and 'aws_bedrock' recipe generation providers are supported."""
        normalized = str(value).strip().lower()
        if normalized not in {"mock", "ollama", "aws_bedrock"}:
            raise ValueError(
                "RECIPE_GENERATION_PROVIDER must be 'mock', 'ollama', or 'aws_bedrock'."
            )
        return normalized

    @field_validator("ORCHESTRATION_PROVIDER", mode="before")
    @classmethod
    def validate_orchestration_provider(cls, value: Any) -> str:
        """Only 'strands' and 'direct' orchestration providers are supported."""
        normalized = str(value).strip().lower()
        if normalized not in {"strands", "direct"}:
            raise ValueError("ORCHESTRATION_PROVIDER must be 'strands' or 'direct'.")
        return normalized

    @field_validator("LOCAL_WHISPER_DEVICE", mode="before")
    @classmethod
    def validate_local_whisper_device(cls, value: Any) -> str:
        """Only 'auto', 'cpu', and 'cuda' devices are supported for faster-whisper."""
        normalized = str(value).strip().lower()
        if normalized not in {"auto", "cpu", "cuda"}:
            raise ValueError("LOCAL_WHISPER_DEVICE must be 'auto', 'cpu', or 'cuda'.")
        return normalized

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: Any) -> list[str]:
        """Accept either a JSON array or a comma-separated string of origins."""
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return []
            if stripped.startswith("["):
                parsed = json.loads(stripped)
                if isinstance(parsed, list):
                    return [str(item).strip() for item in parsed if str(item).strip()]
            return [origin.strip() for origin in stripped.split(",") if origin.strip()]
        raise ValueError("CORS_ORIGINS must be a list or comma-separated string.")


_CLOUD_TRANSCRIPTION_PROVIDERS = frozenset({"aws_transcribe"})
_CLOUD_VISUAL_PROVIDERS = frozenset({"aws_bedrock"})
_CLOUD_RECIPE_PROVIDERS = frozenset({"aws_bedrock"})


def validate_ai_provider_policy(settings: Settings) -> None:
    """Enforce zero-cost local-first policy: block cloud/paid providers unless explicitly approved."""
    if settings.ALLOW_CLOUD_FALLBACK and not settings.CLOUD_AI_ENABLED:
        raise ValueError(
            "ALLOW_CLOUD_FALLBACK=true is prohibited while CLOUD_AI_ENABLED=false."
        )

    active_cloud: list[str] = []
    if settings.TRANSCRIPTION_PROVIDER in _CLOUD_TRANSCRIPTION_PROVIDERS:
        active_cloud.append(f"TRANSCRIPTION_PROVIDER={settings.TRANSCRIPTION_PROVIDER}")
    if settings.VISUAL_ANALYSIS_PROVIDER in _CLOUD_VISUAL_PROVIDERS:
        active_cloud.append(f"VISUAL_ANALYSIS_PROVIDER={settings.VISUAL_ANALYSIS_PROVIDER}")
    if settings.RECIPE_GENERATION_PROVIDER in _CLOUD_RECIPE_PROVIDERS:
        active_cloud.append(f"RECIPE_GENERATION_PROVIDER={settings.RECIPE_GENERATION_PROVIDER}")

    if active_cloud and (not settings.CLOUD_AI_ENABLED or not settings.PAID_AI_ENABLED):
        joined = ", ".join(active_cloud)
        raise ValueError(
            f"Cloud/paid AI provider configuration ({joined}) is blocked by policy. "
            "Set both CLOUD_AI_ENABLED=true and PAID_AI_ENABLED=true only after explicit owner approval."
        )


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
