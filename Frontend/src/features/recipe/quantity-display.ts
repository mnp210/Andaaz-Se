import type { Ingredient, QuantityStatus } from "@/lib/types";

export interface IngredientQuantityDisplay {
  /** Formatted quantity + unit when safely displayable; null when unavailable or not_observable. */
  amountText: string | null;
  /** Human-readable certainty label or unavailable-quantity explanation. */
  statusLabel: string;
  /** Visual/semantic tone so certainty is never communicated by colour alone. */
  tone: "reliable" | "caution" | "unavailable";
}

function hasValidQuantity(quantity: Ingredient["quantity"]): quantity is string | number {
  if (quantity === null || quantity === undefined) return false;
  if (typeof quantity === "number") return Number.isFinite(quantity) && quantity > 0;
  return quantity.trim().length > 0;
}

function formatAmount(quantity: string | number, unit: string | null): string {
  const qtyText = typeof quantity === "number" ? String(quantity) : quantity.trim();
  const unitText = typeof unit === "string" ? unit.trim() : "";
  return unitText ? `${qtyText} ${unitText}` : qtyText;
}

const UNAVAILABLE_LABEL = "Amount not clear from the recording.";

/**
 * Resolves an Ingredient into safe, trustworthy display text.
 *
 * Rules:
 * - Never displays a quantity when quantity_status is "not_observable", even if
 *   an inconsistent payload includes a quantity value.
 * - Never fabricates a missing quantity or unit when quantity/unit is null.
 * - Marks AI-inferred quantities explicitly so cooks verify them before measuring.
 */
export function resolveIngredientQuantity(ingredient: Ingredient): IngredientQuantityDisplay {
  const status: QuantityStatus | string = ingredient.quantity_status;

  if (status === "not_observable" || !hasValidQuantity(ingredient.quantity)) {
    return {
      amountText: null,
      statusLabel: UNAVAILABLE_LABEL,
      tone: "unavailable",
    };
  }

  const amountText = formatAmount(ingredient.quantity, ingredient.unit);

  switch (status) {
    case "observed":
      return {
        amountText,
        statusLabel: "Observed in recording",
        tone: "reliable",
      };
    case "spoken":
      return {
        amountText,
        statusLabel: "Mentioned by the cook",
        tone: "reliable",
      };
    case "inferred":
      return {
        amountText,
        statusLabel: "AI-inferred — please verify",
        tone: "caution",
      };
    default:
      return {
        amountText: null,
        statusLabel: UNAVAILABLE_LABEL,
        tone: "unavailable",
      };
  }
}

export function resolveStepQuantityNote(status: QuantityStatus | string): {
  label: string;
  tone: "reliable" | "caution" | "unavailable";
} | null {
  switch (status) {
    case "observed":
      return { label: "Amounts observed in recording", tone: "reliable" };
    case "spoken":
      return { label: "Amounts mentioned by the cook", tone: "reliable" };
    case "inferred":
      return { label: "AI-inferred quantity — please verify", tone: "caution" };
    case "not_observable":
      return { label: UNAVAILABLE_LABEL, tone: "unavailable" };
    default:
      return null;
  }
}
