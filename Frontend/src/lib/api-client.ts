import { getApiBaseUrl } from "@/lib/config";
import {
  JOB_STAGES,
  JOB_STATUSES,
  QUANTITY_STATUSES,
  type ApiError,
  type EvidenceFrame,
  type HealthResponse,
  type Ingredient,
  type JobResponse,
  type JobStage,
  type JobStatus,
  type ProcessResponse,
  type QuantityStatus,
  type Recipe,
  type RecipeStep,
  type UploadProgressCallback,
  type UploadResponse,
  type UploadVideoOptions,
} from "@/lib/types";

/**
 * Typed error raised by the Andaaz Se API layer.
 * Carries a machine-readable code, a safe user-facing message, and an optional
 * HTTP status when the error originated from an HTTP response.
 */
export class ApiClientError extends Error {
  readonly code: string;
  readonly status?: number;

  constructor(message: string, code: string, status?: number) {
    super(message);
    this.name = "ApiClientError";
    this.code = code;
    this.status = status;
  }
}

/* ---------- Lightweight runtime validation helpers ---------- */

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value.length > 0;
}

function isNullableString(value: unknown): value is string | null {
  return value === null || typeof value === "string";
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function isNullableNumber(value: unknown): value is number | null {
  return value === null || isFiniteNumber(value);
}

function isJobStatus(value: unknown): value is JobStatus {
  return typeof value === "string" && (JOB_STATUSES as readonly string[]).includes(value);
}

function isJobStage(value: unknown): value is JobStage {
  return typeof value === "string" && (JOB_STAGES as readonly string[]).includes(value);
}

function isQuantityStatus(value: unknown): value is QuantityStatus {
  return typeof value === "string" && (QUANTITY_STATUSES as readonly string[]).includes(value);
}

function malformed(detail: string): never {
  throw new ApiClientError(
    `Received an unexpected response from the server (${detail}).`,
    "MALFORMED_RESPONSE",
  );
}

function sanitizeServerMessage(raw: string, fallback: string): string {
  const firstLine = raw.split(/\r?\n/)[0]?.trim() ?? "";
  if (!firstLine || firstLine.length > 240) return fallback;
  if (/\b(Traceback|Exception|Error:\s|at\s+\S+\s+\(|SELECT\s+.+\s+FROM)\b/i.test(firstLine)) {
    return fallback;
  }
  return firstLine;
}

function parseApiError(value: unknown): ApiError | null {
  if (!isRecord(value)) return null;
  if (!isNonEmptyString(value.code) || !isNonEmptyString(value.message)) return null;
  return {
    code: value.code,
    message: sanitizeServerMessage(value.message, "The request could not be completed."),
  };
}

export function validateHealthResponse(data: unknown): HealthResponse {
  if (!isRecord(data) || data.status !== "ok") {
    malformed("invalid health payload");
  }
  return { status: "ok" };
}

export function validateUploadResponse(data: unknown): UploadResponse {
  if (
    !isRecord(data) ||
    !isNonEmptyString(data.video_id) ||
    !isNonEmptyString(data.filename) ||
    data.status !== "uploaded"
  ) {
    malformed("invalid upload response");
  }
  return {
    video_id: data.video_id,
    filename: data.filename,
    status: "uploaded",
  };
}

export function validateProcessResponse(data: unknown): ProcessResponse {
  if (
    !isRecord(data) ||
    !isNonEmptyString(data.job_id) ||
    !isNonEmptyString(data.video_id) ||
    data.status !== "queued"
  ) {
    malformed("invalid process response");
  }
  return {
    job_id: data.job_id,
    video_id: data.video_id,
    status: "queued",
  };
}

export function validateJobResponse(data: unknown): JobResponse {
  if (!isRecord(data)) malformed("invalid job response");
  if (!isNonEmptyString(data.job_id)) malformed("missing job_id");
  if (!isJobStatus(data.status)) malformed("invalid job status");
  if (!isJobStage(data.stage)) malformed("invalid job stage");
  if (!isFiniteNumber(data.progress) || data.progress < 0 || data.progress > 100) {
    malformed("invalid job progress");
  }
  if (!isNullableString(data.recipe_id)) malformed("invalid recipe_id");

  let parsedError: ApiError | null = null;
  if (data.error !== null) {
    parsedError = parseApiError(data.error);
    if (!parsedError) malformed("invalid job error object");
  }

  if (data.status === "completed" && !isNonEmptyString(data.recipe_id)) {
    malformed("completed job missing recipe_id");
  }

  return {
    job_id: data.job_id,
    status: data.status,
    stage: data.stage,
    progress: data.progress,
    recipe_id: data.recipe_id,
    error: parsedError,
  };
}

function validateEvidenceFrame(data: unknown): EvidenceFrame {
  if (!isRecord(data) || !isFiniteNumber(data.timestamp) || !isNonEmptyString(data.image_url)) {
    malformed("invalid evidence frame");
  }
  return {
    timestamp: data.timestamp,
    image_url: data.image_url,
  };
}

function validateIngredient(data: unknown): Ingredient {
  if (!isRecord(data)) malformed("invalid ingredient");
  if (!isNonEmptyString(data.name)) malformed("ingredient missing name");
  const validQuantity =
    data.quantity === null || typeof data.quantity === "string" || isFiniteNumber(data.quantity);
  if (!validQuantity) malformed("invalid ingredient quantity");
  if (!isNullableString(data.unit)) malformed("invalid ingredient unit");
  if (!isQuantityStatus(data.quantity_status)) malformed("invalid ingredient quantity_status");
  if (!isNullableNumber(data.confidence)) malformed("invalid ingredient confidence");

  return {
    name: data.name,
    quantity: data.quantity as string | number | null,
    unit: data.unit,
    quantity_status: data.quantity_status,
    confidence: data.confidence,
  };
}

function validateRecipeStep(data: unknown): RecipeStep {
  if (!isRecord(data)) malformed("invalid recipe step");
  if (!isFiniteNumber(data.step_number)) malformed("step missing step_number");
  if (!isFiniteNumber(data.start_time) || !isFiniteNumber(data.end_time)) {
    malformed("step missing timestamps");
  }
  if (typeof data.original_speech !== "string") malformed("step missing original_speech");
  if (!isNonEmptyString(data.instruction)) malformed("step missing instruction");
  if (!isNullableString(data.visual_cue)) malformed("invalid step visual_cue");
  if (!isQuantityStatus(data.quantity_status)) malformed("invalid step quantity_status");
  if (!isNullableNumber(data.speech_confidence)) malformed("invalid speech_confidence");
  if (!isNullableNumber(data.visual_confidence)) malformed("invalid visual_confidence");
  if (!isNullableNumber(data.alignment_confidence)) malformed("invalid alignment_confidence");
  if (!Array.isArray(data.evidence_frames)) malformed("invalid evidence_frames");

  return {
    step_number: data.step_number,
    start_time: data.start_time,
    end_time: data.end_time,
    original_speech: data.original_speech,
    instruction: data.instruction,
    visual_cue: data.visual_cue,
    quantity_status: data.quantity_status,
    speech_confidence: data.speech_confidence,
    visual_confidence: data.visual_confidence,
    alignment_confidence: data.alignment_confidence,
    evidence_frames: data.evidence_frames.map(validateEvidenceFrame),
  };
}

export function validateRecipe(data: unknown): Recipe {
  if (!isRecord(data)) malformed("invalid recipe response");
  if (!isNonEmptyString(data.recipe_id)) malformed("recipe missing recipe_id");
  if (!isNonEmptyString(data.title)) malformed("recipe missing title");
  if (!isNonEmptyString(data.language)) malformed("recipe missing language");
  if (typeof data.summary !== "string") malformed("recipe missing summary");
  if (data.video_url !== undefined && !isNullableString(data.video_url)) {
    malformed("invalid recipe video_url");
  }
  if (!Array.isArray(data.ingredients)) malformed("recipe missing ingredients array");
  if (!Array.isArray(data.steps)) malformed("recipe missing steps array");
  if (!Array.isArray(data.warnings) || !data.warnings.every((w) => typeof w === "string")) {
    malformed("recipe missing warnings array");
  }

  const recipe: Recipe = {
    recipe_id: data.recipe_id,
    title: data.title,
    language: data.language,
    summary: data.summary,
    ingredients: data.ingredients.map(validateIngredient),
    steps: data.steps.map(validateRecipeStep),
    warnings: data.warnings,
  };

  if (data.video_url !== undefined) {
    recipe.video_url = data.video_url;
  }

  return recipe;
}

/* ---------- Core HTTP transport ---------- */

async function request<T>(
  path: string,
  init: RequestInit,
  validate: (payload: unknown) => T,
): Promise<T> {
  const url = `${getApiBaseUrl()}${path}`;

  let response: Response;
  try {
    response = await fetch(url, init);
  } catch {
    throw new ApiClientError(
      "Unable to reach the Andaaz Se server. Please check your connection and try again.",
      "NETWORK_ERROR",
    );
  }

  if (!response.ok) {
    const fallbackMessage = `Request failed (HTTP ${response.status}).`;
    const fallbackCode = `HTTP_${response.status}`;

    let parsedBody: unknown = null;
    try {
      parsedBody = await response.json();
    } catch {
      parsedBody = null;
    }

    if (isRecord(parsedBody) && parsedBody.error !== undefined) {
      const apiError = parseApiError(parsedBody.error);
      if (apiError) {
        throw new ApiClientError(apiError.message, apiError.code, response.status);
      }
    }

    throw new ApiClientError(fallbackMessage, fallbackCode, response.status);
  }

  let body: unknown;
  try {
    body = await response.json();
  } catch {
    malformed("response body was not valid JSON");
  }

  return validate(body);
}

/* ---------- Locked API endpoints ---------- */

export async function getHealth(): Promise<HealthResponse> {
  return request("/api/v1/health", { method: "GET" }, validateHealthResponse);
}

function normalizeUploadOptions(
  onProgressOrOptions?: UploadProgressCallback | UploadVideoOptions,
): UploadVideoOptions {
  if (typeof onProgressOrOptions === "function") {
    return { onProgress: onProgressOrOptions };
  }
  return onProgressOrOptions ?? {};
}

function parseErrorPayload(rawText: string, status: number): ApiClientError {
  const fallbackMessage = `Request failed (HTTP ${status}).`;
  const fallbackCode = `HTTP_${status}`;

  let parsedBody: unknown = null;
  try {
    parsedBody = JSON.parse(rawText);
  } catch {
    parsedBody = null;
  }

  if (isRecord(parsedBody) && parsedBody.error !== undefined) {
    const apiError = parseApiError(parsedBody.error);
    if (apiError) {
      return new ApiClientError(apiError.message, apiError.code, status);
    }
  }

  return new ApiClientError(fallbackMessage, fallbackCode, status);
}

function uploadVideoWithXhr(
  url: string,
  form: FormData,
  options: UploadVideoOptions,
): Promise<UploadResponse> {
  return new Promise<UploadResponse>((resolve, reject) => {
    if (options.signal?.aborted) {
      reject(new ApiClientError("The upload was cancelled.", "UPLOAD_ABORTED"));
      return;
    }

    const xhr = new XMLHttpRequest();
    xhr.open("POST", url);

    const handleAbortSignal = () => {
      xhr.abort();
    };
    options.signal?.addEventListener("abort", handleAbortSignal, { once: true });

    const cleanup = () => {
      options.signal?.removeEventListener("abort", handleAbortSignal);
    };

    if (options.onProgress && xhr.upload) {
      xhr.upload.addEventListener("progress", (event: ProgressEvent) => {
        if (event.lengthComputable && event.total > 0) {
          const percent = Math.min(100, Math.max(0, Math.round((event.loaded / event.total) * 100)));
          options.onProgress?.({
            percent,
            loaded: event.loaded,
            total: event.total,
            indeterminate: false,
          });
        } else {
          options.onProgress?.({
            percent: null,
            loaded: event.loaded,
            total: null,
            indeterminate: true,
          });
        }
      });
    }

    xhr.addEventListener("load", () => {
      cleanup();
      const rawText = typeof xhr.responseText === "string" ? xhr.responseText : "";

      if (xhr.status < 200 || xhr.status >= 300) {
        reject(parseErrorPayload(rawText, xhr.status));
        return;
      }

      let parsed: unknown;
      try {
        parsed = JSON.parse(rawText);
      } catch {
        reject(
          new ApiClientError(
            "Received an unexpected response from the server (response body was not valid JSON).",
            "MALFORMED_RESPONSE",
          ),
        );
        return;
      }

      try {
        resolve(validateUploadResponse(parsed));
      } catch (err) {
        reject(err);
      }
    });

    xhr.addEventListener("error", () => {
      cleanup();
      reject(
        new ApiClientError(
          "Unable to reach the Andaaz Se server. Please check your connection and try again.",
          "NETWORK_ERROR",
        ),
      );
    });

    xhr.addEventListener("abort", () => {
      cleanup();
      reject(new ApiClientError("The upload was cancelled.", "UPLOAD_ABORTED"));
    });

    // Never set Content-Type manually; XMLHttpRequest generates the multipart boundary.
    xhr.send(form);
  });
}

export async function uploadVideo(
  file: File,
  onProgressOrOptions?: UploadProgressCallback | UploadVideoOptions,
): Promise<UploadResponse> {
  const options = normalizeUploadOptions(onProgressOrOptions);
  const form = new FormData();
  // Exact multipart field name required by backend contract.
  // Never set Content-Type manually; the browser generates the boundary.
  form.append("file", file);

  const url = `${getApiBaseUrl()}/api/v1/videos`;
  if (typeof XMLHttpRequest !== "undefined") {
    return uploadVideoWithXhr(url, form, options);
  }

  // Fallback for Node test environments without XMLHttpRequest
  return request("/api/v1/videos", { method: "POST", body: form, signal: options.signal }, validateUploadResponse);
}

export async function startProcessing(videoId: string): Promise<ProcessResponse> {
  const encodedId = encodeURIComponent(videoId);
  return request(`/api/v1/videos/${encodedId}/process`, { method: "POST" }, validateProcessResponse);
}

export async function getJob(jobId: string): Promise<JobResponse> {
  const encodedId = encodeURIComponent(jobId);
  return request(`/api/v1/jobs/${encodedId}`, { method: "GET" }, validateJobResponse);
}

export async function getRecipe(recipeId: string): Promise<Recipe> {
  const encodedId = encodeURIComponent(recipeId);
  return request(`/api/v1/recipes/${encodedId}`, { method: "GET" }, validateRecipe);
}
