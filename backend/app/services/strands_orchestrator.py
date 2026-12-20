"""Strands Agents orchestration for the Andaaz Se recipe-processing pipeline.

This module integrates the official `strands-agents` SDK (`Agent`, `@tool`, `Model`,
and `BedrockModel`) into the worker's AI processing stages:
  1. `transcribe_audio` — runs/reuses speech transcription (`mock`, `local_whisper`, `aws_transcribe`).
  2. `analyze_visual_frames` — runs/reuses bounded visual frame analysis (`mock`, `ollama`, `aws_bedrock`).
  3. `align_speech_and_visual` — runs/reuses deterministic speech-to-visual alignment.
  4. `generate_and_validate_recipe` — generates, validates (Pydantic), and persists the recipe.

Infrastructure responsibilities (SQLite atomic job claiming, heartbeats, retries,
stale-job recovery, and storage adapters) remain owned by `WorkerRunner` and `WorkerPipeline`.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterable, Callable
from dataclasses import dataclass
import json
import logging
import threading
from typing import Any, TypeVar

from pydantic import BaseModel
from strands import Agent, tool
from strands.models.bedrock import BedrockModel
from strands.models.model import Model
from strands.types.content import Messages, SystemContentBlock
from strands.types.streaming import StreamEvent
from strands.types.tools import ToolChoice, ToolSpec

from app.schemas.alignment import AlignmentDocument
from app.schemas.media import MediaArtifactManifest
from app.schemas.recipe import PersistedRecipe
from app.schemas.transcript import TranscriptDocument
from app.schemas.visual_analysis import VisualAnalysisDocument

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

STRANDS_ORCHESTRATION_SYSTEM_PROMPT = (
    "You are the Andaaz Se cooking-video recipe orchestration agent. "
    "Execute the four pipeline tools in strict order: "
    "(1) transcribe_audio, (2) analyze_visual_frames, (3) align_speech_and_visual, "
    "(4) generate_and_validate_recipe. "
    "Never fabricate ingredient quantities, timestamps, visual observations, or confidence scores. "
    "Preserve all uncertainty warnings returned by the tools."
)

_ORDERED_TOOLS: tuple[str, ...] = (
    "transcribe_audio",
    "analyze_visual_frames",
    "align_speech_and_visual",
    "generate_and_validate_recipe",
)


@dataclass(slots=True)
class StrandsOrchestrationResult:
    """Artifacts and telemetry produced by a Strands-orchestrated pipeline run."""

    transcript: TranscriptDocument
    visual_analysis: VisualAnalysisDocument
    alignment: AlignmentDocument
    recipe: PersistedRecipe
    tools_invoked: tuple[str, ...]
    model_provider: str
    agent_response_text: str


class DeterministicPipelineModel(Model):
    """Offline Strands `Model` that drives the tool-use loop deterministically without AWS/LLM calls."""

    def __init__(self, tool_order: tuple[str, ...] = _ORDERED_TOOLS) -> None:
        self._tool_order = tool_order
        self._config: dict[str, Any] = {
            "model_id": "andaaz-deterministic-pipeline",
            "tool_order": list(tool_order),
        }

    def update_config(self, **model_config: Any) -> None:
        self._config.update(model_config)

    def get_config(self) -> dict[str, Any]:
        return dict(self._config)

    @staticmethod
    def _completed_tool_names(messages: Messages) -> set[str]:
        """Identify which toolUseIds have received a toolResult and map them back to tool names."""
        id_to_name: dict[str, str] = {}
        completed_ids: set[str] = set()

        for msg in messages:
            for block in msg.get("content", []):
                if isinstance(block, dict):
                    tool_use = block.get("toolUse")
                    if isinstance(tool_use, dict):
                        tu_id = tool_use.get("toolUseId")
                        tu_name = tool_use.get("name")
                        if isinstance(tu_id, str) and isinstance(tu_name, str):
                            id_to_name[tu_id] = tu_name
                    tool_result = block.get("toolResult")
                    if isinstance(tool_result, dict):
                        tr_id = tool_result.get("toolUseId")
                        if isinstance(tr_id, str):
                            completed_ids.add(tr_id)

        return {id_to_name[tid] for tid in completed_ids if tid in id_to_name}

    async def stream(
        self,
        messages: Messages,
        tool_specs: list[ToolSpec] | None = None,
        system_prompt: str | None = None,
        *,
        tool_choice: ToolChoice | None = None,
        system_prompt_content: list[SystemContentBlock] | None = None,
        invocation_state: dict[str, Any] | None = None,
        model_state: dict[str, Any] | None = None,
        dynamic_trailing_blocks: int = 0,
        cancel_signal: threading.Event | None = None,
        agent_metadata: Any | None = None,
        structured_output_model: type[BaseModel] | None = None,
        **kwargs: Any,
    ) -> AsyncIterable[StreamEvent]:
        available_names = {
            spec["name"]
            for spec in (tool_specs or [])
            if isinstance(spec, dict) and isinstance(spec.get("name"), str)
        }
        completed = self._completed_tool_names(messages)

        next_tool: str | None = None
        for candidate in self._tool_order:
            if candidate in available_names and candidate not in completed:
                next_tool = candidate
                break

        yield {"messageStart": {"role": "assistant"}}

        if next_tool is not None:
            tool_use_id = f"andaaz_tu_{len(completed) + 1}_{next_tool}"
            yield {
                "contentBlockStart": {
                    "start": {
                        "toolUse": {
                            "toolUseId": tool_use_id,
                            "name": next_tool,
                        }
                    }
                }
            }
            yield {"contentBlockDelta": {"delta": {"toolUse": {"input": "{}"}}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "tool_use"}}
        else:
            summary_payload = json.dumps(
                {
                    "status": "completed",
                    "tools_executed": [t for t in self._tool_order if t in completed],
                }
            )
            yield {"contentBlockStart": {"start": {}}}
            yield {"contentBlockDelta": {"delta": {"text": summary_payload}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "end_turn"}}

        yield {
            "metadata": {
                "usage": {"inputTokens": 0, "outputTokens": 0, "totalTokens": 0},
                "metrics": {"latencyMs": 0},
            }
        }

    async def structured_output(
        self,
        output_model: type[T],
        prompt: Messages,
        system_prompt: str | None = None,
        **kwargs: Any,
    ) -> AsyncGenerator[dict[str, T | Any], None]:
        raise NotImplementedError(
            "DeterministicPipelineModel drives @tool execution and does not support structured_output."
        )
        yield  # pragma: no cover


class StrandsRecipeOrchestrator:
    """Runs the AI stages of a cooking-video job inside a Strands `Agent` tool loop."""

    def __init__(
        self,
        *,
        use_bedrock_model: bool = False,
        bedrock_model_id: str = "",
        aws_region: str = "ap-south-1",
    ) -> None:
        self._use_bedrock_model = use_bedrock_model
        self._bedrock_model_id = bedrock_model_id.strip()
        self._aws_region = aws_region

    def _build_model(self) -> tuple[Model, str]:
        if self._use_bedrock_model and self._bedrock_model_id:
            return (
                BedrockModel(
                    model_id=self._bedrock_model_id,
                    region_name=self._aws_region,
                ),
                "strands_bedrock",
            )
        return DeterministicPipelineModel(), "strands_deterministic"

    def run(
        self,
        *,
        video_id: str,
        job_id: str,
        manifest: MediaArtifactManifest,
        run_transcription: Callable[[], TranscriptDocument],
        run_visual_analysis: Callable[[], VisualAnalysisDocument],
        run_alignment: Callable[[], AlignmentDocument],
        run_recipe_generation: Callable[[], PersistedRecipe],
    ) -> StrandsOrchestrationResult:
        """Execute transcription -> visual analysis -> alignment -> recipe generation via Strands Agent."""
        state: dict[str, Any] = {
            "transcript": None,
            "visual_analysis": None,
            "alignment": None,
            "recipe": None,
            "tools_invoked": [],
            "fatal_error": None,
        }

        def _capture_call(name: str, fn: Callable[[], Any], key: str) -> str:
            if state["fatal_error"] is not None:
                raise state["fatal_error"]
            try:
                result = fn()
            except BaseException as exc:
                state["fatal_error"] = exc
                raise
            state[key] = result
            state["tools_invoked"].append(name)
            return name

        @tool
        def transcribe_audio() -> str:
            """Transcribe extracted audio (or handle silent video) into timestamped speech segments."""
            _capture_call("transcribe_audio", run_transcription, "transcript")
            doc: TranscriptDocument = state["transcript"]
            return json.dumps(
                {
                    "status": "ok",
                    "provider": doc.provider,
                    "language_code": doc.language_code,
                    "segment_count": len(doc.segments),
                    "warnings": doc.warnings,
                }
            )

        @tool
        def analyze_visual_frames() -> str:
            """Analyze bounded extracted cooking frames for visible ingredients, utensils, and actions."""
            _capture_call("analyze_visual_frames", run_visual_analysis, "visual_analysis")
            doc: VisualAnalysisDocument = state["visual_analysis"]
            return json.dumps(
                {
                    "status": "ok",
                    "provider": doc.provider,
                    "observation_count": len(doc.observations),
                    "warnings": doc.warnings,
                }
            )

        @tool
        def align_speech_and_visual() -> str:
            """Align spoken transcript segments with timestamped visual cooking observations."""
            _capture_call("align_speech_and_visual", run_alignment, "alignment")
            doc: AlignmentDocument = state["alignment"]
            return json.dumps(
                {
                    "status": "ok",
                    "matched_segment_count": doc.metadata.matched_segment_count,
                    "unmatched_segment_count": doc.metadata.unmatched_segment_count,
                    "unmatched_observation_count": doc.metadata.unmatched_observation_count,
                    "warnings": doc.warnings,
                }
            )

        @tool
        def generate_and_validate_recipe() -> str:
            """Synthesize, Pydantic-validate, and persist the evidence-grounded recipe."""
            _capture_call("generate_and_validate_recipe", run_recipe_generation, "recipe")
            recipe: PersistedRecipe = state["recipe"]
            return json.dumps(
                {
                    "status": "ok",
                    "recipe_id": recipe.recipe_id,
                    "ingredient_count": len(recipe.ingredients),
                    "step_count": len(recipe.steps),
                    "warning_count": len(recipe.warnings),
                }
            )

        model, model_provider = self._build_model()
        agent = Agent(
            model=model,
            tools=[
                transcribe_audio,
                analyze_visual_frames,
                align_speech_and_visual,
                generate_and_validate_recipe,
            ],
            system_prompt=STRANDS_ORCHESTRATION_SYSTEM_PROMPT,
            callback_handler=None,
            name="andaaz-se-recipe-orchestrator",
        )

        prompt = (
            f"Orchestrate recipe preservation for video_id={video_id}, job_id={job_id}, "
            f"extracted_frames={len(manifest.frames)}, has_audio={manifest.audio is not None}."
        )

        try:
            agent_result = agent(prompt)
        except BaseException:
            if state["fatal_error"] is not None:
                raise state["fatal_error"] from None
            raise

        if state["fatal_error"] is not None:
            raise state["fatal_error"]

        if (
            state["transcript"] is None
            or state["visual_analysis"] is None
            or state["alignment"] is None
            or state["recipe"] is None
        ):
            raise RuntimeError(
                "Strands orchestration completed without producing all required pipeline artifacts."
            )

        return StrandsOrchestrationResult(
            transcript=state["transcript"],
            visual_analysis=state["visual_analysis"],
            alignment=state["alignment"],
            recipe=state["recipe"],
            tools_invoked=tuple(state["tools_invoked"]),
            model_provider=model_provider,
            agent_response_text=str(agent_result),
        )
