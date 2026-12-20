import { IconAlert, IconBook } from "@/components/icons";
import { classifyRecipeWarning } from "@/features/recipe/recipe-formatters";

type RecipeWarningsProps = {
  warnings: readonly string[];
};

/**
 * Displays backend-provided warnings and certainty notices openly near the
 * recipe summary. Returns null when there are no warnings.
 */
export function RecipeWarnings({ warnings }: RecipeWarningsProps) {
  const nonEmptyWarnings = warnings.map((w) => w.trim()).filter((w) => w.length > 0);
  if (nonEmptyWarnings.length === 0) {
    return null;
  }

  return (
    <section
      aria-label="Recipe notes and warnings"
      className="rounded-md border border-line-strong/80 bg-paper p-4 shadow-soft sm:p-5"
    >
      <div className="flex items-center gap-2 text-[0.76rem] font-semibold uppercase tracking-[0.14em] text-maroon">
        <IconAlert size={16} className="shrink-0" />
        <h2>Notes &amp; things to verify</h2>
      </div>

      <ul className="mt-3 space-y-2.5">
        {nonEmptyWarnings.map((warning, index) => {
          const kind = classifyRecipeWarning(warning);

          return (
            <li
              key={`${index}-${warning.slice(0, 24)}`}
              className={`flex items-start gap-3 rounded-sm border px-3.5 py-2.5 text-[0.92rem] leading-relaxed ${
                kind === "uncertainty"
                  ? "border-maroon/25 bg-maroon-tint/45 text-ink"
                  : kind === "demo"
                    ? "border-saffron/50 bg-saffron-soft/35 text-ink-soft"
                    : "border-line bg-cream/65 text-ink-soft"
              }`}
            >
              {kind === "demo" ? (
                <IconBook size={16} className="mt-1 shrink-0 text-ink-soft" />
              ) : (
                <IconAlert
                  size={16}
                  className={`mt-1 shrink-0 ${kind === "uncertainty" ? "text-maroon" : "text-ink-soft"}`}
                />
              )}
              <div className="min-w-0 flex-1">
                <span className="mr-2 inline-block rounded bg-paper/90 px-1.5 py-0.5 text-[0.7rem] font-semibold uppercase tracking-[0.1em] text-ink-soft">
                  {kind === "demo"
                    ? "Demo notice"
                    : kind === "uncertainty"
                      ? "Check quantity"
                      : "Note"}
                </span>
                <span>{warning}</span>
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
