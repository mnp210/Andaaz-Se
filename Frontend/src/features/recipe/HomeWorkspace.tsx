"use client";

import { useCallback, useEffect, useState, type CSSProperties, type ReactNode } from "react";
import { Footer } from "@/components/Footer";
import { Header } from "@/components/Header";
import { IconArrowRight } from "@/components/icons";
import { UploadPanel } from "@/components/UploadPanel";
import { RecipeView } from "@/features/recipe/RecipeView";
import { useRecipeProcessing } from "@/features/upload/use-recipe-processing";
import { useVideoSelection } from "@/features/upload/use-video-selection";
import { getHealth, isMockMode } from "@/lib/api";
import { BRAND_PROMISE } from "@/lib/brand";

type HomeWorkspaceProps = {
  /** Server-rendered "How Andaaz Se works" editorial section from page.tsx. */
  workflowSection: ReactNode;
};

/**
 * Coordinates the Stage 1-3 landing/upload experience and the Stage 4 RecipeView
 * within the same application experience, keeping the completed Recipe object,
 * source File, and object URL alive across the transition until reset.
 */
export function HomeWorkspace({ workflowSection }: HomeWorkspaceProps) {
  const videoSelection = useVideoSelection();
  const [viewingRecipe, setViewingRecipe] = useState(false);
  const [sourceDurationSeconds, setSourceDurationSeconds] = useState<number | null>(null);

  const processingController = useRecipeProcessing(Boolean(videoSelection.selected), {
    persistSession: !isMockMode,
  });

  const [backendStatus, setBackendStatus] = useState<"checking" | "ok" | "unavailable">(
    isMockMode ? "ok" : "checking",
  );

  const checkBackendHealth = useCallback(async () => {
    if (isMockMode) return;
    setBackendStatus("checking");
    try {
      await getHealth();
      setBackendStatus("ok");
    } catch {
      setBackendStatus("unavailable");
    }
  }, []);

  useEffect(() => {
    if (isMockMode) return;
    let active = true;
    void getHealth()
      .then(() => {
        if (active) setBackendStatus("ok");
      })
      .catch(() => {
        if (active) setBackendStatus("unavailable");
      });
    return () => {
      active = false;
    };
  }, []);

  const handleViewRecipe = useCallback(() => {
    setViewingRecipe(true);
    if (typeof window !== "undefined") {
      window.scrollTo({ top: 0, behavior: "auto" });
    }
  }, []);

  const handlePreserveAnother = useCallback(() => {
    setViewingRecipe(false);
    setSourceDurationSeconds(null);
    processingController.reset(false);
    videoSelection.clear();
    if (typeof window !== "undefined") {
      window.scrollTo({ top: 0, behavior: "auto" });
    }
  }, [processingController, videoSelection]);

  const recipeToRender = viewingRecipe ? processingController.state.recipe : null;
  // Retained original source video for the current session. The File reference
  // and object URL stay owned here / useVideoSelection; RecipeView only reads them.
  const retainedSourceVideo = videoSelection.selected
    ? {
        file: videoSelection.selected.file,
        previewUrl: videoSelection.selected.previewUrl,
        durationSeconds: sourceDurationSeconds,
      }
    : null;

  return (
    <div id="top" className="flex min-h-dvh flex-col">
      <Header onReturnToUpload={recipeToRender ? handlePreserveAnother : undefined} />

      <main
        id="main"
        className="flex-1"
        data-has-source-video={retainedSourceVideo ? "true" : "false"}
      >
        {recipeToRender ? (
          <RecipeView
            recipe={recipeToRender}
            sourceFileName={retainedSourceVideo?.file.name ?? null}
            localPreviewUrl={retainedSourceVideo?.previewUrl ?? null}
            sourceDurationSeconds={retainedSourceVideo?.durationSeconds ?? null}
            isDemoMode={isMockMode}
            onPreserveAnother={handlePreserveAnother}
          />
        ) : (
          <>
            {/* Hero + primary upload workspace */}
            <section aria-labelledby="hero-heading" className="relative border-b border-line/80">
              <div className="wrap grid items-center gap-12 py-12 sm:py-16 lg:min-h-[calc(100dvh-4.75rem)] lg:grid-cols-12 lg:gap-14 lg:py-16">
                {/* Editorial opening column */}
                <div className="lg:col-span-6">
                  <p
                    className="eyebrow enter flex items-center gap-3"
                    style={{ "--enter-i": 0 } as CSSProperties}
                  >
                    <span aria-hidden="true" className="h-px w-8 bg-saffron" />
                    Family Recipe Preservation
                  </p>

                  <h1
                    id="hero-heading"
                    className="enter mt-6 text-[length:var(--t-display)] leading-[1.03] tracking-[-0.02em] text-ink"
                    style={{ "--enter-i": 1 } as CSSProperties}
                  >
                    Some recipes are <em className="text-maroon">never</em> written down.
                  </h1>

                  <p
                    className="enter mt-6 max-w-[44ch] text-[length:var(--t-lead)] leading-relaxed text-ink-soft"
                    style={{ "--enter-i": 2 } as CSSProperties}
                  >
                    They live in the hands, memories and andaaz of the people who make them. Let’s
                    preserve yours.
                  </p>

                  <blockquote
                    className="enter mt-8 border-l-2 border-saffron pl-5"
                    style={{ "--enter-i": 3 } as CSSProperties}
                  >
                    <p className="font-display text-[1.25rem] italic leading-snug text-ink sm:text-[1.4rem]">
                      “{BRAND_PROMISE}”
                    </p>
                  </blockquote>

                  <div
                    className="enter mt-9 flex flex-wrap items-center gap-x-6 gap-y-3"
                    style={{ "--enter-i": 4 } as CSSProperties}
                  >
                    <a href="#upload" className="btn btn-solid lg:hidden">
                      Choose a recording
                      <IconArrowRight size={16} className="btn-arrow" />
                    </a>
                    <a
                      href="#how-it-works"
                      className="inline-flex min-h-11 items-center gap-2 text-[0.95rem] font-medium text-ink-soft hover:text-maroon"
                    >
                      <span className="link-draw">See how it works</span>
                      <IconArrowRight size={16} />
                    </a>
                  </div>
                </div>

                {/* Primary upload panel column */}
                <div
                  id="upload"
                  className="enter scroll-mt-24 lg:col-span-6"
                  style={{ "--enter-i": 2 } as CSSProperties}
                >
                  <div className="mb-3 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 px-1">
                    <h2 className="font-sans text-[0.75rem] font-semibold uppercase tracking-[0.14em] text-muted sm:text-[0.8rem]">
                      Start with a recording
                    </h2>
                    {isMockMode ? (
                      <span className="whitespace-nowrap text-[0.78rem] font-medium text-muted">
                        Demo mode · Simulated processing
                      </span>
                    ) : backendStatus === "unavailable" ? (
                      <button
                        type="button"
                        onClick={() => void checkBackendHealth()}
                        className="whitespace-nowrap text-[0.78rem] font-medium text-maroon underline underline-offset-2"
                      >
                        Backend unreachable · Retry check
                      </button>
                    ) : null}
                  </div>
                  <UploadPanel
                    videoSelection={videoSelection}
                    processingController={processingController}
                    onDurationMeasured={setSourceDurationSeconds}
                    onViewRecipe={handleViewRecipe}
                  />
                </div>
              </div>
            </section>

            {workflowSection}
          </>
        )}
      </main>

      <Footer />
    </div>
  );
}
