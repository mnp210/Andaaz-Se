import { fireEvent } from "@testing-library/react";
import { vi } from "vitest";
import { VideoPlayer } from "@/components/VideoPlayer";
import { useVideoPlayback } from "@/features/recipe/use-video-playback";
import type { EvidenceFrame, Recipe, RecipeStep } from "@/lib/types";

export function makeStep(overrides: Partial<RecipeStep> = {}): RecipeStep {
  return {
    step_number: 1,
    start_time: 12,
    end_time: 18,
    original_speech: "Thoda sa ghee daal do.",
    instruction: "Add ghee to the pan.",
    visual_cue: null,
    quantity_status: "not_observable",
    speech_confidence: null,
    visual_confidence: null,
    alignment_confidence: null,
    evidence_frames: [],
    ...overrides,
  };
}

export function makeRecipe(overrides: Partial<Recipe> = {}): Recipe {
  return {
    recipe_id: "recipe_test_stage5",
    title: "Dadi's Gajar Ka Halwa",
    language: "hi-IN",
    summary: "Slow-cooked winter carrot halwa.",
    video_url: null,
    ingredients: [
      {
        name: "Ghee",
        quantity: null,
        unit: null,
        quantity_status: "not_observable",
        confidence: null,
      },
    ],
    steps: [
      makeStep(),
      makeStep({
        step_number: 2,
        start_time: 24,
        end_time: 42,
        instruction: "Add the grated carrots and sauté gently.",
        original_speech: "Ab gajar daal ke achhe se bhoon lo.",
      }),
    ],
    warnings: ["Exact ghee quantity could not be determined."],
    ...overrides,
  };
}

export function makeFrame(overrides: Partial<EvidenceFrame> = {}): EvidenceFrame {
  return {
    timestamp: 12,
    image_url: "https://evidence.example.com/frames/frame-12.jpg",
    ...overrides,
  };
}

/** Overrides a numeric media property on a jsdom video element (jsdom has no media engine). */
export function setVideoDuration(video: HTMLVideoElement, duration: number): void {
  Object.defineProperty(video, "duration", { configurable: true, get: () => duration });
}

export function setVideoReadyState(video: HTMLVideoElement, readyState: number): void {
  Object.defineProperty(video, "readyState", { configurable: true, get: () => readyState });
}

/** Simulates the browser finishing metadata load for a jsdom video element. */
export function loadMetadata(video: HTMLVideoElement, duration: number): void {
  setVideoDuration(video, duration);
  setVideoReadyState(video, 1);
  fireEvent.loadedMetadata(video);
}

/** Deterministically mocks HTMLMediaElement.play/pause for jsdom. */
export function installMediaElementMocks(playImpl?: () => Promise<void>) {
  const originalPlay = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, "play");
  const originalPause = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, "pause");
  const play = vi.fn(playImpl ?? (() => Promise.resolve()));
  const pause = vi.fn();

  Object.defineProperty(HTMLMediaElement.prototype, "play", {
    configurable: true,
    writable: true,
    value: play,
  });
  Object.defineProperty(HTMLMediaElement.prototype, "pause", {
    configurable: true,
    writable: true,
    value: pause,
  });

  return {
    play,
    pause,
    restore() {
      if (originalPlay) {
        Object.defineProperty(HTMLMediaElement.prototype, "play", originalPlay);
      }
      if (originalPause) {
        Object.defineProperty(HTMLMediaElement.prototype, "pause", originalPause);
      }
    },
  };
}

/** Installs a deterministic scrollIntoView spy (jsdom does not implement it). */
export function installScrollIntoViewMock() {
  const scrollIntoView = vi.fn();
  const hadOwn = Object.getOwnPropertyDescriptor(Element.prototype, "scrollIntoView");
  Object.defineProperty(Element.prototype, "scrollIntoView", {
    configurable: true,
    writable: true,
    value: scrollIntoView,
  });
  return {
    scrollIntoView,
    restore() {
      if (hadOwn) {
        Object.defineProperty(Element.prototype, "scrollIntoView", hadOwn);
      } else {
        delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
      }
    },
  };
}

export interface PlaybackSnapshot {
  currentTime: number;
  duration: number | null;
  isPlaying: boolean;
  isLoading: boolean;
  isReady: boolean;
  activeStepNumber: number | null;
  pendingSeek: number | null;
  playbackError: string | null;
  statusNotice: string | null;
  sourceKind: "local" | "backend" | null;
  sourceUrl: string | null;
}

type PlaybackHarnessProps = {
  localPreviewUrl?: string | null;
  backendVideoUrl?: string | null;
  steps: readonly RecipeStep[];
  initialDurationSeconds?: number | null;
  seekTargets?: readonly number[];
};

/** Test harness wiring the real hook to the real VideoPlayer plus seek triggers. */
export function PlaybackHarness({
  localPreviewUrl = null,
  backendVideoUrl = null,
  steps,
  initialDurationSeconds = null,
  seekTargets = [],
}: PlaybackHarnessProps) {
  const controller = useVideoPlayback({
    localPreviewUrl,
    backendVideoUrl,
    steps,
    initialDurationSeconds,
  });

  const snapshot: PlaybackSnapshot = {
    currentTime: controller.currentTime,
    duration: controller.duration,
    isPlaying: controller.isPlaying,
    isLoading: controller.isLoading,
    isReady: controller.isReady,
    activeStepNumber: controller.activeStepNumber,
    pendingSeek: controller.pendingSeek,
    playbackError: controller.playbackError,
    statusNotice: controller.statusNotice,
    sourceKind: controller.source?.kind ?? null,
    sourceUrl: controller.source?.url ?? null,
  };

  return (
    <div>
      <VideoPlayer controller={controller} recipeTitle="Test Recipe" sourceFileName="test.mp4" />
      <div data-testid="playback-state" data-state={JSON.stringify(snapshot)} hidden />
      {seekTargets.map((seconds, index) => (
        <button
          key={`${index}-${String(seconds)}`}
          type="button"
          data-testid={`seek-${index}`}
          onClick={() => controller.seekAndPlay(seconds)}
        >
          seek {String(seconds)}
        </button>
      ))}
    </div>
  );
}

export function readPlaybackState(): PlaybackSnapshot {
  const node = document.querySelector('[data-testid="playback-state"]');
  const raw = node?.getAttribute("data-state");
  if (!raw) {
    throw new Error("Playback state snapshot not found");
  }
  return JSON.parse(raw) as PlaybackSnapshot;
}
