import { describeDuration } from "@/lib/format-time";
import type { RecipeStep } from "@/lib/types";

const LANGUAGE_FALLBACK_NAMES: Record<string, string> = {
  hi: "Hindi",
  pa: "Punjabi",
  mr: "Marathi",
  gu: "Gujarati",
  bn: "Bengali",
  ta: "Tamil",
  te: "Telugu",
  kn: "Kannada",
  ml: "Malayalam",
  ur: "Urdu",
  en: "English",
};

/**
 * Converts a BCP-47 language code (e.g. "hi-IN") into an understandable
 * human label ("Hindi") instead of exposing a raw technical identifier.
 */
export function formatRecipeLanguage(code: string | null | undefined): string {
  const trimmed = code?.trim() ?? "";
  if (!trimmed || trimmed.toLowerCase() === "und" || trimmed.toLowerCase() === "unknown") {
    return "Family kitchen language";
  }

  const base = trimmed.split(/[-_]/)[0]?.toLowerCase() ?? "";
  if (base && LANGUAGE_FALLBACK_NAMES[base]) {
    return LANGUAGE_FALLBACK_NAMES[base];
  }

  if (typeof Intl !== "undefined" && typeof Intl.DisplayNames === "function") {
    try {
      const displayNames = new Intl.DisplayNames(["en"], { type: "language" });
      const resolvedBase = base ? displayNames.of(base) : undefined;
      if (
        resolvedBase &&
        resolvedBase.toLowerCase() !== base &&
        resolvedBase.toLowerCase() !== "unknown language"
      ) {
        return resolvedBase;
      }
      const normalizedTag = trimmed.replace(/_/g, "-");
      const resolvedFull = displayNames.of(normalizedTag);
      if (
        resolvedFull &&
        resolvedFull.toLowerCase() !== normalizedTag.toLowerCase() &&
        resolvedFull.toLowerCase() !== "unknown language"
      ) {
        return resolvedFull;
      }
    } catch {
      // Fall through to safe generic label for malformed language tags.
    }
  }

  return "Spoken language in recording";
}

/**
 * Pads minutes to two digits (`00:12`) for recording timestamp markers.
 */
export function formatRecordingTimestamp(totalSeconds: number): string | null {
  if (!Number.isFinite(totalSeconds) || totalSeconds < 0) return null;

  const whole = Math.round(totalSeconds);
  const hours = Math.floor(whole / 3600);
  const minutes = Math.floor((whole % 3600) / 60);
  const seconds = whole % 60;

  const mm = String(minutes).padStart(2, "0");
  const ss = String(seconds).padStart(2, "0");
  if (hours > 0) {
    return `${hours}:${mm}:${ss}`;
  }
  return `${mm}:${ss}`;
}

export interface FormattedTimestampRange {
  label: string;
  spoken: string;
}

/**
 * Formats source recording timestamps (`In recording · 00:12–00:14`).
 * Explicitly identifies the range as a video location, not a cooking duration.
 */
export function formatRecordingTimestampRange(
  startTime: number,
  endTime: number,
): FormattedTimestampRange | null {
  const startClock = formatRecordingTimestamp(startTime);
  if (!startClock) return null;

  const endClock = formatRecordingTimestamp(endTime);
  const startSpoken = describeDuration(startTime) ?? startClock;

  if (!endClock || endTime < startTime || startClock === endClock) {
    return {
      label: `In recording · ${startClock}`,
      spoken: `In recording at ${startSpoken}`,
    };
  }

  const endSpoken = describeDuration(endTime) ?? endClock;
  return {
    label: `In recording · ${startClock}–${endClock}`,
    spoken: `In recording from ${startSpoken} to ${endSpoken}`,
  };
}

/** Returns a new array of steps ordered by step_number without mutating input. */
export function sortRecipeSteps(steps: readonly RecipeStep[]): RecipeStep[] {
  return [...steps].sort((a, b) => {
    if (a.step_number !== b.step_number) {
      return a.step_number - b.step_number;
    }
    return a.start_time - b.start_time;
  });
}

export type WarningKind = "demo" | "uncertainty" | "note";

export function classifyRecipeWarning(warning: string): WarningKind {
  if (/\bdemo mode\b|\bsample recipe\b|\bstatic fixture\b|\bsimulated\b/i.test(warning)) {
    return "demo";
  }
  if (
    /\bcould not\b|\bnot clear\b|\bnot observable\b|\buncertain\b|\bverify\b|\bestimat|\bapprox|\binferred\b|\bmissing\b|\bunavailable\b/i.test(
      warning,
    )
  ) {
    return "uncertainty";
  }
  return "note";
}
