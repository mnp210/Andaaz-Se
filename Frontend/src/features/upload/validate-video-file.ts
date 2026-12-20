/**
 * Preliminary, client-side checks for a selected recording.
 *
 * This is only a courtesy to the user. The backend is the authority on what
 * it accepts. Maximum size and duration are intentionally NOT enforced here:
 * those limits have not been confirmed with the backend owner yet.
 */

/** Passed straight to the file input's `accept` attribute. */
export const ACCEPTED_VIDEO_TYPES = "video/*";

export type VideoValidationResult =
  | { ok: true; file: File }
  | { ok: false; message: string };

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
