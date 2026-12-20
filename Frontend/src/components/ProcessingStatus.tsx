import { IconAlert, IconCheck } from "@/components/icons";
import type { ProcessingPhase } from "@/features/upload/use-recipe-processing";
import { JOB_STAGES, type JobResponse, type JobStage } from "@/lib/api";

export const STAGE_LABELS: Record<JobStage | "queued", string> = {
  queued: "Your video is waiting to be processed",
  uploading: "Preparing your video",
  transcribing: "Listening to the cook's words",
  extracting_frames: "Finding the important moments",
  visual_analysis: "Understanding the cooking actions",
  aligning: "Connecting spoken instructions with what happens in the video",
  generating_recipe: "Preparing your family recipe",
  validating: "Checking the recipe details",
  completed: "Your family recipe is ready",
};

const STAGE_DESCRIPTIONS: Record<JobStage | "queued", string> = {
  queued: "Your recording is in line and will begin shortly.",
  uploading: "Organising the recording so our pipeline can inspect audio and video.",
  transcribing: "Capturing the cook’s spoken cues, tips, and phrasing.",
  extracting_frames: "Selecting key moments from the kitchen recording.",
  visual_analysis: "Observing ingredients, heat changes, and hand gestures.",
  aligning: "Matching what the cook says with what happens in the pan.",
  generating_recipe: "Drafting clear, beginner-friendly steps alongside the cook’s words.",
  validating: "Reviewing steps and marking any unmeasurable quantities honestly.",
  completed: "Retrieving your preserved recipe.",
};

/** Ordered visible steps in the editorial cooking timeline (excluding terminal 'completed'). */
const TIMELINE_STAGES: readonly JobStage[] = JOB_STAGES.filter((s) => s !== "completed");

type ProcessingStatusProps = {
  phase: Extract<ProcessingPhase, "starting" | "queued" | "processing" | "loading_recipe">;
  job: JobResponse | null;
  fileName: string;
  pollWarning: string | null;
  isDemoMode: boolean;
};

function resolveCurrentHeadline(
  phase: ProcessingStatusProps["phase"],
  job: JobResponse | null,
): { headline: string; detail: string } {
  if (phase === "starting") {
    return {
      headline: "Starting recipe preservation",
      detail: "Your recording uploaded cleanly. Requesting a processing slot now.",
    };
  }
  if (phase === "loading_recipe") {
    return {
      headline: STAGE_LABELS.completed,
      detail: "Loading your prepared recipe now.",
    };
  }
  if (phase === "queued" && (!job || job.stage === "uploading")) {
    const key = job?.stage === "uploading" ? "uploading" : "queued";
    return {
      headline: STAGE_LABELS[key],
      detail:
        job?.stage === "uploading"
          ? "Your recording is queued and being prepared for analysis."
          : STAGE_DESCRIPTIONS.queued,
    };
  }

  const stage = job?.stage ?? "uploading";
  return {
    headline: STAGE_LABELS[stage],
    detail: STAGE_DESCRIPTIONS[stage],
  };
}

function getStageIndex(stage: JobStage | undefined): number {
  if (!stage) return -1;
  return TIMELINE_STAGES.indexOf(stage);
}

export function ProcessingStatus({
  phase,
  job,
  fileName,
  pollWarning,
  isDemoMode,
}: ProcessingStatusProps) {
  const { headline, detail } = resolveCurrentHeadline(phase, job);

  // Only show a numeric percentage when the backend reports a valid 0-100 progress value
  // and never force 100% before the backend reports completed.
  const hasBackendPercent =
    job !== null &&
    typeof job.progress === "number" &&
    Number.isFinite(job.progress) &&
    job.progress >= 0 &&
    job.progress <= 100;

  const displayPercent = hasBackendPercent
    ? job.status === "completed"
      ? 100
      : Math.min(99, Math.round(job.progress))
    : null;

  const activeStageIndex =
    phase === "loading_recipe" || job?.status === "completed"
      ? TIMELINE_STAGES.length
      : getStageIndex(job?.stage);

  return (
    <div
      className="rounded-md border border-line bg-cream/55 p-4 sm:p-5"
      aria-busy="true"
      aria-live="polite"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="flex items-center gap-2 text-[0.75rem] font-semibold uppercase tracking-[0.14em] text-maroon">
          <span
            aria-hidden="true"
            className="inline-block size-2 rounded-full bg-saffron motion-safe:animate-pulse"
          />
          {phase === "queued"
            ? "Queued"
            : phase === "starting"
              ? "Starting"
              : phase === "loading_recipe"
                ? "Loading recipe"
                : "Preserving"}
        </p>

        {isDemoMode ? (
          <span className="rounded-full border border-saffron/45 bg-saffron-soft/55 px-2.5 py-0.5 text-[0.72rem] font-medium text-ink-soft">
            Demo mode · Simulated processing
          </span>
        ) : null}
      </div>

      <h3 className="mt-3 font-display text-[1.45rem] leading-snug text-ink sm:text-[1.6rem]">
        {headline}
      </h3>
      <p className="mt-1.5 text-[0.92rem] leading-relaxed text-ink-soft">{detail}</p>

      {/* Backend progress indicator */}
      <div className="mt-4">
        <div className="flex items-baseline justify-between gap-3 text-[0.82rem] text-muted">
          <span className="truncate" title={fileName}>
            {fileName}
          </span>
          <span className="shrink-0 font-medium tabular-nums text-ink-soft">
            {displayPercent !== null ? `${displayPercent}%` : "In progress"}
          </span>
        </div>

        <div
          role="progressbar"
          aria-label={headline}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={displayPercent ?? undefined}
          className="mt-2 h-2 w-full overflow-hidden rounded-full bg-paper-deep"
        >
          {displayPercent !== null ? (
            <div
              className="h-full rounded-full bg-maroon transition-[width] duration-300 ease-out"
              style={{ width: `${displayPercent}%` }}
            />
          ) : (
            <div className="progress-indeterminate h-full rounded-full bg-maroon/80" />
          )}
        </div>
      </div>

      {/* Compact editorial cooking-stage timeline */}
      <ol
        aria-label="Processing stages"
        className="mt-5 grid gap-2 border-t border-line/80 pt-4 sm:grid-cols-2 sm:gap-x-5 sm:gap-y-2.5"
      >
        {TIMELINE_STAGES.map((stage, idx) => {
          const isDone = activeStageIndex > idx;
          const isCurrent = activeStageIndex === idx;

          return (
            <li
              key={stage}
              aria-current={isCurrent ? "step" : undefined}
              className={`flex items-start gap-2.5 text-[0.84rem] leading-snug ${
                isCurrent
                  ? "font-semibold text-ink"
                  : isDone
                    ? "text-ink-soft"
                    : "text-muted/75"
              }`}
            >
              <span
                aria-hidden="true"
                className={`mt-0.5 flex size-4 shrink-0 items-center justify-center rounded-full border ${
                  isDone
                    ? "border-success bg-success text-paper"
                    : isCurrent
                      ? "border-maroon bg-maroon-tint"
                      : "border-line-strong bg-paper"
                }`}
              >
                {isDone ? (
                  <IconCheck size={10} strokeWidth={2.4} />
                ) : isCurrent ? (
                  <span className="size-1.5 rounded-full bg-maroon" />
                ) : null}
              </span>
              <span>{STAGE_LABELS[stage]}</span>
            </li>
          );
        })}
      </ol>

      {pollWarning ? (
        <p
          role="status"
          className="mt-4 flex items-center gap-2 rounded-md border border-saffron/45 bg-saffron-soft/45 px-3 py-2 text-[0.84rem] text-ink-soft"
        >
          <IconAlert size={15} className="shrink-0 text-maroon" />
          <span>{pollWarning}</span>
        </p>
      ) : null}
    </div>
  );
}
