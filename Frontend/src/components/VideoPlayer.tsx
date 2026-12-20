"use client";

import { IconAlert, IconClose, IconVideo } from "@/components/icons";
import { formatRecordingTimestamp } from "@/features/recipe/recipe-formatters";
import type { VideoPlaybackController } from "@/features/recipe/use-video-playback";

type VideoPlayerProps = {
  controller: VideoPlaybackController;
  recipeTitle: string;
  sourceFileName?: string | null;
};

/**
 * Integrated native HTML5 video player for the preserved family recording.
 * Coordinates with RecipeStep timestamps and VideoEvidence frames through the
 * single shared playback controller. Never autoplays and never creates or
 * revokes object URLs of its own.
 */
export function VideoPlayer({ controller, recipeTitle, sourceFileName }: VideoPlayerProps) {
  const {
    videoRef,
    playerContainerRef,
    source,
    isLoading,
    isReady,
    currentTime,
    duration,
    playbackError,
    statusNotice,
    pendingSeek,
    clearNotice,
    handlers,
  } = controller;

  const currentClock = formatRecordingTimestamp(currentTime) ?? "00:00";
  const durationClock = duration !== null ? formatRecordingTimestamp(duration) : null;
  const pendingClock = pendingSeek !== null ? formatRecordingTimestamp(pendingSeek) : null;
  const isUnavailable = !source || Boolean(playbackError);
  const descriptionId = "original-recording-description";

  return (
    <section
      ref={playerContainerRef}
      aria-labelledby="original-recording-heading"
      className="scroll-mt-24 rounded-lg border border-line bg-paper p-3.5 shadow-soft sm:p-4"
    >
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <div className="min-w-0">
          <h2
            id="original-recording-heading"
            className="font-sans text-[0.75rem] font-semibold uppercase tracking-[0.14em] text-maroon"
          >
            Original recording
          </h2>
          {sourceFileName ? (
            <p className="mt-0.5 truncate text-[0.84rem] text-ink-soft" title={sourceFileName}>
              {sourceFileName}
            </p>
          ) : null}
        </div>

        {!isUnavailable ? (
          <p
            className="shrink-0 text-[0.8rem] font-medium tabular-nums text-muted"
            aria-label={`Playback position ${currentClock}${durationClock ? ` of ${durationClock}` : ""}`}
          >
            <span aria-hidden="true">
              {currentClock}
              {durationClock ? ` / ${durationClock}` : ""}
            </span>
          </p>
        ) : null}
      </div>

      {isUnavailable ? (
        <div
          role="status"
          className="flex aspect-video flex-col items-center justify-center gap-3 rounded-md border border-line bg-cream/70 px-5 py-6 text-center"
        >
          <span className="flex size-11 items-center justify-center rounded-full bg-paper-deep text-maroon">
            <IconVideo size={22} />
          </span>
          <div className="space-y-1">
            <p className="font-medium text-ink">
              {playbackError ? "Recording playback unavailable" : "Original recording unavailable"}
            </p>
            <p className="mx-auto max-w-[42ch] text-[0.86rem] leading-relaxed text-ink-soft">
              {playbackError ??
                "The original video is not available in this session. You can still follow every step, the visual evidence, and the cook’s words below."}
            </p>
          </div>
        </div>
      ) : (
        <div className="overflow-hidden rounded-md bg-ink">
          <video
            key={source.url}
            ref={videoRef}
            src={source.url}
            controls
            playsInline
            preload="metadata"
            aria-label={`Original cooking recording for ${recipeTitle}`}
            aria-describedby={descriptionId}
            className="block aspect-video w-full bg-ink object-contain"
            {...handlers}
          />
          <p id={descriptionId} className="sr-only">
            The original recording this recipe was made from. Use the built-in video controls to
            play, pause, or move through the recording.
          </p>

          {isLoading && !isReady ? (
            <div
              role="status"
              aria-live="polite"
              className="flex items-center gap-2 bg-ink px-3 py-2 text-[0.78rem] text-paper/90"
            >
              <span
                aria-hidden="true"
                className="inline-block size-1.5 shrink-0 rounded-full bg-saffron motion-safe:animate-pulse"
              />
              <span>
                {pendingClock
                  ? `Loading recording to jump to ${pendingClock}…`
                  : "Loading recording metadata…"}
              </span>
            </div>
          ) : null}
        </div>
      )}

      {statusNotice ? (
        <div
          role="status"
          aria-live="polite"
          className="mt-3 flex items-start gap-2.5 rounded-md border border-saffron/55 bg-saffron-soft/45 py-2 pl-3 pr-1.5 text-[0.85rem] text-ink"
        >
          <IconAlert size={16} className="mt-0.5 shrink-0 text-maroon" />
          <p className="flex-1 leading-snug">{statusNotice}</p>
          <button
            type="button"
            onClick={clearNotice}
            aria-label="Dismiss playback notice"
            className="flex size-9 shrink-0 cursor-pointer items-center justify-center rounded hover:bg-ink/5"
          >
            <IconClose size={14} />
          </button>
        </div>
      ) : null}
    </section>
  );
}
