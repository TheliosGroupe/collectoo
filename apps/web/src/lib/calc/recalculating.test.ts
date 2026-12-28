import { describe, expect, it } from "vitest";
import { type Summary, headline, packNotice, statusChip } from "./card";
import { chipWhileRecalculating, whileRecalculating } from "./recalculating";

function summary(over: Partial<Summary> = {}): Summary {
  return {
    as_of: "2026-11-30",
    status: "ok",
    computable: true,
    final: true,
    pack_state: "active",
    pack: { code: "b2b_invoice.commercial_b2b", effective_from: "2019-04-26", revision: 1 },
    principal_minor: "100000",
    interest_minor: "0",
    indemnity_minor: "4000",
    other_minor: "0",
    total_minor: "104000",
    ledger_principal_minor: "100000",
    ledger_interest_minor: "0",
    ledger_indemnity_minor: "0",
    ledger_other_minor: "0",
    ledger_total_minor: "100000",
    pending_minor: "4000",
    frozen_from: null,
    reasons: [],
    notes: [],
    computed_at: "2026-11-30T08:00:00Z",
    ...over,
  } as Summary;
}

describe("« Solde et calcul » while a step that changes the figures is still to run", () => {
  it("never says « Calcul à jour » nor « Solde dû » of the figures from before it", () => {
    const s = summary();
    expect(statusChip(s).label).toBe("Calcul à jour");
    expect(chipWhileRecalculating(statusChip(s), true)).toEqual({
      chip: { label: "Recalcul en cours…", tone: "neutral" },
      beside: false,
    });
    expect(headline(s)).toBe("Solde dû au 30/11/2026");
    expect(headline(whileRecalculating(s, true))).toBe("Calcul indicatif au 30/11/2026");
    expect(packNotice(whileRecalculating(s, true))).toBe(
      "Barème b2b_invoice.commercial_b2b du 26/04/2019 (r1) activé, calcul non à jour : ces montants sont indicatifs et ne sont pas un solde dû.",
    );
  });

  it("keeps a status that says something else, with « Recalcul en cours… » beside it", () => {
    for (const status of ["provisional", "blocked", "hors_calcul"]) {
      const chip = statusChip(summary({ status, final: false }));
      expect(chipWhileRecalculating(chip, true)).toEqual({ chip, beside: true });
    }
  });

  it("shows the summary as it is once nothing is pending", () => {
    const s = summary();
    expect(whileRecalculating(s, false)).toEqual(s);
    expect(chipWhileRecalculating(statusChip(s), false)).toEqual({ chip: statusChip(s), beside: false });
  });
});
