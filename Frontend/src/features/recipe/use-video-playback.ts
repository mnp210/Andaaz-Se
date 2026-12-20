"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { formatRecordingTimestamp } from "@/features/recipe/recipe-formatters";
import {
  findActiveStepNumber,
  getFallbackVideoSource,
  isValidSeekTimestamp,
  resolveInitialVideoSource,
  type ResolvedVideoSource,
} from "@/features/recipe/recipe-media-utils";
import type { RecipeStep } from "@/lib/types";

export interface UseVideoPlaybackOptions {
  localPreviewUrl?: string | null;
  backendVideoUrl?: string | null;
  steps: readonly RecipeStep[];
  initialDurationSeconds?: number | null;
}

export interface VideoPlaybackHandlers {
  onLoadedMetadata: () => void;
  onLoadedData: () => void;
  onCanPlay: () => void;
  onTimeUpdate: () => void;
  onSeeking: () => void;
  onSeeked: () => void;
  onPlay: () => void;
  onPause: () => void;
  onEnded: () => void;
  onError: () => void;
}

export interface VideoPlaybackController {
  videoRef: React.RefObject<HTMLVideoElement | null>;
  playerContainerRef: React.RefObject<HTMLDivElement | null>;
  source: ResolvedVideoSource | null;
  isLoading: boolean;
  isReady: boolean;
  isPlaying: boolean;
  currentTime: number;
  duration: number | null;
  playbackError: string | null;
  statusNotice: string | null;
  activeStepNumber: number | null;
  pendingSeek: number | null;
  seekAndPlay: (seconds: number) => void;
  clearNotice: () => void;
  handlers: VideoPlaybackHandlers;
}

/**
 * Internal render state, tagged with the media source key it belongs to.
 * When the active source changes, a fresh default state is derived for the new
 * key instead of mutating state inside an effect. This guarantees stale
 * loading/error/pending-seek state from a previous source can never leak into
 * the new player.
 */
interface MediaUiState {
  key: string;
  isLoading: boolean;
  isReady: boolean;
  isPlaying: boolean;
  currentTime: number;
  duration: number | null;
  playbackError: string | null;
  statusNotice: string | null;
  pendingSeek: number | null;
  activeStepNumber: number | null;
}

function normaliseDuration(value: number | null | undefined): number | null {
  return typeof value === "number" && Number.isFinite(value) && value > 0 ? value : null;
}

function createMediaUiState(
  key: string,
  hasSource: boolean,
  initialDurationSeconds: number | null | undefined,
): MediaUiState {
  return {
    key,
    isLoading: hasSource,
    isReady: false,
    isPlaying: false,
    currentTime: 0,
    duration: normaliseDuration(initialDurationSeconds),
    playbackError: null,
    statusNotice: null,
    pendingSeek: null,
    activeStepNumber: null,
  };
}

function prefersReducedMotion(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return false;
  }
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

const INVALID_TIMESTAMP_NOTICE = "That recording timestamp is unavailable or invalid.";
const UNAVAILABLE_NOTICE = "The original recording cannot be played right now.";

/**
 * Shared playback controller coordinating VideoPlayer, RecipeStep timestamps,
 * and VideoEvidence frames without duplicating media state or leaking URLs.
 *
 * - Accepts and seeks to exact numeric timestamps supplied by the Recipe.
 * - Queues at most one pending seek until metadata is available, and clears it
 *   when the source changes or the player errors.
 * - Never creates or revokes object URLs; useVideoSelection owns local URLs.
 */
export function useVideoPlayback({
  localPreviewUrl,
  backendVideoUrl,
  steps,
  initialDurationSeconds = null,
}: UseVideoPlaybackOptions): VideoPlaybackController {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const playerContainerRef = useRef<HTMLDivElement | null>(null);
  const pendingSeekRef = useRef<{ key: string; seconds: number } | null>(null);
  const mountedRef = useRef(true);

  // 1. Resolve the active source: retained local preview first, then Recipe.video_url.
  const baseSource = useMemo(
    () => resolveInitialVideoSource(localPreviewUrl, backendVideoUrl),
    [localPreviewUrl, backendVideoUrl],
  );
  const baseKey = baseSource ? `${baseSource.kind}:${baseSource.url}` : "none";

  // 2. A single, one-way fallback from a failed local source to the backend URL.
  const [fallback, setFallback] = useState<{
    baseKey: string;
    source: ResolvedVideoSource;
  } | null>(null);
  const fallbackActive = fallback !== null && fallback.baseKey === baseKey;
  const source = fallbackActive ? fallback.source : baseSource;
  const hasSource = source !== null;
  const activeKey = `${baseKey}|${
    fallbackActive ? `fallback:${fallback.source.kind}:${fallback.source.url}` : "initial"
  }`;

  const activeKeyRef = useRef(activeKey);
  useEffect(() => {
    activeKeyRef.current = activeKey;
  }, [activeKey]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      pendingSeekRef.current = null;
    };
  }, []);

  // 3. State is derived per source key, so source changes reset it synchronously
  //    without an effect (and without stale pending seeks / errors surviving).
  const [stored, setStored] = useState<MediaUiState>(() =>
    createMediaUiState(activeKey, hasSource, initialDurationSeconds),
  );
  const ui = stored.key === activeKey
    ? stored
    : createMediaUiState(activeKey, hasSource, initialDurationSeconds);

  /**
   * Applies an update belonging to the current render's source key. Updates
   * arriving from a superseded source key are dropped.
   */
  const patch = useCallback(
    (updater: (prev: MediaUiState) => MediaUiState) => {
      setStored((prev) => {
        if (activeKeyRef.current !== activeKey) return prev;
        const base =
          prev.key === activeKey
            ? prev
            : createMediaUiState(activeKey, hasSource, initialDurationSeconds);
        return updater(base);
      });
    },
    [activeKey, hasSource, initialDurationSeconds],
  );

  const showPlayBlockedNotice = useCallback(
    (seconds: number) => {
      const clock = formatRecordingTimestamp(seconds) ?? "00:00";
      patch((prev) => ({
        ...prev,
        statusNotice: `Positioned at ${clock}. Press play to continue.`,
      }));
    },
    [patch],
  );

  const attemptPlay = useCallback(
    (video: HTMLVideoElement, targetSeconds: number) => {
      let playResult: Promise<void> | undefined;
      try {
        playResult = video.play();
      } catch {
        showPlayBlockedNotice(targetSeconds);
        return;
      }

      if (playResult && typeof playResult.then === "function") {
        playResult.then(
          () => {
            if (!mountedRef.current) return;
            // Playback started: clear a manual-play hint, but never clear an
            // unrelated notice such as an out-of-range timestamp message.
            patch((prev) =>
              prev.statusNotice !== null && prev.statusNotice.startsWith("Positioned at ")
                ? { ...prev, statusNotice: null }
                : prev,
            );
          },
          () => {
            // Browser autoplay/playback policy rejected play: stay at the
            // requested position and tell the user to press play themselves.
            if (!mountedRef.current) return;
            showPlayBlockedNotice(targetSeconds);
          },
        );
      }
    },
    [patch, showPlayBlockedNotice],
  );

  const applyValidatedSeek = useCallback(
    (video: HTMLVideoElement, targetSeconds: number) => {
      if (!isValidSeekTimestamp(targetSeconds)) {
        patch((prev) => ({
          ...prev,
          pendingSeek: null,
          statusNotice: INVALID_TIMESTAMP_NOTICE,
        }));
        return;
      }

      const mediaDuration =
        normaliseDuration(video.duration) ?? normaliseDuration(ui.duration);

      if (mediaDuration !== null && targetSeconds > mediaDuration) {
        const targetClock = formatRecordingTimestamp(targetSeconds) ?? `${targetSeconds}s`;
        const maxClock = formatRecordingTimestamp(mediaDuration) ?? `${mediaDuration}s`;
        patch((prev) => ({
          ...prev,
          pendingSeek: null,
          statusNotice: `Timestamp ${targetClock} is past the end of this recording (${maxClock}).`,
        }));
        return;
      }

      // Preserve the exact numeric timestamp from the API (no rounding).
      video.currentTime = targetSeconds;
      const activeStep = findActiveStepNumber(steps, targetSeconds);

      patch((prev) => ({
        ...prev,
        pendingSeek: null,
        currentTime: targetSeconds,
        activeStepNumber: activeStep,
        statusNotice: null,
      }));

      attemptPlay(video, targetSeconds);
    },
    [attemptPlay, patch, steps, ui.duration],
  );

  const seekAndPlay = useCallback(
    (seconds: number) => {
      if (!isValidSeekTimestamp(seconds)) {
        patch((prev) => ({ ...prev, statusNotice: INVALID_TIMESTAMP_NOTICE }));
        return;
      }

      if (!source || ui.playbackError) {
        patch((prev) => ({ ...prev, statusNotice: UNAVAILABLE_NOTICE }));
        return;
      }

      // Bring the player into view, especially on mobile, without animation
      // when the user prefers reduced motion.
      const container = playerContainerRef.current;
      if (container && typeof container.scrollIntoView === "function") {
        container.scrollIntoView({
          behavior: prefersReducedMotion() ? "auto" : "smooth",
          block: "nearest",
        });
      }

      const video = videoRef.current;
      if (!video || video.readyState < 1) {
        // Metadata is not available yet: retain exactly one pending seek for
        // this source, and apply it once loadedmetadata fires.
        pendingSeekRef.current = { key: activeKey, seconds };
        patch((prev) => ({ ...prev, pendingSeek: seconds, statusNotice: null }));
        return;
      }

      pendingSeekRef.current = null;
      applyValidatedSeek(video, seconds);
    },
    [activeKey, applyValidatedSeek, patch, source, ui.playbackError],
  );

  const clearNotice = useCallback(() => {
    patch((prev) => (prev.statusNotice === null ? prev : { ...prev, statusNotice: null }));
  }, [patch]);

  const onLoadedMetadata = useCallback(() => {
    const video = videoRef.current;
    if (!video || !mountedRef.current) return;

    const mediaDuration = normaliseDuration(video.duration);
    const queued = pendingSeekRef.current;
    pendingSeekRef.current = null;
    const shouldApplyQueuedSeek = queued !== null && queued.key === activeKey;

    patch((prev) => ({
      ...prev,
      isReady: true,
      isLoading: false,
      playbackError: null,
      pendingSeek: null,
      duration: mediaDuration ?? prev.duration,
    }));

    if (shouldApplyQueuedSeek) {
      applyValidatedSeek(video, queued.seconds);
    }
  }, [activeKey, applyValidatedSeek, patch]);

  const onLoadedData = useCallback(() => {
    if (!mountedRef.current) return;
    patch((prev) =>
      prev.isReady && !prev.isLoading ? prev : { ...prev, isReady: true, isLoading: false },
    );
  }, [patch]);

  const onCanPlay = useCallback(() => {
    if (!mountedRef.current) return;
    patch((prev) =>
      prev.isReady && !prev.isLoading ? prev : { ...prev, isReady: true, isLoading: false },
    );
  }, [patch]);

  /** Syncs the displayed time and active step from the video element. */
  const syncTimeFromVideo = useCallback(
    (forceExactTime: boolean) => {
      const video = videoRef.current;
      if (!video || !mountedRef.current) return;
      const time = video.currentTime;
      if (!Number.isFinite(time)) return;

      const activeStep = findActiveStepNumber(steps, time);
      patch((prev) => {
        // timeupdate fires ~4x/second; only re-render when the displayed whole
        // second or the active step actually changes.
        const sameDisplayedSecond = Math.round(prev.currentTime) === Math.round(time);
        if (!forceExactTime && sameDisplayedSecond && prev.activeStepNumber === activeStep) {
          return prev;
        }
        return { ...prev, currentTime: time, activeStepNumber: activeStep };
      });
    },
    [patch, steps],
  );

  const onTimeUpdate = useCallback(() => {
    syncTimeFromVideo(false);
  }, [syncTimeFromVideo]);

  const onSeeking = useCallback(() => {
    syncTimeFromVideo(true);
  }, [syncTimeFromVideo]);

  const onSeeked = useCallback(() => {
    syncTimeFromVideo(true);
  }, [syncTimeFromVideo]);

  const onPlay = useCallback(() => {
    if (!mountedRef.current) return;
    patch((prev) => ({ ...prev, isPlaying: true, statusNotice: null }));
  }, [patch]);

  const onPause = useCallback(() => {
    if (!mountedRef.current) return;
    patch((prev) => (prev.isPlaying ? { ...prev, isPlaying: false } : prev));
  }, [patch]);

  const onEnded = useCallback(() => {
    const video = videoRef.current;
    if (!mountedRef.current) return;
    const time = video && Number.isFinite(video.currentTime) ? video.currentTime : null;

    patch((prev) => ({
      ...prev,
      isPlaying: false,
      currentTime: time ?? prev.currentTime,
      activeStepNumber:
        time !== null ? findActiveStepNumber(steps, time) : prev.activeStepNumber,
    }));
  }, [patch, steps]);

  const onError = useCallback(() => {
    if (!mountedRef.current) return;

    // Old source events must never leak a pending seek into a fallback or error state.
    pendingSeekRef.current = null;

    const fallbackSource = getFallbackVideoSource(
      source?.kind ?? null,
      source?.url ?? null,
      backendVideoUrl,
      fallbackActive,
    );

    if (fallbackSource) {
      setFallback((prev) =>
        prev && prev.baseKey === baseKey && prev.source.url === fallbackSource.url
          ? prev
          : { baseKey, source: fallbackSource },
      );
      return;
    }

    const message =
      source?.kind === "backend"
        ? "This recording could not be played. The video link may be unavailable or may have expired. The recipe steps and the cook’s words remain available below."
        : "Your browser could not play this recording. The recipe steps and the cook’s words remain available below.";

    patch((prev) => ({
      ...prev,
      pendingSeek: null,
      isPlaying: false,
      isLoading: false,
      isReady: false,
      playbackError: message,
    }));
  }, [backendVideoUrl, baseKey, fallbackActive, patch, source]);

  return {
    videoRef,
    playerContainerRef,
    source,
    isLoading: ui.isLoading,
    isReady: ui.isReady,
    isPlaying: ui.isPlaying,
    currentTime: ui.currentTime,
    duration: ui.duration,
    playbackError: ui.playbackError,
    statusNotice: ui.statusNotice,
    activeStepNumber: ui.activeStepNumber,
    pendingSeek: ui.pendingSeek,
    seekAndPlay,
    clearNotice,
    handlers: {
      onLoadedMetadata,
      onLoadedData,
      onCanPlay,
      onTimeUpdate,
      onSeeking,
      onSeeked,
      onPlay,
      onPause,
      onEnded,
      onError,
    },
  };
}
