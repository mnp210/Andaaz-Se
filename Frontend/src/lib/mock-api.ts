import { ApiClientError, validateJobResponse, validateRecipe } from "@/lib/api-client";
import { getMockScenario, type MockScenario } from "@/lib/config";
import type {
  HealthResponse,
  JobResponse,
  JobStage,
  JobStatus,
  ProcessResponse,
  Recipe,
  UploadProgressCallback,
  UploadResponse,
  UploadVideoOptions,
} from "@/lib/types";
import jobCompletedFixture from "@/mocks/job-completed.json";
import jobFailedFixture from "@/mocks/job-failed.json";
import jobProcessingFixture from "@/mocks/job-processing.json";
import recipeResponseFixture from "@/mocks/recipe-response.json";
import uploadResponseFixture from "@/mocks/upload-response.json";

interface MockStep {
  status: JobStatus;
  stage: JobStage;
  progress: number;
}

/**
 * Predictable stage sequence advanced on each getJob() poll so UI polling
 * (every 2-4s) can observe every contract stage deterministically.
 */
const SUCCESS_SEQUENCE: readonly MockStep[] = [
  { status: "queued", stage: "uploading", progress: 5 },
  { status: "processing", stage: "transcribing", progress: 20 },
  { status: "processing", stage: "extracting_frames", progress: 35 },
  {
    status: "processing",
    stage: (jobProcessingFixture.stage as JobStage) ?? "visual_analysis",
    progress: jobProcessingFixture.progress,
  },
  { status: "processing", stage: "aligning", progress: 70 },
  { status: "processing", stage: "generating_recipe", progress: 85 },
  { status: "processing", stage: "validating", progress: 95 },
  { status: "completed", stage: "completed", progress: 100 },
];

const FAILURE_SEQUENCE: readonly MockStep[] = [
  { status: "queued", stage: "uploading", progress: 5 },
  { status: "processing", stage: "transcribing", progress: 20 },
  {
    status: "failed",
    stage: (jobFailedFixture.stage as JobStage) ?? "visual_analysis",
    progress: jobFailedFixture.progress,
  },
];

interface MockJobState {
  jobId: string;
  videoId: string;
  scenario: MockScenario;
  pollCount: number;
}

const uploadedVideos = new Map<string, UploadResponse>();
const activeJobs = new Map<string, MockJobState>();
let sequenceCounter = 0;
let mockUploadStepDelayMs = 150;

/** Clears in-memory mock session state (used by deterministic tests). */
export function resetMockApiState(): void {
  uploadedVideos.clear();
  activeJobs.clear();
  sequenceCounter = 0;
  mockUploadStepDelayMs = 150;
}

/** Overrides the per-step delay for simulated mock upload progress (useful in tests). */
export function setMockUploadStepDelayMs(ms: number): void {
  mockUploadStepDelayMs = Math.max(0, ms);
}

function sleepAbortable(ms: number, signal?: AbortSignal): Promise<void> {
  if (ms <= 0) {
    return signal?.aborted
      ? Promise.reject(new ApiClientError("The upload was cancelled.", "UPLOAD_ABORTED"))
      : Promise.resolve();
  }

  return new Promise<void>((resolve, reject) => {
    if (signal?.aborted) {
      reject(new ApiClientError("The upload was cancelled.", "UPLOAD_ABORTED"));
      return;
    }

    const onAbort = () => {
      clearTimeout(timer);
      reject(new ApiClientError("The upload was cancelled.", "UPLOAD_ABORTED"));
    };

    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);

    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

function nextId(prefix: string): string {
  sequenceCounter += 1;
  return `${prefix}_${sequenceCounter}`;
}

export async function getHealth(): Promise<HealthResponse> {
  return { status: "ok" };
}

export async function uploadVideo(
  file: File,
  onProgressOrOptions?: UploadProgressCallback | UploadVideoOptions,
): Promise<UploadResponse> {
  const options: UploadVideoOptions =
    typeof onProgressOrOptions === "function"
      ? { onProgress: onProgressOrOptions }
      : (onProgressOrOptions ?? {});

  if (options.signal?.aborted) {
    throw new ApiClientError("The upload was cancelled.", "UPLOAD_ABORTED");
  }

  if (options.onProgress) {
    const total = file.size > 0 ? file.size : null;
    const ticks = [20, 55, 85, 100] as const;
    for (const percent of ticks) {
      await sleepAbortable(mockUploadStepDelayMs, options.signal);
      options.onProgress({
        percent,
        loaded: total ? Math.round((total * percent) / 100) : 0,
        total,
        indeterminate: false,
      });
    }
  }

  const videoId = sequenceCounter === 0 ? uploadResponseFixture.video_id : nextId("vid_mock");
  if (sequenceCounter === 0) {
    sequenceCounter = 1;
  }

  const response: UploadResponse = {
    video_id: videoId,
    filename: file.name || uploadResponseFixture.filename,
    status: "uploaded",
  };

  uploadedVideos.set(videoId, response);
  return { ...response };
}

export async function startProcessing(videoId: string): Promise<ProcessResponse> {
  if (!videoId.trim()) {
    throw new ApiClientError("A valid video_id is required to start processing.", "INVALID_VIDEO_ID", 400);
  }

  const jobId =
    activeJobs.size === 0 ? jobCompletedFixture.job_id : nextId("job_mock");

  activeJobs.set(jobId, {
    jobId,
    videoId,
    scenario: getMockScenario(),
    pollCount: 0,
  });

  return {
    job_id: jobId,
    video_id: videoId,
    status: "queued",
  };
}

export async function getJob(jobId: string): Promise<JobResponse> {
  const job = activeJobs.get(jobId);
  if (!job) {
    throw new ApiClientError(`Job "${jobId}" was not found.`, "JOB_NOT_FOUND", 404);
  }

  const sequence = job.scenario === "failure" ? FAILURE_SEQUENCE : SUCCESS_SEQUENCE;
  const index = Math.min(job.pollCount, sequence.length - 1);
  const step = sequence[index];
  job.pollCount += 1;

  if (step.status === "completed") {
    return validateJobResponse({
      ...jobCompletedFixture,
      job_id: job.jobId,
    });
  }

  if (step.status === "failed") {
    return validateJobResponse({
      ...jobFailedFixture,
      job_id: job.jobId,
    });
  }

  return validateJobResponse({
    job_id: job.jobId,
    status: step.status,
    stage: step.stage,
    progress: step.progress,
    recipe_id: null,
    error: null,
  });
}

export async function getRecipe(recipeId: string): Promise<Recipe> {
  if (recipeId !== recipeResponseFixture.recipe_id) {
    throw new ApiClientError(`Recipe "${recipeId}" was not found.`, "RECIPE_NOT_FOUND", 404);
  }

  // Deep-clone fixture data so callers cannot mutate shared mock state.
  const cloned = structuredClone(recipeResponseFixture);
  return validateRecipe(cloned);
}
