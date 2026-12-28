/**
 * M3b-1 follow-up verification (new:waiver-from-origin-misses-later-dated-versions): « Conditions » of a file, rendered.
 * The claim policy in force today is said as it applies — lowered by the waivers from origin that reach it, with what
 * they removed and their clauses (claim-policy.ts, the engine's reading: rules.claims) —, a waiver from origin is never
 * the version shown, and every version to come has its own line, in the order they take over (the card said the first
 * only). Brought down from M3b-2 (review rounds 7 to 9), in the words of a business invoice.
 */
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { ClaimPolicyVersion } from "@/lib/calc/card";

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: () => undefined }) }));
vi.mock("./calc-actions", () => ({ recordAccountEvent: vi.fn(), voidAccountEvent: vi.fn() }));

const { CalcCards } = await import("./calc-cards");
type CalcCard = import("./calc-cards").CalcCard;

const B2B = "b2b_invoice.commercial_b2b";
const BOTH = ["late_penalty", "b2b_flat_indemnity"];

function version(v: number, from: string, claimed: string[], clause: string, waiver: string | null = null): ClaimPolicyVersion {
  return {
    scope: "mandate",
    version: v,
    effective_from: from,
    claimed_components: claimed,
    pre_cutoff: "from_servicing_start",
    waiver_scope: waiver,
    mandate_clause_ref: clause,
  };
}

/** The texts of the elements of one data-testid. */
function lines(claim_policy: ClaimPolicyVersion[], testId: string): string[] {
  const card = {
    account: { id: "a", currency: "EUR", rule_pack_code: B2B, servicing_start: "2026-05-04" },
    today: "2026-11-30",
    can_act: false,
    dirty: false,
    pack: { code: B2B, effective_from: "2019-04-26", revision: 1, state: "to_validate" },
    summary: null,
    items: [],
    events: [],
    last_event_id: null,
    documents: [],
    contract_terms: [],
    creditor_terms: [],
    floor_micro: null,
    claim_policy,
  } as unknown as CalcCard;
  const html = renderToStaticMarkup(createElement(CalcCards, { card }));
  return [...html.matchAll(new RegExp(`<li data-testid="${testId}">(.*?)</li>`, "g"))].map((m) =>
    m[1].replace(/<[^>]+>/g, "").replace(/&#x27;/g, "'"),
  );
}

describe("« Conditions »: the claim policy as it applies", () => {
  // the rows as public.set_claim_policy stores them: the waiver, version 3, dated from version 1
  const waived = [
    version(2, "2026-06-01", BOTH, "art. 5"),
    version(3, "2026-01-01", ["late_penalty"], "art. 8", "from_origin"),
    version(1, "2026-01-01", BOTH, "art. 4.2"),
  ];

  it("says what a waiver from origin took from the version in force, dated after it", () => {
    expect(lines(waived, "calc-policy")).toEqual([
      "Accessoires réclamés depuis le 01/06/2026 : pénalités de retard (mandat, art. 5) ; non réclamés depuis l'origine (renonciation, mandat, art. 8) : indemnité forfaitaire pour frais de recouvrement.",
    ]);
    expect(lines(waived, "calc-policy-next")).toEqual([]);
  });

  it("gives every version to come its own line, in the order they take over, lowered too", () => {
    const rows = [
      version(4, "2027-02-01", BOTH, "art. 6"),
      version(2, "2027-01-15", ["b2b_flat_indemnity"], "art. 5"),
      ...waived.filter((p) => p.version !== 2),
    ];
    expect(lines(rows, "calc-policy")).toEqual([
      "Accessoires réclamés depuis le 01/01/2026 : pénalités de retard (mandat, art. 4.2) ; non réclamés depuis l'origine (renonciation, mandat, art. 8) : indemnité forfaitaire pour frais de recouvrement.",
    ]);
    expect(lines(rows, "calc-policy-next")).toEqual([
      "À partir du 15/01/2027 : aucun (mandat, art. 5) ; non réclamés depuis l'origine (renonciation, mandat, art. 8) : indemnité forfaitaire pour frais de recouvrement.",
      "À partir du 01/02/2027 : pénalités de retard, indemnité forfaitaire pour frais de recouvrement (mandat, art. 6).",
    ]);
  });

  // fourth round of this verification (new:file-card-lines-citing-several-waivers-still-untested): the version in force
  // and the one to come each cite every waiver that removed a component, not one of them only
  it("cites every waiver from origin that removed a component, on the version in force and on the one to come", () => {
    const rows = [
      version(4, "2026-01-01", ["late_penalty"], "art. 9", "from_origin"),
      version(3, "2026-01-01", BOTH, "art. 8", "from_origin"),
      version(2, "2027-01-15", [...BOTH, "contractual_indemnity"], "art. 5"),
      version(1, "2026-01-01", [...BOTH, "contractual_indemnity"], "art. 4.2"),
    ];
    const removed =
      "non réclamés depuis l'origine (renonciation, mandat, art. 8, art. 9) : indemnité forfaitaire pour frais de recouvrement, indemnité contractuelle (clause pénale).";
    expect(lines(rows, "calc-policy")).toEqual([`Accessoires réclamés depuis le 01/01/2026 : pénalités de retard (mandat, art. 4.2) ; ${removed}`]);
    expect(lines(rows, "calc-policy-next")).toEqual([`À partir du 15/01/2027 : pénalités de retard (mandat, art. 5) ; ${removed}`]);
  });
});
