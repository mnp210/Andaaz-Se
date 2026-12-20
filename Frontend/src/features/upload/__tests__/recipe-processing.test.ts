import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ACTIVE_JOB_STORAGE_KEY,
  RecipeProcessingController,
  type RecipeProcessingState,
} from "@/features/upload/use-recipe-processing";
import {
  MAX_VIDEO_DURATION_SECONDS,
  validateVideoDuration,
  validateVideoFiles,
} from "@/features/upload/validate-video-file";
import * as api from "@/lib/api";
import { ApiClientError } from "@/lib/api";
import { resetMockApiState, setMockUploadStepDelayMs } from "@/lib/mock-api";
import { JOB_STAGES, type JobStage, type Recipe } from "@/lib/types";
import jobCompletedFixture from "@/mocks/job-completed.json";
import recipeResponseFixture from "@/mocks/recipe-response.json";

const originalEnv = { ...process.env };

function makeVideoFile(name = "dadi_gajar_halwa.mp4"): File {
  return new File([new Uint8Array([0, 0, 0, 24, 102, 116, 121, 112])], name, {
    type: "video/mp4",
  });
}

describe("RecipeProcessingController (Stage 3 upload, polling & retry)", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    process.env.NEXT_PUBLIC_USE_MOCK_API = "true";
    process.env.NEXT_PUBLIC_MOCK_SCENARIO = "success";
    resetMockApiState();
    setMockUploadStepDelayMs(50);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    process.env = { ...originalEnv };
  });

  it("completes the full mock success journey, emits upload progress, advances all stages, and stops polling", async () => {
    const getJobSpy = vi.spyOn(api, "getJob");
    const onRecipeReady = vi.fn();
    const controller = new RecipeProcessingController(true, {
      pollIntervalMs: 2500,
      onRecipeReady,
    });

    const uploadPercentages: Array<number | null> = [];
    const seenStages: JobStage[] = [];
    const seenPhases: RecipeProcessingState["phase"][] = [];

    controller.subscribe((s) => {
      seenPhases.push(s.phase);
      if (s.phase === "uploading" && s.uploadProgress) {
        uploadPercentages.push(s.uploadProgress.percent);
      }
      if (s.job && seenStages[seenStages.length - 1] !== s.job.stage) {
        seenStages.push(s.job.stage);
      }
    });

    const startPromise = controller.start(makeVideoFile());

    // Advance through simulated upload ticks (4 * 50ms) and recursive 2.5s polls
    await vi.advanceTimersByTimeAsync(2500 * 10);
    await startPromise;

    const finalState = controller.getState();
    expect(finalState.phase).toBe("completed");
    expect(finalState.uploadProgress).toBeNull();
    expect(finalState.recipe?.recipe_id).toBe(recipeResponseFixture.recipe_id);
    expect(finalState.recipe?.title).toBe("Dadi's Gajar Ka Halwa");
    expect(onRecipeReady).toHaveBeenCalledTimes(1);
    expect(uploadPercentages).toContain(20);
    expect(uploadPercentages).toContain(100);
    expect(seenStages).toEqual([...JOB_STAGES]);
    expect(seenPhases).toContain("loading_recipe");

    // Verify polling stopped completely after completion
    const callsAtCompletion = getJobSpy.mock.calls.length;
    await vi.advanceTimersByTimeAsync(2500 * 5);
    expect(getJobSpy.mock.calls.length).toBe(callsAtCompletion);

    controller.destroy();
  });

  it("prevents duplicate submissions while a run is already active", async () => {
    const uploadSpy = vi.spyOn(api, "uploadVideo");
    const processSpy = vi.spyOn(api, "startProcessing");
    const controller = new RecipeProcessingController(true, { pollIntervalMs: 2500 });
    const file = makeVideoFile();

    const first = controller.start(file);
    const second = controller.start(file);

    await vi.advanceTimersByTimeAsync(2500 * 10);
    await Promise.all([first, second]);

    expect(uploadSpy).toHaveBeenCalledTimes(1);
    expect(processSpy).toHaveBeenCalledTimes(1);
    controller.destroy();
  });

  it("handles mock failure scenario cleanly and stops polling on failed status", async () => {
    process.env.NEXT_PUBLIC_MOCK_SCENARIO = "failure";
    const getJobSpy = vi.spyOn(api, "getJob");
    const controller = new RecipeProcessingController(true, { pollIntervalMs: 2500 });

    const run = controller.start(makeVideoFile());
    await vi.advanceTimersByTimeAsync(2500 * 5);
    await run;

    const state = controller.getState();
    expect(state.phase).toBe("failed");
    expect(state.error?.kind).toBe("backend_job");
    expect(state.error?.code).toBe("VIDEO_PROCESSING_FAILED");
    expect(state.error?.message).toBe("Unable to process this video.");

    const callsAtFailure = getJobSpy.mock.calls.length;
    await vi.advanceTimersByTimeAsync(2500 * 5);
    expect(getJobSpy.mock.calls.length).toBe(callsAtFailure);

    controller.destroy();
  });

  it("cleans up polling timers on reset and destroy (unmount)", async () => {
    const getJobSpy = vi.spyOn(api, "getJob");
    const controller = new RecipeProcessingController(true, { pollIntervalMs: 2500 });

    const run = controller.start(makeVideoFile());
    // Let upload finish and 1st poll execute
    await vi.advanceTimersByTimeAsync(300);
    await run;

    const callsBeforeReset = getJobSpy.mock.calls.length;
    expect(callsBeforeReset).toBe(1);

    controller.reset(true);
    expect(controller.getState().phase).toBe("selected");

    await vi.advanceTimersByTimeAsync(2500 * 5);
    expect(getJobSpy.mock.calls.length).toBe(callsBeforeReset);

    // Start again and destroy (unmount) mid-polling
    const run2 = controller.start(makeVideoFile());
    await vi.advanceTimersByTimeAsync(300);
    await run2;

    const callsBeforeDestroy = getJobSpy.mock.calls.length;
    controller.destroy();
    await vi.advanceTimersByTimeAsync(2500 * 5);
    expect(getJobSpy.mock.calls.length).toBe(callsBeforeDestroy);
  });

  it("handles transient network errors during polling and supports resumePolling without re-uploading", async () => {
    setMockUploadStepDelayMs(0);
    const uploadSpy = vi.spyOn(api, "uploadVideo");
    const startProcSpy = vi.spyOn(api, "startProcessing");

    let pollAttempt = 0;
    vi.spyOn(api, "getJob").mockImplementation(async (jobId) => {
      pollAttempt += 1;
      // 3 consecutive network errors exhaust bounded retries (maxTransientPollRetries: 3)
      if (pollAttempt <= 3) {
        throw new ApiClientError("Network down", "NETWORK_ERROR");
      }
      return {
        ...jobCompletedFixture,
        job_id: jobId,
        status: "completed",
        stage: "completed",
      };
    });

    const controller = new RecipeProcessingController(true, {
      pollIntervalMs: 1000,
      maxTransientPollRetries: 3,
    });

    const run = controller.start(makeVideoFile());
    await vi.advanceTimersByTimeAsync(5000);
    await run;

    expect(controller.getState().phase).toBe("failed");
    expect(controller.getState().error?.kind).toBe("poll_network");
    expect(controller.getState().jobId).toBeTruthy();

    // Resuming polling should NOT re-upload or call startProcessing again
    await controller.resumePolling();
    expect(controller.getState().phase).toBe("completed");
    expect(uploadSpy).toHaveBeenCalledTimes(1);
    expect(startProcSpy).toHaveBeenCalledTimes(1);

    controller.destroy();
  });

  it("separates recipe retrieval failure and retries getRecipe without restarting processing", async () => {
    setMockUploadStepDelayMs(0);
    const uploadSpy = vi.spyOn(api, "uploadVideo");
    const startProcSpy = vi.spyOn(api, "startProcessing");
    vi.spyOn(api, "getJob").mockResolvedValue({
      ...jobCompletedFixture,
      status: "completed",
      stage: "completed",
    });

    const getRecipeSpy = vi
      .spyOn(api, "getRecipe")
      .mockRejectedValueOnce(new ApiClientError("Temporary recipe fetch failure", "HTTP_503", 503))
      .mockResolvedValueOnce(structuredClone(recipeResponseFixture) as Recipe);

    const controller = new RecipeProcessingController(true, { pollIntervalMs: 1000 });
    await controller.start(makeVideoFile());

    expect(controller.getState().phase).toBe("failed");
    expect(controller.getState().error?.kind).toBe("recipe_retrieval");
    expect(controller.getState().recipeId).toBe(jobCompletedFixture.recipe_id);

    await controller.retryRecipeRetrieval();

    expect(controller.getState().phase).toBe("completed");
    expect(controller.getState().recipe?.recipe_id).toBe(recipeResponseFixture.recipe_id);
    expect(getRecipeSpy).toHaveBeenCalledTimes(2);
    expect(uploadSpy).toHaveBeenCalledTimes(1);
    expect(startProcSpy).toHaveBeenCalledTimes(1);

    controller.destroy();
  });

  it("preserves recoverable upload error and allows retry", async () => {
    setMockUploadStepDelayMs(0);
    vi.spyOn(api, "uploadVideo")
      .mockRejectedValueOnce(new ApiClientError("Upload interrupted", "NETWORK_ERROR"))
      .mockResolvedValueOnce({
        video_id: "vid_retry_1",
        filename: "dadi_gajar_halwa.mp4",
        status: "uploaded",
      });
    vi.spyOn(api, "getJob").mockResolvedValue({
      ...jobCompletedFixture,
      status: "completed",
      stage: "completed",
    });

    const controller = new RecipeProcessingController(true, { pollIntervalMs: 1000 });
    const file = makeVideoFile();

    await controller.start(file);
    expect(controller.getState().phase).toBe("failed");
    expect(controller.getState().error?.kind).toBe("upload");

    await controller.start(file);
    expect(controller.getState().phase).toBe("completed");

    controller.destroy();
  });

  it("keeps preliminary non-video validation rejecting invalid files", () => {
    const txt = new File(["notes"], "grocery-list.txt", { type: "text/plain" });
    const res = validateVideoFiles([txt]);
    expect(res.ok).toBe(false);
    if (!res.ok) {
      expect(res.message).toContain("grocery-list.txt");
    }
  });

  it("enforces the 600-second (10-minute) video duration boundary", () => {
    expect(MAX_VIDEO_DURATION_SECONDS).toBe(600);

    // 300s (5 minutes) — allowed
    expect(validateVideoDuration(300)).toEqual({ ok: true });

    // 600s (exact 10-minute boundary) — allowed
    expect(validateVideoDuration(600)).toEqual({ ok: true });

    // Over 600s (600.1s and 601s) — rejected with clear VIDEO_DURATION_EXCEEDED error
    for (const overSeconds of [600.1, 601, 720]) {
      const result = validateVideoDuration(overSeconds);
      expect(result.ok).toBe(false);
      if (!result.ok) {
        expect(result.code).toBe("VIDEO_DURATION_EXCEEDED");
        expect(result.message).toContain("10 minutes (600 seconds)");
      }
    }

    // Unreadable browser metadata defers to backend ffprobe validation
    expect(validateVideoDuration(Number.NaN)).toEqual({ ok: true });
    expect(validateVideoDuration(Number.POSITIVE_INFINITY)).toEqual({ ok: true });
    expect(validateVideoDuration(0)).toEqual({ ok: true });
  });

  it("persists active job_id across page refresh and resumes polling to recipe completion", async () => {
    const store = new Map<string, string>();
    vi.stubGlobal("window", {
      sessionStorage: {
        getItem: (k: string) => store.get(k) ?? null,
        setItem: (k: string, v: string) => {
          store.set(k, v);
        },
        removeItem: (k: string) => {
          store.delete(k);
        },
      },
    });
    try {
      vi.spyOn(api, "uploadVideo").mockResolvedValue({
        video_id: "vid_refresh_1",
        filename: "dadi_gajar_halwa.mp4",
        status: "uploaded",
      });
      vi.spyOn(api, "startProcessing").mockResolvedValue({
        job_id: "job_refresh_1",
        video_id: "vid_refresh_1",
        status: "queued",
      });
      vi.spyOn(api, "getRecipe").mockResolvedValue(recipeResponseFixture as Recipe);
      const getJobSpy = vi
        .spyOn(api, "getJob")
        .mockResolvedValueOnce({
          ...jobCompletedFixture,
          job_id: "job_refresh_1",
          status: "processing",
          stage: "visual_analysis",
          progress: 65,
          recipe_id: null,
          error: null,
        })
        .mockResolvedValueOnce({
          ...jobCompletedFixture,
          job_id: "job_refresh_1",
          status: "completed",
          stage: "completed",
          progress: 100,
        });

      const firstTab = new RecipeProcessingController(true, {
        pollIntervalMs: 1000,
        persistSession: true,
      });
      await firstTab.start(makeVideoFile());
      expect(firstTab.getState().phase).toBe("processing");
      expect(store.get(ACTIVE_JOB_STORAGE_KEY)).toContain("job_refresh_1");

      firstTab.destroy();
      const refreshedTab = new RecipeProcessingController(false, {
        pollIntervalMs: 1000,
        persistSession: true,
      });
      refreshedTab.resumeFromSession();
      await vi.runAllTimersAsync();

      expect(getJobSpy).toHaveBeenCalledTimes(2);
      expect(refreshedTab.getState().phase).toBe("completed");
      expect(refreshedTab.getState().recipe?.recipe_id).toBe(recipeResponseFixture.recipe_id);
      expect(store.has(ACTIVE_JOB_STORAGE_KEY)).toBe(false);
      refreshedTab.destroy();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("retries failed backend jobs using the existing video_id without re-uploading", async () => {
    const uploadSpy = vi.spyOn(api, "uploadVideo").mockResolvedValue({
      video_id: "vid_reuse_1",
      filename: "dadi_gajar_halwa.mp4",
      status: "uploaded",
    });
    const processSpy = vi
      .spyOn(api, "startProcessing")
      .mockResolvedValueOnce({
        job_id: "job_fail_1",
        video_id: "vid_reuse_1",
        status: "queued",
      })
      .mockResolvedValueOnce({
        job_id: "job_ok_2",
        video_id: "vid_reuse_1",
        status: "queued",
      });
    vi.spyOn(api, "getJob")
      .mockResolvedValueOnce({
        job_id: "job_fail_1",
        status: "failed",
        stage: "generating_recipe",
        progress: 92,
        recipe_id: null,
        error: { code: "OLLAMA_BAD_REQUEST", message: "Context exceeded." },
      })
      .mockResolvedValueOnce({
        ...jobCompletedFixture,
        job_id: "job_ok_2",
        status: "completed",
        stage: "completed",
        progress: 100,
      });
    vi.spyOn(api, "getRecipe").mockResolvedValue(recipeResponseFixture as Recipe);

    const controller = new RecipeProcessingController(true, { pollIntervalMs: 1000 });
    await controller.start(makeVideoFile());
    expect(controller.getState().phase).toBe("failed");
    expect(controller.getState().videoId).toBe("vid_reuse_1");
    expect(uploadSpy).toHaveBeenCalledTimes(1);

    await controller.retryProcessing();
    expect(uploadSpy).toHaveBeenCalledTimes(1); // Did NOT re-upload
    expect(processSpy).toHaveBeenCalledTimes(2);
    expect(processSpy).toHaveBeenLastCalledWith("vid_reuse_1");
    expect(controller.getState().phase).toBe("completed");
    controller.destroy();
  });
});
