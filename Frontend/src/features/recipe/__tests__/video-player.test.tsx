// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import {
  installMediaElementMocks,
  installScrollIntoViewMock,
  loadMetadata,
  makeStep,
  PlaybackHarness,
  readPlaybackState,
} from "./video-test-helpers";

const STEPS = [
  makeStep({ step_number: 1, start_time: 12, end_time: 18 }),
  makeStep({ step_number: 2, start_time: 24, end_time: 42 }),
];

let media: ReturnType<typeof installMediaElementMocks>;
let scroll: ReturnType<typeof installScrollIntoViewMock>;

beforeEach(() => {
  media = installMediaElementMocks();
  scroll = installScrollIntoViewMock();
});

afterEach(() => {
  cleanup();
  media.restore();
  scroll.restore();
});

function getVideo(container: HTMLElement): HTMLVideoElement {
  const video = container.querySelector("video");
  if (!video) throw new Error("Expected a <video> element");
  return video;
}

describe("VideoPlayer (with shared playback controller)", () => {
  it("renders the provided source with native controls, playsInline and preload=metadata", () => {
    const { container } = render(
      <PlaybackHarness localPreviewUrl="blob:mock/local-1" steps={STEPS} />,
    );
    const video = getVideo(container);

    expect(video.getAttribute("src")).toBe("blob:mock/local-1");
    expect(video.controls).toBe(true);
    expect(video.hasAttribute("controls")).toBe(true);
    expect(video.hasAttribute("playsinline")).toBe(true);
    expect(video.getAttribute("preload")).toBe("metadata");
    expect(video.getAttribute("aria-label")).toBe("Original cooking recording for Test Recipe");
    expect(video.hasAttribute("autoplay")).toBe(false);
    expect(video.hasAttribute("poster")).toBe(false);

    // Never autoplays when the recipe opens.
    expect(media.play).not.toHaveBeenCalled();
  });

  it("shows a loading state until metadata arrives, then displays duration and position", async () => {
    const { container } = render(
      <PlaybackHarness localPreviewUrl="blob:mock/local-1" steps={STEPS} />,
    );
    const video = getVideo(container);

    expect(screen.getByText("Loading recording metadata…")).toBeTruthy();
    expect(readPlaybackState().isLoading).toBe(true);
    expect(readPlaybackState().isReady).toBe(false);

    await act(async () => {
      loadMetadata(video, 125);
    });

    expect(screen.queryByText("Loading recording metadata…")).toBeNull();
    expect(screen.getByText("00:00 / 02:05")).toBeTruthy();
    expect(readPlaybackState().isLoading).toBe(false);
    expect(readPlaybackState().isReady).toBe(true);
    expect(readPlaybackState().duration).toBe(125);
    expect(media.play).not.toHaveBeenCalled();
  });

  it("uses the duration measured during selection until real metadata arrives", () => {
    const { container } = render(
      <PlaybackHarness
        localPreviewUrl="blob:mock/local-1"
        steps={STEPS}
        initialDurationSeconds={93}
      />,
    );
    expect(screen.getByText("00:00 / 01:33")).toBeTruthy();
    expect(readPlaybackState().duration).toBe(93);
    expect(getVideo(container)).toBeTruthy();
  });

  it("handles a missing source with a graceful unavailable state and no video element", () => {
    const { container } = render(
      <PlaybackHarness localPreviewUrl={null} backendVideoUrl={null} steps={STEPS} />,
    );

    expect(container.querySelector("video")).toBeNull();
    expect(screen.getByText("Original recording unavailable")).toBeTruthy();
    expect(
      screen.getByText(/not available in this session\. You can still follow every step/i),
    ).toBeTruthy();
    expect(readPlaybackState().sourceKind).toBeNull();
    expect(readPlaybackState().isLoading).toBe(false);
    expect(media.play).not.toHaveBeenCalled();
  });

  it("shows a playback error state when the browser cannot play a local-only source", () => {
    const { container } = render(
      <PlaybackHarness localPreviewUrl="blob:mock/local-1" steps={STEPS} />,
    );
    const video = getVideo(container);

    fireEvent.error(video);

    expect(container.querySelector("video")).toBeNull();
    expect(screen.getByText("Recording playback unavailable")).toBeTruthy();
    expect(
      screen.getByText(
        "Your browser could not play this recording. The recipe steps and the cook’s words remain available below.",
      ),
    ).toBeTruthy();
    expect(readPlaybackState().playbackError).toContain("could not play this recording");
    expect(readPlaybackState().isLoading).toBe(false);
  });

  it("falls back exactly once from a failed local source to a distinct backend URL", async () => {
    const backendUrl =
      "https://media.example.com/recording.mp4?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Signature=secret-sig%2B1";
    const { container, rerender } = render(
      <PlaybackHarness
        localPreviewUrl="blob:mock/local-1"
        backendVideoUrl={backendUrl}
        steps={STEPS}
      />,
    );

    fireEvent.error(getVideo(container));

    // Switched once to the exact backend URL.
    const fallbackVideo = getVideo(container);
    expect(fallbackVideo.getAttribute("src")).toBe(backendUrl);
    expect(readPlaybackState().sourceKind).toBe("backend");
    expect(readPlaybackState().sourceUrl).toBe(backendUrl);
    expect(readPlaybackState().isLoading).toBe(true);
    expect(readPlaybackState().playbackError).toBeNull();

    // Still not autoplaying; fallback source can load metadata and be played.
    expect(media.play).not.toHaveBeenCalled();
    await act(async () => {
      loadMetadata(fallbackVideo, 60);
    });
    expect(readPlaybackState().isReady).toBe(true);
    expect(readPlaybackState().duration).toBe(60);

    // If the fallback also fails, no further switching or retries happen.
    fireEvent.error(fallbackVideo);
    expect(container.querySelector("video")).toBeNull();
    expect(screen.getByText("Recording playback unavailable")).toBeTruthy();
    expect(
      screen.getByText(/The video link may be unavailable or may have expired\./i),
    ).toBeTruthy();

    // Signed query parameters are never shown in visible UI text.
    expect(document.body.textContent ?? "").not.toContain("secret-sig");
    expect(document.body.textContent ?? "").not.toContain("X-Amz-Signature");

    // Re-rendering with the same props must not restart the fallback cycle.
    rerender(
      <PlaybackHarness
        localPreviewUrl="blob:mock/local-1"
        backendVideoUrl={backendUrl}
        steps={STEPS}
      />,
    );
    expect(container.querySelector("video")).toBeNull();
    expect(
      screen.getByText(/The video link may be unavailable or may have expired\./i),
    ).toBeTruthy();
  });

  it("tracks play, pause, ended, seeking, seeked and timeupdate events without per-event churn", async () => {
    const { container } = render(
      <PlaybackHarness localPreviewUrl="blob:mock/local-1" steps={STEPS} />,
    );
    const video = getVideo(container);
    await act(async () => {
      loadMetadata(video, 120);
    });

    expect(readPlaybackState().isPlaying).toBe(false);
    fireEvent.play(video);
    expect(readPlaybackState().isPlaying).toBe(true);

    video.currentTime = 13.1;
    fireEvent.timeUpdate(video);
    expect(readPlaybackState().activeStepNumber).toBe(1);
    expect(readPlaybackState().currentTime).toBe(13.1);
    expect(screen.getByText("00:13 / 02:00")).toBeTruthy();

    // A second timeupdate within the same displayed second and step keeps state stable.
    const before = readPlaybackState();
    video.currentTime = 13.4;
    fireEvent.timeUpdate(video);
    expect(readPlaybackState().currentTime).toBe(before.currentTime);
    expect(readPlaybackState().activeStepNumber).toBe(1);

    video.currentTime = 20;
    fireEvent.timeUpdate(video);
    expect(readPlaybackState().activeStepNumber).toBeNull();

    fireEvent.pause(video);
    expect(readPlaybackState().isPlaying).toBe(false);

    fireEvent.play(video);
    video.currentTime = 30;
    fireEvent.seeking(video);
    expect(readPlaybackState().currentTime).toBe(30);
    expect(readPlaybackState().activeStepNumber).toBe(2);
    fireEvent.seeked(video);
    expect(readPlaybackState().currentTime).toBe(30);

    fireEvent.ended(video);
    expect(readPlaybackState().isPlaying).toBe(false);
    expect(media.play).toHaveBeenCalledTimes(0);
  });

  it("resets loading, error and pending-seek state when the source changes", async () => {
    const { container, rerender } = render(
      <PlaybackHarness
        localPreviewUrl="blob:mock/local-1"
        steps={STEPS}
        seekTargets={[12]}
      />,
    );

    // Queue a pending seek against the first source (metadata not loaded).
    fireEvent.click(screen.getByTestId("seek-0"));
    expect(readPlaybackState().pendingSeek).toBe(12);

    await act(async () => {
      rerender(
        <PlaybackHarness
          localPreviewUrl="blob:mock/local-2"
          steps={STEPS}
          seekTargets={[12]}
        />,
      );
    });

    const newVideo = getVideo(container);
    expect(newVideo.getAttribute("src")).toBe("blob:mock/local-2");
    expect(readPlaybackState().pendingSeek).toBeNull();
    expect(readPlaybackState().currentTime).toBe(0);
    expect(readPlaybackState().activeStepNumber).toBeNull();
    expect(readPlaybackState().isReady).toBe(false);
    expect(readPlaybackState().isLoading).toBe(true);

    // Metadata for the new source must NOT apply the old source's pending seek.
    await act(async () => {
      loadMetadata(newVideo, 120);
    });
    expect(newVideo.currentTime).toBe(0);
    expect(media.play).not.toHaveBeenCalled();
    expect(readPlaybackState().pendingSeek).toBeNull();
    expect(readPlaybackState().activeStepNumber).toBeNull();
  });

  it("clears an error state when a new source becomes available", () => {
    const { container, rerender } = render(
      <PlaybackHarness localPreviewUrl="blob:mock/local-1" steps={STEPS} />,
    );
    fireEvent.error(getVideo(container));
    expect(readPlaybackState().playbackError).not.toBeNull();

    rerender(<PlaybackHarness localPreviewUrl="blob:mock/local-2" steps={STEPS} />);
    expect(readPlaybackState().playbackError).toBeNull();
    expect(getVideo(container).getAttribute("src")).toBe("blob:mock/local-2");
  });
});
