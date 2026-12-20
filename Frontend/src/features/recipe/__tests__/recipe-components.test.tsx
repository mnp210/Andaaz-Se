// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { IngredientList } from "@/components/IngredientList";
import { RecipeHeader } from "@/components/RecipeHeader";
import { RecipeStep } from "@/components/RecipeStep";
import { RecipeWarnings } from "@/features/recipe/RecipeWarnings";
import { RecipeView } from "@/features/recipe/RecipeView";
import type { Ingredient, Recipe, RecipeStep as RecipeStepType } from "@/lib/types";
import recipeResponseFixture from "@/mocks/recipe-response.json";

afterEach(() => {
  cleanup();
});

function makeStep(overrides: Partial<RecipeStepType> = {}): RecipeStepType {
  return {
    step_number: 1,
    start_time: 12,
    end_time: 14,
    original_speech: "Thoda sa ghee daal do.",
    instruction: "Add ghee to the pan.",
    visual_cue: null,
    quantity_status: "not_observable",
    speech_confidence: null,
    visual_confidence: null,
    alignment_confidence: null,
    evidence_frames: [],
    ...overrides,
  };
}

function makeRecipe(overrides: Partial<Recipe> = {}): Recipe {
  return {
    recipe_id: "recipe_test_1",
    title: "Dadi's Gajar Ka Halwa",
    language: "hi-IN",
    summary: "Slow-cooked winter carrot halwa.",
    video_url: null,
    ingredients: [
      {
        name: "Ghee",
        quantity: null,
        unit: null,
        quantity_status: "not_observable",
        confidence: null,
      },
    ],
    steps: [makeStep()],
    warnings: ["Exact ghee quantity could not be determined."],
    ...overrides,
  };
}

describe("RecipeHeader", () => {
  it("renders title, summary, readable language for hi-IN, and family origin label", () => {
    const recipe = makeRecipe();
    render(<RecipeHeader recipe={recipe} sourceFileName="dadi_halwa.mp4" />);

    expect(screen.getByRole("heading", { level: 1, name: "Dadi's Gajar Ka Halwa" })).toBeTruthy();
    expect(screen.getByText("Slow-cooked winter carrot halwa.")).toBeTruthy();
    expect(screen.getByText("Hindi")).toBeTruthy();
    expect(screen.getByText("Preserved from a family recording")).toBeTruthy();
    expect(screen.getByText("dadi_halwa.mp4")).toBeTruthy();
  });

  it("handles very long recipe titles and unknown language codes safely", () => {
    const longTitle =
      "Nani's Slow-Simmered Winter Red Carrot and Roasted Khoya Halwa Made Over Low Flame";
    const recipe = makeRecipe({
      title: longTitle,
      language: "und",
    });

    render(<RecipeHeader recipe={recipe} />);
    expect(screen.getByRole("heading", { level: 1, name: longTitle })).toBeTruthy();
    expect(screen.getByText("Family kitchen language")).toBeTruthy();
  });

  it("maps non-Hindi BCP-47 language codes to readable names without raw technical codes", () => {
    const recipe = makeRecipe({ language: "pa-IN" });
    render(<RecipeHeader recipe={recipe} />);
    expect(screen.getByText("Punjabi")).toBeTruthy();
  });
});

describe("IngredientList", () => {
  it("renders observed, spoken, inferred, and not_observable quantities with exact safety rules", () => {
    const ingredients: Ingredient[] = [
      {
        name: "Ghee",
        quantity: 2,
        unit: "tbsp",
        quantity_status: "observed",
        confidence: 0.9,
      },
      {
        name: "Cardamom pods",
        quantity: 4,
        unit: null,
        quantity_status: "spoken",
        confidence: null,
      },
      {
        name: "Milk",
        quantity: "500",
        unit: "ml",
        quantity_status: "inferred",
        confidence: 0.4,
      },
      {
        name: "Sugar",
        quantity: null,
        unit: null,
        quantity_status: "not_observable",
        confidence: null,
      },
    ];

    render(<IngredientList ingredients={ingredients} />);

    // Observed
    expect(screen.getByText("Ghee")).toBeTruthy();
    expect(screen.getByText("2 tbsp")).toBeTruthy();
    expect(screen.getByText("Observed in recording")).toBeTruthy();

    // Spoken with null unit (must not invent a unit)
    expect(screen.getByText("Cardamom pods")).toBeTruthy();
    expect(screen.getByText("4")).toBeTruthy();
    expect(screen.getByText("Mentioned by the cook")).toBeTruthy();

    // Inferred must carry explicit caution label
    expect(screen.getByText("Milk")).toBeTruthy();
    expect(screen.getByText("500 ml")).toBeTruthy();
    expect(screen.getByText("AI-inferred — please verify")).toBeTruthy();

    // not_observable & null quantity
    expect(screen.getByText("Sugar")).toBeTruthy();
    expect(screen.getByText("Amount not clear from the recording.")).toBeTruthy();
  });

  it("never displays a quantity when quantity_status is not_observable even if payload includes a number", () => {
    const inconsistent: Ingredient[] = [
      {
        name: "Chilli powder",
        quantity: 3,
        unit: "tsp",
        quantity_status: "not_observable",
        confidence: null,
      },
      {
        name: "Turmeric",
        quantity: null,
        unit: "tsp",
        quantity_status: "observed",
        confidence: null,
      },
    ];

    render(<IngredientList ingredients={inconsistent} />);

    expect(screen.queryByText("3 tsp")).toBeNull();
    expect(screen.queryByText("tsp")).toBeNull();
    expect(screen.getAllByText("Amount not clear from the recording.")).toHaveLength(2);
  });

  it("renders a graceful empty state when ingredients array is empty", () => {
    render(<IngredientList ingredients={[]} />);
    expect(
      screen.getByText(/No individual ingredients were extracted from this recording/i),
    ).toBeTruthy();
  });
});

describe("RecipeStep & step ordering", () => {
  it("renders step number, instruction, verbatim original speech, timestamp, and null visual cue", () => {
    const step = makeStep({
      step_number: 1,
      start_time: 12,
      end_time: 14,
      original_speech: "Thoda sa ghee daal do, dheemi aanch par.",
      instruction: "Add ghee to the pan on low heat.",
      visual_cue: null,
      speech_confidence: null,
      visual_confidence: null,
      alignment_confidence: null,
    });

    render(
      <ol>
        <RecipeStep step={step} languageCode="hi-IN" />
      </ol>,
    );

    expect(screen.getByText("Step 1")).toBeTruthy();
    expect(screen.getByText("Add ghee to the pan on low heat.")).toBeTruthy();
    expect(screen.getByText("Original words")).toBeTruthy();
    expect(screen.getByText(/Thoda sa ghee daal do, dheemi aanch par\./)).toBeTruthy();
    expect(screen.getByText("In recording · 00:12–00:14")).toBeTruthy();
    expect(screen.queryByText("What the recording appears to show")).toBeNull();
  });

  it("renders visual cue under observational wording when present, and fallback when original_speech is empty", () => {
    const step = makeStep({
      step_number: 2,
      original_speech: "   ",
      visual_cue: "Grated carrots appear to darken slightly in the pan.",
    });

    render(
      <ol>
        <RecipeStep step={step} />
      </ol>,
    );

    expect(screen.getByText("Original speech unavailable for this step.")).toBeTruthy();
    expect(screen.getByText("What the recording appears to show")).toBeTruthy();
    expect(screen.getByText("Grated carrots appear to darken slightly in the pan.")).toBeTruthy();
  });

  it("sorts out-of-order steps by step_number without mutating the original Recipe object", () => {
    const step3 = makeStep({ step_number: 3, start_time: 50, end_time: 60, instruction: "Third step" });
    const step1 = makeStep({ step_number: 1, start_time: 5, end_time: 12, instruction: "First step" });
    const step2 = makeStep({ step_number: 2, start_time: 20, end_time: 30, instruction: "Second step" });

    const recipe = makeRecipe({ steps: [step3, step1, step2] });
    render(<RecipeView recipe={recipe} />);

    // Original array order untouched
    expect(recipe.steps.map((s) => s.step_number)).toEqual([3, 1, 2]);

    // Rendered DOM order sorted 1 -> 2 -> 3
    const methodSection = screen.getByRole("heading", { name: "Method" }).closest("section")!;
    const renderedArticles = within(methodSection).getAllByRole("article");
    expect(renderedArticles.map((el) => el.getAttribute("aria-label"))).toEqual([
      "Step 1",
      "Step 2",
      "Step 3",
    ]);
  });

  it("renders an explicit empty state when steps array is empty", () => {
    render(<RecipeView recipe={makeRecipe({ steps: [] })} />);
    expect(
      screen.getByText(/No step-by-step instructions were returned for this recording yet/i),
    ).toBeTruthy();
  });
});

describe("RecipeWarnings", () => {
  it("renders single and multiple warnings visibly without fabricating content", () => {
    const { rerender } = render(
      <RecipeWarnings warnings={["Exact ghee quantity could not be determined."]} />,
    );
    expect(screen.getByText("Exact ghee quantity could not be determined.")).toBeTruthy();

    rerender(
      <RecipeWarnings
        warnings={[
          "Demo mode active: sample fixture.",
          "Exact sugar amount could not be determined.",
        ]}
      />,
    );
    expect(screen.getByText("Demo mode active: sample fixture.")).toBeTruthy();
    expect(screen.getByText("Exact sugar amount could not be determined.")).toBeTruthy();
  });

  it("renders nothing when warnings array is empty", () => {
    const { container } = render(<RecipeWarnings warnings={[]} />);
    expect(container.firstChild).toBeNull();
  });
});

describe("RecipeView demo vs real mode fidelity", () => {
  it("renders demo label when isDemoMode=true and hides it in real mode without substituting fake data", () => {
    const realRecipe: Recipe = {
      recipe_id: "recipe_real_99",
      title: "Amma's Dal Tadka",
      language: "hi-IN",
      summary: "Everyday yellow lentils tempered with cumin and garlic.",
      ingredients: [
        {
          name: "Toor dal",
          quantity: 1,
          unit: "cup",
          quantity_status: "spoken",
          confidence: 0.88,
        },
      ],
      steps: [
        makeStep({
          step_number: 1,
          original_speech: "Ek katori dal dho ke chadha do.",
          instruction: "Rinse one bowl of lentils and set them to simmer.",
        }),
      ],
      warnings: [],
    };

    const { rerender } = render(
      <RecipeView recipe={realRecipe} isDemoMode={false} onPreserveAnother={vi.fn()} />,
    );

    expect(screen.queryByText(/Demo mode · Simulated processing/i)).toBeNull();
    expect(screen.queryByText(/Dadi's Gajar Ka Halwa/i)).toBeNull();
    expect(screen.getByText("Amma's Dal Tadka")).toBeTruthy();
    expect(screen.getByText("1 cup")).toBeTruthy();

    rerender(
      <RecipeView
        recipe={recipeResponseFixture as Recipe}
        isDemoMode={true}
        onPreserveAnother={vi.fn()}
      />,
    );
    expect(screen.getByText(/Demo mode · Simulated processing/i)).toBeTruthy();
    expect(screen.getByText("Dadi's Gajar Ka Halwa")).toBeTruthy();
  });

  it("fires onPreserveAnother from header and footer actions", () => {
    const onPreserveAnother = vi.fn();
    render(<RecipeView recipe={makeRecipe()} onPreserveAnother={onPreserveAnother} />);

    const buttons = screen.getAllByRole("button", { name: /Preserve another recording/i });
    expect(buttons.length).toBe(2);
    fireEvent.click(buttons[0]);
    expect(onPreserveAnother).toHaveBeenCalledTimes(1);
  });
});
