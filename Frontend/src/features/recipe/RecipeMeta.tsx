import { formatRecipeLanguage } from "@/features/recipe/recipe-formatters";

type RecipeMetaProps = {
  language: string;
  ingredientCount: number;
  stepCount: number;
  sourceFileName?: string | null;
};

/**
 * Displays factual, contract-backed metadata for the preserved recipe.
 * Never fabricates preparation times, servings, calories, or region.
 */
export function RecipeMeta({
  language,
  ingredientCount,
  stepCount,
  sourceFileName,
}: RecipeMetaProps) {
  const languageLabel = formatRecipeLanguage(language);

  return (
    <dl className="flex flex-wrap items-center gap-x-6 gap-y-2 border-y border-line/90 py-3.5 text-[0.88rem] text-ink-soft">
      <div className="flex items-baseline gap-2">
        <dt className="text-[0.72rem] font-semibold uppercase tracking-[0.14em] text-muted">
          Language
        </dt>
        <dd className="font-medium text-ink">{languageLabel}</dd>
      </div>

      <div className="flex items-baseline gap-2">
        <dt className="text-[0.72rem] font-semibold uppercase tracking-[0.14em] text-muted">
          Ingredients
        </dt>
        <dd className="font-medium tabular-nums text-ink">{ingredientCount}</dd>
      </div>

      <div className="flex items-baseline gap-2">
        <dt className="text-[0.72rem] font-semibold uppercase tracking-[0.14em] text-muted">
          Steps
        </dt>
        <dd className="font-medium tabular-nums text-ink">{stepCount}</dd>
      </div>

      {sourceFileName ? (
        <div className="flex min-w-0 items-baseline gap-2">
          <dt className="shrink-0 text-[0.72rem] font-semibold uppercase tracking-[0.14em] text-muted">
            Recording
          </dt>
          <dd className="max-w-[22ch] truncate font-medium text-ink" title={sourceFileName}>
            {sourceFileName}
          </dd>
        </div>
      ) : null}
    </dl>
  );
}
