import type { EvidenceFrame, RecipeStep } from "@/lib/types";

export type VideoSourceKind = "local" | "backend";

export interface ResolvedVideoSource {
  kind: VideoSourceKind;
  url: string;
}

/**
 * Validates that a candidate media or evidence URL uses a safe browser-playable
 * or image-displayable scheme without inspecting, logging, or rewriting query
 * parameters. Returned URLs are always used exactly as supplied by the source.
 */
export function isSafeMediaUrl(raw: string | null | undefined): raw is string {
  const trimmed = raw?.trim();
  if (!trimmed) return false;

  if (trimmed.startsWith("/") && !trimmed.startsWith("//")) return true;
  if (trimmed.startsWith("blob:")) return true;
  if (trimmed.startsWith("data:image/")) return true;

  try {
    const parsed = new URL(trimmed);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

/**
 * Chooses the initial video source:
 * 1. Prefer the retained local previewUrl from the current session.
 * 2. Fall back to Recipe.video_url when the local source is unavailable.
 * 3. Return null when neither exists.
 *
 * Signed or temporary URLs are never constructed, modified, or normalised
 * beyond trimming surrounding whitespace.
 */
export function resolveInitialVideoSource(
  localPreviewUrl: string | null | undefined,
  backendVideoUrl: string | null | undefined,
): ResolvedVideoSource | null {
  if (isSafeMediaUrl(localPreviewUrl)) {
    return { kind: "local", url: localPreviewUrl.trim() };
  }
  if (isSafeMediaUrl(backendVideoUrl)) {
    return { kind: "backend", url: backendVideoUrl.trim() };
  }
  return null;
}

/**
 * Allows at most one controlled fallback from a failed local source to a
 * distinct backend video_url. Never loops back or retries repeatedly.
 */
export function getFallbackVideoSource(
  currentKind: VideoSourceKind | null,
  currentUrl: string | null,
  backendVideoUrl: string | null | undefined,
  hasTriedFallback: boolean,
): ResolvedVideoSource | null {
  if (hasTriedFallback || currentKind !== "local") {
    return null;
  }
  if (!isSafeMediaUrl(backendVideoUrl)) {
    return null;
  }
  const normalized = backendVideoUrl.trim();
  if (normalized === currentUrl) {
    return null;
  }
  return { kind: "backend", url: normalized };
}

/** A usable seek target is a finite, non-negative number of seconds. */
export function isValidSeekTimestamp(seconds: unknown): seconds is number {
  return typeof seconds === "number" && Number.isFinite(seconds) && seconds >= 0;
}

/**
 * Finds the active step whose [start_time, end_time] interval contains
 * currentTime. Returns null when no step interval matches, so no arbitrary
 * step is highlighted.
 */
export function findActiveStepNumber(
  steps: readonly RecipeStep[],
  currentTime: number,
): number | null {
  if (!Number.isFinite(currentTime) || currentTime < 0) return null;

  const hasValidInterval = (step: RecipeStep) =>
    isValidSeekTimestamp(step.start_time) &&
    isValidSeekTimestamp(step.end_time) &&
    step.start_time <= step.end_time;

  // Prefer half-open [start, end) intervals so that at the shared boundary of
  // two adjacent steps (step 1 ends at 18, step 2 starts at 18) the later step
  // is the one highlighted, including when seeking straight to its start_time.
  for (const step of steps) {
    if (
      hasValidInterval(step) &&
      currentTime >= step.start_time &&
      currentTime < step.end_time
    ) {
      return step.step_number;
    }
  }

  // At the exact end of a step (for example the final frame of the recording),
  // keep that step highlighted rather than showing nothing.
  for (const step of steps) {
    if (hasValidInterval(step) && currentTime === step.end_time) {
      return step.step_number;
    }
  }

  return null;
}

/**
 * Returns a new, timestamp-sorted list of valid, de-duplicated EvidenceFrames.
 * Never mutates the original RecipeStep.evidence_frames array, never invents
 * timestamps, and never constructs or rewrites image URLs.
 */
export function prepareEvidenceFrames(frames: readonly EvidenceFrame[]): EvidenceFrame[] {
  if (!Array.isArray(frames)) return [];

  const valid: EvidenceFrame[] = [];
  for (const frame of frames) {
    if (!frame || typeof frame !== "object") continue;
    if (!isValidSeekTimestamp(frame.timestamp)) continue;
    if (!isSafeMediaUrl(frame.image_url)) continue;
    valid.push({ timestamp: frame.timestamp, image_url: frame.image_url.trim() });
  }

  valid.sort((a, b) => a.timestamp - b.timestamp);

  // The same image URL represents one frame; keep its earliest returned timestamp.
  const seenUrls = new Set<string>();
  const result: EvidenceFrame[] = [];
  for (const frame of valid) {
    if (seenUrls.has(frame.image_url)) continue;
    seenUrls.add(frame.image_url);
    result.push(frame);
  }
  return result;
}
