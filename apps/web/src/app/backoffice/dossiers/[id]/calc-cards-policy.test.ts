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
import packComponents from "@/lib/calc/pack-components.fixture.json";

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

/** The texts of the elements of one data-testid, on a file of the B2B pack unless named. */
function lines(claim_policy: ClaimPolicyVersion[], testId: string, today = "2026-11-30", code = B2B, components = BOTH): string[] {
  const card = {
    account: { id: "a", currency: "EUR", rule_pack_code: code, servicing_start: "2026-05-04" },
    today,
    can_act: false,
    dirty: false,
    // limitation, pre_cutoff and components: M3b-2's, as public.account_calc_card gives them
    pack: { code, effective_from: "2019-04-26", revision: 1, state: "to_validate", limitation: [], pre_cutoff: null, components },
    summary: null,
    items: [],
    events: [],
    last_event_id: null,
    documents: [],
    contract_terms: [],
    creditor_terms: [],
    floor_micro: null,
    claim_policy,
    schedule: [],
    refused_direct_payments: [],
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
  // and the one to come each cite every waiver that removed a component, not one of them only; fifth round
  // (new:clauses-of-the-two-kinds-of-removal-can-be-mixed-untested): and no other, neither one that removed only the days
  // before our start nor one that reaches only the other version
  it("cites every waiver from origin that removed a component, on the version in force and on the one to come", () => {
    const all = [...BOTH, "contractual_indemnity"];
    const legal = (p: ClaimPolicyVersion): ClaimPolicyVersion => ({ ...p, pre_cutoff: "from_legal_start" });
    const rows = [
      version(6, "2026-01-01", all, "art. 10", "from_origin"), // only the days before our start: never cited here
      legal(version(5, "2026-01-01", ["late_penalty"], "art. 9", "from_origin")),
      legal(version(4, "2026-01-01", BOTH, "art. 8", "from_origin")),
      legal(version(3, "2027-01-15", all, "art. 5")),
      legal(version(2, "2026-01-01", BOTH, "art. 7", "from_origin")), // before version 3 was recorded: of version 1 only
      legal(version(1, "2026-01-01", all, "art. 4.2")),
    ];
    const removed = (clauses: string) =>
      `non réclamés depuis l'origine (renonciation, mandat, ${clauses}) : indemnité forfaitaire pour frais de recouvrement, indemnité contractuelle (clause pénale).`;
    expect(lines(rows, "calc-policy")).toEqual([
      `Accessoires réclamés depuis le 01/01/2026 : pénalités de retard (mandat, art. 4.2) ; ${removed("art. 7, art. 8, art. 9")}`,
    ]);
    expect(lines(rows, "calc-policy-next")).toEqual([`À partir du 15/01/2027 : pénalités de retard (mandat, art. 5) ; ${removed("art. 8, art. 9")}`]);
  });

  // M3b-3: the same on a professional loan's own components, on its file's page: two waivers on the version in force, the
  // later one alone on the version to come, recorded after the first
  it("cites every waiver from origin that removed a component of a professional loan", () => {
    const code = "professional_loan.professional_credit";
    const loan = (packComponents as Record<string, string[]>)[code];
    const rows = [
      version(4, "2026-01-01", ["contractual_interest"], "art. 9", "from_origin"),
      version(3, "2027-01-15", ["contractual_interest", "contractual_indemnity", "late_interest"], "art. 5"),
      version(2, "2026-01-01", ["contractual_interest", "contractual_indemnity"], "art. 8", "from_origin"),
      version(1, "2026-01-01", ["contractual_interest", "late_interest", "capitalised_interest", "contractual_indemnity"], "art. 4.2"),
    ];
    expect(lines(rows, "calc-policy", "2026-11-30", code, loan)).toEqual([
      "Accessoires réclamés depuis le 01/01/2026 : intérêts conventionnels échus (mandat, art. 4.2) ; non réclamés depuis l'origine (renonciation, mandat, art. 8, art. 9) : intérêts de retard, intérêts capitalisés, indemnité contractuelle (clause pénale).",
    ]);
    expect(lines(rows, "calc-policy-next", "2026-11-30", code, loan)).toEqual([
      "À partir du 15/01/2027 : intérêts conventionnels échus (mandat, art. 5) ; non réclamés depuis l'origine (renonciation, mandat, art. 9) : indemnité contractuelle (clause pénale), intérêts de retard.",
    ]);
  });

  // M3b-4: the same on a consumer instalment loan's components, D312-16's indemnity among them, on both packs
  it.each(["consumer_instalment_loan.consumer_credit_pre_ccd2", "consumer_instalment_loan.consumer_credit_ccd2"])(
    "cites every waiver from origin that removed a component of a consumer loan: %s",
    (code) => {
      const loan = (packComponents as Record<string, string[]>)[code];
      const rows = [
        version(4, "2026-01-01", ["contractual_interest"], "art. 9", "from_origin"),
        version(3, "2027-01-15", loan, "art. 5"),
        version(2, "2026-01-01", ["contractual_interest", "statutory_indemnity"], "art. 8", "from_origin"),
        version(1, "2026-01-01", loan, "art. 4.2"),
      ];
      expect(lines(rows, "calc-policy", "2026-11-30", code, loan)).toEqual([
        "Accessoires réclamés depuis le 01/01/2026 : intérêts conventionnels échus (mandat, art. 4.2) ; non réclamés depuis l'origine (renonciation, mandat, art. 8, art. 9) : intérêts de retard, indemnité légale de défaillance.",
      ]);
      expect(lines(rows, "calc-policy-next", "2026-11-30", code, loan)).toEqual([
        "À partir du 15/01/2027 : intérêts conventionnels échus (mandat, art. 5) ; non réclamés depuis l'origine (renonciation, mandat, art. 9) : intérêts de retard, indemnité légale de défaillance.",
      ]);
    },
  );

  it("says of each version to come what it says of it once in force, never what the waivers did to another one", () => {
    const all = [...BOTH, "contractual_indemnity"];
    const waiver = (v: number, claimed: string[]) => version(v, "2026-01-01", claimed, `art. ${v}`, "from_origin");
    const rows = [
      version(7, "2027-06-01", BOTH, "art. 7"),
      waiver(6, ["late_penalty", "contractual_indemnity"]),
      version(5, "2027-03-01", all, "art. 5"),
      waiver(4, ["late_penalty", "contractual_indemnity"]),
      version(3, "2027-01-15", all, "art. 3"),
      waiver(2, BOTH),
      version(1, "2026-01-01", ["late_penalty", "contractual_indemnity"], "art. 1"), // never claimed what 4 and 6 remove
    ];
    const words = (line: string) => line.slice(line.indexOf(" : ") + 3);
    const days = ["2026-11-30", "2027-01-15", "2027-03-01", "2027-06-01"];
    const inForce = days.flatMap((day) => lines(rows, "calc-policy", day)).map(words);
    expect(inForce.map((w) => /\(renonciation.*?\)/.exec(w)?.[0])).toEqual([
      "(renonciation, mandat, art. 2)",
      "(renonciation, mandat, art. 4, art. 6)",
      "(renonciation, mandat, art. 6)",
      undefined,
    ]);
    days.forEach((day, i) => expect(lines(rows, "calc-policy-next", day).map(words), day).toEqual(inForce.slice(i + 1)));
  });
});
