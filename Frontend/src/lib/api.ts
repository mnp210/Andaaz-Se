/**
 * Single API entrypoint for all Andaaz Se frontend components.
 *
 * Components must import API functions from this module only—never call fetch()
 * directly or import api-client.ts / mock-api.ts directly.
 */

import * as realApi from "@/lib/api-client";
import { getUseMockApi } from "@/lib/config";
import * as mockApi from "@/lib/mock-api";
import type {
  HealthResponse,
  JobResponse,
  ProcessResponse,
  Recipe,
  UploadProgressCallback,
  UploadResponse,
  UploadVideoOptions,
} from "@/lib/types";

export { ApiClientError } from "@/lib/api-client";
export { getUseMockApi, isMockMode } from "@/lib/config";
export { JOB_STAGES, JOB_STATUSES, QUANTITY_STATUSES } from "@/lib/types";
export type {
  ApiError,
  EvidenceFrame,
  HealthResponse,
  Ingredient,
  JobResponse,
  JobStage,
  JobStatus,
  ProcessResponse,
  QuantityStatus,
  Recipe,
  RecipeStep,
  UploadProgress,
  UploadProgressCallback,
  UploadResponse,
  UploadVideoOptions,
} from "@/lib/types";

export async function getHealth(): Promise<HealthResponse> {
  return getUseMockApi() ? mockApi.getHealth() : realApi.getHealth();
}

export async function uploadVideo(
  file: File,
  onProgressOrOptions?: UploadProgressCallback | UploadVideoOptions,
): Promise<UploadResponse> {
  return getUseMockApi()
    ? mockApi.uploadVideo(file, onProgressOrOptions)
    : realApi.uploadVideo(file, onProgressOrOptions);
}

export async function startProcessing(videoId: string): Promise<ProcessResponse> {
  return getUseMockApi() ? mockApi.startProcessing(videoId) : realApi.startProcessing(videoId);
}

export async function getJob(jobId: string): Promise<JobResponse> {
  return getUseMockApi() ? mockApi.getJob(jobId) : realApi.getJob(jobId);
}

export async function getRecipe(recipeId: string): Promise<Recipe> {
  return getUseMockApi() ? mockApi.getRecipe(recipeId) : realApi.getRecipe(recipeId);
}
