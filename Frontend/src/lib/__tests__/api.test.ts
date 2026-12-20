import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ApiClientError,
  getHealth,
  getJob,
  getRecipe,
  startProcessing,
  uploadVideo,
} from "@/lib/api";
import {
  DEFAULT_API_BASE_URL,
  normalizeApiBaseUrl,
  resolveMockScenario,
  resolveUseMockApi,
} from "@/lib/config";
import { resetMockApiState } from "@/lib/mock-api";
import { JOB_STAGES, type JobStage, type Recipe } from "@/lib/types";
import jobCompletedFixture from "@/mocks/job-completed.json";
import jobFailedFixture from "@/mocks/job-failed.json";
import recipeResponseFixture from "@/mocks/recipe-response.json";
import uploadResponseFixture from "@/mocks/upload-response.json";

const originalEnv = { ...process.env };

function makeVideoFile(name = "dadi_gajar_halwa.mp4"): File {
  return new File([new Uint8Array([0, 0, 0, 24])], name, { type: "video/mp4" });
}

function mockFetchJson(body: unknown, status = 200): ReturnType<typeof vi.fn> {
  const fn = vi.fn().mockResolvedValue(
    new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    }),
  );
  vi.stubGlobal("fetch", fn);
  return fn;
}

describe("config helpers", () => {
  it("normalises API base URL and defaults to http://localhost:8000", () => {
    expect(normalizeApiBaseUrl(undefined)).toBe(DEFAULT_API_BASE_URL);
    expect(normalizeApiBaseUrl("   ")).toBe(DEFAULT_API_BASE_URL);
    expect(normalizeApiBaseUrl("http://localhost:8000///")).toBe("http://localhost:8000");
    expect(normalizeApiBaseUrl("https://api.andaazse.app/v1/")).toBe("https://api.andaazse.app/v1");
  });

  it("rejects malformed or non-http API base URLs", () => {
    expect(() => normalizeApiBaseUrl("not-a-url")).toThrow(/Invalid NEXT_PUBLIC_API_BASE_URL/);
    expect(() => normalizeApiBaseUrl("ftp://example.com")).toThrow(/Unsupported protocol/);
  });

  it("resolves mock mode and scenario defaults cleanly", () => {
    expect(resolveUseMockApi(undefined, "development")).toBe(true);
    expect(resolveUseMockApi(undefined, "production")).toBe(false);
    expect(resolveUseMockApi("true", "production")).toBe(true);
    expect(resolveUseMockApi("false", "development")).toBe(false);
    expect(resolveMockScenario(undefined)).toBe("success");
    expect(resolveMockScenario("failure")).toBe("failure");
    expect(resolveMockScenario("unknown")).toBe("success");
  });
});

describe("mock mode API (NEXT_PUBLIC_USE_MOCK_API=true)", () => {
  beforeEach(() => {
    process.env.NEXT_PUBLIC_USE_MOCK_API = "true";
    process.env.NEXT_PUBLIC_MOCK_SCENARIO = "success";
    resetMockApiState();
  });

  afterEach(() => {
    process.env = { ...originalEnv };
    vi.unstubAllGlobals();
  });

  it("returns ok from getHealth", async () => {
    await expect(getHealth()).resolves.toEqual({ status: "ok" });
  });

  it("returns a valid UploadResponse and preserves the selected filename", async () => {
    const file = makeVideoFile("nani_winter_halwa.mov");
    const result = await uploadVideo(file);

    expect(result.status).toBe("uploaded");
    expect(result.video_id).toBeTruthy();
    expect(result.filename).toBe("nani_winter_halwa.mov");
  });

  it("returns a valid ProcessResponse when starting processing", async () => {
    const uploaded = await uploadVideo(makeVideoFile());
    const proc = await startProcessing(uploaded.video_id);

    expect(proc.status).toBe("queued");
    expect(proc.video_id).toBe(uploaded.video_id);
    expect(proc.job_id).toBeTruthy();
  });

  it("progresses through valid stages and reaches completed with a recipe_id", async () => {
    const uploaded = await uploadVideo(makeVideoFile());
    const { job_id } = await startProcessing(uploaded.video_id);

    const observedStages: JobStage[] = [];
    let latest = await getJob(job_id);
    observedStages.push(latest.stage);

    for (let i = 0; i < 12 && latest.status !== "completed"; i += 1) {
      latest = await getJob(job_id);
      observedStages.push(latest.stage);
    }

    expect(observedStages).toEqual([...JOB_STAGES]);
    expect(latest.status).toBe("completed");
    expect(latest.stage).toBe("completed");
    expect(latest.progress).toBe(100);
    expect(latest.recipe_id).toBe(jobCompletedFixture.recipe_id);
    expect(latest.error).toBeNull();
  });

  it("returns a Recipe preserving null quantities, null confidence values, and empty evidence_frames", async () => {
    const recipe: Recipe = await getRecipe(recipeResponseFixture.recipe_id);

    expect(recipe.recipe_id).toBe(recipeResponseFixture.recipe_id);
    expect(recipe.title).toBe("Dadi's Gajar Ka Halwa");
    expect(recipe.video_url).toBeNull();
    expect(recipe.warnings.length).toBeGreaterThan(0);

    // Null quantities and null confidences preserved
    expect(recipe.ingredients.length).toBeGreaterThan(0);
    for (const ingredient of recipe.ingredients) {
      expect(ingredient.quantity).toBeNull();
      expect(ingredient.unit).toBeNull();
      expect(ingredient.quantity_status).toBe("not_observable");
      expect(ingredient.confidence).toBeNull();
    }

    // Empty evidence_frames & null step confidences preserved
    expect(recipe.steps.length).toBeGreaterThan(0);
    expect(recipe.steps[0].original_speech).toBe("Thoda sa ghee daal do.");
    expect(recipe.steps[0].instruction).toBe("Add ghee to the pan.");
    for (const step of recipe.steps) {
      expect(step.visual_cue).toBeNull();
      expect(step.speech_confidence).toBeNull();
      expect(step.visual_confidence).toBeNull();
      expect(step.alignment_confidence).toBeNull();
      expect(step.evidence_frames).toEqual([]);
    }
  });

  it("simulates the failure scenario with status failed and an ApiError", async () => {
    process.env.NEXT_PUBLIC_MOCK_SCENARIO = "failure";

    const uploaded = await uploadVideo(makeVideoFile());
    const { job_id } = await startProcessing(uploaded.video_id);

    let latest = await getJob(job_id);
    for (let i = 0; i < 6 && latest.status !== "failed"; i += 1) {
      latest = await getJob(job_id);
    }

    expect(latest.status).toBe("failed");
    expect(latest.recipe_id).toBeNull();
    expect(latest.error).toEqual(jobFailedFixture.error);
  });
});

describe("real API client mode (NEXT_PUBLIC_USE_MOCK_API=false)", () => {
  beforeEach(() => {
    process.env.NEXT_PUBLIC_USE_MOCK_API = "false";
    process.env.NEXT_PUBLIC_API_BASE_URL = "http://localhost:8000";
  });

  afterEach(() => {
    process.env = { ...originalEnv };
    vi.unstubAllGlobals();
  });

  it("uploads the File via FormData with exact field name 'file' and no manual Content-Type header", async () => {
    const file = makeVideoFile("dadi_gajar_halwa.mp4");
    const fetchMock = mockFetchJson(uploadResponseFixture, 200);

    const result = await uploadVideo(file);

    expect(result).toEqual(uploadResponseFixture);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://localhost:8000/api/v1/videos");
    expect(init.method).toBe("POST");
    expect(init.body).toBeInstanceOf(FormData);

    const form = init.body as FormData;
    const uploadedEntry = form.get("file");
    expect(uploadedEntry).toBeInstanceOf(File);
    expect((uploadedEntry as File).name).toBe("dadi_gajar_halwa.mp4");

    // Must not manually set multipart Content-Type
    const headers = new Headers(init.headers);
    expect(headers.has("content-type")).toBe(false);
  });

  it("calls the exact startProcessing, getJob, getRecipe, and getHealth endpoints", async () => {
    const healthFetch = mockFetchJson({ status: "ok" });
    await expect(getHealth()).resolves.toEqual({ status: "ok" });
    expect(healthFetch.mock.calls[0]?.[0]).toBe("http://localhost:8000/api/v1/health");

    const procFetch = mockFetchJson({
      job_id: "job_123",
      video_id: "vid/123",
      status: "queued",
    });
    await startProcessing("vid/123");
    expect(procFetch.mock.calls[0]?.[0]).toBe("http://localhost:8000/api/v1/videos/vid%2F123/process");
    expect((procFetch.mock.calls[0]?.[1] as RequestInit).method).toBe("POST");

    const jobFetch = mockFetchJson(jobCompletedFixture);
    await expect(getJob("job_123")).resolves.toEqual(jobCompletedFixture);
    expect(jobFetch.mock.calls[0]?.[0]).toBe("http://localhost:8000/api/v1/jobs/job_123");

    const recipeWithoutVideoUrl = { ...recipeResponseFixture };
    delete (recipeWithoutVideoUrl as Partial<Recipe>).video_url;
    const recipeFetch = mockFetchJson(recipeWithoutVideoUrl);
    const loaded = await getRecipe("recipe_123");
    expect(loaded.video_url).toBeUndefined();
    expect(recipeFetch.mock.calls[0]?.[0]).toBe("http://localhost:8000/api/v1/recipes/recipe_123");
  });

  it("fails safely on malformed API responses", async () => {
    mockFetchJson({ unexpected: true }, 200);

    await expect(getJob("job_bad")).rejects.toMatchObject({
      name: "ApiClientError",
      code: "MALFORMED_RESPONSE",
    });
  });

  it("parses non-2xx API error responses safely without leaking stack traces", async () => {
    mockFetchJson(
      {
        error: {
          code: "VIDEO_PROCESSING_FAILED",
          message: "Unable to process this video.",
        },
      },
      422,
    );

    await expect(startProcessing("vid_123")).rejects.toMatchObject({
      name: "ApiClientError",
      code: "VIDEO_PROCESSING_FAILED",
      message: "Unable to process this video.",
      status: 422,
    });

    // Stack trace in message should be sanitised to a safe fallback
    mockFetchJson(
      {
        error: {
          code: "INTERNAL_ERROR",
          message: "Traceback (most recent call last):\n  File app.py",
        },
      },
      500,
    );

    try {
      await getRecipe("recipe_123");
      expect.unreachable("Expected ApiClientError");
    } catch (err) {
      expect(err).toBeInstanceOf(ApiClientError);
      const apiErr = err as ApiClientError;
      expect(apiErr.code).toBe("INTERNAL_ERROR");
      expect(apiErr.status).toBe(500);
      expect(apiErr.message).not.toContain("Traceback");
    }
  });

  it("handles network failures with a safe NETWORK_ERROR message", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));

    await expect(getHealth()).rejects.toMatchObject({
      name: "ApiClientError",
      code: "NETWORK_ERROR",
    });
  });

  it("uses XMLHttpRequest for upload progress when available and reports measurable & indeterminate progress", async () => {
    const setHeaderCalls: Array<[string, string]> = [];
    let capturedBody: unknown = null;
    let openedMethod = "";
    let openedUrl = "";

    class MockXMLHttpRequest {
      status = 200;
      responseText = JSON.stringify(uploadResponseFixture);
      private listeners = new Map<string, Array<(e?: unknown) => void>>();
      upload = {
        listeners: new Map<string, Array<(e: Partial<ProgressEvent>) => void>>(),
        addEventListener(type: string, cb: (e: Partial<ProgressEvent>) => void) {
          const list = this.listeners.get(type) ?? [];
          list.push(cb);
          this.listeners.set(type, list);
        },
      };

      open(method: string, url: string) {
        openedMethod = method;
        openedUrl = url;
      }
      setRequestHeader(name: string, value: string) {
        setHeaderCalls.push([name, value]);
      }
      addEventListener(type: string, cb: (e?: unknown) => void) {
        const list = this.listeners.get(type) ?? [];
        list.push(cb);
        this.listeners.set(type, list);
      }
      abort() {
        for (const cb of this.listeners.get("abort") ?? []) cb();
      }
      send(body: unknown) {
        capturedBody = body;
        for (const cb of this.upload.listeners.get("progress") ?? []) {
          cb({ lengthComputable: true, loaded: 50, total: 100 });
          cb({ lengthComputable: false, loaded: 75, total: 0 });
        }
        for (const cb of this.listeners.get("load") ?? []) cb();
      }
    }

    vi.stubGlobal("XMLHttpRequest", MockXMLHttpRequest);

    const events: Array<{ percent: number | null; indeterminate: boolean }> = [];
    const result = await uploadVideo(makeVideoFile(), (p) => {
      events.push({ percent: p.percent, indeterminate: p.indeterminate });
    });

    expect(result).toEqual(uploadResponseFixture);
    expect(openedMethod).toBe("POST");
    expect(openedUrl).toBe("http://localhost:8000/api/v1/videos");
    expect(capturedBody).toBeInstanceOf(FormData);
    expect((capturedBody as FormData).get("file")).toBeInstanceOf(File);
    expect(setHeaderCalls.some(([k]) => k.toLowerCase() === "content-type")).toBe(false);
    expect(events).toEqual([
      { percent: 50, indeterminate: false },
      { percent: null, indeterminate: true },
    ]);
  });
});
