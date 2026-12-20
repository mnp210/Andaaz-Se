// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { RecipeView } from "@/features/recipe/RecipeView";
import {
  installMediaElementMocks,
  installScrollIntoViewMock,
  loadMetadata,
  makeFrame,
  makeRecipe,
  makeStep,
} from "./video-test-helpers";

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

function getVideo(): HTMLVideoElement {
  const video = document.querySelector("video");
  if (!video) throw new Error("Expected a <video> element");
  return video;
}

describe("RecipeView media integration (Stage 5)", () => {
  it("connects the retained local source video, step timestamps and evidence frames through one controller", async () => {
    const recipe = makeRecipe({
      steps: [
        makeStep({
          step_number: 1,
          start_time: 12,
          end_time: 18,
          instruction: "Add ghee to the pan.",
          evidence_frames: [
            makeFrame({
              timestamp: 12.5,
              image_url: "https://evidence.example.com/frames/ghee.jpg",
            }),
          ],
        }),
        makeStep({
          step_number: 2,
          start_time: 24,
          end_time: 42,
          instruction: "Add the grated carrots and sauté gently.",
          original_speech: "Ab gajar daal ke achhe se bhoon lo.",
        }),
      ],
    });

    render(
      <RecipeView
        recipe={recipe}
        sourceFileName="dadi_halwa.mp4"
        localPreviewUrl="blob:mock/retained-local"
        isDemoMode
      />,
    );

    const video = getVideo();
    expect(video.getAttribute("src")).toBe("blob:mock/retained-local");
    expect(video.controls).toBe(true);
    expect(screen.queryByText("Original recording unavailable")).toBeNull();
    expect(screen.getByText(/Demo mode · Simulated processing/i)).toBeTruthy();

    const step1Button = screen.getByRole("button", {
      name: "Watch step 1 from 00:12 in the original recording",
    });
    const step2Button = screen.getByRole("button", {
      name: "Watch step 2 from 00:24 in the original recording",
    });
    const frameButton = screen.getByRole("button", {
      name: "Watch step 1 evidence at 00:13 in the original recording",
    });

    // Seek before metadata is loaded: queued, player brought into view, not playing yet.
    fireEvent.click(step1Button);
    expect(media.play).not.toHaveBeenCalled();
    expect(scroll.scrollIntoView).toHaveBeenCalled();
    expect(screen.getByText("Loading recording to jump to 00:12…")).toBeTruthy();

    await act(async () => {
      loadMetadata(video, 120);
    });

    // Exact step start_time applied and playback attempted from that moment.
    expect(video.currentTime).toBe(12);
    expect(media.play).toHaveBeenCalledTimes(1);
    const activeStep = document.querySelector('li[aria-current="step"]');
    expect(activeStep?.textContent).toContain("Add ghee to the pan.");
    expect(screen.getByText("Now playing")).toBeTruthy();

    // Evidence frame uses the same controller with its exact timestamp.
    await act(async () => {
      fireEvent.click(frameButton);
    });
    expect(video.currentTime).toBe(12.5);
    expect(media.play).toHaveBeenCalledTimes(2);

    // A later step moves the same video to its own start_time and transfers the active state.
    await act(async () => {
      fireEvent.click(step2Button);
    });
    expect(video.currentTime).toBe(24);
    expect(media.play).toHaveBeenCalledTimes(3);
    const nextActiveStep = document.querySelector('li[aria-current="step"]');
    expect(nextActiveStep?.textContent).toContain("Add the grated carrots and sauté gently.");
    expect(nextActiveStep?.textContent).not.toContain("Add ghee to the pan.");
    expect(screen.getAllByText("Now playing")).toHaveLength(1);

    // Playback moving into a gap between steps removes the active highlight entirely.
    video.currentTime = 20;
    fireEvent.timeUpdate(video);
    expect(document.querySelector('li[aria-current="step"]')).toBeNull();
    expect(screen.queryByText("Now playing")).toBeNull();

    // Playback entering a step interval highlights that step again.
    video.currentTime = 30;
    fireEvent.timeUpdate(video);
    expect(document.querySelector('li[aria-current="step"]')?.textContent).toContain(
      "Add the grated carrots and sauté gently.",
    );
  });

  it("keeps the recipe fully readable when no video source exists and omits watch actions", () => {
    const recipe = makeRecipe({
      video_url: null,
      steps: [
        makeStep({
          step_number: 1,
          start_time: 12,
          end_time: 18,
          evidence_frames: [
            makeFrame({
              timestamp: 12,
              image_url: "https://evidence.example.com/frames/ghee.jpg",
            }),
          ],
        }),
        makeStep({
          step_number: 2,
          start_time: 24,
          end_time: 42,
          instruction: "Add the grated carrots and sauté gently.",
          original_speech: "Ab gajar daal ke achhe se bhoon lo.",
        }),
      ],
    });

    render(
      <RecipeView
        recipe={recipe}
        localPreviewUrl={null}
        sourceDurationSeconds={null}
        isDemoMode
      />,
    );

    expect(document.querySelector("video")).toBeNull();
    expect(screen.getByText("Original recording unavailable")).toBeTruthy();

    // No watch actions anywhere, but static timestamps stay intact.
    expect(screen.queryByRole("button", { name: /Watch step/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /Watch this moment/i })).toBeNull();
    expect(screen.getByText("In recording · 00:12–00:18")).toBeTruthy();
    expect(screen.getByText("In recording · 00:24–00:42")).toBeTruthy();

    // Full recipe remains readable.
    expect(screen.getByRole("heading", { level: 1, name: "Dadi's Gajar Ka Halwa" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Method" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Ingredients" })).toBeTruthy();
    expect(screen.getByText("Add ghee to the pan.")).toBeTruthy();
    expect(screen.getByText("Add the grated carrots and sauté gently.")).toBeTruthy();
    expect(screen.getByText(/Ab gajar daal ke achhe se bhoon lo\./)).toBeTruthy();

    // Evidence remains visible with its timestamp, without a seek action.
    expect(screen.getByRole("img").getAttribute("src")).toBe(
      "https://evidence.example.com/frames/ghee.jpg",
    );
    expect(
      screen.getByText("No visual evidence frames were returned for this step."),
    ).toBeTruthy();
  });

  it("uses Recipe.video_url unchanged when there is no local source and handles playback failure gracefully", async () => {
    const signedUrl =
      "https://media.example.com/recordings/halwa.mp4?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Signature=topsecret%2Btoken";
    const recipe = makeRecipe({ video_url: signedUrl });

    render(<RecipeView recipe={recipe} localPreviewUrl={null} isDemoMode />);

    const video = getVideo();
    expect(video.getAttribute("src")).toBe(signedUrl);
    expect(document.body.textContent ?? "").not.toContain("topsecret");

    const step1Button = screen.getByRole("button", {
      name: "Watch step 1 from 00:12 in the original recording",
    });

    await act(async () => {
      loadMetadata(video, 60);
    });
    await act(async () => {
      fireEvent.click(step1Button);
    });
    expect(video.currentTime).toBe(12);
    expect(media.play).toHaveBeenCalledTimes(1);

    // Backend URL failed (expired/unavailable): no retry loop, recipe stays readable.
    fireEvent.error(video);
    expect(document.querySelector("video")).toBeNull();
    expect(screen.getByText("Recording playback unavailable")).toBeTruthy();
    expect(
      screen.getByText(/The video link may be unavailable or may have expired\./i),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Watch step 1 from/i })).toBeNull();
    expect(screen.getByText("In recording · 00:12–00:18")).toBeTruthy();
    expect(screen.getByText("Add ghee to the pan.")).toBeTruthy();
    expect(screen.getByText("Ghee")).toBeTruthy();
    expect(media.play).toHaveBeenCalledTimes(1);
  });

  it("falls back once from a failed local recording to the backend URL and clears stale pending seeks", async () => {
    const backendUrl = "https://media.example.com/recordings/backup.mp4?X-Amz-Signature=sig123";
    const recipe = makeRecipe({ video_url: backendUrl });

    render(
      <RecipeView
        recipe={recipe}
        localPreviewUrl="blob:mock/retained-local"
        sourceFileName="halwa.mp4"
      />,
    );

    const localVideo = getVideo();
    expect(localVideo.getAttribute("src")).toBe("blob:mock/retained-local");

    const step2Button = screen.getByRole("button", {
      name: "Watch step 2 from 00:24 in the original recording",
    });

    // Queue a pending seek on the local source, then the local source errors.
    fireEvent.click(step2Button);
    expect(screen.getByText("Loading recording to jump to 00:24…")).toBeTruthy();
    fireEvent.error(localVideo);

    const fallbackVideo = getVideo();
    expect(fallbackVideo.getAttribute("src")).toBe(backendUrl);
    expect(screen.queryByText("Recording playback unavailable")).toBeNull();

    // The stale pending seek from the failed local source is not applied to the fallback.
    await act(async () => {
      loadMetadata(fallbackVideo, 90);
    });
    expect(fallbackVideo.currentTime).toBe(0);
    expect(media.play).not.toHaveBeenCalled();
    expect(document.querySelector('li[aria-current="step"]')).toBeNull();

    // The same step action now works against the fallback source.
    await act(async () => {
      fireEvent.click(step2Button);
    });
    expect(fallbackVideo.currentTime).toBe(24);
    expect(media.play).toHaveBeenCalledTimes(1);
    expect(document.querySelector('li[aria-current="step"]')?.textContent).toContain(
      "Add the grated carrots and sauté gently.",
    );

    // If the backend fallback also fails, both sources are exhausted and the state is honest.
    fireEvent.error(fallbackVideo);
    expect(document.querySelector("video")).toBeNull();
    expect(screen.getByText("Recording playback unavailable")).toBeTruthy();
    expect(screen.getByText("Add ghee to the pan.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Watch step/i })).toBeNull();
  });

  it("keeps the step usable and shows a branded fallback when an evidence image fails to load", async () => {
    const recipe = makeRecipe({
      steps: [
        makeStep({
          step_number: 1,
          start_time: 12,
          end_time: 18,
          evidence_frames: [
            makeFrame({
              timestamp: 12,
              image_url: "https://evidence.example.com/frames/expired.jpg?X-Amz-Signature=abc",
            }),
          ],
        }),
      ],
    });

    render(
      <RecipeView recipe={recipe} localPreviewUrl="blob:mock/retained-local" isDemoMode />,
    );
    const video = getVideo();
    const image = screen.getByRole("img");

    fireEvent.error(image);

    expect(screen.getByText("This evidence image is currently unavailable.")).toBeTruthy();
    expect(screen.queryByRole("img")).toBeNull();
    // Timestamp and step content stay visible.
    expect(screen.getByText("In recording · 00:12–00:18")).toBeTruthy();
    expect(screen.getByText("Add ghee to the pan.")).toBeTruthy();
    expect(screen.getByText("00:12")).toBeTruthy();

    // The step and the evidence's seek action still work against the video.
    const evidenceButton = screen.getByRole("button", {
      name: "Watch step 1 evidence at 00:12 in the original recording",
    });
    await act(async () => {
      loadMetadata(video, 120);
    });
    await act(async () => {
      fireEvent.click(evidenceButton);
    });
    expect(video.currentTime).toBe(12);
    expect(media.play).toHaveBeenCalledTimes(1);
    expect(document.querySelector('li[aria-current="step"]')?.textContent).toContain(
      "Add ghee to the pan.",
    );
  });
});
