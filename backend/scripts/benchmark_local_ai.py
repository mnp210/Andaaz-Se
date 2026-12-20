r"""Reproducible local-first Stage 2 AI benchmark (FFmpeg + faster-whisper + Ollama).

Run from backend/:
    .\.venv\Scripts\python.exe scripts\benchmark_local_ai.py
    .\.venv\Scripts\python.exe scripts\benchmark_local_ai.py --video path\to\cooking.mp4
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import tracemalloc
from typing import Any

import httpx

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import Settings
from app.processing.ffmpeg_service import FFmpegMediaService
from app.services.alignment import DeterministicAlignmentService
from app.services.local_whisper import LocalWhisperTranscriptionService
from app.services.ollama_ai import (
    OllamaRecipeGenerationService,
    OllamaVisualAnalysisService,
)
from app.services.storage import LocalVideoStorage


def _query_gpu_vram_mib() -> dict[str, Any] | None:
    if not shutil.which("nvidia-smi"):
        return None
    try:
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,memory.used,memory.free",
                "--format=csv,noheader,nounits",
            ],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        ).strip()
        if not out:
            return None
        parts = [p.strip() for p in out.splitlines()[0].split(",")]
        if len(parts) == 4:
            return {
                "gpu_name": parts[0],
                "vram_total_mib": int(parts[1]),
                "vram_used_mib": int(parts[2]),
                "vram_free_mib": int(parts[3]),
            }
    except Exception:
        return None
    return None


def _check_ollama(base_url: str) -> tuple[bool, list[str]]:
    try:
        resp = httpx.get(f"{base_url.rstrip('/')}/api/tags", timeout=3.0)
        if resp.status_code != 200:
            return False, []
        data = resp.json()
        models = [
            str(m.get("name", "")).strip()
            for m in data.get("models", [])
            if isinstance(m, dict) and m.get("name")
        ]
        return True, models
    except Exception:
        return False, []


def _create_synthetic_cooking_video(ffmpeg_path: str, output_path: Path) -> None:
    """Create a 6-second synthetic MP4 (video + 16kHz sine audio) for offline benchmarking."""
    cmd = [
        ffmpeg_path,
        "-y",
        "-f",
        "lavfi",
        "-i",
        "testsrc=duration=6:size=640x360:rate=24",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:sample_rate=16000:duration=6",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(output_path),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark Stage 2 local AI providers.")
    parser.add_argument("--video", type=str, default="", help="Optional path to a non-private MP4.")
    parser.add_argument("--whisper-device", type=str, default="cpu", choices=["auto", "cpu", "cuda"])
    parser.add_argument("--whisper-model", type=str, default="small")
    parser.add_argument("--whisper-compute-type", type=str, default="int8")
    parser.add_argument("--ollama-url", type=str, default="http://localhost:11434")
    parser.add_argument("--vision-model", type=str, default="qwen2.5vl:3b")
    parser.add_argument("--text-model", type=str, default="qwen2.5:3b")
    args = parser.parse_args()

    cfg = Settings(_env_file=None)
    ffmpeg_service = FFmpegMediaService.from_settings(cfg)
    gpu_before = _query_gpu_vram_mib()
    ollama_up, ollama_models = _check_ollama(args.ollama_url)

    report: dict[str, Any] = {
        "hardware_before": gpu_before,
        "whisper_config": {
            "model": args.whisper_model,
            "device": args.whisper_device,
            "compute_type": args.whisper_compute_type,
        },
        "ollama_config": {
            "base_url": args.ollama_url,
            "reachable": ollama_up,
            "installed_models": ollama_models,
            "vision_model": args.vision_model,
            "text_model": args.text_model,
        },
        "timings_seconds": {},
        "model_requests": {"whisper": 0, "ollama_vision": 0, "ollama_recipe": 0},
        "validation_failures": 0,
    }

    tracemalloc.start()
    total_t0 = time.perf_counter()

    with tempfile.TemporaryDirectory(prefix="andaaz_bench_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        storage = LocalVideoStorage(tmp_path / "media")
        video_id = "vid_bench01"

        if args.video:
            source_mp4 = Path(args.video).resolve()
            report["video_source"] = str(source_mp4)
        else:
            source_mp4 = tmp_path / "synthetic_cooking.mp4"
            _create_synthetic_cooking_video(cfg.FFMPEG_PATH, source_mp4)
            report["video_source"] = "synthetic_6s_mp4"

        orig_key = f"videos/{video_id}/original.mp4"
        storage.put_file(orig_key, source_mp4, content_type="video/mp4")

        # 1. Real FFmpeg media extraction
        t0 = time.perf_counter()
        manifest = ffmpeg_service.process_and_store(
            video_id=video_id,
            original_video_key=orig_key,
            video_path=source_mp4,
            storage=storage,
        )
        report["timings_seconds"]["ffmpeg_extraction"] = round(time.perf_counter() - t0, 3)
        report["extracted_frames"] = len(manifest.frames)
        report["has_audio"] = manifest.audio is not None

        # 2. Real faster-whisper local transcription
        if manifest.audio is not None:
            t0 = time.perf_counter()
            whisper_svc = LocalWhisperTranscriptionService(
                model_size_or_path=args.whisper_model,
                device=args.whisper_device,
                compute_type=args.whisper_compute_type,
                storage=storage,
            )
            transcript = whisper_svc.transcribe(
                video_id=video_id,
                job_id="job_bench01",
                audio_storage_key=manifest.audio.storage_key,
            )
            report["timings_seconds"]["faster_whisper_transcription"] = round(
                time.perf_counter() - t0, 3
            )
            report["model_requests"]["whisper"] = 1
            report["transcript_summary"] = {
                "provider": transcript.provider,
                "model_id": transcript.metadata.get("model_id"),
                "language_code": transcript.language_code,
                "is_silent": transcript.is_silent,
                "segment_count": len(transcript.segments),
                "item_count": len(transcript.items),
            }
        else:
            transcript = None

        # 3. Real Ollama visual analysis + alignment + recipe generation (only if Ollama & models are present)
        has_vision = any(m.startswith(args.vision_model) for m in ollama_models)
        has_text = any(m.startswith(args.text_model) for m in ollama_models)

        if ollama_up and has_vision and has_text and transcript is not None:
            t0 = time.perf_counter()
            vis_svc = OllamaVisualAnalysisService(
                base_url=args.ollama_url,
                model_id=args.vision_model,
                max_frames_per_request=4,
            )
            visual_doc = vis_svc.analyze(manifest=manifest, storage=storage)
            report["timings_seconds"]["ollama_visual_analysis"] = round(
                time.perf_counter() - t0, 3
            )
            report["model_requests"]["ollama_vision"] = max(
                1, (len(manifest.frames) + 3) // 4
            )

            t0 = time.perf_counter()
            alignment = DeterministicAlignmentService().align(
                transcript=transcript, visual_analysis=visual_doc
            )
            report["timings_seconds"]["deterministic_alignment"] = round(
                time.perf_counter() - t0, 3
            )

            t0 = time.perf_counter()
            rec_svc = OllamaRecipeGenerationService(
                base_url=args.ollama_url,
                model_id=args.text_model,
            )
            try:
                recipe = rec_svc.generate(
                    recipe_id="rcp_bench01",
                    transcript=transcript,
                    visual_analysis=visual_doc,
                    alignment=alignment,
                )
                report["recipe_title"] = recipe.title
                report["recipe_steps"] = len(recipe.steps)
            except Exception as exc:
                report["validation_failures"] += 1
                report["recipe_error"] = f"{type(exc).__name__}: {exc}"
            report["timings_seconds"]["ollama_recipe_generation"] = round(
                time.perf_counter() - t0, 3
            )
            report["model_requests"]["ollama_recipe"] = 1
        else:
            report["ollama_benchmark_status"] = (
                "SKIPPED_OLLAMA_NOT_INSTALLED_OR_MODELS_MISSING"
            )

    current_bytes, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    report["timings_seconds"]["total"] = round(time.perf_counter() - total_t0, 3)
    report["python_peak_traced_mb"] = round(peak_bytes / (1024 * 1024), 2)
    report["hardware_after"] = _query_gpu_vram_mib()

    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
