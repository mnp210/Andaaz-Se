"use client";

import { useCallback, useEffect, useState } from "react";
import {
  ApiClientError,
  getJob,
  getRecipe,
  startProcessing,
  uploadVideo,
  type JobResponse,
  type Recipe,
  type UploadProgress,
} from "@/lib/api";

export const DEFAULT_POLL_INTERVAL_MS = 2500;
export const DEFAULT_MAX_TRANSIENT_POLL_RETRIES = 3;
export const ACTIVE_JOB_STORAGE_KEY = "andaaz_se_active_job_v1";

interface PersistedActiveJob {
  jobId: string;
  videoId: string | null;
}

function readPersistedJob(): PersistedActiveJob | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.sessionStorage.getItem(ACTIVE_JOB_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<PersistedActiveJob>;
    if (typeof parsed.jobId === "string" && parsed.jobId.length > 0) {
      return {
        jobId: parsed.jobId,
        videoId: typeof parsed.videoId === "string" ? parsed.videoId : null,
      };
    }
    return null;
  } catch {
    return null;
  }
}

function writePersistedJob(entry: PersistedActiveJob | null): void {
  if (typeof window === "undefined") return;
  try {
    if (entry === null) {
      window.sessionStorage.removeItem(ACTIVE_JOB_STORAGE_KEY);
    } else {
      window.sessionStorage.setItem(ACTIVE_JOB_STORAGE_KEY, JSON.stringify(entry));
    }
  } catch {
    // Ignore storage quota / private-mode restrictions
  }
}

export type ProcessingPhase =
  | "idle"
  | "selected"
  | "uploading"
  | "starting"
  | "queued"
  | "processing"
  | "loading_recipe"
  | "completed"
  | "failed";

export type FailureKind =
  | "upload"
  | "start_processing"
  | "poll_network"
  | "backend_job"
  | "recipe_retrieval"
  | "unexpected";

export interface ProcessingError {
  kind: FailureKind;
  message: string;
  code?: string;
}

export interface RecipeProcessingState {
  phase: ProcessingPhase;
  /** Real or simulated browser upload bytes progress. Cleared once upload completes. */
  uploadProgress: UploadProgress | null;
  videoId: string | null;
  jobId: string | null;
  /** Latest backend job snapshot from GET /api/v1/jobs/{job_id}. */
  job: JobResponse | null;
  recipeId: string | null;
  /** Complete validated Recipe object retained for Stage 4 presentation. */
  recipe: Recipe | null;
  error: ProcessingError | null;
  /** Non-fatal notice shown during bounded transient polling retries. */
  pollWarning: string | null;
}

export interface RecipeProcessingOptions {
  pollIntervalMs?: number;
  maxTransientPollRetries?: number;
  onRecipeReady?: (recipe: Recipe) => void;
  /** Persist active job_id in sessionStorage so page refresh resumes polling. */
  persistSession?: boolean;
}

export function createInitialProcessingState(hasSelectedFile = false): RecipeProcessingState {
  return {
    phase: hasSelectedFile ? "selected" : "idle",
    uploadProgress: null,
    videoId: null,
    jobId: null,
    job: null,
    recipeId: null,
    recipe: null,
    error: null,
    pollWarning: null,
  };
}

function toSafeError(err: unknown, fallbackMessage: string): { message: string; code?: string } {
  if (err instanceof ApiClientError) {
    return { message: err.message, code: err.code };
  }
  if (process.env.NODE_ENV !== "production" && err instanceof Error) {
    console.error("[Andaaz Se] Unexpected processing error:", err);
  }
  return { message: fallbackMessage, code: "UNEXPECTED_ERROR" };
}

function isActivePhase(phase: ProcessingPhase): boolean {
  return (
    phase === "uploading" ||
    phase === "starting" ||
    phase === "queued" ||
    phase === "processing" ||
    phase === "loading_recipe"
  );
}

/**
 * Framework-agnostic controller for the full Stage 3 workflow:
 * upload -> startProcessing -> recursive setTimeout job polling -> getRecipe.
 *
 * Uses a monotonically increasing runId token so stale async responses from a
 * cancelled or reset run can never mutate state or schedule new timers.
 */
export class RecipeProcessingController {
  private state: RecipeProcessingState;
  private readonly listeners = new Set<(state: RecipeProcessingState) => void>();
  private readonly pollIntervalMs: number;
  private readonly maxTransientPollRetries: number;
  private readonly onRecipeReady?: (recipe: Recipe) => void;
  private readonly persistSession: boolean;

  private runId = 0;
  private destroyed = false;
  private pollTimer: ReturnType<typeof setTimeout> | null = null;
  private abortController: AbortController | null = null;
  private consecutivePollErrors = 0;

  constructor(hasSelectedFile = false, options: RecipeProcessingOptions = {}) {
    this.state = createInitialProcessingState(hasSelectedFile);
    this.pollIntervalMs = options.pollIntervalMs ?? DEFAULT_POLL_INTERVAL_MS;
    this.maxTransientPollRetries =
      options.maxTransientPollRetries ?? DEFAULT_MAX_TRANSIENT_POLL_RETRIES;
    this.onRecipeReady = options.onRecipeReady;
    this.persistSession = options.persistSession ?? false;
  }

  getState(): RecipeProcessingState {
    return this.state;
  }

  subscribe(listener: (state: RecipeProcessingState) => void): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  private setState(next: RecipeProcessingState): void {
    if (this.destroyed) return;
    this.state = next;
    for (const listener of this.listeners) {
      listener(next);
    }
  }

  private clearPollTimer(): void {
    if (this.pollTimer !== null) {
      clearTimeout(this.pollTimer);
      this.pollTimer = null;
    }
  }

  private cancelInFlight(): void {
    this.runId += 1;
    this.clearPollTimer();
    this.consecutivePollErrors = 0;
    if (this.abortController) {
      this.abortController.abort();
      this.abortController = null;
    }
  }

  private isStale(token: number): boolean {
    return this.destroyed || token !== this.runId;
  }

  /** Synchronises idle/selected state when the user picks, replaces, or removes a file. */
  syncFilePresence(hasFile: boolean): void {
    if (isActivePhase(this.state.phase)) {
      this.cancelInFlight();
    }
    if (this.persistSession) {
      writePersistedJob(null);
    }
    this.setState(createInitialProcessingState(hasFile));
  }

  /** Resets back to the selected file (preserving the user's video & preview) or idle. */
  reset(hasSelectedFile: boolean): void {
    this.cancelInFlight();
    if (this.persistSession) {
      writePersistedJob(null);
    }
    this.setState(createInitialProcessingState(hasSelectedFile));
  }

  /** Restores and resumes polling an active job saved before a page refresh. */
  resumeFromSession(): void {
    if (!this.persistSession || this.destroyed || this.state.phase === "completed") {
      return;
    }

    // Handle React Strict Mode double-mount in dev mode:
    // Mount 1 sets phase="processing" + jobId, unmount cancels in-flight poll,
    // and Mount 2 revives and must restart polling for that same jobId.
    if (
      this.state.phase === "processing" &&
      this.state.jobId &&
      this.pollTimer === null &&
      this.abortController === null
    ) {
      const token = this.runId;
      void this.pollOnce(this.state.jobId, token);
      return;
    }

    if (isActivePhase(this.state.phase) || this.state.jobId) {
      return;
    }
    const saved = readPersistedJob();
    if (!saved) return;

    this.cancelInFlight();
    const token = this.runId;
    this.consecutivePollErrors = 0;
    this.setState({
      ...createInitialProcessingState(false),
      phase: "processing",
      videoId: saved.videoId,
      jobId: saved.jobId,
    });
    void this.pollOnce(saved.jobId, token);
  }

  /** Re-enables the controller after React Strict Mode double-effect remounts. */
  revive(): void {
    this.destroyed = false;
  }

  /** Cleans up all timers and aborts any active upload on unmount. */
  destroy(): void {
    this.cancelInFlight();
    this.destroyed = true;
    this.listeners.clear();
  }

  /**
   * Starts upload -> startProcessing -> polling for the selected File.
   * Ignores duplicate invocations while a run is already active.
   */
  async start(file: File): Promise<void> {
    if (this.destroyed || isActivePhase(this.state.phase)) {
      return;
    }

    this.cancelInFlight();
    const token = this.runId;
    const controller = new AbortController();
    this.abortController = controller;

    this.setState({
      phase: "uploading",
      uploadProgress: { percent: 0, loaded: 0, total: file.size || null, indeterminate: false },
      videoId: null,
      jobId: null,
      job: null,
      recipeId: null,
      recipe: null,
      error: null,
      pollWarning: null,
    });

    let videoId: string;
    try {
      const uploaded = await uploadVideo(file, {
        signal: controller.signal,
        onProgress: (progress) => {
          if (this.isStale(token)) return;
          this.setState({
            ...this.state,
            phase: "uploading",
            uploadProgress: progress,
          });
        },
      });
      if (this.isStale(token)) return;
      videoId = uploaded.video_id;
    } catch (err) {
      if (this.isStale(token)) return;
      const safe = toSafeError(err, "Unable to upload this recording. Please try again.");
      this.setState({
        ...this.state,
        phase: "failed",
        uploadProgress: null,
        error: { kind: "upload", message: safe.message, code: safe.code },
      });
      return;
    } finally {
      if (this.abortController === controller) {
        this.abortController = null;
      }
    }

    // Upload finished: clear uploadProgress so browser bytes % is never mixed with backend progress.
    this.setState({
      ...this.state,
      phase: "starting",
      uploadProgress: null,
      videoId,
      error: null,
      pollWarning: null,
    });

    await this.submitProcessingJob(videoId, token);
  }

  private async submitProcessingJob(videoId: string, token: number): Promise<void> {
    try {
      const proc = await startProcessing(videoId);
      if (this.isStale(token)) return;

      this.setState({
        ...this.state,
        phase: "queued",
        videoId,
        jobId: proc.job_id,
        job: null,
        error: null,
        pollWarning: null,
      });
      if (this.persistSession) {
        writePersistedJob({ jobId: proc.job_id, videoId });
      }

      this.consecutivePollErrors = 0;
      await this.pollOnce(proc.job_id, token);
    } catch (err) {
      if (this.isStale(token)) return;
      const safe = toSafeError(
        err,
        "Your recording uploaded, but processing could not be started. Please start over.",
      );
      this.setState({
        ...this.state,
        phase: "failed",
        error: { kind: "start_processing", message: safe.message, code: safe.code },
      });
    }
  }

  private scheduleNextPoll(jobId: string, token: number): void {
    this.clearPollTimer();
    if (this.isStale(token)) return;

    this.pollTimer = setTimeout(() => {
      this.pollTimer = null;
      if (this.isStale(token)) return;
      void this.pollOnce(jobId, token);
    }, this.pollIntervalMs);
  }

  private async pollOnce(jobId: string, token: number): Promise<void> {
    if (this.isStale(token)) return;

    try {
      const job = await getJob(jobId);
      if (this.isStale(token)) return;

      this.consecutivePollErrors = 0;

      if (job.status === "completed") {
        this.clearPollTimer();
        const recipeId = job.recipe_id;
        if (!recipeId) {
          this.setState({
            ...this.state,
            phase: "failed",
            job,
            pollWarning: null,
            error: {
              kind: "recipe_retrieval",
              message: "Processing finished, but no recipe reference was returned.",
              code: "MISSING_RECIPE_ID",
            },
          });
          return;
        }

        this.setState({
          ...this.state,
          phase: "loading_recipe",
          job,
          recipeId,
          pollWarning: null,
          error: null,
        });

        await this.loadRecipe(recipeId, token);
        return;
      }

      if (job.status === "failed") {
        this.clearPollTimer();
        if (this.persistSession) {
          writePersistedJob(null);
        }
        this.setState({
          ...this.state,
          phase: "failed",
          job,
          pollWarning: null,
          error: {
            kind: "backend_job",
            message: job.error?.message ?? "Unable to process this video.",
            code: job.error?.code ?? "VIDEO_PROCESSING_FAILED",
          },
        });
        return;
      }

      // Still queued or processing -> update state and schedule next poll recursively.
      this.setState({
        ...this.state,
        phase: job.status === "queued" ? "queued" : "processing",
        job,
        pollWarning: null,
        error: null,
      });

      this.scheduleNextPoll(jobId, token);
    } catch (err) {
      if (this.isStale(token)) return;

      const isNetworkError = err instanceof ApiClientError && err.code === "NETWORK_ERROR";
      if (isNetworkError) {
        this.consecutivePollErrors += 1;
        if (this.consecutivePollErrors < this.maxTransientPollRetries) {
          this.setState({
            ...this.state,
            pollWarning:
              "Connection hiccup while checking processing status. Retrying automatically…",
          });
          this.scheduleNextPoll(jobId, token);
          return;
        }

        this.clearPollTimer();
        this.setState({
          ...this.state,
          phase: "failed",
          pollWarning: null,
          error: {
            kind: "poll_network",
            message:
              "We lost connection while checking your video’s progress. Your recording may still be processing—resume checking status below.",
            code: "NETWORK_ERROR",
          },
        });
        return;
      }

      this.clearPollTimer();
      const safe = toSafeError(err, "Unable to check processing status right now.");
      this.setState({
        ...this.state,
        phase: "failed",
        pollWarning: null,
        error: { kind: "unexpected", message: safe.message, code: safe.code },
      });
    }
  }

  /** Resumes polling an existing job_id after a network interruption without re-uploading. */
  async resumePolling(): Promise<void> {
    const jobId = this.state.jobId;
    if (this.destroyed || !jobId || isActivePhase(this.state.phase)) {
      return;
    }

    this.cancelInFlight();
    const token = this.runId;
    this.consecutivePollErrors = 0;

    this.setState({
      ...this.state,
      phase: this.state.job?.status === "processing" ? "processing" : "queued",
      error: null,
      pollWarning: null,
    });

    await this.pollOnce(jobId, token);
  }

  private async loadRecipe(recipeId: string, token: number): Promise<void> {
    if (this.isStale(token)) return;

    try {
      const recipe = await getRecipe(recipeId);
      if (this.isStale(token)) return;
      if (this.persistSession) {
        writePersistedJob(null);
      }

      this.setState({
        ...this.state,
        phase: "completed",
        recipeId,
        recipe,
        error: null,
        pollWarning: null,
      });

      this.onRecipeReady?.(recipe);
    } catch (err) {
      if (this.isStale(token)) return;
      const safe = toSafeError(
        err,
        "Your recipe was prepared, but we couldn’t load it just now. Please retry loading.",
      );
      this.setState({
        ...this.state,
        phase: "failed",
        recipeId,
        error: { kind: "recipe_retrieval", message: safe.message, code: safe.code },
      });
    }
  }

  /** Retries processing for an already-uploaded video_id so completed backend stages are reused. */
  async retryProcessing(): Promise<void> {
    const videoId = this.state.videoId;
    if (this.destroyed || !videoId || isActivePhase(this.state.phase)) {
      return;
    }

    this.cancelInFlight();
    const token = this.runId;

    this.setState({
      ...this.state,
      phase: "starting",
      uploadProgress: null,
      jobId: null,
      job: null,
      error: null,
      pollWarning: null,
    });

    await this.submitProcessingJob(videoId, token);
  }

  /** Retries GET /api/v1/recipes/{recipe_id} without re-uploading or restarting processing. */
  async retryRecipeRetrieval(): Promise<void> {
    const recipeId = this.state.recipeId;
    if (this.destroyed || !recipeId || isActivePhase(this.state.phase)) {
      return;
    }

    this.cancelInFlight();
    const token = this.runId;

    this.setState({
      ...this.state,
      phase: "loading_recipe",
      error: null,
      pollWarning: null,
    });

    await this.loadRecipe(recipeId, token);
  }
}

/**
 * React hook wrapping RecipeProcessingController with automatic cleanup on unmount.
 */
export function useRecipeProcessing(
  hasSelectedFile: boolean,
  options: RecipeProcessingOptions = {},
) {
  const [controller] = useState(() => new RecipeProcessingController(hasSelectedFile, options));
  const [state, setState] = useState<RecipeProcessingState>(() => controller.getState());

  useEffect(() => {
    controller.revive();
    const unsubscribe = controller.subscribe(setState);
    controller.resumeFromSession();
    return () => {
      unsubscribe();
      controller.destroy();
    };
  }, [controller]);

  const syncFilePresence = useCallback(
    (present: boolean) => {
      controller.syncFilePresence(present);
    },
    [controller],
  );

  const start = useCallback(
    (file: File) => {
      return controller.start(file);
    },
    [controller],
  );

  const resumePolling = useCallback(() => {
    return controller.resumePolling();
  }, [controller]);

  const retryProcessing = useCallback(() => {
    return controller.retryProcessing();
  }, [controller]);

  const retryRecipeRetrieval = useCallback(() => {
    return controller.retryRecipeRetrieval();
  }, [controller]);

  const reset = useCallback(
    (present: boolean) => {
      controller.reset(present);
    },
    [controller],
  );

  return {
    state,
    syncFilePresence,
    start,
    retryProcessing,
    resumePolling,
    retryRecipeRetrieval,
    reset,
  };
}
