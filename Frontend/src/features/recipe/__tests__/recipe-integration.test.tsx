// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { HomeWorkspace } from "@/features/recipe/HomeWorkspace";
import * as api from "@/lib/api";
import { resetMockApiState, setMockUploadStepDelayMs } from "@/lib/mock-api";
import type { Recipe } from "@/lib/types";
import {
  installMediaElementMocks,
  installScrollIntoViewMock,
  loadMetadata,
} from "./video-test-helpers";

const originalEnv = { ...process.env };
const originalCreateObjectURL = URL.createObjectURL;
const originalRevokeObjectURL = URL.revokeObjectURL;

function makeVideoFile(name = "nani_halwa.mp4"): File {
  return new File([new Uint8Array([0, 0, 0, 24, 102, 116, 121, 112])], name, {
    type: "video/mp4",
  });
}

describe("HomeWorkspace Stage 3 -> Stage 4 integration", () => {
  let createdUrls: string[];
  let revokedUrls: string[];

  beforeEach(() => {
    vi.useFakeTimers();
    createdUrls = [];
    revokedUrls = [];

    URL.createObjectURL = vi.fn(() => {
      const url = `blob:mock/${createdUrls.length + 1}`;
      createdUrls.push(url);
      return url;
    });
    URL.revokeObjectURL = vi.fn((url: string) => {
      revokedUrls.push(url);
    });
    window.scrollTo = vi.fn();

    process.env.NEXT_PUBLIC_USE_MOCK_API = "true";
    process.env.NEXT_PUBLIC_MOCK_SCENARIO = "success";
    resetMockApiState();
    setMockUploadStepDelayMs(0);
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.restoreAllMocks();
    window.history.replaceState(null, "", "/");
    URL.createObjectURL = originalCreateObjectURL;
    URL.revokeObjectURL = originalRevokeObjectURL;
    process.env = { ...originalEnv };
  });

  it("flows from Stage 3 completion -> 'View your recipe' -> RecipeView (without re-fetching) -> 'Preserve another recording' reset", async () => {
    const getRecipeSpy = vi.spyOn(api, "getRecipe");
    const startProcSpy = vi.spyOn(api, "startProcessing");

    render(<HomeWorkspace workflowSection={<section id="how-it-works">Workflow</section>} />);

    // Select a video
    const fileInput = screen.getByLabelText("Choose a cooking video") as HTMLInputElement;
    const videoFile = makeVideoFile("dadi_winter_halwa.mp4");
    fireEvent.change(fileInput, { target: { files: [videoFile] } });

    expect(screen.getByText("dadi_winter_halwa.mp4")).toBeTruthy();
    expect(createdUrls).toEqual(["blob:mock/1"]);

    // Submit for processing
    fireEvent.click(screen.getByRole("button", { name: /Preserve this recipe/i }));

    // Advance through all recursive 2500ms polls until completed
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2500 * 10);
    });

    // Stage 3 completion confirmation appears with "View your recipe"
    const viewRecipeBtn = screen.getByRole("button", { name: /View your recipe/i });
    expect(viewRecipeBtn).toBeTruthy();
    expect(getRecipeSpy).toHaveBeenCalledTimes(1);
    expect(startProcSpy).toHaveBeenCalledTimes(1);

    // Click "View your recipe" -> transitions to Stage 4 RecipeView with the exact Recipe object
    fireEvent.click(viewRecipeBtn);

    // Persists recipe ID in the URL so browser refresh reopens the completed recipe
    expect(new URLSearchParams(window.location.search).get("recipe")).toBe(
      "recipe_mock_gajar_halwa",
    );

    // Does NOT rerun processing or re-fetch getRecipe
    expect(getRecipeSpy).toHaveBeenCalledTimes(1);
    expect(startProcSpy).toHaveBeenCalledTimes(1);

    // Object URL is still preserved (not prematurely revoked during transition) for Stage 5
    expect(revokedUrls).toEqual([]);
    expect(screen.getByRole("main").getAttribute("data-has-source-video")).toBe("true");

    // RecipeView renders full recipe details
    expect(
      screen.getByRole("heading", { level: 1, name: "Dadi's Gajar Ka Halwa" }),
    ).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Ingredients" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Method" })).toBeTruthy();
    expect(screen.getByText(/Thoda sa ghee daal do\./)).toBeTruthy();
    expect(screen.getByText("Add ghee to the pan.")).toBeTruthy();
    expect(screen.getByText("In recording · 00:12–00:18")).toBeTruthy();
    expect(screen.getByText(/Demo mode · Simulated processing/i)).toBeTruthy();

    // Return to upload via "Preserve another recording"
    const resetButtons = screen.getAllByRole("button", { name: /Preserve another recording/i });
    fireEvent.click(resetButtons[0]);

    // Cleanly revoked object URL, reset source video, cleared URL query, and returned to upload dropzone
    expect(window.location.search).toBe("");
    expect(revokedUrls).toEqual(["blob:mock/1"]);
    expect(screen.getByRole("main").getAttribute("data-has-source-video")).toBe("false");
    expect(screen.getByText("Drop a cooking video here")).toBeTruthy();
  });

  it("renders a real API Recipe response without substituting mock fixture data when mock mode is off", async () => {
    const realRecipe: Recipe = {
      recipe_id: "recipe_live_42",
      title: "Masi's Methi Thepla",
      language: "gu-IN",
      summary: "Spiced fenugreek flatbreads rolled thin for travel.",
      video_url: null,
      ingredients: [
        {
          name: "Fresh methi leaves",
          quantity: 2,
          unit: "cups",
          quantity_status: "spoken",
          confidence: 0.91,
        },
      ],
      steps: [
        {
          step_number: 1,
          start_time: 8,
          end_time: 21,
          original_speech: "Methi barik samari ne aata ma bhelvi do.",
          instruction: "Finely chop the fenugreek leaves and fold them into the wheat flour.",
          visual_cue: "Leaves appear finely chopped before mixing with flour.",
          quantity_status: "spoken",
          speech_confidence: 0.9,
          visual_confidence: 0.82,
          alignment_confidence: 0.87,
          evidence_frames: [],
        },
      ],
      warnings: [],
    };

    vi.spyOn(api, "uploadVideo").mockResolvedValue({
      video_id: "vid_live_42",
      filename: "masi_thepla.mp4",
      status: "uploaded",
    });
    vi.spyOn(api, "startProcessing").mockResolvedValue({
      job_id: "job_live_42",
      video_id: "vid_live_42",
      status: "queued",
    });
    vi.spyOn(api, "getJob").mockResolvedValue({
      job_id: "job_live_42",
      status: "completed",
      stage: "completed",
      progress: 100,
      recipe_id: "recipe_live_42",
      error: null,
    });
    vi.spyOn(api, "getRecipe").mockResolvedValue(realRecipe);

    render(<HomeWorkspace workflowSection={<section id="how-it-works">Workflow</section>} />);

    const fileInput = screen.getByLabelText("Choose a cooking video") as HTMLInputElement;
    fireEvent.change(fileInput, { target: { files: [makeVideoFile("masi_thepla.mp4")] } });
    fireEvent.click(screen.getByRole("button", { name: /Preserve this recipe/i }));

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2500 * 2);
    });

    fireEvent.click(screen.getByRole("button", { name: /View your recipe/i }));

    expect(screen.getByRole("heading", { level: 1, name: "Masi's Methi Thepla" })).toBeTruthy();
    expect(screen.getByText("Gujarati")).toBeTruthy();
    expect(screen.getByText("2 cups")).toBeTruthy();
    expect(screen.getByText("Mentioned by the cook")).toBeTruthy();
    expect(screen.getByText(/Methi barik samari ne aata ma bhelvi do\./)).toBeTruthy();
    expect(screen.getByText("What the recording appears to show")).toBeTruthy();
    expect(screen.queryByText("Dadi's Gajar Ka Halwa")).toBeNull();
  });

  it("wires the retained Stage 4 source video into the player, seeks from a step, and cleans playback on reset", async () => {
    const media = installMediaElementMocks();
    const scroll = installScrollIntoViewMock();

    try {
      const getRecipeSpy = vi.spyOn(api, "getRecipe");
      const startProcSpy = vi.spyOn(api, "startProcessing");

      render(<HomeWorkspace workflowSection={<section id="how-it-works">Workflow</section>} />);

      const fileInput = screen.getByLabelText("Choose a cooking video") as HTMLInputElement;
      fireEvent.change(fileInput, {
        target: { files: [makeVideoFile("nani_stage5_halwa.mp4")] },
      });
      fireEvent.click(screen.getByRole("button", { name: /Preserve this recipe/i }));

      await act(async () => {
        await vi.advanceTimersByTimeAsync(2500 * 10);
      });
      fireEvent.click(screen.getByRole("button", { name: /View your recipe/i }));

      // The player receives the exact retained local object URL; no extra URL was created.
      expect(createdUrls).toEqual(["blob:mock/1"]);
      const video = document.querySelector("video");
      expect(video).not.toBeNull();
      expect(video?.getAttribute("src")).toBe("blob:mock/1");
      expect(video?.controls).toBe(true);
      expect(screen.queryByText("Original recording unavailable")).toBeNull();

      // Real step action targeting step 1's exact start_time (12).
      const step1Button = screen.getByRole("button", {
        name: "Watch step 1 from 00:12 in the original recording",
      });
      fireEvent.click(step1Button);
      expect(media.play).not.toHaveBeenCalled();
      expect(screen.getByText("Loading recording to jump to 00:12…")).toBeTruthy();

      await act(async () => {
        loadMetadata(video as HTMLVideoElement, 120);
      });

      expect((video as HTMLVideoElement).currentTime).toBe(12);
      expect(media.play).toHaveBeenCalledTimes(1);
      expect(scroll.scrollIntoView).toHaveBeenCalled();
      const activeStep = document.querySelector('li[aria-current="step"]');
      expect(activeStep?.textContent).toContain("Add ghee to the pan.");
      expect(activeStep?.textContent).toContain("Now playing");

      // The default mock recipe returns no evidence frames: each step stays honest.
      expect(
        screen.getAllByText("No visual evidence frames were returned for this step."),
      ).toHaveLength(4);
      expect(document.querySelectorAll("img")).toHaveLength(0);

      // Playback and recipe processing are not re-run by media interaction.
      expect(getRecipeSpy).toHaveBeenCalledTimes(1);
      expect(startProcSpy).toHaveBeenCalledTimes(1);

      // Returning to upload unmounts the player and lets useVideoSelection revoke its URL exactly once.
      const resetButtons = screen.getAllByRole("button", { name: /Preserve another recording/i });
      fireEvent.click(resetButtons[0]);

      expect(document.querySelector("video")).toBeNull();
      expect(screen.queryByRole("button", { name: /Watch step/i })).toBeNull();
      expect(screen.getByText("Drop a cooking video here")).toBeTruthy();
      expect(revokedUrls).toEqual(["blob:mock/1"]);
      expect(createdUrls).toEqual(["blob:mock/1"]);
      expect(screen.getByRole("main").getAttribute("data-has-source-video")).toBe("false");

      // Advancing timers after reset triggers no stale player or processing work.
      await act(async () => {
        await vi.advanceTimersByTimeAsync(2500 * 3);
      });
      expect(media.play).toHaveBeenCalledTimes(1);
      expect(getRecipeSpy).toHaveBeenCalledTimes(1);
    } finally {
      media.restore();
      scroll.restore();
    }
  });

  it("renders backend evidence frames and video_url from a real API Recipe without substituting mock data", async () => {
    vi.useFakeTimers();
    const media = installMediaElementMocks();
    const scroll = installScrollIntoViewMock();

    try {
      const signedBackendUrl =
        "https://media.example.com/recordings/methi.mp4?X-Amz-Signature=backend-secret";
      const realRecipe: Recipe = {
        recipe_id: "recipe_live_stage5",
        title: "Masi's Methi Thepla",
        language: "gu-IN",
        summary: "Spiced fenugreek flatbreads rolled thin for travel.",
        video_url: signedBackendUrl,
        ingredients: [
          {
            name: "Fresh methi leaves",
            quantity: 2,
            unit: "cups",
            quantity_status: "spoken",
            confidence: 0.91,
          },
        ],
        steps: [
          {
            step_number: 1,
            start_time: 8,
            end_time: 21,
            original_speech: "Methi barik samari ne aata ma bhelvi do.",
            instruction: "Finely chop the fenugreek leaves and fold them into the wheat flour.",
            visual_cue: null,
            quantity_status: "spoken",
            speech_confidence: 0.9,
            visual_confidence: 0.82,
            alignment_confidence: 0.87,
            evidence_frames: [
              {
                timestamp: 8,
                image_url:
                  "https://evidence.example.com/frames/methi-8.jpg?X-Amz-Signature=frame-secret",
              },
            ],
          },
        ],
        warnings: [],
      };

      vi.spyOn(api, "uploadVideo").mockResolvedValue({
        video_id: "vid_live_s5",
        filename: "masi_thepla.mp4",
        status: "uploaded",
      });
      vi.spyOn(api, "startProcessing").mockResolvedValue({
        job_id: "job_live_s5",
        video_id: "vid_live_s5",
        status: "queued",
      });
      vi.spyOn(api, "getJob").mockResolvedValue({
        job_id: "job_live_s5",
        status: "completed",
        stage: "completed",
        progress: 100,
        recipe_id: "recipe_live_stage5",
        error: null,
      });
      vi.spyOn(api, "getRecipe").mockResolvedValue(realRecipe);

      render(<HomeWorkspace workflowSection={<section id="how-it-works">Workflow</section>} />);

      const fileInput = screen.getByLabelText("Choose a cooking video") as HTMLInputElement;
      fireEvent.change(fileInput, { target: { files: [makeVideoFile("masi_thepla.mp4")] } });
      fireEvent.click(screen.getByRole("button", { name: /Preserve this recipe/i }));

      await act(async () => {
        await vi.advanceTimersByTimeAsync(2500 * 2);
      });
      fireEvent.click(screen.getByRole("button", { name: /View your recipe/i }));

      // Local retained preview is preferred over Recipe.video_url during this session.
      const video = document.querySelector("video");
      expect(video?.getAttribute("src")).toBe("blob:mock/1");

      // Backend evidence frame is rendered with its exact timestamp; clicking connects to the same player.
      expect(screen.getByRole("img").getAttribute("src")).toBe(
        "https://evidence.example.com/frames/methi-8.jpg?X-Amz-Signature=frame-secret",
      );
      await act(async () => {
        loadMetadata(video as HTMLVideoElement, 60);
      });
      await act(async () => {
        fireEvent.click(
          screen.getByRole("button", {
            name: "Watch step 1 evidence at 00:08 in the original recording",
          }),
        );
      });
      expect((video as HTMLVideoElement).currentTime).toBe(8);
      expect(media.play).toHaveBeenCalledTimes(1);
      expect(document.querySelector('li[aria-current="step"]')?.textContent).toContain(
        "Finely chop the fenugreek leaves",
      );

      // Signed parameters never appear in visible UI text.
      expect(document.body.textContent ?? "").not.toContain("backend-secret");
      expect(document.body.textContent ?? "").not.toContain("frame-secret");
      expect(scroll.scrollIntoView).toHaveBeenCalled();
    } finally {
      media.restore();
      scroll.restore();
    }
  });

  it("still handles mock backend failure cleanly without crashing Stage 4 integration", async () => {
    process.env.NEXT_PUBLIC_MOCK_SCENARIO = "failure";

    render(<HomeWorkspace workflowSection={<section id="how-it-works">Workflow</section>} />);

    const fileInput = screen.getByLabelText("Choose a cooking video") as HTMLInputElement;
    fireEvent.change(fileInput, { target: { files: [makeVideoFile("broken.mp4")] } });
    fireEvent.click(screen.getByRole("button", { name: /Preserve this recipe/i }));

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2500 * 5);
    });

    expect(screen.getByText("Unable to finish processing this recording")).toBeTruthy();
    expect(screen.getByText("VIDEO_PROCESSING_FAILED")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /View your recipe/i })).toBeNull();
    // Selected recording stays preserved
    expect(screen.getByText("broken.mp4")).toBeTruthy();
  });

  it("restores a saved recipe from ?recipe=<id> on refresh using getRecipe and renders evidence frames", async () => {
    vi.useRealTimers();
    const savedRecipe: Recipe = {
      recipe_id: "rcp_saved_42",
      title: "Saved Masala Chai",
      language: "hi-IN",
      summary: "Spiced stovetop tea.",
      video_url: "http://localhost:8000/api/v1/media/videos/vid_chai/video",
      ingredients: [
        {
          name: "Ginger",
          quantity: null,
          unit: null,
          quantity_status: "observed",
          confidence: 0.8,
        },
      ],
      steps: [
        {
          step_number: 1,
          start_time: 2,
          end_time: 6,
          original_speech: "",
          instruction: "Crush ginger into the simmering water.",
          visual_cue: "Fresh ginger added to pot.",
          quantity_status: "observed",
          speech_confidence: null,
          visual_confidence: 0.85,
          alignment_confidence: null,
          evidence_frames: [
            {
              timestamp: 2,
              image_url: "http://localhost:8000/api/v1/media/videos/vid_chai/frames/frame_000002000.jpg",
            },
          ],
        },
      ],
      warnings: ["EMPTY_TRANSCRIPT: No transcript segments available for speech-to-visual alignment."],
    };

    window.history.replaceState(null, "", "/?recipe=rcp_saved_42");
    const getRecipeSpy = vi.spyOn(api, "getRecipe").mockResolvedValue(savedRecipe);

    render(<HomeWorkspace workflowSection={<section id="how-it-works">Workflow</section>} />);

    expect(await screen.findByRole("heading", { level: 1, name: "Saved Masala Chai" })).toBeTruthy();
    expect(getRecipeSpy).toHaveBeenCalledTimes(1);
    expect(getRecipeSpy).toHaveBeenCalledWith("rcp_saved_42");
    expect(screen.getByRole("img").getAttribute("src")).toBe(
      "http://localhost:8000/api/v1/media/videos/vid_chai/frames/frame_000002000.jpg",
    );
    expect(screen.getByText(/EMPTY_TRANSCRIPT/)).toBeTruthy();

    fireEvent.click(screen.getAllByRole("button", { name: /Preserve another recording/i })[0]);
    expect(window.location.search).toBe("");
    expect(screen.getByText("Drop a cooking video here")).toBeTruthy();
  });

  it("handles malformed recipe IDs gracefully without calling getRecipe", async () => {
    vi.useRealTimers();
    window.history.replaceState(null, "", "/?recipe=..%2Fbad!");
    const getRecipeSpy = vi.spyOn(api, "getRecipe");

    render(<HomeWorkspace workflowSection={<section id="how-it-works">Workflow</section>} />);

    expect(await screen.findByText(/This recipe link is invalid/i)).toBeTruthy();
    expect(getRecipeSpy).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /Return to upload/i }));
    expect(window.location.search).toBe("");
    expect(screen.getByText("Drop a cooking video here")).toBeTruthy();
  });

  it("handles missing (404) saved recipes gracefully and returns to upload", async () => {
    vi.useRealTimers();
    window.history.replaceState(null, "", "/?recipe=rcp_missing_999");
    vi.spyOn(api, "getRecipe").mockRejectedValue(
      new api.ApiClientError("Recipe not found.", "RECIPE_NOT_FOUND", 404),
    );

    render(<HomeWorkspace workflowSection={<section id="how-it-works">Workflow</section>} />);

    expect(await screen.findByText(/This saved recipe could not be found/i)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Retry loading recipe/i })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /Return to upload/i }));
    expect(window.location.search).toBe("");
    expect(screen.getByText("Drop a cooking video here")).toBeTruthy();
  });

  it("allows retrying a transient network error when reopening a saved recipe", async () => {
    vi.useRealTimers();
    window.history.replaceState(null, "", "/?recipe=rcp_retry_7");
    const getRecipeSpy = vi
      .spyOn(api, "getRecipe")
      .mockRejectedValueOnce(new api.ApiClientError("Network down", "NETWORK_ERROR"))
      .mockResolvedValueOnce({
        recipe_id: "rcp_retry_7",
        title: "Recovered Dal Tadka",
        language: "hi-IN",
        summary: "Tempered lentils.",
        video_url: null,
        ingredients: [],
        steps: [],
        warnings: [],
      });

    render(<HomeWorkspace workflowSection={<section id="how-it-works">Workflow</section>} />);

    expect(await screen.findByText("Network down")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Retry loading recipe/i }));

    expect(await screen.findByRole("heading", { level: 1, name: "Recovered Dal Tadka" })).toBeTruthy();
    expect(getRecipeSpy).toHaveBeenCalledTimes(2);
  });
});
