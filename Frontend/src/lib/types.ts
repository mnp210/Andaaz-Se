/**
 * Canonical TypeScript contracts for the Andaaz Se backend API.
 *
 * Field names are locked in snake_case to match the backend JSON payloads
 * exactly. Do not rename fields for UI convenience.
 */

export const JOB_STATUSES = ["queued", "processing", "completed", "failed"] as const;
export type JobStatus = (typeof JOB_STATUSES)[number];

export const JOB_STAGES = [
  "uploading",
  "transcribing",
  "extracting_frames",
  "visual_analysis",
  "aligning",
  "generating_recipe",
  "validating",
  "completed",
] as const;
export type JobStage = (typeof JOB_STAGES)[number];

export const QUANTITY_STATUSES = [
  "observed",
  "spoken",
  "inferred",
  "not_observable",
] as const;
export type QuantityStatus = (typeof QUANTITY_STATUSES)[number];

export interface HealthResponse {
  status: "ok";
}

export interface UploadResponse {
  video_id: string;
  filename: string;
  status: "uploaded";
}

export interface UploadProgress {
  /** Real percentage (0-100) when measurable; null when indeterminate. */
  percent: number | null;
  loaded: number;
  total: number | null;
  indeterminate: boolean;
}

export type UploadProgressCallback = (progress: UploadProgress) => void;

export interface UploadVideoOptions {
  onProgress?: UploadProgressCallback;
  signal?: AbortSignal;
}

export interface ProcessResponse {
  job_id: string;
  video_id: string;
  status: "queued";
}

export interface ApiError {
  code: string;
  message: string;
}

export interface JobResponse {
  job_id: string;
  status: JobStatus;
  stage: JobStage;
  progress: number;
  recipe_id: string | null;
  error: ApiError | null;
}

export interface EvidenceFrame {
  timestamp: number;
  image_url: string;
}

export interface Ingredient {
  name: string;
  quantity: string | number | null;
  unit: string | null;
  quantity_status: QuantityStatus;
  confidence: number | null;
}

export interface RecipeStep {
  step_number: number;
  start_time: number;
  end_time: number;
  original_speech: string;
  instruction: string;
  visual_cue: string | null;
  quantity_status: QuantityStatus;
  speech_confidence: number | null;
  visual_confidence: number | null;
  alignment_confidence: number | null;
  evidence_frames: EvidenceFrame[];
}

export interface Recipe {
  recipe_id: string;
  title: string;
  language: string;
  summary: string;
  video_url?: string | null;
  ingredients: Ingredient[];
  steps: RecipeStep[];
  warnings: string[];
}
