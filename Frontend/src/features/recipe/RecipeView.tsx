"use client";

import { useMemo } from "react";
import { IconReplace } from "@/components/icons";
import { IngredientList } from "@/components/IngredientList";
import { RecipeHeader } from "@/components/RecipeHeader";
import { RecipeStep } from "@/components/RecipeStep";
import { VideoPlayer } from "@/components/VideoPlayer";
import { sortRecipeSteps } from "@/features/recipe/recipe-formatters";
import { RecipeWarnings } from "@/features/recipe/RecipeWarnings";
import { useVideoPlayback } from "@/features/recipe/use-video-playback";
import { BRAND_PROMISE } from "@/lib/brand";
import type { Recipe } from "@/lib/types";

type RecipeViewProps = {
  recipe: Recipe;
  sourceFileName?: string | null;
  /** Retained local object URL for this session's selected file, if available. */
  localPreviewUrl?: string | null;
  /** Duration measured during selection, shown until media metadata arrives. */
  sourceDurationSeconds?: number | null;
  isDemoMode?: boolean;
  onPreserveAnother?: () => void;
};

/**
 * Complete recipe presentation connected to the original recording.
 *
 * One shared playback controller (useVideoPlayback) coordinates the original
 * video player, per-step "Watch this moment" actions, active-step highlighting,
 * and backend-returned visual evidence frames. No backend calls are made here.
 */
export function RecipeView({
  recipe,
  sourceFileName,
  localPreviewUrl,
  sourceDurationSeconds,
  isDemoMode = false,
  onPreserveAnother,
}: RecipeViewProps) {
  const orderedSteps = useMemo(() => sortRecipeSteps(recipe.steps), [recipe.steps]);

  const playback = useVideoPlayback({
    localPreviewUrl: localPreviewUrl ?? null,
    backendVideoUrl: recipe.video_url ?? null,
    steps: orderedSteps,
    initialDurationSeconds: sourceDurationSeconds ?? null,
  });

  const canWatchRecording = playback.source !== null && playback.playbackError === null;

  return (
    <article aria-label={recipe.title} className="wrap py-10 sm:py-14 lg:py-16">
      <div className="space-y-8">
        <RecipeHeader
          recipe={recipe}
          sourceFileName={sourceFileName}
          isDemoMode={isDemoMode}
          onPreserveAnother={onPreserveAnother}
        />

        <RecipeWarnings warnings={recipe.warnings} />
      </div>

      {/*
        Editorial recipe body.
        - Mobile / tablet: single column, ordered original recording -> method -> ingredients.
        - Desktop (lg+): media-and-ingredients column beside the method column. The player
          stays in view while the recipe scrolls, and ingredients scroll beneath it.
      */}
      <div className="mt-10 flex flex-col gap-8 lg:mt-12 lg:grid lg:grid-cols-12 lg:gap-10">
        <div className="contents lg:col-span-5 lg:flex lg:flex-col lg:gap-6">
          <div className="order-1 min-w-0 lg:sticky lg:top-24">
            <VideoPlayer
              controller={playback}
              recipeTitle={recipe.title}
              sourceFileName={sourceFileName}
            />
          </div>

          <div className="order-3 min-w-0">
            <IngredientList ingredients={recipe.ingredients} />
          </div>
        </div>

        <section
          aria-labelledby="steps-heading"
          className="order-2 min-w-0 lg:col-span-7"
        >
          <div className="flex items-baseline justify-between gap-3 border-b border-line pb-3.5">
            <h2
              id="steps-heading"
              className="font-display text-[1.75rem] leading-tight text-ink sm:text-[2rem]"
            >
              Method
            </h2>
            <span className="text-[0.84rem] font-medium tabular-nums text-muted">
              {orderedSteps.length} {orderedSteps.length === 1 ? "step" : "steps"}
            </span>
          </div>

          {orderedSteps.length === 0 ? (
            <div className="mt-5 rounded-md border border-line bg-paper p-6 text-ink-soft">
              <p className="text-[0.98rem] leading-relaxed">
                No step-by-step instructions were returned for this recording yet.
              </p>
            </div>
          ) : (
            <ol className="mt-2 divide-y divide-line border-b border-line">
              {orderedSteps.map((step) => (
                <RecipeStep
                  key={`${step.step_number}-${step.start_time}`}
                  step={step}
                  languageCode={recipe.language}
                  isActive={playback.activeStepNumber === step.step_number}
                  canWatch={canWatchRecording}
                  onWatchTimestamp={playback.seekAndPlay}
                />
              ))}
            </ol>
          )}
        </section>
      </div>

      {/* Subtle closing reflection */}
      <aside
        aria-label="Closing note"
        className="mt-14 flex flex-col gap-5 rounded-lg border border-line bg-paper px-6 py-7 sm:mt-16 sm:flex-row sm:items-center sm:justify-between sm:px-8"
      >
        <div className="space-y-1">
          <p className="font-display text-[1.25rem] italic text-ink sm:text-[1.4rem]">
            “{BRAND_PROMISE}”
          </p>
          <p className="text-[0.88rem] text-muted">
            Kept in the cook’s own words alongside clear beginner steps.
          </p>
        </div>

        {onPreserveAnother ? (
          <button type="button" className="btn btn-solid shrink-0" onClick={onPreserveAnother}>
            <IconReplace size={16} />
            Preserve another recording
          </button>
        ) : null}
      </aside>
    </article>
  );
}
