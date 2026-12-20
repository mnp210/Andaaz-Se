/**
 * Centralised public runtime configuration for the Andaaz Se frontend.
 *
 * Only non-sensitive public variables belong here. Never place AWS credentials
 * or private backend secrets in NEXT_PUBLIC_* environment variables.
 */

export const DEFAULT_API_BASE_URL = "http://localhost:8000";

export type MockScenario = "success" | "failure";

/**
 * Validates and normalises the backend API origin, stripping any trailing
 * slashes so endpoint paths can be joined cleanly.
 */
export function normalizeApiBaseUrl(raw?: string): string {
  const trimmed = raw?.trim();
  if (!trimmed) return DEFAULT_API_BASE_URL;

  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    throw new Error(
      `Invalid NEXT_PUBLIC_API_BASE_URL "${trimmed}". Expected an http(s) URL such as ${DEFAULT_API_BASE_URL}.`,
    );
  }

  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new Error(
      `Unsupported protocol "${parsed.protocol}" in NEXT_PUBLIC_API_BASE_URL. Use http: or https:.`,
    );
  }

  const normalizedPath = parsed.pathname.replace(/\/+$/, "");
  return `${parsed.origin}${normalizedPath}`;
}

export function resolveUseMockApi(raw?: string, nodeEnv?: string): boolean {
  const normalized = raw?.trim().toLowerCase();
  if (normalized === "true") return true;
  if (normalized === "false") return false;
  return nodeEnv !== "production";
}

export function resolveMockScenario(raw?: string): MockScenario {
  const normalized = raw?.trim().toLowerCase();
  return normalized === "failure" ? "failure" : "success";
}

export function getApiBaseUrl(): string {
  return normalizeApiBaseUrl(process.env.NEXT_PUBLIC_API_BASE_URL);
}

export function getUseMockApi(): boolean {
  return resolveUseMockApi(process.env.NEXT_PUBLIC_USE_MOCK_API, process.env.NODE_ENV);
}

export function getMockScenario(): MockScenario {
  return resolveMockScenario(process.env.NEXT_PUBLIC_MOCK_SCENARIO);
}

/**
 * Convenience flag for UI components (e.g. displaying an honest demo-mode
 * indicator in later stages).
 */
export const isMockMode: boolean = getUseMockApi();
