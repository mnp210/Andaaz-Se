const UNITS = ["B", "KB", "MB", "GB", "TB"] as const;

/**
 * Formats a byte count for people, e.g. 1536 -> "1.5 KB", 734003200 -> "700 MB".
 * Uses binary (1024) steps, which matches what most operating systems show.
 */
export function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return "Unknown size";
  if (bytes < 1024) return `${bytes} B`;

  let value = bytes;
  let unitIndex = 0;
  while (value >= 1024 && unitIndex < UNITS.length - 1) {
    value /= 1024;
    unitIndex += 1;
  }

  const digits = value >= 100 ? 0 : 1;
  const rounded = value.toFixed(digits).replace(/\.0$/, "");
  return `${rounded} ${UNITS[unitIndex]}`;
}
