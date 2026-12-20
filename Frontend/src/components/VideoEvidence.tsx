"use client";

import { useState } from "react";
import { IconVideo } from "@/components/icons";
import { formatRecordingTimestamp } from "@/features/recipe/recipe-formatters";
import { prepareEvidenceFrames } from "@/features/recipe/recipe-media-utils";
import type { EvidenceFrame } from "@/lib/types";

type VideoEvidenceProps = {
  frames: readonly EvidenceFrame[];
  stepNumber: number;
  canSeek: boolean;
  onWatchTimestamp?: (seconds: number) => void;
};

/**
 * Displays backend-supplied visual evidence frames for a recipe step.
 *
 * - Frames are sorted by timestamp without mutating the Recipe object.
 * - Image URLs are passed to the browser exactly as returned by the backend.
 * - Broken or expired images fall back once (no retry loops) while keeping
 *   their timestamp visible and the step fully usable.
 * - Never fabricates thumbnails or claims an image was verified.
 */
export function VideoEvidence({
  frames,
  stepNumber,
  canSeek,
  onWatchTimestamp,
}: VideoEvidenceProps) {
  const rawFrames = Array.isArray(frames) ? frames : [];
  const preparedFrames = prepareEvidenceFrames(rawFrames);
  const [failedUrls, setFailedUrls] = useState<ReadonlySet<string>>(() => new Set());

  const markFailed = (url: string) => {
    setFailedUrls((prev) => {
      if (prev.has(url)) return prev;
      const next = new Set(prev);
      next.add(url);
      return next;
    });
  };

  return (
    <div className="space-y-2.5">
      <h3 className="font-sans text-[0.72rem] font-semibold uppercase tracking-[0.14em] text-ink-soft">
        Visual evidence
      </h3>

      {preparedFrames.length === 0 ? (
        <p className="text-[0.82rem] italic leading-relaxed text-muted">
          {rawFrames.length === 0
            ? "No visual evidence frames were returned for this step."
            : "No displayable visual evidence frames were returned for this step."}
        </p>
      ) : (
        <ul
          aria-label={`Visual evidence for step ${stepNumber}`}
          className="relative flex gap-3 overflow-x-auto overscroll-x-contain pb-1.5 sm:grid sm:grid-cols-2 sm:overflow-visible sm:pb-0 md:grid-cols-3 lg:grid-cols-2 xl:grid-cols-3"
        >
          {/*
            `relative` above makes this list the containing block for the
            absolutely positioned sr-only labels inside each card, so the
            mobile horizontal strip clips them and never widens the document
            scroll width.
          */}
          {preparedFrames.map((frame) => {
            const clock = formatRecordingTimestamp(frame.timestamp) ?? "00:00";
            const hasFailed = failedUrls.has(frame.image_url);

            return (
              <li
                key={`${frame.timestamp}-${frame.image_url}`}
                className="w-48 shrink-0 overflow-hidden rounded-md border border-line bg-paper sm:w-auto sm:min-w-0"
              >
                <div className="aspect-video w-full bg-cream/80">
                  {hasFailed ? (
                    <div className="flex h-full flex-col items-center justify-center gap-1.5 px-3 text-center">
                      <IconVideo size={18} className="text-muted" />
                      <p className="text-[0.76rem] leading-snug text-muted">
                        This evidence image is currently unavailable.
                      </p>
                    </div>
                  ) : (
                    /* Raw backend URL is passed as-is; never rewritten, appended to, or logged. */
                    // eslint-disable-next-line @next/next/no-img-element
                    <img
                      ref={(node) => {
                        // If the image already failed before React attached onError
                        // (for example a lazy image that errored during hydration),
                        // show the same fallback once the element is attached.
                        if (node && node.complete && node.naturalWidth === 0) {
                          markFailed(frame.image_url);
                        }
                      }}
                      src={frame.image_url}
                      alt={`Evidence frame from the original recording at ${clock} for step ${stepNumber}`}
                      loading="lazy"
                      decoding="async"
                      className="h-full w-full object-contain"
                      onError={() => markFailed(frame.image_url)}
                    />
                  )}
                </div>

                <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1 border-t border-line/80 px-2.5 py-2">
                  <span className="text-[0.76rem] font-medium tabular-nums text-ink-soft">
                    <span className="sr-only">Evidence frame at </span>
                    {clock}
                  </span>

                  {canSeek && onWatchTimestamp ? (
                    <button
                      type="button"
                      onClick={() => onWatchTimestamp(frame.timestamp)}
                      aria-label={`Watch step ${stepNumber} evidence at ${clock} in the original recording`}
                      className="inline-flex min-h-8 cursor-pointer items-center rounded px-2 py-1 text-[0.76rem] font-semibold text-maroon transition-colors hover:bg-maroon-tint/70"
                    >
                      Watch at {clock}
                    </button>
                  ) : null}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
