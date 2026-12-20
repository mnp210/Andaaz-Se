"use client";

import { useCallback, useEffect, useId, useRef, useState, type ChangeEvent } from "react";
import { ErrorState } from "@/components/ErrorState";
import {
  IconAlert,
  IconArrowRight,
  IconBook,
  IconCheck,
  IconClose,
  IconReplace,
  IconVideo,
} from "@/components/icons";
import { ProcessingStatus } from "@/components/ProcessingStatus";
import { useFileDrop } from "@/features/upload/use-file-drop";
import { useRecipeProcessing } from "@/features/upload/use-recipe-processing";
import { useVideoSelection } from "@/features/upload/use-video-selection";
import {
  ACCEPTED_VIDEO_TYPES,
  MAX_VIDEO_DURATION_MINUTES,
  validateVideoDuration,
} from "@/features/upload/validate-video-file";
import { VideoPreview } from "@/features/upload/VideoPreview";
import { isMockMode, type Recipe } from "@/lib/api";
import { formatFileSize } from "@/lib/format-file-size";
import { describeDuration, formatTime } from "@/lib/format-time";

/** "kitchen.MOV" -> "MOV"; falls back to the MIME subtype. */
function formatLabel(file: File): string {
  const ext = file.name.includes(".") ? file.name.split(".").pop() : "";
  if (ext) return ext.toUpperCase();
  return file.type.replace("video/", "").toUpperCase() || "Video";
}

export type VideoSelectionHandle = ReturnType<typeof useVideoSelection>;
export type RecipeProcessingHandle = ReturnType<typeof useRecipeProcessing>;

export type UploadPanelProps = {
  /** Called once the backend completes and the validated Recipe object is retrieved. */
  onRecipeReady?: (recipe: Recipe) => void;
  /** Called when the user selects "View your recipe" from the prepared confirmation. */
  onViewRecipe?: (recipe: Recipe) => void;
  /** Optional shared video duration callback (preserves metadata for Stage 5). */
  onDurationMeasured?: (seconds: number) => void;
  /** Optional lifted selection state so source video metadata survives view switches. */
  videoSelection?: VideoSelectionHandle;
  /** Optional lifted processing state so completed Recipe data survives view switches. */
  processingController?: RecipeProcessingHandle;
};

type UploadPanelInnerProps = Omit<
  UploadPanelProps,
  "videoSelection" | "processingController"
> & {
  videoSelection: VideoSelectionHandle;
  processingController: RecipeProcessingHandle;
};

function UploadPanelInner({
  onViewRecipe,
  onDurationMeasured,
  videoSelection,
  processingController,
}: UploadPanelInnerProps) {
  const inputId = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const chooseButtonRef = useRef<HTMLButtonElement>(null);
  const fileNameRef = useRef<HTMLHeadingElement>(null);
  const pendingFocus = useRef<"selected" | "empty" | null>(null);

  const { selected, error: selectionError, select, clear, dismissError } = videoSelection;
  const {
    state: processing,
    syncFilePresence,
    start,
    retryProcessing,
    resumePolling,
    retryRecipeRetrieval,
    reset: resetProcessing,
  } = processingController;

  const [duration, setDuration] = useState<{ url: string; seconds: number } | null>(null);
  const [announcement, setAnnouncement] = useState("");

  const isBusy =
    processing.phase === "uploading" ||
    processing.phase === "starting" ||
    processing.phase === "queued" ||
    processing.phase === "processing" ||
    processing.phase === "loading_recipe";

  const acceptFiles = useCallback(
    (files: FileList | null) => {
      if (isBusy) return;
      if (select(files) && files?.[0]) {
        syncFilePresence(true);
        pendingFocus.current = "selected";
        setAnnouncement(`Selected ${files[0].name}, ${formatFileSize(files[0].size)}.`);
      }
    },
    [isBusy, select, syncFilePresence],
  );

  const { isDragging, dropHandlers } = useFileDrop(acceptFiles);

  const openPicker = () => {
    if (isBusy) return;
    inputRef.current?.click();
  };

  const onInputChange = (event: ChangeEvent<HTMLInputElement>) => {
    acceptFiles(event.target.files);
    // Reset so choosing the same file again still fires a change event.
    event.target.value = "";
  };

  const removeSelection = () => {
    resetProcessing(false);
    clear();
    setDuration(null);
    pendingFocus.current = "empty";
    setAnnouncement("Recording removed. You can choose another video.");
  };

  const seconds = selected && duration?.url === selected.previewUrl ? duration.seconds : null;
  const clock = seconds === null ? null : formatTime(seconds);
  const spokenDuration = seconds === null ? null : describeDuration(seconds);
  const durationValidation = seconds === null ? null : validateVideoDuration(seconds);
  const isDurationExceeded = durationValidation !== null && !durationValidation.ok;

  const handlePreserveClick = () => {
    if (!selected || isBusy || isDurationExceeded) return;
    setAnnouncement("Uploading your recording to preserve the recipe.");
    void start(selected.file);
  };

  const handleStartOverWithSameFile = () => {
    resetProcessing(Boolean(selected));
    setAnnouncement("Ready to try preserving this recording again.");
  };

  // Keep keyboard focus somewhere sensible when the panel swaps between empty and selected.
  useEffect(() => {
    if (pendingFocus.current === "selected") fileNameRef.current?.focus();
    if (pendingFocus.current === "empty") chooseButtonRef.current?.focus();
    pendingFocus.current = null;
  }, [selected]);

  const isProcessingStage =
    processing.phase === "starting" ||
    processing.phase === "queued" ||
    processing.phase === "processing" ||
    processing.phase === "loading_recipe";

  return (
    <div
      {...dropHandlers}
      className="relative rounded-lg border border-line bg-paper p-2.5 shadow-page sm:p-3"
    >
      <label htmlFor={inputId} className="sr-only">
        Choose a cooking video
      </label>
      <input
        ref={inputRef}
        id={inputId}
        type="file"
        accept={ACCEPTED_VIDEO_TYPES}
        tabIndex={-1}
        disabled={isBusy}
        className="sr-only"
        onChange={onInputChange}
      />

      {selected || processing.phase !== "idle" ? (
        <div className="space-y-4">
          {/* Keep the selected recording preview available during selection, upload, and failures */}
          {selected && processing.phase !== "completed" ? (
            <VideoPreview
              key={selected.previewUrl}
              src={selected.previewUrl}
              fileName={selected.file.name}
              onDuration={(value) => {
                setDuration({ url: selected.previewUrl, seconds: value });
                onDurationMeasured?.(value);
              }}
            />
          ) : null}

          {/* File header + Replace / Remove controls (hidden once completed, disabled while busy) */}
          {selected && processing.phase !== "completed" ? (
            <div className="flex flex-col gap-4 px-2 pt-1 sm:flex-row sm:items-start sm:justify-between sm:px-3">
              <div className="min-w-0">
                <p className="flex items-center gap-1.5 text-[0.8rem] font-semibold uppercase tracking-[0.14em] text-success">
                  <IconCheck size={15} />
                  Recording selected
                </p>
                <h3
                  ref={fileNameRef}
                  tabIndex={-1}
                  title={selected.file.name}
                  className="mt-1.5 truncate font-sans text-[1.12rem] font-semibold tracking-normal text-ink"
                >
                  {selected.file.name}
                </h3>
                <dl className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-[0.88rem] text-muted">
                  <div className="flex gap-1">
                    <dt className="sr-only">Size</dt>
                    <dd>{formatFileSize(selected.file.size)}</dd>
                  </div>
                  {clock ? (
                    <div className="flex gap-1">
                      <dt className="sr-only">Length</dt>
                      <dd>
                        <span aria-hidden="true">{clock}</span>
                        <span className="sr-only">{spokenDuration}</span>
                      </dd>
                    </div>
                  ) : null}
                  <div className="flex gap-1">
                    <dt className="sr-only">Format</dt>
                    <dd>{formatLabel(selected.file)}</dd>
                  </div>
                </dl>
              </div>

              <div className="flex shrink-0 flex-wrap gap-2">
                <button
                  type="button"
                  disabled={isBusy}
                  className="btn btn-quiet flex-1 disabled:cursor-not-allowed disabled:opacity-50 sm:flex-none"
                  onClick={openPicker}
                >
                  <IconReplace size={17} />
                  Replace
                </button>
                <button
                  type="button"
                  disabled={isBusy}
                  className="btn btn-quiet flex-1 disabled:cursor-not-allowed disabled:opacity-50 sm:flex-none"
                  onClick={removeSelection}
                  aria-label={`Remove ${selected.file.name}`}
                >
                  <IconClose size={17} />
                  Remove
                </button>
              </div>
            </div>
          ) : null}

          {/* Primary action in Selected state */}
          {processing.phase === "selected" ? (
            isDurationExceeded && durationValidation && !durationValidation.ok ? (
              <div
                role="alert"
                className="mx-2 mb-1 flex items-start gap-3 rounded-md border border-danger/30 bg-danger-tint/85 px-4 py-3.5 text-ink sm:mx-3"
              >
                <IconAlert size={18} className="mt-0.5 shrink-0 text-danger" />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="text-[0.9rem] font-semibold text-danger">
                      Recording exceeds the {MAX_VIDEO_DURATION_MINUTES}-minute limit
                    </p>
                    <span className="rounded bg-paper/80 px-2 py-0.5 font-mono text-[0.72rem] text-ink-soft">
                      {durationValidation.code}
                    </span>
                  </div>
                  <p className="mt-1 text-[0.88rem] leading-relaxed text-ink-soft">
                    {durationValidation.message}
                  </p>
                </div>
              </div>
            ) : (
              <div className="mx-2 mb-1 flex flex-col gap-3 rounded-md bg-paper-deep px-4 py-3.5 sm:mx-3 sm:flex-row sm:items-center sm:justify-between">
                <div className="min-w-0">
                  <p className="text-[0.9rem] leading-relaxed text-ink-soft">
                    Ready when you are. Make sure the cook and the pan are both in view.
                  </p>
                  {isMockMode ? (
                    <p className="mt-1 text-[0.78rem] font-medium text-muted">
                      Demo mode · Simulated processing
                    </p>
                  ) : null}
                </div>
                <button
                  type="button"
                  className="btn btn-solid shrink-0"
                  onClick={handlePreserveClick}
                >
                  Preserve this recipe
                  <IconArrowRight size={16} className="btn-arrow" />
                </button>
              </div>
            )
          ) : null}

          {/* File upload progress state (browser upload bytes, separate from backend processing %) */}
          {processing.phase === "uploading" ? (
            <div
              className="mx-2 mb-1 rounded-md border border-line bg-cream/65 p-4 sm:mx-3"
              aria-busy="true"
              aria-live="polite"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-[0.8rem] font-semibold uppercase tracking-[0.14em] text-maroon">
                  Uploading recording
                </p>
                {isMockMode ? (
                  <span className="rounded-full border border-saffron/45 bg-saffron-soft/55 px-2.5 py-0.5 text-[0.72rem] font-medium text-ink-soft">
                    Demo mode · Simulated processing
                  </span>
                ) : null}
              </div>

              <div className="mt-3 flex items-baseline justify-between gap-3 text-[0.88rem] text-ink-soft">
                <span>
                  {isMockMode
                    ? "Simulating video upload in demo mode…"
                    : processing.uploadProgress?.indeterminate
                      ? "Sending your recording to Andaaz Se…"
                      : "Sending your recording to Andaaz Se"}
                </span>
                <span className="shrink-0 font-semibold tabular-nums text-ink">
                  {processing.uploadProgress &&
                  !processing.uploadProgress.indeterminate &&
                  processing.uploadProgress.percent !== null
                    ? `${processing.uploadProgress.percent}%`
                    : "Uploading…"}
                </span>
              </div>

              <div
                role="progressbar"
                aria-label="Video upload progress"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={
                  processing.uploadProgress && !processing.uploadProgress.indeterminate
                    ? (processing.uploadProgress.percent ?? undefined)
                    : undefined
                }
                className="mt-2 h-2 w-full overflow-hidden rounded-full bg-paper-deep"
              >
                {processing.uploadProgress &&
                !processing.uploadProgress.indeterminate &&
                processing.uploadProgress.percent !== null ? (
                  <div
                    className="h-full rounded-full bg-maroon transition-[width] duration-200 ease-out"
                    style={{ width: `${processing.uploadProgress.percent}%` }}
                  />
                ) : (
                  <div className="progress-indeterminate h-full rounded-full bg-maroon/80" />
                )}
              </div>
            </div>
          ) : null}

          {/* Backend job processing timeline (starting / queued / processing / loading_recipe) */}
          {isProcessingStage ? (
            <div className="mx-2 mb-1 sm:mx-3">
              <ProcessingStatus
                phase={
                  processing.phase as "starting" | "queued" | "processing" | "loading_recipe"
                }
                job={processing.job}
                fileName={selected?.file.name ?? "Uploaded recording"}
                pollWarning={processing.pollWarning}
                isDemoMode={isMockMode}
              />
            </div>
          ) : null}

          {/* Error state (preserves selected video & preview) */}
          {processing.phase === "failed" && processing.error ? (
            <div className="mx-2 mb-1 sm:mx-3">
              <ErrorState
                error={processing.error}
                onRetryUpload={handlePreserveClick}
                onRetryProcessing={
                  processing.videoId ? () => void retryProcessing() : handlePreserveClick
                }
                onResumePolling={() => void resumePolling()}
                onRetryRecipe={() => void retryRecipeRetrieval()}
                onStartOver={handleStartOverWithSameFile}
                onChooseAnother={openPicker}
              />
            </div>
          ) : null}

          {/* Completed confirmation -> Stage 4 handoff */}
          {processing.phase === "completed" && processing.recipe ? (
            <div className="rounded-md border border-line bg-cream/55 p-5 sm:p-6">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="flex items-center gap-1.5 text-[0.78rem] font-semibold uppercase tracking-[0.14em] text-success">
                  <IconCheck size={15} />
                  Recipe prepared
                </p>
                {isMockMode ? (
                  <span className="rounded-full border border-saffron/45 bg-saffron-soft/55 px-2.5 py-0.5 text-[0.72rem] font-medium text-ink-soft">
                    Demo mode · Simulated processing
                  </span>
                ) : null}
              </div>

              <h3 className="mt-3 font-display text-[1.7rem] leading-tight text-ink sm:text-[1.95rem]">
                {processing.recipe.title}
              </h3>

              <p className="mt-2.5 text-[0.95rem] leading-relaxed text-ink-soft">
                {processing.recipe.summary}
              </p>

              <p className="mt-4 text-[0.84rem] text-muted">
                {processing.recipe.ingredients.length}{" "}
                {processing.recipe.ingredients.length === 1 ? "ingredient" : "ingredients"} ·{" "}
                {processing.recipe.steps.length}{" "}
                {processing.recipe.steps.length === 1 ? "step" : "steps"} captured from{" "}
                <span className="font-medium text-ink-soft">
                  {selected?.file.name ?? "your recording"}
                </span>
              </p>

              {processing.recipe.warnings.length > 0 ? (
                <div className="mt-4 rounded-md border border-saffron/45 bg-saffron-soft/35 px-3.5 py-2.5 text-[0.84rem] leading-relaxed text-ink-soft">
                  {processing.recipe.warnings[0]}
                </div>
              ) : null}

              <div className="mt-5 flex flex-wrap items-center gap-3 border-t border-line pt-4">
                {onViewRecipe ? (
                  <button
                    type="button"
                    className="btn btn-solid"
                    onClick={() => onViewRecipe(processing.recipe!)}
                  >
                    <IconBook size={17} />
                    View your recipe
                    <IconArrowRight size={16} className="btn-arrow" />
                  </button>
                ) : null}

                <button
                  type="button"
                  className="btn btn-quiet"
                  onClick={removeSelection}
                >
                  Preserve another recording
                </button>
              </div>
            </div>
          ) : null}

          {isDragging && !isBusy ? (
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-2.5 flex items-center justify-center rounded-md border-2 border-dashed border-maroon bg-paper/92 sm:inset-3"
            >
              <p className="font-display text-2xl text-maroon">Release to replace this recording</p>
            </div>
          ) : null}
        </div>
      ) : (
        <div
          className={`flex min-h-[21rem] flex-col items-center justify-center rounded-md border-2 border-dashed px-6 py-12 text-center transition-colors duration-200 sm:min-h-[24rem] ${
            isDragging ? "border-maroon bg-maroon-tint/60" : "border-line-strong bg-cream/40"
          }`}
        >
          <span
            className={`flex size-16 items-center justify-center rounded-full transition-transform duration-300 ease-out ${
              isDragging ? "-translate-y-1 bg-maroon text-paper" : "bg-maroon-tint text-maroon"
            }`}
          >
            <IconVideo size={28} />
          </span>
          <h3 className="mt-6 text-[1.75rem] leading-tight text-ink sm:text-[2rem]">
            {isDragging ? "Release to add this recording" : "Drop a cooking video here"}
          </h3>
          <p className="mt-2 text-ink-soft">or choose one from your phone or computer.</p>
          <button ref={chooseButtonRef} type="button" className="btn btn-solid mt-7" onClick={openPicker}>
            <IconVideo size={18} />
            Choose a video
          </button>
          <p className="mt-5 text-[0.85rem] text-muted">
            One video file at a time · Up to {MAX_VIDEO_DURATION_MINUTES} minutes.
            {isMockMode ? " Demo mode · Simulated processing." : ""}
          </p>
        </div>
      )}

      {selectionError ? (
        <div
          role="alert"
          className="mt-3 flex items-start gap-3 rounded-md border border-danger/25 bg-danger-tint py-2 pl-4 pr-2 text-[0.92rem] text-danger"
        >
          <IconAlert size={18} className="mt-[0.6rem] shrink-0" />
          <p className="flex-1 py-2 leading-snug">{selectionError}</p>
          <button
            type="button"
            onClick={dismissError}
            aria-label="Dismiss message"
            className="flex size-11 shrink-0 items-center justify-center rounded-md hover:bg-danger/10"
          >
            <IconClose size={16} />
          </button>
        </div>
      ) : null}

      <p aria-live="polite" className="sr-only">
        {announcement}
      </p>
    </div>
  );
}

function UploadPanelStandalone({ onRecipeReady, ...rest }: UploadPanelProps) {
  const videoSelection = useVideoSelection();
  const processingController = useRecipeProcessing(Boolean(videoSelection.selected), {
    onRecipeReady,
  });

  return (
    <UploadPanelInner
      {...rest}
      videoSelection={videoSelection}
      processingController={processingController}
    />
  );
}

/**
 * Lets someone choose a cooking recording by picker or drag-and-drop, preview it,
 * upload it with real progress feedback, track backend processing stages, and
 * hand off the validated Recipe object to Stage 4 presentation.
 */
export function UploadPanel(props: UploadPanelProps) {
  if (props.videoSelection && props.processingController) {
    return (
      <UploadPanelInner
        {...props}
        videoSelection={props.videoSelection}
        processingController={props.processingController}
      />
    );
  }
  return <UploadPanelStandalone {...props} />;
}
