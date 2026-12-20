import { resolveIngredientQuantity } from "@/features/recipe/quantity-display";
import type { Ingredient } from "@/lib/types";

type IngredientListProps = {
  ingredients: readonly Ingredient[];
};

/**
 * Displays the recipe's ingredients with explicit quantity certainty so cooks
 * know which amounts were seen, spoken, AI-inferred, or done by andaaz.
 */
export function IngredientList({ ingredients }: IngredientListProps) {
  return (
    <section
      aria-labelledby="ingredients-heading"
      className="rounded-lg border border-line bg-paper p-5 shadow-soft sm:p-6"
    >
      <div className="flex items-baseline justify-between gap-3 border-b border-line pb-3.5">
        <h2
          id="ingredients-heading"
          className="font-display text-[1.6rem] leading-tight text-ink sm:text-[1.75rem]"
        >
          Ingredients
        </h2>
        <span className="text-[0.82rem] font-medium tabular-nums text-muted">
          {ingredients.length} {ingredients.length === 1 ? "item" : "items"}
        </span>
      </div>

      {ingredients.length === 0 ? (
        <p className="mt-4 rounded-sm bg-cream/70 px-4 py-3.5 text-[0.92rem] leading-relaxed text-ink-soft">
          No individual ingredients were extracted from this recording. Follow the steps alongside
          the cook’s words.
        </p>
      ) : (
        <ul className="divide-y divide-line/85">
          {ingredients.map((ingredient, index) => {
            const display = resolveIngredientQuantity(ingredient);

            return (
              <li
                key={`${index}-${ingredient.name}`}
                className="py-3.5 first:pt-4 last:pb-1"
              >
                <div className="flex items-baseline justify-between gap-3">
                  <span className="text-[1rem] font-semibold leading-snug text-ink">
                    {ingredient.name}
                  </span>
                  {display.amountText ? (
                    <span className="shrink-0 font-medium tabular-nums text-ink">
                      {display.amountText}
                    </span>
                  ) : null}
                </div>

                <p
                  className={`mt-1 text-[0.82rem] leading-snug ${
                    display.tone === "caution"
                      ? "inline-block rounded border border-saffron/60 bg-saffron-soft/45 px-2 py-0.5 font-medium text-ink"
                      : display.tone === "reliable"
                        ? "text-success"
                        : "text-muted"
                  }`}
                >
                  {display.statusLabel}
                </p>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
