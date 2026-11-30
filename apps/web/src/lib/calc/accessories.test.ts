import { describe, expect, it } from "vitest";
import {
  ENGINE_COMPONENTS,
  type ClaimPolicy,
  type CreditorTerms,
  claimedFromForm,
  creditorTermsInWords,
  currentCreditorTerms,
  mandateVersions,
  percentFr,
  policyInWords,
  policyState,
  rateFromText,
} from "./accessories";

const labels = new Map([
  ["late_penalty", "Pénalités de retard"],
  ["b2b_flat_indemnity", "Indemnité forfaitaire pour frais de recouvrement"],
]);

function policy(over: Partial<ClaimPolicy>): ClaimPolicy {
  return {
    id: "p1",
    mandate_id: "m1",
    portfolio_id: null,
    account_id: null,
    claim_item_id: null,
    version: 1,
    effective_from: "2026-12-01",
    claimed_components: ["late_penalty", "b2b_flat_indemnity"],
    pre_cutoff: "from_servicing_start",
    waiver_scope: null,
    mandate_clause_ref: "art. 4.2",
    recorded_at: "2026-11-30T10:00:00Z",
    ...over,
  };
}

describe("the mandate's accessories (R124-3 1°)", () => {
  it("says what is claimed and what is not, with the clause", () => {
    const lines = policyInWords(policy({}), labels);
    expect(lines[0]).toBe(
      "Accessoires réclamés selon le mandat, art. 4.2 : Pénalités de retard, Indemnité forfaitaire pour frais de recouvrement.",
    );
    expect(lines[1]).toMatch(/^Non réclamés : contractual_interest, late_interest/);
    expect(lines[2]).toBe("Avant la date de reprise : seuls les montants déclarés par le cédant.");
  });

  it("says before the cut-off what each kind of claim gets (design §8.5): the legal start for business invoices only", () => {
    const lines = policyInWords(policy({ pre_cutoff: "from_legal_start" }), labels);
    expect(lines[2]).toBe(
      "Avant la date de reprise : factures professionnelles, calculés depuis leur point de départ légal, sur le principal à la date de reprise, s'ils ne sont pas déjà dans les montants du cédant ; factures de particuliers, seulement depuis une mise en demeure prouvée ; prêts, seuls les montants déclarés par le cédant.",
    );
  });

  it("says when nothing is claimed: principal and the seller's figures only", () => {
    expect(policyInWords(policy({ claimed_components: [] }), labels)[0]).toBe(
      "Aucun accessoire réclamé selon le mandat, art. 4.2 : principal et montants déclarés par le cédant seulement.",
    );
  });

  it("takes the latest started version as in force and a later-dated one as to come", () => {
    const v1 = policy({ id: "a", version: 1, effective_from: "2026-11-01" });
    const v2 = policy({ id: "b", version: 2, effective_from: "2026-12-15" });
    const other = policy({ id: "c", version: 3, portfolio_id: "p" });
    const versions = mandateVersions([v1, v2, other], "m1");
    expect(versions.map((v) => v.id)).toEqual(["b", "a"]);
    expect(policyState(versions, "2026-11-30")).toEqual({ current: v1, next: v2 });
    expect(policyState(versions, "2026-12-15")).toEqual({ current: v2, next: null });
  });

  it("reads an explicit choice for every component, and refuses a form where one is missing", () => {
    const form = new FormData();
    for (const c of ENGINE_COMPONENTS) form.set(`component_${c}`, c === "late_penalty" ? "claimed" : "not_claimed");
    expect(claimedFromForm(form)).toEqual(["late_penalty"]);
    form.delete("component_enforcement_cost");
    expect(claimedFromForm(form)).toBeNull();
  });
});

describe("the client's late-payment clause (D4)", () => {
  const t = (over: Partial<CreditorTerms>): CreditorTerms => ({
    id: "t1",
    portfolio_id: null,
    applies_to_invoices_issued_from: "2026-09-01",
    penalty_clause: "cgv_rate",
    cgv_rate_percent: "10.000000",
    supersedes_id: null,
    recorded_at: "2026-11-30T10:00:00Z",
    ...over,
  });

  it("states the CGV rate as written, with its invoices", () => {
    expect(creditorTermsInWords(t({}))).toBe("Pénalités : taux des CGV 10,00 % (factures émises à partir du 01/09/2026).");
    expect(percentFr("12.125000")).toBe("12,125 %");
    expect(creditorTermsInWords(t({ penalty_clause: "no_clause", cgv_rate_percent: null }))).toBe(
      "Pas de clause de pénalités dans les CGV : taux prévu par la loi à défaut de clause (C. com. L441-10 II), taux BCE majoré de 10 points (factures émises à partir du 01/09/2026).",
    );
    // never « taux légal », which names the taux de l'intérêt légal (CMF L313-2)
    expect(creditorTermsInWords(t({ penalty_clause: "no_clause", cgv_rate_percent: null }))).not.toContain("taux légal");
    expect(creditorTermsInWords(t({ penalty_clause: "unknown", cgv_rate_percent: null }))).toContain(
      "le plus bas de trois fois le taux d'intérêt légal",
    );
  });

  it("keeps the head of each correction chain", () => {
    const a = t({ id: "a" });
    const b = t({ id: "b", supersedes_id: "a", cgv_rate_percent: "12" });
    const c = t({ id: "c", applies_to_invoices_issued_from: "2027-01-01" });
    expect(currentCreditorTerms([a, b, c]).map((x) => x.id)).toEqual(["c", "b"]);
  });

  it("reads a rate as text, never as a float", () => {
    expect(rateFromText("10,5 %")).toBe("10.5");
    expect(rateFromText(" 12.125 ")).toBe("12.125");
    expect(rateFromText("100")).toBe("100");
    expect(rateFromText("100,01")).toBeNull();
    expect(rateFromText("0")).toBeNull();
    expect(rateFromText("1,1234567")).toBeNull();
    expect(rateFromText("abc")).toBeNull();
  });
});
