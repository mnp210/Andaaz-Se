import { IconAlert, IconReplace } from "@/components/icons";
import type { ProcessingError } from "@/features/upload/use-recipe-processing";

const ERROR_TITLES: Record<ProcessingError["kind"], string> = {
  upload: "Could not upload this recording",
  start_processing: "Could not start recipe processing",
  poll_network: "Connection paused while checking progress",
  backend_job: "Unable to finish processing this recording",
  recipe_retrieval: "Recipe is ready, but could not be loaded",
  unexpected: "Something interrupted the process",
};

type ErrorStateProps = {
  error: ProcessingError;
  onRetryUpload?: () => void;
  onRetryProcessing?: () => void;
  onResumePolling?: () => void;
  onRetryRecipe?: () => void;
  onStartOver: () => void;
  onChooseAnother?: () => void;
};

export function ErrorState({
  error,
  onRetryUpload,
  onRetryProcessing,
  onResumePolling,
  onRetryRecipe,
  onStartOver,
  onChooseAnother,
}: ErrorStateProps) {
  const title = ERROR_TITLES[error.kind];

  return (
    <div
      role="alert"
      className="rounded-md border border-danger/30 bg-danger-tint/85 p-4 text-ink sm:p-5"
    >
      <div className="flex items-start gap-3">
        <IconAlert size={20} className="mt-0.5 shrink-0 text-danger" />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="font-sans text-[1rem] font-semibold tracking-normal text-danger">
              {title}
            </h3>
            {error.code ? (
              <span className="rounded bg-paper/80 px-2 py-0.5 font-mono text-[0.72rem] text-ink-soft">
                {error.code}
              </span>
            ) : null}
          </div>
          <p className="mt-1.5 text-[0.92rem] leading-relaxed text-ink-soft">{error.message}</p>

          <div className="mt-4 flex flex-wrap gap-2">
            {error.kind === "upload" && onRetryUpload ? (
              <button type="button" className="btn btn-solid" onClick={onRetryUpload}>
                Try uploading again
              </button>
            ) : null}

            {error.kind === "poll_network" && onResumePolling ? (
              <button type="button" className="btn btn-solid" onClick={onResumePolling}>
                Resume status check
              </button>
            ) : null}

            {error.kind === "recipe_retrieval" && onRetryRecipe ? (
              <button type="button" className="btn btn-solid" onClick={onRetryRecipe}>
                Retry loading recipe
              </button>
            ) : null}

            {error.kind === "backend_job" && (onRetryProcessing || onRetryUpload) ? (
              <button
                type="button"
                className="btn btn-solid"
                onClick={onRetryProcessing ?? onRetryUpload}
              >
                Try again
              </button>
            ) : null}

            {error.kind === "start_processing" || error.kind === "unexpected" ? (
              <button type="button" className="btn btn-solid" onClick={onStartOver}>
                Start over
              </button>
            ) : (
              <button type="button" className="btn btn-quiet" onClick={onStartOver}>
                Start over
              </button>
            )}

            {onChooseAnother && error.kind !== "recipe_retrieval" && error.kind !== "poll_network" ? (
              <button type="button" className="btn btn-quiet" onClick={onChooseAnother}>
                <IconReplace size={16} />
                Choose another video
              </button>
            ) : null}
          </div>
        </div>
      </div>
    </div>
  );
}
