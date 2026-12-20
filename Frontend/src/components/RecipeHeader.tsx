import { BrandMark } from "@/components/BrandMark";
import { IconReplace } from "@/components/icons";
import { RecipeMeta } from "@/features/recipe/RecipeMeta";
import type { Recipe } from "@/lib/types";

type RecipeHeaderProps = {
  recipe: Recipe;
  sourceFileName?: string | null;
  isDemoMode?: boolean;
  onPreserveAnother?: () => void;
};

/**
 * Editorial opening header for a preserved family recipe.
 * Keeps the dish title dominant while honouring its family-recording origin.
 */
export function RecipeHeader({
  recipe,
  sourceFileName,
  isDemoMode = false,
  onPreserveAnother,
}: RecipeHeaderProps) {
  return (
    <header className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="eyebrow flex items-center gap-2.5">
          <BrandMark size={22} />
          <span>Preserved from a family recording</span>
        </p>

        <div className="flex flex-wrap items-center gap-2.5">
          {isDemoMode ? (
            <span className="rounded-full border border-saffron/45 bg-saffron-soft/55 px-3 py-1 text-[0.75rem] font-medium text-ink-soft">
              Demo mode · Simulated processing
            </span>
          ) : null}

          {onPreserveAnother ? (
            <button type="button" className="btn btn-quiet" onClick={onPreserveAnother}>
              <IconReplace size={16} />
              Preserve another recording
            </button>
          ) : null}
        </div>
      </div>

      <div className="space-y-4">
        <h1 className="max-w-[24ch] break-words font-display text-[clamp(2.25rem,1.4rem+3.4vw,4rem)] leading-[1.06] tracking-[-0.02em] text-ink">
          {recipe.title}
        </h1>

        {recipe.summary.trim() ? (
          <p className="max-w-[62ch] text-[length:var(--t-lead)] leading-relaxed text-ink-soft">
            {recipe.summary}
          </p>
        ) : null}
      </div>

      <RecipeMeta
        language={recipe.language}
        ingredientCount={recipe.ingredients.length}
        stepCount={recipe.steps.length}
        sourceFileName={sourceFileName}
      />
    </header>
  );
}
