import { describe, expect, it } from "vitest";
import {
  findActiveStepNumber,
  getFallbackVideoSource,
  isSafeMediaUrl,
  isValidSeekTimestamp,
  prepareEvidenceFrames,
  resolveInitialVideoSource,
} from "@/features/recipe/recipe-media-utils";
import type { EvidenceFrame } from "@/lib/types";
import { makeFrame, makeStep } from "./video-test-helpers";

describe("resolveInitialVideoSource", () => {
  it("prefers the retained local preview URL over Recipe.video_url", () => {
    expect(
      resolveInitialVideoSource("blob:mock/local-1", "https://media.example.com/recording.mp4"),
    ).toEqual({ kind: "local", url: "blob:mock/local-1" });
  });

  it("uses Recipe.video_url when no local preview exists, preserving the URL as-is", () => {
    const signed = "https://s3.example.com/recording.mp4?X-Amz-Signature=abc%2B123&X-Amz-Expires=900";
    expect(resolveInitialVideoSource(null, signed)).toEqual({ kind: "backend", url: signed });
    expect(resolveInitialVideoSource("   ", signed)).toEqual({ kind: "backend", url: signed });
  });

  it("returns null when neither source is usable and never invents a URL", () => {
    expect(resolveInitialVideoSource(null, null)).toBeNull();
    expect(resolveInitialVideoSource("", "")).toBeNull();
    expect(resolveInitialVideoSource(undefined, undefined)).toBeNull();
    expect(resolveInitialVideoSource("javascript:alert(1)", "not a url")).toBeNull();
    expect(resolveInitialVideoSource("data:text/html,hi", "ftp://example.com/a.mp4")).toBeNull();
  });
});

describe("getFallbackVideoSource", () => {
  const backend = "https://media.example.com/recording.mp4?X-Amz-Signature=sig";

  it("offers one backend fallback when the local source fails", () => {
    expect(getFallbackVideoSource("local", "blob:mock/1", backend, false)).toEqual({
      kind: "backend",
      url: backend,
    });
  });

  it("never retries a fallback that was already attempted or when the current source is backend", () => {
    expect(getFallbackVideoSource("local", "blob:mock/1", backend, true)).toBeNull();
    expect(getFallbackVideoSource("backend", backend, backend, false)).toBeNull();
    expect(getFallbackVideoSource(null, null, backend, false)).toBeNull();
  });

  it("does not fall back when the backend URL is missing, invalid, or identical to the local URL", () => {
    expect(getFallbackVideoSource("local", "blob:mock/1", null, false)).toBeNull();
    expect(getFallbackVideoSource("local", "blob:mock/1", "javascript:alert(1)", false)).toBeNull();
    expect(getFallbackVideoSource("local", backend, ` ${backend} `, false)).toBeNull();
  });
});

describe("isSafeMediaUrl / isValidSeekTimestamp", () => {
  it("accepts browser-playable and image schemes and rejects unsafe strings", () => {
    expect(isSafeMediaUrl("/media/local.mp4")).toBe(true);
    expect(isSafeMediaUrl("blob:mock/1")).toBe(true);
    expect(isSafeMediaUrl("https://example.com/a.jpg?signature=x")).toBe(true);
    expect(isSafeMediaUrl("http://example.com/a.mp4")).toBe(true);
    expect(isSafeMediaUrl("data:image/png;base64,AAAA")).toBe(true);
    expect(isSafeMediaUrl("//evil.example.com/a.jpg")).toBe(false);
    expect(isSafeMediaUrl("javascript:alert(1)")).toBe(false);
    expect(isSafeMediaUrl("data:text/html,<script>")).toBe(false);
    expect(isSafeMediaUrl("")).toBe(false);
    expect(isSafeMediaUrl(null)).toBe(false);
  });

  it("accepts only finite, non-negative numeric timestamps", () => {
    expect(isValidSeekTimestamp(0)).toBe(true);
    expect(isValidSeekTimestamp(12.345)).toBe(true);
    expect(isValidSeekTimestamp(-0.01)).toBe(false);
    expect(isValidSeekTimestamp(Number.NaN)).toBe(false);
    expect(isValidSeekTimestamp(Number.POSITIVE_INFINITY)).toBe(false);
    expect(isValidSeekTimestamp(Number.NEGATIVE_INFINITY)).toBe(false);
    expect(isValidSeekTimestamp("12")).toBe(false);
    expect(isValidSeekTimestamp(null)).toBe(false);
  });
});

describe("findActiveStepNumber", () => {
  const steps = [
    makeStep({ step_number: 1, start_time: 12, end_time: 18 }),
    makeStep({ step_number: 2, start_time: 18, end_time: 24 }),
    makeStep({ step_number: 3, start_time: 30, end_time: 40 }),
  ];

  it("matches only the step interval that contains the playback position", () => {
    expect(findActiveStepNumber(steps, 11.9)).toBeNull();
    expect(findActiveStepNumber(steps, 12)).toBe(1);
    expect(findActiveStepNumber(steps, 17.99)).toBe(1);
    expect(findActiveStepNumber(steps, 25)).toBeNull();
    expect(findActiveStepNumber(steps, 35)).toBe(3);
  });

  it("prefers the later step at a shared boundary and keeps the final step at the exact end", () => {
    expect(findActiveStepNumber(steps, 18)).toBe(2);
    expect(findActiveStepNumber(steps, 24)).toBe(2);
    expect(findActiveStepNumber(steps, 40)).toBe(3);
  });

  it("returns null for invalid positions and never highlights an arbitrary step", () => {
    expect(findActiveStepNumber(steps, Number.NaN)).toBeNull();
    expect(findActiveStepNumber(steps, -1)).toBeNull();
    expect(findActiveStepNumber([], 12)).toBeNull();
    expect(
      findActiveStepNumber(
        [makeStep({ step_number: 1, start_time: Number.NaN, end_time: 20 })],
        5,
      ),
    ).toBeNull();
  });
});

describe("prepareEvidenceFrames", () => {
  it("sorts frames by timestamp without mutating the original array or objects", () => {
    const frames: EvidenceFrame[] = [
      makeFrame({ timestamp: 30, image_url: "https://evidence.example.com/30.jpg" }),
      makeFrame({ timestamp: 8, image_url: "https://evidence.example.com/08.jpg" }),
      makeFrame({ timestamp: 12.5, image_url: "https://evidence.example.com/12.jpg" }),
    ];
    const before = JSON.parse(JSON.stringify(frames)) as EvidenceFrame[];

    const prepared = prepareEvidenceFrames(frames);

    expect(prepared.map((f) => f.timestamp)).toEqual([8, 12.5, 30]);
    expect(frames).toEqual(before);
    expect(frames.map((f) => f.timestamp)).toEqual([30, 8, 12.5]);
    expect(prepared[0]).not.toBe(frames[1]);
  });

  it("drops frames with invalid timestamps or missing/unsafe image URLs", () => {
    const frames = [
      makeFrame({ timestamp: 12, image_url: "https://evidence.example.com/ok.jpg" }),
      makeFrame({ timestamp: -1, image_url: "https://evidence.example.com/negative.jpg" }),
      makeFrame({ timestamp: Number.NaN, image_url: "https://evidence.example.com/nan.jpg" }),
      makeFrame({ timestamp: 15, image_url: "" }),
      makeFrame({ timestamp: 16, image_url: "   " }),
      makeFrame({ timestamp: 17, image_url: "javascript:alert(1)" }),
    ];

    const prepared = prepareEvidenceFrames(frames);
    expect(prepared).toEqual([
      { timestamp: 12, image_url: "https://evidence.example.com/ok.jpg" },
    ]);
  });

  it("de-duplicates repeated frames while keeping the earliest timestamp for a repeated image URL", () => {
    const frames = [
      makeFrame({ timestamp: 12, image_url: "https://evidence.example.com/frame-12.jpg" }),
      makeFrame({ timestamp: 12, image_url: "https://evidence.example.com/frame-12.jpg" }),
      makeFrame({ timestamp: 20, image_url: "https://evidence.example.com/frame-12.jpg" }),
      makeFrame({ timestamp: 25, image_url: "https://evidence.example.com/frame-25.jpg" }),
    ];

    expect(prepareEvidenceFrames(frames)).toEqual([
      { timestamp: 12, image_url: "https://evidence.example.com/frame-12.jpg" },
      { timestamp: 25, image_url: "https://evidence.example.com/frame-25.jpg" },
    ]);
  });

  it("preserves signed query parameters exactly as supplied", () => {
    const signed =
      "https://bucket.s3.example.com/frame-12.jpg?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Signature=ab%2Bcd%3D";
    expect(prepareEvidenceFrames([makeFrame({ timestamp: 12, image_url: signed })])).toEqual([
      { timestamp: 12, image_url: signed },
    ]);
  });

  it("returns an empty array when given an empty or non-array value", () => {
    expect(prepareEvidenceFrames([])).toEqual([]);
    expect(prepareEvidenceFrames(undefined as unknown as EvidenceFrame[])).toEqual([]);
  });
});
