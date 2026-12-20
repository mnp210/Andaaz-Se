// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RecipeStep } from "@/components/RecipeStep";
import { VideoEvidence } from "@/components/VideoEvidence";
import type { EvidenceFrame } from "@/lib/types";
import { makeFrame, makeStep } from "./video-test-helpers";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("VideoEvidence", () => {
  it("renders multiple evidence frames in timestamp order without mutating the input", () => {
    const frames: EvidenceFrame[] = [
      makeFrame({ timestamp: 30, image_url: "https://evidence.example.com/frame-30.jpg" }),
      makeFrame({ timestamp: 8, image_url: "https://evidence.example.com/frame-08.jpg" }),
      makeFrame({ timestamp: 12, image_url: "https://evidence.example.com/frame-12.jpg" }),
    ];
    const originalOrder = frames.map((frame) => frame.timestamp);

    render(<VideoEvidence frames={frames} stepNumber={2} canSeek onWatchTimestamp={vi.fn()} />);

    expect(screen.getByText("Visual evidence")).toBeTruthy();
    const items = within(screen.getByRole("list", { name: "Visual evidence for step 2" })).getAllByRole(
      "listitem",
    );
    expect(items).toHaveLength(3);

    // Rendered order: 00:08, 00:12, 00:30
    expect(within(items[0]).getByText("00:08")).toBeTruthy();
    expect(within(items[1]).getByText("00:12")).toBeTruthy();
    expect(within(items[2]).getByText("00:30")).toBeTruthy();

    const images = screen.getAllByRole("img");
    expect(images.map((img) => img.getAttribute("src"))).toEqual([
      "https://evidence.example.com/frame-08.jpg",
      "https://evidence.example.com/frame-12.jpg",
      "https://evidence.example.com/frame-30.jpg",
    ]);
    expect(images[0].getAttribute("loading")).toBe("lazy");
    expect(images[0].getAttribute("alt")).toBe(
      "Evidence frame from the original recording at 00:08 for step 2",
    );

    // Original array and objects remain untouched.
    expect(frames.map((frame) => frame.timestamp)).toEqual(originalOrder);
    expect(originalOrder).toEqual([30, 8, 12]);
  });

  it("calls the seek callback with the exact frame timestamp when clicked", () => {
    const onWatchTimestamp = vi.fn();
    const frames = [
      makeFrame({ timestamp: 12.75, image_url: "https://evidence.example.com/frame-12.jpg" }),
    ];

    render(
      <VideoEvidence frames={frames} stepNumber={1} canSeek onWatchTimestamp={onWatchTimestamp} />,
    );

    const button = screen.getByRole("button", {
      name: "Watch step 1 evidence at 00:13 in the original recording",
    });
    expect(button.textContent).toContain("Watch at 00:13");

    fireEvent.click(button);
    expect(onWatchTimestamp).toHaveBeenCalledTimes(1);
    expect(onWatchTimestamp).toHaveBeenCalledWith(12.75);
  });

  it("shows the honest empty-state fallback when no evidence frames were returned", () => {
    const { container } = render(
      <VideoEvidence frames={[]} stepNumber={1} canSeek onWatchTimestamp={vi.fn()} />,
    );

    expect(
      screen.getByText("No visual evidence frames were returned for this step."),
    ).toBeTruthy();
    expect(screen.getByText("Visual evidence")).toBeTruthy();
    expect(container.querySelectorAll("img")).toHaveLength(0);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("filters frames with missing or unsafe image URLs and explains when none are displayable", () => {
    const mixed: EvidenceFrame[] = [
      makeFrame({ timestamp: 12, image_url: "https://evidence.example.com/ok.jpg" }),
      makeFrame({ timestamp: 13, image_url: "" }),
      makeFrame({ timestamp: 14, image_url: "   " }),
      makeFrame({ timestamp: 15, image_url: "javascript:alert(1)" }),
    ];

    const { rerender } = render(
      <VideoEvidence frames={mixed} stepNumber={1} canSeek onWatchTimestamp={vi.fn()} />,
    );

    const images = screen.getAllByRole("img");
    expect(images).toHaveLength(1);
    expect(images[0].getAttribute("src")).toBe("https://evidence.example.com/ok.jpg");

    rerender(
      <VideoEvidence
        frames={mixed.slice(1)}
        stepNumber={1}
        canSeek
        onWatchTimestamp={vi.fn()}
      />,
    );
    expect(
      screen.getByText("No displayable visual evidence frames were returned for this step."),
    ).toBeTruthy();
    expect(screen.queryAllByRole("img")).toHaveLength(0);
  });

  it("renders duplicate frames only once", () => {
    const frames: EvidenceFrame[] = [
      makeFrame({ timestamp: 12, image_url: "https://evidence.example.com/frame-12.jpg" }),
      makeFrame({ timestamp: 12, image_url: "https://evidence.example.com/frame-12.jpg" }),
      makeFrame({ timestamp: 20, image_url: "https://evidence.example.com/frame-12.jpg" }),
      makeFrame({ timestamp: 25, image_url: "https://evidence.example.com/frame-25.jpg" }),
    ];

    render(<VideoEvidence frames={frames} stepNumber={1} canSeek onWatchTimestamp={vi.fn()} />);

    const images = screen.getAllByRole("img");
    expect(images.map((img) => img.getAttribute("src"))).toEqual([
      "https://evidence.example.com/frame-12.jpg",
      "https://evidence.example.com/frame-25.jpg",
    ]);
    expect(screen.getByText("00:12")).toBeTruthy();
    expect(screen.getByText("00:25")).toBeTruthy();
    expect(screen.queryByText("00:20")).toBeNull();
  });

  it("keeps the mobile evidence strip self-contained so it cannot widen the document", () => {
    render(
      <VideoEvidence
        frames={[makeFrame({ timestamp: 12, image_url: "https://evidence.example.com/frame-12.jpg" })]}
        stepNumber={1}
        canSeek
        onWatchTimestamp={vi.fn()}
      />,
    );

    const list = screen.getByRole("list", { name: "Visual evidence for step 1" });
    // Horizontal scrolling stays inside the list; `relative` contains the
    // absolutely positioned sr-only labels within the scroll container.
    expect(list.className).toContain("overflow-x-auto");
    expect(list.className).toContain("relative");
  });

  it("shows the branded fallback once when an image fails, keeping its timestamp and seek action", () => {
    const onWatchTimestamp = vi.fn();
    const frames = [
      makeFrame({ timestamp: 12, image_url: "https://evidence.example.com/expired.jpg?Signature=abc" }),
      makeFrame({ timestamp: 26, image_url: "https://evidence.example.com/frame-26.jpg" }),
    ];

    render(
      <VideoEvidence frames={frames} stepNumber={3} canSeek onWatchTimestamp={onWatchTimestamp} />,
    );

    const images = screen.getAllByRole("img");
    expect(images).toHaveLength(2);

    fireEvent.error(images[0]);

    // Fallback appears in place of the failed image, without retrying the URL.
    expect(screen.getByText("This evidence image is currently unavailable.")).toBeTruthy();
    const remainingImages = screen.getAllByRole("img");
    expect(remainingImages).toHaveLength(1);
    expect(remainingImages[0].getAttribute("src")).toBe(
      "https://evidence.example.com/frame-26.jpg",
    );

    // Timestamp stays visible and the step's evidence action still works.
    expect(screen.getByText("00:12")).toBeTruthy();
    const watchButton = screen.getByRole("button", {
      name: "Watch step 3 evidence at 00:12 in the original recording",
    });
    fireEvent.click(watchButton);
    expect(onWatchTimestamp).toHaveBeenCalledWith(12);

    // Failure text never claims the frame was verified.
    expect(screen.queryByText(/verified/i)).toBeNull();
  });

  it("shows the fallback when an image had already failed before handlers were attached", () => {
    vi.spyOn(HTMLImageElement.prototype, "complete", "get").mockReturnValue(true);
    vi.spyOn(HTMLImageElement.prototype, "naturalWidth", "get").mockReturnValue(0);
    const frames = [
      makeFrame({ timestamp: 12, image_url: "https://evidence.example.com/early-fail.jpg" }),
    ];

    render(
      <VideoEvidence frames={frames} stepNumber={1} canSeek onWatchTimestamp={vi.fn()} />,
    );

    expect(screen.getByText("This evidence image is currently unavailable.")).toBeTruthy();
    expect(screen.queryByRole("img")).toBeNull();
    expect(screen.getByText("00:12")).toBeTruthy();
    expect(
      screen.getByRole("button", {
        name: "Watch step 1 evidence at 00:12 in the original recording",
      }),
    ).toBeTruthy();
  });

  it("keeps timestamps visible but omits seek actions when no playable video exists", () => {
    const frames = [makeFrame({ timestamp: 12, image_url: "https://evidence.example.com/frame-12.jpg" })];
    render(
      <VideoEvidence
        frames={frames}
        stepNumber={1}
        canSeek={false}
        onWatchTimestamp={vi.fn()}
      />,
    );

    expect(screen.getByText("00:12")).toBeTruthy();
    expect(screen.getByRole("img")).toBeTruthy();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("passes signed backend image URLs to the browser unchanged and makes no fetch calls", () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);

    const signedUrl =
      "https://bucket.s3.example.com/frames/frame-12.jpg?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Credential=AKIA%2F2026&X-Amz-Signature=abc%2Bdef%3D";
    render(
      <VideoEvidence
        frames={[makeFrame({ timestamp: 12, image_url: signedUrl })]}
        stepNumber={1}
        canSeek
        onWatchTimestamp={vi.fn()}
      />,
    );

    expect(screen.getByRole("img").getAttribute("src")).toBe(signedUrl);
    expect(fetchSpy).not.toHaveBeenCalled();
    // Signed query parameters are not surfaced as visible text.
    expect(document.body.textContent ?? "").not.toContain("X-Amz-Signature");
  });
});

describe("RecipeStep timestamp action and evidence integration", () => {
  it("renders a real, accessible 'Watch this moment' action that receives the exact start_time", () => {
    const onWatchTimestamp = vi.fn();
    const step = makeStep({
      step_number: 2,
      start_time: 24.375,
      end_time: 42.5,
      instruction: "Add the grated carrots and sauté gently.",
      original_speech: "Ab gajar daal ke achhe se bhoon lo.",
      visual_cue: "Carrots appear to deepen in colour.",
    });

    render(
      <ol>
        <RecipeStep
          step={step}
          languageCode="hi-IN"
          canWatch
          onWatchTimestamp={onWatchTimestamp}
        />
      </ol>,
    );

    // All Stage 4 content is preserved.
    expect(screen.getByText("In recording · 00:24–00:43")).toBeTruthy();
    expect(screen.getByText("Add the grated carrots and sauté gently.")).toBeTruthy();
    expect(screen.getByText(/Ab gajar daal ke achhe se bhoon lo\./)).toBeTruthy();
    expect(screen.getByText("What the recording appears to show")).toBeTruthy();

    const button = screen.getByRole("button", {
      name: "Watch step 2 from 00:24 in the original recording",
    });
    expect(button.textContent).toContain("Watch this moment");
    // Not nested inside another interactive element.
    expect(button.parentElement?.closest("button")).toBeNull();

    fireEvent.click(button);
    expect(onWatchTimestamp).toHaveBeenCalledTimes(1);
    expect(onWatchTimestamp).toHaveBeenCalledWith(24.375);
  });

  it("omits the action and keeps static timestamps when no playable source exists", () => {
    render(
      <ol>
        <RecipeStep step={makeStep({ step_number: 1 })} canWatch={false} />
      </ol>,
    );

    expect(screen.getByText("In recording · 00:12–00:18")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Watch this moment/i })).toBeNull();
    expect(
      screen.getByText("No visual evidence frames were returned for this step."),
    ).toBeTruthy();
    // Step text remains readable.
    expect(screen.getByText("Add ghee to the pan.")).toBeTruthy();
  });

  it("marks the step as active with a subtle treatment only while it is the active step", () => {
    const step = makeStep({ step_number: 1 });
    const { rerender } = render(
      <ol>
        <RecipeStep step={step} isActive={false} />
      </ol>,
    );

    expect(screen.queryByText("Now playing")).toBeNull();
    expect(document.querySelector("li")?.getAttribute("aria-current")).toBeNull();

    rerender(
      <ol>
        <RecipeStep step={step} isActive />
      </ol>,
    );

    expect(screen.getByText("Now playing")).toBeTruthy();
    expect(document.querySelector("li")?.getAttribute("aria-current")).toBe("step");
  });

  it("renders evidence frames belonging to the step and forwards frame clicks to the same seek callback", () => {
    const onWatchTimestamp = vi.fn();
    const step = makeStep({
      step_number: 3,
      start_time: 51,
      end_time: 60,
      evidence_frames: [
        makeFrame({ timestamp: 55.25, image_url: "https://evidence.example.com/frame-55.jpg" }),
      ],
    });

    render(
      <ol>
        <RecipeStep step={step} canWatch onWatchTimestamp={onWatchTimestamp} />
      </ol>,
    );

    const frameButton = screen.getByRole("button", {
      name: "Watch step 3 evidence at 00:55 in the original recording",
    });
    fireEvent.click(frameButton);
    expect(onWatchTimestamp).toHaveBeenCalledWith(55.25);

    fireEvent.click(
      screen.getByRole("button", {
        name: "Watch step 3 from 00:51 in the original recording",
      }),
    );
    expect(onWatchTimestamp).toHaveBeenNthCalledWith(2, 51);
  });
});
