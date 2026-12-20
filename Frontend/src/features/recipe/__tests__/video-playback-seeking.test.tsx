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
  makeStep({ step_number: 3, start_time: 55, end_time: 78 }),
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

async function seekWithMetadata(
  container: HTMLElement,
  seconds: number,
  duration = 120,
): Promise<HTMLVideoElement> {
  const video = getVideo(container);
  await act(async () => {
    loadMetadata(video, duration);
  });
  await act(async () => {
    fireEvent.click(screen.getByTestId("seek-0"));
  });
  return video;
}

describe("timestamp seeking", () => {
  it("seeks to the exact start_time and attempts playback once metadata is loaded", async () => {
    const exactStart = 12.345;
    const { container } = render(
      <PlaybackHarness
        localPreviewUrl="blob:mock/local-1"
        steps={STEPS}
        seekTargets={[exactStart]}
      />,
    );

    const video = await seekWithMetadata(container, exactStart);

    // Exact numeric timestamp preserved — no rounding to whole seconds.
    expect(video.currentTime).toBe(exactStart);
    expect(media.play).toHaveBeenCalledTimes(1);
    expect(readPlaybackState().currentTime).toBe(exactStart);
    expect(readPlaybackState().activeStepNumber).toBe(1);
    expect(readPlaybackState().statusNotice).toBeNull();
    expect(scroll.scrollIntoView).toHaveBeenCalled();
  });

  it("queues one pending seek before metadata loads and applies it on loadedmetadata", async () => {
    const { container } = render(
      <PlaybackHarness
        localPreviewUrl="blob:mock/local-1"
        steps={STEPS}
        seekTargets={[24]}
      />,
    );
    const video = getVideo(container);

    fireEvent.click(screen.getByTestId("seek-0"));
    expect(readPlaybackState().pendingSeek).toBe(24);
    expect(screen.getByText("Loading recording to jump to 00:24…")).toBeTruthy();
    expect(media.play).not.toHaveBeenCalled();
    expect(video.currentTime).toBe(0);

    await act(async () => {
      loadMetadata(video, 120);
    });

    expect(video.currentTime).toBe(24);
    expect(media.play).toHaveBeenCalledTimes(1);
    expect(readPlaybackState().pendingSeek).toBeNull();
    expect(readPlaybackState().currentTime).toBe(24);
    expect(readPlaybackState().activeStepNumber).toBe(2);
    expect(screen.queryByText("Loading recording to jump to 00:24…")).toBeNull();
  });

  it("retains only the latest pending seek when clicked repeatedly before metadata loads", async () => {
    const { container } = render(
      <PlaybackHarness
        localPreviewUrl="blob:mock/local-1"
        steps={STEPS}
        seekTargets={[12, 24, 55]}
      />,
    );
    const video = getVideo(container);

    fireEvent.click(screen.getByTestId("seek-0"));
    fireEvent.click(screen.getByTestId("seek-1"));
    fireEvent.click(screen.getByTestId("seek-2"));
    expect(readPlaybackState().pendingSeek).toBe(55);

    await act(async () => {
      loadMetadata(video, 120);
    });

    expect(video.currentTime).toBe(55);
    expect(media.play).toHaveBeenCalledTimes(1);
    expect(readPlaybackState().activeStepNumber).toBe(3);
  });

  it("does not apply a stale pending seek after the source changes", async () => {
    const { container, rerender } = render(
      <PlaybackHarness
        localPreviewUrl="blob:mock/local-1"
        steps={STEPS}
        seekTargets={[24]}
      />,
    );

    fireEvent.click(screen.getByTestId("seek-0"));
    expect(readPlaybackState().pendingSeek).toBe(24);

    rerender(
      <PlaybackHarness
        localPreviewUrl="blob:mock/local-2"
        steps={STEPS}
        seekTargets={[24]}
      />,
    );
    const newVideo = getVideo(container);
    expect(readPlaybackState().pendingSeek).toBeNull();

    await act(async () => {
      loadMetadata(newVideo, 120);
    });

    expect(newVideo.currentTime).toBe(0);
    expect(media.play).not.toHaveBeenCalled();
    expect(readPlaybackState().activeStepNumber).toBeNull();
  });

  it("rejects invalid timestamps without seeking, playing, or crashing", async () => {
    const invalidTargets = [Number.NaN, -1, Number.POSITIVE_INFINITY, -0.001];
    const { container } = render(
      <PlaybackHarness
        localPreviewUrl="blob:mock/local-1"
        steps={STEPS}
        seekTargets={invalidTargets}
      />,
    );
    const video = getVideo(container);
    await act(async () => {
      loadMetadata(video, 120);
    });

    for (let index = 0; index < invalidTargets.length; index += 1) {
      await act(async () => {
        fireEvent.click(screen.getByTestId(`seek-${index}`));
      });
      expect(readPlaybackState().statusNotice).toBe(
        "That recording timestamp is unavailable or invalid.",
      );
      expect(video.currentTime).toBe(0);
      expect(media.play).not.toHaveBeenCalled();
      expect(readPlaybackState().currentTime).toBe(0);
      expect(readPlaybackState().activeStepNumber).toBeNull();
    }

    expect(screen.getByText("That recording timestamp is unavailable or invalid.")).toBeTruthy();
  });

  it("rejects an out-of-range timestamp with a clear message and does not pretend the seek succeeded", async () => {
    const { container } = render(
      <PlaybackHarness
        localPreviewUrl="blob:mock/local-1"
        steps={STEPS}
        seekTargets={[55]}
      />,
    );
    const video = await seekWithMetadata(container, 55, 30);

    expect(video.currentTime).toBe(0);
    expect(media.play).not.toHaveBeenCalled();
    expect(readPlaybackState().currentTime).toBe(0);
    expect(readPlaybackState().activeStepNumber).toBeNull();
    expect(
      screen.getByText("Timestamp 00:55 is past the end of this recording (00:30)."),
    ).toBeTruthy();
  });

  it("applies the out-of-range check when a pending seek is resolved against real metadata", async () => {
    const { container } = render(
      <PlaybackHarness
        localPreviewUrl="blob:mock/local-1"
        steps={STEPS}
        seekTargets={[55]}
      />,
    );
    const video = getVideo(container);
    fireEvent.click(screen.getByTestId("seek-0"));

    await act(async () => {
      loadMetadata(video, 40);
    });

    expect(video.currentTime).toBe(0);
    expect(media.play).not.toHaveBeenCalled();
    expect(readPlaybackState().pendingSeek).toBeNull();
    expect(
      screen.getByText("Timestamp 00:55 is past the end of this recording (00:40)."),
    ).toBeTruthy();
  });

  it("handles a rejected play() promise without unhandled rejection and keeps the position", async () => {
    media.play.mockImplementationOnce(() => Promise.reject(new Error("NotAllowedError")));
    const { container } = render(
      <PlaybackHarness
        localPreviewUrl="blob:mock/local-1"
        steps={STEPS}
        seekTargets={[12]}
      />,
    );

    const video = await seekWithMetadata(container, 12);

    expect(video.currentTime).toBe(12);
    expect(media.play).toHaveBeenCalledTimes(1);
    expect(readPlaybackState().currentTime).toBe(12);
    expect(readPlaybackState().activeStepNumber).toBe(1);
    expect(readPlaybackState().isPlaying).toBe(false);
    expect(
      screen.getByText("Positioned at 00:12. Press play to continue."),
    ).toBeTruthy();

    // Once the user starts playback themselves (native controls), the notice clears.
    await act(async () => {
      fireEvent.play(video);
    });
    expect(readPlaybackState().isPlaying).toBe(true);
    expect(
      screen.queryByText("Positioned at 00:12. Press play to continue."),
    ).toBeNull();
  });

  it("handles play() throwing synchronously as a blocked play without crashing", async () => {
    media.play.mockImplementationOnce(() => {
      throw new Error("NotSupportedError");
    });
    const { container } = render(
      <PlaybackHarness
        localPreviewUrl="blob:mock/local-1"
        steps={STEPS}
        seekTargets={[24]}
      />,
    );

    const video = await seekWithMetadata(container, 24);

    expect(video.currentTime).toBe(24);
    expect(screen.getByText("Positioned at 00:24. Press play to continue.")).toBeTruthy();
    expect(readPlaybackState().activeStepNumber).toBe(2);
  });

  it("updates the active step as playback crosses intervals and clears it in gaps", async () => {
    const { container } = render(
      <PlaybackHarness localPreviewUrl="blob:mock/local-1" steps={STEPS} />,
    );
    const video = getVideo(container);
    await act(async () => {
      loadMetadata(video, 120);
    });

    // Opening the recipe highlights nothing until playback/seeking occurs.
    expect(readPlaybackState().activeStepNumber).toBeNull();

    // Each step stays highlighted through its exact end_time; beyond it the
    // position falls into a gap and nothing is highlighted.
    const positions: Array<[number, number | null]> = [
      [0, null],
      [5, null],
      [11.999, null],
      [12, 1],
      [17.999, 1],
      [18, 1],
      [20, null],
      [24, 2],
      [41.999, 2],
      [42, 2],
      [50, null],
      [55, 3],
      [77.999, 3],
    ];

    for (const [time, expected] of positions) {
      video.currentTime = time;
      fireEvent.timeUpdate(video);
      expect(readPlaybackState().activeStepNumber, `at ${time}s`).toBe(expected);
    }
  });

  it("creates exactly one seek and one play attempt per click once metadata is loaded", async () => {
    const { container } = render(
      <PlaybackHarness
        localPreviewUrl="blob:mock/local-1"
        steps={STEPS}
        seekTargets={[12, 24]}
      />,
    );
    const video = getVideo(container);
    await act(async () => {
      loadMetadata(video, 120);
    });

    await act(async () => {
      fireEvent.click(screen.getByTestId("seek-0"));
    });
    expect(media.play).toHaveBeenCalledTimes(1);
    expect(video.currentTime).toBe(12);
    expect(readPlaybackState().activeStepNumber).toBe(1);

    await act(async () => {
      fireEvent.click(screen.getByTestId("seek-1"));
    });
    expect(media.play).toHaveBeenCalledTimes(2);
    expect(video.currentTime).toBe(24);
    expect(readPlaybackState().activeStepNumber).toBe(2);
    expect(scroll.scrollIntoView).toHaveBeenCalledTimes(2);
  });

  it("uses instant scrolling when the user prefers reduced motion", async () => {
    const originalMatchMedia = window.matchMedia;
    Object.defineProperty(window, "matchMedia", {
      configurable: true,
      writable: true,
      value: (query: string) => ({
        matches: query === "(prefers-reduced-motion: reduce)",
        media: query,
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
        addListener: () => undefined,
        removeListener: () => undefined,
        onchange: null,
        dispatchEvent: () => false,
      }),
    });

    try {
      const { container } = render(
        <PlaybackHarness
          localPreviewUrl="blob:mock/local-1"
          steps={STEPS}
          seekTargets={[24]}
        />,
      );
      await seekWithMetadata(container, 24);
      expect(scroll.scrollIntoView).toHaveBeenCalledWith({ behavior: "auto", block: "nearest" });
    } finally {
      Object.defineProperty(window, "matchMedia", {
        configurable: true,
        writable: true,
        value: originalMatchMedia,
      });
    }
  });
});
