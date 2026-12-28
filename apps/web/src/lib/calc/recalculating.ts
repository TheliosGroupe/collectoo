import type { Chip, Summary } from "./card";

/**
 * « Solde et calcul » while the file is to be computed again — marked so, or a step that changes its figures is still to
 * run (a payment matched and not allocated yet: lib/payments/pending.figuresPending): the figures shown are those from
 * before it, so they are never headed « Solde dû » (nor their pack said final).
 */
export function whileRecalculating(s: Summary, recalculating: boolean): Summary {
  return recalculating ? { ...s, final: false } : s;
}

/** The status chip meanwhile: never « Calcul à jour » but « Recalcul en cours… » (design docs/design/m3-calculation.md
 * §13); a status that says something else (« Provisoire », « Bloqué », « Hors calcul ») stays, with « Recalcul en
 * cours… » `beside` it. */
export function chipWhileRecalculating(chip: Chip, recalculating: boolean): { chip: Chip; beside: boolean } {
  if (recalculating && chip.tone === "ok") return { chip: { label: "Recalcul en cours…", tone: "neutral" }, beside: false };
  return { chip, beside: recalculating };
}
