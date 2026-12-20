// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { UploadPanel } from "@/components/UploadPanel";

const originalCreateObjectURL = URL.createObjectURL;
const originalRevokeObjectURL = URL.revokeObjectURL;

beforeEach(() => {
  URL.createObjectURL = vi.fn(() => "blob:andaaz-test-video");
  URL.revokeObjectURL = vi.fn();
});

afterEach(() => {
  cleanup();
  URL.createObjectURL = originalCreateObjectURL;
  URL.revokeObjectURL = originalRevokeObjectURL;
});

function selectVideoWithDuration(container: HTMLElement, durationSeconds: number, name = "dal.mp4") {
  const input = container.querySelector('input[type="file"]') as HTMLInputElement | null;
  if (!input) throw new Error("Expected file input");
  const file = new File([new Uint8Array([0, 0, 0, 24, 102, 116, 121, 112])], name, {
    type: "video/mp4",
  });
  fireEvent.change(input, { target: { files: [file] } });

  const video = container.querySelector("video") as HTMLVideoElement | null;
  if (!video) throw new Error("Expected preview <video> element");
  Object.defineProperty(video, "duration", {
    configurable: true,
    get: () => durationSeconds,
  });
  fireEvent.loadedMetadata(video);
}

describe("UploadPanel 10-minute (600s) duration limit", () => {
  it("displays the 10-minute limit in the empty upload dropzone", () => {
    render(<UploadPanel />);
    expect(screen.getByText(/Up to 10 minutes/i)).toBeTruthy();
  });

  it("allows 300-second (5-minute) and 600-second (10-minute) recordings", () => {
    for (const seconds of [300, 600]) {
      const { container, unmount } = render(<UploadPanel />);
      selectVideoWithDuration(container, seconds, `clip_${seconds}.mp4`);
      expect(screen.getByRole("button", { name: /Preserve this recipe/i })).toBeTruthy();
      expect(screen.queryByText("VIDEO_DURATION_EXCEEDED")).toBeNull();
      unmount();
    }
  });

  it("rejects recordings over 600 seconds with VIDEO_DURATION_EXCEEDED and blocks upload", () => {
    const { container } = render(<UploadPanel />);
    selectVideoWithDuration(container, 601, "long_clip.mp4");

    expect(screen.getByRole("alert")).toBeTruthy();
    expect(screen.getByText("VIDEO_DURATION_EXCEEDED")).toBeTruthy();
    expect(screen.getByText(/10 minutes \(600 seconds\)/i)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Preserve this recipe/i })).toBeNull();
  });
});
