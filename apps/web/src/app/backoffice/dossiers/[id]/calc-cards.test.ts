/**
 * M3b-2 review round 1 (UI-5, UI-1, LAW-8): the file page's cards rendered (renderToStaticMarkup), so the wiring between
 * the summary and the lists « Solde et calcul » shows is tested on the page itself, not only in card.ts: a mutant that
 * drops a reason or a note in calc-cards.tsx, or one that lists from the wrong rank in cardLines, fails here.
 */
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { Summary } from "@/lib/calc/card";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ refresh: () => undefined, push: () => undefined, replace: () => undefined }),
  usePathname: () => "/",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("./calc-actions", () => ({ recordAccountEvent: vi.fn(), voidAccountEvent: vi.fn() }));

const { CalcCards } = await import("./calc-cards");
type CalcCard = import("./calc-cards").CalcCard;

const SUMMARY: Summary = {
  as_of: "2027-03-31",
  status: "ok",
  computable: true,
  final: false,
  pack_state: "to_validate",
  pack: { code: "b2c_invoice.consumer_b2c", effective_from: "2016-10-01", revision: 1 },
  principal_minor: "78000",
  interest_minor: "0",
  indemnity_minor: "0",
  other_minor: "0",
  total_minor: "78000",
  ledger_principal_minor: "78000",
  ledger_interest_minor: "0",
  ledger_indemnity_minor: "0",
  ledger_other_minor: "0",
  ledger_total_minor: "78000",
  pending_minor: null,
  frozen_from: null,
  reasons: [],
  notes: [],
  computed_at: "2027-03-31T02:00:00Z",
};

function card(over: Partial<Summary>, pack = "b2c_invoice.consumer_b2c"): CalcCard {
  return {
    account: { id: "acc-1", currency: "EUR", rule_pack_code: pack, servicing_start: "2026-03-01" },
    today: "2027-03-31",
    can_act: false,
    dirty: false,
    pack: { code: pack, effective_from: "2016-10-01", revision: 1, state: "to_validate", limitation: [], pre_cutoff: null },
    summary: { ...SUMMARY, pack: { code: pack, effective_from: "2016-10-01", revision: 1 }, ...over },
    items: [
      { id: "i-1", ref: "F-1", kind: "invoice", issue_date: "2026-01-10", due_date: null },
      { id: "i-2", ref: "F-2", kind: "invoice", issue_date: "2026-01-10", due_date: "2026-02-10" },
    ],
    events: [],
    last_event_id: null,
    documents: [],
    contract_terms: [],
    creditor_terms: [
      {
        id: "ct-1",
        portfolio_id: null,
        applies_to_invoices_issued_from: "2026-01-01",
        penalty_clause: "cgv_rate",
        cgv_rate_percent: "5.000000",
        cgv_legal_multiple: null,
        supersedes_id: null,
        recorded_at: "2026-03-01T09:00:00Z",
      },
    ],
    floor_micro: "8250000",
    claim_policy: [],
  };
}

const decode = (html: string) =>
  html
    .replace(/<[^>]+>/g, "")
    .replace(/&#x27;/g, "'")
    .replace(/&quot;/g, '"')
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&amp;/g, "&");

/** The texts of the `<li>` of the list `testId`, or null without that list. */
function items(html: string, testId: string): string[] | null {
  const m = new RegExp(`<ul[^>]*data-testid="${testId}"[^>]*>(.*?)</ul>`).exec(html);
  if (!m) return null;
  return [...m[1].matchAll(/<li[^>]*>(.*?)<\/li>/g)].map((x) => decode(x[1]));
}

/** The text of the section `testId`. */
function section(html: string, testId: string): string {
  const m = new RegExp(`<section[^>]*data-testid="${testId}"[^>]*>(.*?)</section>`).exec(html);
  return m ? decode(m[1]) : "";
}

const render = (c: CalcCard) => renderToStaticMarkup(createElement(CalcCards, { card: c }));

const rate = { state: "provisional", reason: "rate_missing", item_id: "i-2", component: "legal_interest", detail: "legal_rate_other 2027-H1" };
const dueDate = { state: "blocked", reason: "input_missing", item_id: "i-1", component: "legal_interest", detail: "item.due_date" };

describe("« Solde et calcul » rendered", () => {
  it("lists every reason after the chip's, once, and every note (UI-5)", () => {
    const three = render(card({ status: "blocked", reasons: [{ state: "blocked", reason: "legal_date_missing" }, dueDate, rate] }));
    expect(items(three, "calc-reasons")).toEqual(["échéance de la facture F-1 inconnue", "taux d'intérêt légal du 1ᵉʳ semestre 2027 non chargé"]);
    const two = render(card({ status: "blocked", reasons: [{ state: "blocked", reason: "legal_date_missing" }, dueDate] }));
    expect(items(two, "calc-reasons")).toEqual(["échéance de la facture F-1 inconnue"]);
    // the chip's own reason is never listed again: one reason, no list
    expect(items(render(card({ status: "blocked", reasons: [dueDate] })), "calc-reasons")).toBeNull();
    const notes = [
      { code: "not_claimed", item_id: "i-1", component: "legal_interest" },
      { code: "notice_missing", item_id: "i-2", component: "legal_interest" },
    ];
    expect(items(render(card({ notes })), "calc-notes")).toEqual([
      "F-1 : accessoire non réclamé selon le mandat.",
      "F-2 : intérêts au taux légal non comptés : aucune mise en demeure saisie avec sa pièce (C. civ. 1231-6).",
    ]);
  });

  it("says that an invoice pack reads no money pending (LAW-8)", () => {
    const words = "Paiements rattachés au dossier mais non encore imputés : ce barème ne les lit pas, ils ne figurent dans aucun montant.";
    expect(section(render(card({})), "calc-card")).toContain(words);
    expect(section(render(card({}, "b2b_invoice.commercial_b2b")), "calc-card")).toContain(words);
    expect(section(render(card({}, "consumer_instalment_loan.consumer_credit_pre_ccd2")), "calc-card")).not.toContain(words);
  });
});

/** The text of the `<li>` `testId`, or null without it. */
function item(html: string, testId: string): string | null {
  const m = new RegExp(`<li[^>]*data-testid="${testId}"[^>]*>(.*?)</li>`).exec(html);
  return m ? decode(m[1]) : null;
}

/** The texts of every `<li>` `testId`. */
function allItems(html: string, testId: string): string[] {
  return [...html.matchAll(new RegExp(`<li[^>]*data-testid="${testId}"[^>]*>(.*?)</li>`, "g"))].map((m) => decode(m[1]));
}

describe("« Conditions » rendered", () => {
  // review round 7 (new:waiver-from-origin-dated-at-first-version-misses-later-dated-versions): the rows as
  // public.account_calc_card gives them (`effective_from desc, version desc`): the file's version 2 from 2026-05-01, the
  // waiver from origin recorded after it, dated from the file's first version as public.set_claim_policy dates it, and
  // version 1. Version 2 is in force today; it claims nothing once the waiver is applied (65ae754: « intérêts au taux
  // légal (mandat, art. 4.3) »), and the line says why.
  it("shows the claim policy in force once a waiver from origin is applied (review round 7)", () => {
    const row = (version: number, effective_from: string, claimed: string[], clause: string, waiver: string | null = null) => ({
      version,
      effective_from,
      claimed_components: claimed,
      pre_cutoff: "from_servicing_start",
      waiver_scope: waiver,
      mandate_clause_ref: clause,
      scope: "account",
    });
    const rows = [
      row(2, "2026-05-01", ["legal_interest"], "art. 4.3"),
      row(3, "2026-01-01", [], "art. 8", "from_origin"),
      row(1, "2026-01-01", ["legal_interest"], "art. 4.2"),
    ];
    const html = render({ ...card({}), claim_policy: rows });
    expect(item(html, "calc-policy")).toBe(
      "Accessoires réclamés depuis le 01/05/2026 : aucun (mandat, art. 4.3) ; non réclamés depuis l'origine (renonciation, mandat, art. 8) : intérêts au taux légal.",
    );
    expect(item(html, "calc-policy-next")).toBeNull();
    // before version 2 starts, version 1 is in force, lowered by the waiver (review round 8: a waiver is no version of
    // its own; 4e8e780 showed the waiver itself, « aucun (mandat, art. 8, renonciation depuis l'origine) »)
    const before = render({ ...card({}), today: "2026-04-01", claim_policy: rows });
    expect(item(before, "calc-policy")).toBe(
      "Accessoires réclamés depuis le 01/01/2026 : aucun (mandat, art. 4.2) ; non réclamés depuis l'origine (renonciation, mandat, art. 8) : intérêts au taux légal.",
    );
    expect(allItems(before, "calc-policy-next")).toEqual([
      "À partir du 01/05/2026 : aucun (mandat, art. 4.3) ; non réclamés depuis l'origine (renonciation, mandat, art. 8) : intérêts au taux légal.",
    ]);
  });

  // review round 8 (new:claim-policy-out-of-order-versions-client-page-vs-engine): every version scheduled after today,
  // in the order they take over (4e8e780 showed the first one only: « À partir du 01/03/2027 : aucun », version 1's legal
  // interest from 01/06/2027 unsaid); (new:waiver-from-origin-pre-cutoff-raises-days-before-start) a version whose days
  // before our start a waiver from origin removed says so, with the waiver's clause.
  it("lists every scheduled version and what a waiver removed before our start (review round 8)", () => {
    const row = (version: number, effective_from: string, claimed: string[], clause: string, pre = "from_servicing_start", waiver: string | null = null) => ({
      version,
      effective_from,
      claimed_components: claimed,
      pre_cutoff: pre,
      waiver_scope: waiver,
      mandate_clause_ref: clause,
      scope: "mandate",
    });
    const scheduled = render({ ...card({}), today: "2027-01-15", claim_policy: [row(1, "2027-06-01", ["legal_interest"], "art. 4.2"), row(2, "2027-03-01", [], "art. 4.3")] });
    expect(item(scheduled, "calc-policy")).toBe(
      "Accessoires réclamés : aucun mandat ne les liste aujourd'hui (principal et montants du cédant seulement).",
    );
    expect(allItems(scheduled, "calc-policy-next")).toEqual([
      "À partir du 01/03/2027 : aucun (mandat, art. 4.3).",
      "À partir du 01/06/2027 : intérêts au taux légal (mandat, art. 4.2).",
    ]);
    const lowered = render({
      ...card({}),
      claim_policy: [
        row(2, "2026-01-01", ["legal_interest"], "art. 8", "from_servicing_start", "from_origin"),
        row(1, "2026-01-01", ["legal_interest"], "art. 4.2", "from_legal_start"),
      ],
    });
    expect(item(lowered, "calc-policy")).toBe(
      "Accessoires réclamés depuis le 01/01/2026 : intérêts au taux légal (mandat, art. 4.2) ; avant la reprise, non réclamés depuis l'origine (renonciation, mandat, art. 8).",
    );
    const kept = render({
      ...card({}),
      claim_policy: [
        row(2, "2026-01-01", ["legal_interest"], "art. 8", "from_legal_start", "from_origin"),
        row(1, "2026-01-01", ["legal_interest"], "art. 4.2", "from_legal_start"),
      ],
    });
    expect(item(kept, "calc-policy")).toBe(
      "Accessoires réclamés depuis le 01/01/2026 : intérêts au taux légal ; avant la reprise, depuis leur point de départ légal (mandat, art. 4.2).",
    );
  });


  it("shows the CGV only on a pack that reads them (UI-1)", () => {
    const b2c = section(render(card({})), "calc-terms");
    expect(b2c).toContain(
      "CGV du client : sans effet sur ce barème (intérêts au taux légal à partir du lendemain de la réception de la mise en demeure, C. civ. 1231-6).",
    );
    expect(b2c).not.toMatch(/Pénalités|pénalités|plancher|L441-10/);
    const b2b = section(render(card({}, "b2b_invoice.commercial_b2b")), "calc-terms");
    expect(b2b).toMatch(/plancher légal ce semestre 8,25 % : inférieur au plancher/);
    expect(b2b).not.toContain("sans effet sur ce barème");
  });
});
