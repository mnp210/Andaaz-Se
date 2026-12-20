"""Select the RecipeGenerationService implementation from application settings."""

from app.config import Settings
from app.services.ollama_ai import OllamaRecipeGenerationService
from app.services.recipe_generation import (
    BedrockRecipeGenerationService,
    MockRecipeGenerationService,
    RecipeGenerationService,
)


def build_recipe_generation_service(settings: Settings) -> RecipeGenerationService:
    """Return MockRecipeGenerationService, OllamaRecipeGenerationService, or BedrockRecipeGenerationService.

    'mock' (default) runs completely offline without AWS or local LLM weights.
    'ollama' runs local offline text inference against OLLAMA_BASE_URL.
    'aws_bedrock' requires an explicit BEDROCK_RECIPE_MODEL_ID or BEDROCK_MODEL_ID
    (never hardcoded; see D-008) and creates the bedrock-runtime client lazily.
    """
    if settings.RECIPE_GENERATION_PROVIDER == "ollama":
        if not settings.OLLAMA_TEXT_MODEL.strip():
            raise ValueError(
                "OLLAMA_TEXT_MODEL must be set when RECIPE_GENERATION_PROVIDER=ollama."
            )
        return OllamaRecipeGenerationService(
            base_url=settings.OLLAMA_BASE_URL,
            model_id=settings.OLLAMA_TEXT_MODEL.strip(),
            max_input_chars=settings.BEDROCK_RECIPE_MAX_INPUT_CHARS,
            timeout_seconds=settings.OLLAMA_TIMEOUT_SECONDS,
            max_retries=settings.OLLAMA_MAX_RETRIES,
            keep_alive=settings.OLLAMA_KEEP_ALIVE,
            num_ctx=settings.OLLAMA_NUM_CTX,
        )

    if settings.RECIPE_GENERATION_PROVIDER == "aws_bedrock":
        resolved_model_id = (
            settings.BEDROCK_RECIPE_MODEL_ID.strip() or settings.BEDROCK_MODEL_ID.strip()
        )
        if not resolved_model_id:
            raise ValueError(
                "BEDROCK_RECIPE_MODEL_ID or BEDROCK_MODEL_ID must be set when "
                "RECIPE_GENERATION_PROVIDER=aws_bedrock."
            )
        return BedrockRecipeGenerationService(
            model_id=resolved_model_id,
            region=settings.AWS_REGION,
            use_json_schema=settings.BEDROCK_RECIPE_USE_JSON_SCHEMA,
            max_output_tokens=settings.BEDROCK_RECIPE_MAX_OUTPUT_TOKENS,
            max_input_chars=settings.BEDROCK_RECIPE_MAX_INPUT_CHARS,
            max_retries=settings.BEDROCK_MAX_RETRIES,
            timeout_seconds=settings.BEDROCK_TIMEOUT_SECONDS,
        )

    return MockRecipeGenerationService()
