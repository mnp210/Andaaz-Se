import { IconPlay } from "@/components/icons";
import { VideoEvidence } from "@/components/VideoEvidence";
import { resolveStepQuantityNote } from "@/features/recipe/quantity-display";
import {
  formatRecordingTimestamp,
  formatRecordingTimestampRange,
} from "@/features/recipe/recipe-formatters";
import type { RecipeStep as RecipeStepData } from "@/lib/types";

type RecipeStepProps = {
  step: RecipeStepData;
  languageCode?: string;
  /** True while the shared playback position sits inside this step's interval. */
  isActive?: boolean;
  /** True when an original recording is available to seek and play. */
  canWatch?: boolean;
  /** Receives the exact numeric step.start_time (never a rounded value). */
  onWatchTimestamp?: (seconds: number) => void;
};

/**
 * Editorial recipe step preserving the cook's original speech right next to
 * beginner-friendly instruction, visual observations, recording timestamps,
 * and the backend-returned visual evidence frames for this moment.
 */
export function RecipeStep({
  step,
  languageCode,
  isActive = false,
  canWatch = false,
  onWatchTimestamp,
}: RecipeStepProps) {
  const formattedNumber = String(step.step_number).padStart(2, "0");
  const timestamp = formatRecordingTimestampRange(step.start_time, step.end_time);
  const startClock = formatRecordingTimestamp(step.start_time);
  const originalSpeech = step.original_speech.trim();
  const visualCue = step.visual_cue?.trim() || null;
  const quantityNote = resolveStepQuantityNote(step.quantity_status);
  const showWatchAction =
    canWatch && typeof onWatchTimestamp === "function" && startClock !== null;

  return (
    <li
      aria-current={isActive ? "step" : undefined}
      className={`-mx-3 rounded-lg px-3 py-7 transition-colors duration-200 first:pt-2 last:pb-2 sm:py-8 ${
        isActive ? "bg-maroon-tint/45 shadow-[inset_2px_0_0_var(--c-maroon)]" : ""
      }`}
    >
      <article
        aria-label={`Step ${step.step_number}`}
        className="grid gap-4 sm:grid-cols-[4rem_1fr] sm:gap-6"
      >
        <div className="flex items-center justify-between sm:flex-col sm:items-start sm:justify-start sm:gap-2">
          <span
            aria-hidden="true"
            className="font-display text-[2.1rem] italic leading-none text-maroon"
          >
            {formattedNumber}
          </span>
          <span className="text-[0.74rem] font-semibold uppercase tracking-[0.14em] text-muted">
            Step {step.step_number}
          </span>
        </div>

        <div className="min-w-0 space-y-4">
          {timestamp || isActive ? (
            <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
              {timestamp ? (
                <span className="inline-flex items-center rounded-sm border border-line bg-paper px-2.5 py-1 text-[0.78rem] font-medium tabular-nums text-ink-soft">
                  <span aria-hidden="true">{timestamp.label}</span>
                  <span className="sr-only">{timestamp.spoken}</span>
                </span>
              ) : null}

              {showWatchAction ? (
                <button
                  type="button"
                  onClick={() => onWatchTimestamp(step.start_time)}
                  aria-label={`Watch step ${step.step_number} from ${startClock} in the original recording`}
                  className="inline-flex min-h-9 cursor-pointer items-center gap-1.5 rounded-full border border-maroon/40 bg-paper px-3 py-1 text-[0.8rem] font-semibold text-maroon transition-colors duration-150 hover:border-maroon hover:bg-maroon hover:text-paper"
                >
                  <IconPlay size={12} />
                  Watch this moment
                </button>
              ) : null}

              {isActive ? (
                <span className="inline-flex items-center gap-1.5 text-[0.72rem] font-semibold uppercase tracking-[0.12em] text-maroon">
                  <span
                    aria-hidden="true"
                    className="inline-block size-1.5 rounded-full bg-maroon motion-safe:animate-pulse"
                  />
                  Now playing
                </span>
              ) : null}
            </div>
          ) : null}

          <p className="text-[1.08rem] leading-[1.65] text-ink sm:text-[1.14rem]">
            {step.instruction}
          </p>

          {/* Original family words preserved verbatim */}
          <div className="rounded-r-md border-l-2 border-saffron bg-paper px-4 py-3">
            <p className="text-[0.72rem] font-semibold uppercase tracking-[0.14em] text-maroon">
              Original words
            </p>
            {originalSpeech ? (
              <blockquote
                lang={languageCode || undefined}
                className="mt-1.5 font-display text-[1.08rem] italic leading-relaxed text-ink"
              >
                “{originalSpeech}”
              </blockquote>
            ) : (
              <p className="mt-1.5 text-[0.9rem] italic text-muted">
                Original speech unavailable for this step.
              </p>
            )}
          </div>

          {visualCue ? (
            <div className="rounded-md border border-line bg-paper-deep/65 px-4 py-3">
              <p className="text-[0.72rem] font-semibold uppercase tracking-[0.14em] text-ink-soft">
                What the recording appears to show
              </p>
              <p className="mt-1 text-[0.92rem] leading-relaxed text-ink-soft">{visualCue}</p>
            </div>
          ) : null}

          <VideoEvidence
            frames={step.evidence_frames ?? []}
            stepNumber={step.step_number}
            canSeek={showWatchAction}
            onWatchTimestamp={showWatchAction ? onWatchTimestamp : undefined}
          />

          {quantityNote ? (
            <p
              className={`text-[0.82rem] leading-snug ${
                quantityNote.tone === "caution"
                  ? "inline-block rounded border border-saffron/60 bg-saffron-soft/45 px-2.5 py-1 font-medium text-ink"
                  : quantityNote.tone === "reliable"
                    ? "text-success"
                    : "text-muted"
              }`}
            >
              {quantityNote.label}
            </p>
          ) : null}
        </div>
      </article>
    </li>
  );
}
