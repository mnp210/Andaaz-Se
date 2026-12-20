/**
 * Preliminary, client-side checks for a selected recording.
 *
 * This is a courtesy to the user; the backend FFmpeg probe remains authoritative.
 * File size limits remain enforced by the backend upload API (MAX_VIDEO_MB).
 * Maximum supported duration is 600 seconds (10 minutes).
 */

import { formatTime } from "@/lib/format-time";

/** Passed straight to the file input's `accept` attribute. */
export const ACCEPTED_VIDEO_TYPES = "video/*";

/** Maximum supported video duration in seconds (aligned with backend MAX_VIDEO_SECONDS). */
export const MAX_VIDEO_DURATION_SECONDS = 600;
export const MAX_VIDEO_DURATION_MINUTES = MAX_VIDEO_DURATION_SECONDS / 60;

export type VideoValidationResult =
  | { ok: true; file: File }
  | { ok: false; message: string };

export type VideoDurationValidationResult =
  | { ok: true }
  | { ok: false; code: "VIDEO_DURATION_EXCEEDED"; message: string };

export function validateVideoDuration(
  durationSeconds: number,
  maxSeconds: number = MAX_VIDEO_DURATION_SECONDS,
): VideoDurationValidationResult {
  // If the browser cannot read metadata duration (NaN, Infinity, <= 0), defer to backend ffprobe.
  if (!Number.isFinite(durationSeconds) || durationSeconds <= 0) {
    return { ok: true };
  }

  if (durationSeconds > maxSeconds) {
    const measured = formatTime(durationSeconds) ?? `${Math.round(durationSeconds)} seconds`;
    const limitLabel =
      maxSeconds >= 60 && maxSeconds % 60 === 0
        ? `${maxSeconds / 60} minutes (${maxSeconds} seconds)`
        : `${maxSeconds} seconds`;

    return {
      ok: false,
      code: "VIDEO_DURATION_EXCEEDED",
      message: `This recording is ${measured} long, which exceeds the maximum allowed duration of ${limitLabel}. Please choose a video up to ${maxSeconds >= 60 && maxSeconds % 60 === 0 ? `${maxSeconds / 60} minutes` : `${maxSeconds} seconds`} long.`,
    };
  }

  return { ok: true };
}

export function validateVideoFiles(files: FileList | File[] | null): VideoValidationResult {
  const list = files ? Array.from(files) : [];

  if (list.length === 0) {
    return { ok: false, message: "No file was selected. Please choose a video." };
  }

  if (list.length > 1) {
    return {
      ok: false,
      message: "Please choose one recording at a time.",
    };
  }

  const [file] = list;

  if (!file.type.startsWith("video/")) {
    const kind = describeFileKind(file);
    return {
      ok: false,
      message: `“${file.name}” looks like ${kind}, not a video. Please choose a video recording.`,
    };
  }

  if (file.size === 0) {
    return {
      ok: false,
      message: `“${file.name}” appears to be empty. Please choose another recording.`,
    };
  }

  return { ok: true, file };
}

function describeFileKind(file: File): string {
  const type = file.type;
  if (type.startsWith("image/")) return "an image";
  if (type.startsWith("audio/")) return "an audio file";
  if (type === "application/pdf") return "a PDF";
  if (type.startsWith("text/")) return "a text file";
  if (type === "") return "a file your browser could not identify";
  return "a different kind of file";
}
