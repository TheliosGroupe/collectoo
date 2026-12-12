/**
 * M3b-2 review round 1 (UI-5, UI-1, LAW-8): the file page's cards rendered (renderToStaticMarkup), so the wiring between
 * the summary and the lists « Solde et calcul » shows is tested on the page itself, not only in card.ts: a mutant that
 * drops a reason or a note in calc-cards.tsx, or one that lists from the wrong rank in cardLines, fails here.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { ClaimPolicyVersion, Summary } from "@/lib/calc/card";
import packComponents from "@/lib/calc/pack-components.fixture.json";

/** The components each committed pack computes, as public.account_calc_card gives them (`pack.components`; review round
 * 11: the worker's test_card_wiring writes them from the packs and holds them to the golden cases). */
const COMPONENTS = packComponents as Record<string, string[]>;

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
    pack: {
      code: pack,
      effective_from: "2016-10-01",
      revision: 1,
      state: "to_validate",
      limitation: [],
      pre_cutoff: null,
      components: COMPONENTS[pack] ?? [],
    },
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
    schedule: [],
    refused_direct_payments: [],
  };
}

/** The card of a file on a committed invoice pack (the B2C one unless named), whose `pre_cutoff` lets the claim policy
 * count days before our start (review round 10: without it the pack is the reason nothing is counted there). */
const PRE_CUTOFF = { by_claim_policy: true as const, base: "cutoff_principal", skip_if_seller_included: true };
function cardWithPreCutoff(pack = "b2c_invoice.consumer_b2c"): CalcCard {
  const c = card({}, pack);
  return { ...c, pack: c.pack && { ...c.pack, pre_cutoff: PRE_CUTOFF } };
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
      ...cardWithPreCutoff(),
      claim_policy: [
        row(2, "2026-01-01", ["legal_interest"], "art. 8", "from_servicing_start", "from_origin"),
        row(1, "2026-01-01", ["legal_interest"], "art. 4.2", "from_legal_start"),
      ],
    });
    // review round 10: the days before our start are said once, from the version in force at it (« calc-policy-before »),
    // never on a version's own line (4f47ee0: « … (mandat, art. 4.2) ; avant la reprise, non réclamés depuis l'origine
    // (renonciation, mandat, art. 8). »)
    expect(item(lowered, "calc-policy")).toBe("Accessoires réclamés depuis le 01/01/2026 : intérêts au taux légal (mandat, art. 4.2).");
    expect(item(lowered, "calc-policy-before")).toBe(
      "Avant la date de reprise (01/03/2026) : seuls les montants déclarés par le cédant (non réclamés avant elle : renonciation depuis l'origine, mandat, art. 8).",
    );
    const kept = render({
      ...cardWithPreCutoff(),
      claim_policy: [
        row(2, "2026-01-01", ["legal_interest"], "art. 8", "from_legal_start", "from_origin"),
        row(1, "2026-01-01", ["legal_interest"], "art. 4.2", "from_legal_start"),
      ],
    });
    expect(item(kept, "calc-policy")).toBe("Accessoires réclamés depuis le 01/01/2026 : intérêts au taux légal (mandat, art. 4.2).");
    expect(item(kept, "calc-policy-before")).toBe(
      "Avant la date de reprise (01/03/2026) : intérêts au taux légal, depuis leur point de départ légal (mandat, art. 4.2).",
    );
  });

  // review round 9 (new:scheduled-version-cancelled-same-day-still-listed): a scheduled version cancelled by one recorded
  // from its day is never in force, so it is not listed (0aea598 showed « À partir du 01/03/2027 : intérêts au taux légal
  // (mandat, art. 4.3). » beside version 3's « aucun »); (new:waiver-clause-refs-mix-components-and-days-before-start)
  // each removal names only the waivers that made it (0aea598: « art. 8, art. 9 » on both).
  it("lists only the versions that will be in force, each removal with its own waivers (review round 9)", () => {
    const row = (version: number, effective_from: string, claimed: string[], clause: string, pre = "from_servicing_start", waiver: string | null = null) => ({
      version,
      effective_from,
      claimed_components: claimed,
      pre_cutoff: pre,
      waiver_scope: waiver,
      mandate_clause_ref: clause,
      scope: "mandate",
    });
    const cancelled = render({
      ...card({}),
      today: "2026-12-20",
      claim_policy: [row(3, "2027-03-01", [], "art. 4.4"), row(2, "2027-03-01", ["legal_interest"], "art. 4.3"), row(1, "2026-01-01", ["late_penalty"], "art. 4.2")],
    });
    expect(item(cancelled, "calc-policy")).toBe("Accessoires réclamés depuis le 01/01/2026 : pénalités de retard (mandat, art. 4.2).");
    expect(allItems(cancelled, "calc-policy-next")).toEqual(["À partir du 01/03/2027 : aucun (mandat, art. 4.4)."]);
    const both = ["legal_interest", "late_penalty"];
    const refs = render({
      ...cardWithPreCutoff(),
      claim_policy: [
        row(3, "2026-01-01", ["legal_interest"], "art. 9", "from_legal_start", "from_origin"),
        row(2, "2026-01-01", both, "art. 8", "from_servicing_start", "from_origin"),
        row(1, "2026-01-01", both, "art. 4.2", "from_legal_start"),
      ],
    });
    // review round 10: the days before our start on their own line, citing the waiver that removed them only
    expect(item(refs, "calc-policy")).toBe(
      "Accessoires réclamés depuis le 01/01/2026 : intérêts au taux légal (mandat, art. 4.2) ; non réclamés depuis l'origine (renonciation, mandat, art. 9) : pénalités de retard.",
    );
    expect(item(refs, "calc-policy-before")).toBe(
      "Avant la date de reprise (01/03/2026) : seuls les montants déclarés par le cédant (non réclamés avant elle : renonciation depuis l'origine, mandat, art. 8).",
    );
  });

  // review round 12 (new:form-pack-wiring-date-waiver-mutant-survives, the same gap on this list): every version the card
  // gives reaches the lines, a waiver from a date (a version like any other) and the portfolio's scope included
  it("reads a waiver from a date and the portfolio's versions as versions (review round 12)", () => {
    const row = (scope: string, version: number, effective_from: string, claimed: string[], clause: string, waiver: string | null = null) => ({
      version,
      effective_from,
      claimed_components: claimed,
      pre_cutoff: "from_servicing_start",
      waiver_scope: waiver,
      mandate_clause_ref: clause,
      scope,
    });
    const first = row("mandate", 1, "2026-01-01", ["legal_interest"], "art. 4.2");
    for (const later of [row("mandate", 2, "2027-06-01", [], "art. 4.8", "from_date"), row("portfolio", 1, "2027-06-01", [], "art. 5.1")]) {
      const rows = [later, first];
      const now = render({ ...card({}), today: "2026-12-20", claim_policy: rows });
      expect(item(now, "calc-policy")).toBe("Accessoires réclamés depuis le 01/01/2026 : intérêts au taux légal (mandat, art. 4.2).");
      expect(allItems(now, "calc-policy-next")).toEqual([`À partir du 01/06/2027 : aucun (mandat, ${later.mandate_clause_ref}).`]);
      const then = render({ ...card({}), today: "2027-06-01", claim_policy: rows });
      expect(item(then, "calc-policy")).toBe(`Accessoires réclamés depuis le 01/06/2027 : aucun (mandat, ${later.mandate_clause_ref}).`);
      expect(allItems(then, "calc-policy-next")).toEqual([]);
    }
  });

  // review round 10 (new:conditions-pre-start-words-not-from-the-version-at-start): the engine (rules.claims) and the fact
  // form (claimRuns) read the days before our start from the version in force AT the file's servicing start, as applied;
  // 4f47ee0 printed each listed version's own choice, so a version that never governs them spoke of them and, once the
  // version at our start was superseded, nothing did. They are now said once, on their own line, from that version.
  describe("the days before our start, from the version in force at it (review round 10)", () => {
    const row = (version: number, effective_from: string, claimed: string[], clause: string, pre: string, scope = "mandate"): ClaimPolicyVersion => ({
      version,
      effective_from,
      claimed_components: claimed,
      pre_cutoff: pre,
      waiver_scope: null,
      mandate_clause_ref: clause,
      scope,
    });
    /** A waiver from origin, as public.set_claim_policy records it: dated from its scope's first version, claiming no
     * more than every earlier version of it. */
    const waiver = (version: number, claimed: string[], clause: string, pre = "from_legal_start"): ClaimPolicyVersion => ({
      ...row(version, "2026-01-01", claimed, clause, pre),
      waiver_scope: "from_origin",
    });
    const withPack = (rows: ClaimPolicyVersion[], today: string, pack?: string): CalcCard => ({
      ...cardWithPreCutoff(pack),
      today,
      claim_policy: rows,
    });

    it("golden pack-claim-policy-at-start: version 1 at our start, from it only; version 2 from the legal start", () => {
      // as public.account_calc_card orders them (effective_from desc, version desc); the engine: 487,49 €, nothing
      // before 01/03/2026 (4f47ee0: « … : intérêts au taux légal ; avant la reprise, depuis leur point de départ légal
      // (mandat, art. 4.3). »)
      const rows = [
        row(2, "2026-06-01", ["legal_interest"], "art. 4.3", "from_legal_start", "account"),
        row(1, "2026-03-01", ["legal_interest"], "art. 4.2", "from_servicing_start", "account"),
      ];
      const html = render(withPack(rows, "2026-09-30"));
      expect(item(html, "calc-policy")).toBe("Accessoires réclamés depuis le 01/06/2026 : intérêts au taux légal (mandat, art. 4.3).");
      expect(allItems(html, "calc-policy-next")).toEqual([]);
      expect(allItems(html, "calc-policy-before")).toEqual([
        "Avant la date de reprise (01/03/2026) : seuls les montants déclarés par le cédant (non réclamés avant elle : mandat, art. 4.2).",
      ]);
    });

    it("a version scheduled after the boarding never speaks of the days before our start", () => {
      const rows = [
        row(2, "2027-03-01", ["legal_interest"], "art. 4.3", "from_legal_start"),
        row(1, "2026-01-01", ["legal_interest"], "art. 4.1", "from_servicing_start"),
      ];
      const before = "Avant la date de reprise (01/03/2026) : seuls les montants déclarés par le cédant (non réclamés avant elle : mandat, art. 4.1).";
      const now = render(withPack(rows, "2026-12-20"));
      expect(item(now, "calc-policy")).toBe("Accessoires réclamés depuis le 01/01/2026 : intérêts au taux légal (mandat, art. 4.1).");
      expect(allItems(now, "calc-policy-next")).toEqual(["À partir du 01/03/2027 : intérêts au taux légal (mandat, art. 4.3)."]);
      expect(allItems(now, "calc-policy-before")).toEqual([before]);
      const later = render(withPack(rows, "2027-04-01"));
      expect(item(later, "calc-policy")).toBe("Accessoires réclamés depuis le 01/03/2027 : intérêts au taux légal (mandat, art. 4.3).");
      expect(allItems(later, "calc-policy-before")).toEqual([before]);
    });

    it("the version at our start still decides them once it is superseded (the reverse)", () => {
      // the engine claims 21/01/2026 → 28/02/2026 (4f47ee0 said nothing of them)
      const rows = [
        row(2, "2026-06-01", ["legal_interest"], "art. 4.3", "from_servicing_start"),
        row(1, "2026-01-01", ["legal_interest"], "art. 4.1", "from_legal_start"),
      ];
      const html = render(withPack(rows, "2026-12-20"));
      expect(item(html, "calc-policy")).toBe("Accessoires réclamés depuis le 01/06/2026 : intérêts au taux légal (mandat, art. 4.3).");
      expect(allItems(html, "calc-policy-before")).toEqual([
        "Avant la date de reprise (01/03/2026) : intérêts au taux légal, depuis leur point de départ légal (mandat, art. 4.1).",
      ]);
      // golden pack-claim-policy-at-start-other-components (version 1 claims late-payment penalties only): the table of
      // review round 11 below
    });

    it("names what decides them: the pack, no version, the seller's billing", () => {
      const legal = [row(1, "2026-01-01", ["legal_interest", "late_penalty"], "art. 4.2", "from_legal_start")];
      // a pack without `pre_cutoff` counts nothing before our start, whatever the mandate
      expect(item(render({ ...card({}), claim_policy: legal }), "calc-policy-before")).toBe(
        "Avant la date de reprise (01/03/2026) : seuls les montants déclarés par le cédant (ce barème ne compte aucun accessoire avant elle).",
      );
      // no version in force at our start
      const late = [row(1, "2026-06-01", ["legal_interest"], "art. 4.2", "from_legal_start")];
      expect(item(render(withPack(late, "2026-12-20")), "calc-policy-before")).toBe(
        "Avant la date de reprise (01/03/2026) : seuls les montants déclarés par le cédant (aucun mandat ne liste d'accessoires à cette date).",
      );
      // the version at our start lists nothing
      const none = [row(1, "2026-01-01", [], "art. 4.2", "from_legal_start")];
      expect(item(render(withPack(none, "2026-12-20")), "calc-policy-before")).toBe(
        "Avant la date de reprise (01/03/2026) : seuls les montants déclarés par le cédant (aucun accessoire réclamé à cette date : mandat, art. 4.2).",
      );
      // the seller already billed one component, then both (the pack's `skip_if_seller_included`): on the B2B pack, which
      // computes both (review round 11: on the B2C pack, which computes no penalties, 56b3c4e named them)
      const b2bLegal = [row(1, "2026-01-01", ["late_penalty", "b2b_flat_indemnity"], "art. 4.2", "from_legal_start")];
      const billed = (components: string[]) => ({
        ...withPack(b2bLegal, "2026-12-20", "b2b_invoice.commercial_b2b"),
        contract_terms: [{ id: "t-1", claim_item_id: null, terms: { seller_included: components }, source: "tape" }],
      });
      expect(item(render(billed(["b2b_flat_indemnity"])), "calc-policy-before")).toBe(
        "Avant la date de reprise (01/03/2026) : pénalités de retard, depuis leur point de départ légal (mandat, art. 4.2) ; déjà facturés par le cédant : indemnité forfaitaire pour frais de recouvrement.",
      );
      expect(item(render(billed(["b2b_flat_indemnity", "late_penalty"])), "calc-policy-before")).toBe(
        "Avant la date de reprise (01/03/2026) : seuls les montants déclarés par le cédant (déjà facturés par le cédant : pénalités de retard, indemnité forfaitaire pour frais de recouvrement).",
      );
      // no servicing start: no line (the summary names the missing date)
      const noStart = withPack(legal, "2026-12-20");
      expect(item(render({ ...noStart, account: { ...noStart.account, servicing_start: null } }), "calc-policy-before")).toBeNull();
    });

    // new:card-waived-before-start-nothing-claimed-mutant-survives (mutant O7): a version whose every component and days
    // before our start one waiver removed — the waiver's clause cited once, for the components it removed
    it("a waiver that removed every component and the days before our start (mutant O7)", () => {
      const rows = [
        { ...row(2, "2026-01-01", [], "art. 8", "from_servicing_start"), waiver_scope: "from_origin" },
        row(1, "2026-01-01", ["legal_interest"], "art. 4.2", "from_legal_start"),
      ];
      const html = render(withPack(rows, "2026-12-20"));
      expect(item(html, "calc-policy")).toBe(
        "Accessoires réclamés depuis le 01/01/2026 : aucun (mandat, art. 4.2) ; non réclamés depuis l'origine (renonciation, mandat, art. 8) : intérêts au taux légal.",
      );
      expect(item(html, "calc-policy-before")).toBe(
        "Avant la date de reprise (01/03/2026) : seuls les montants déclarés par le cédant (aucun accessoire réclamé à cette date : renonciation depuis l'origine, mandat, art. 8).",
      );
      // the pack without `pre_cutoff`: the pack is the reason
      expect(item(render({ ...card({}), today: "2026-12-20", claim_policy: rows }), "calc-policy-before")).toBe(
        "Avant la date de reprise (01/03/2026) : seuls les montants déclarés par le cédant (ce barème ne compte aucun accessoire avant elle).",
      );
    });

    // review round 11 (new:before-start-line-states-components-the-pack-never-computes): « Avant la date de reprise »
    // names only the components the file's pack computes (public.account_calc_card `pack.components`: the B2C pack
    // legal interest only, the B2B pack the penalties and the €40). 56b3c4e named every component the version at our
    // start claims: on the golden « pénalités de retard, depuis leur point de départ légal » where the engine counts
    // nothing before 01/03/2026 (484,32 €, legal interest from 01/06/2026), on a mixed mandate the €40 on a B2C file and
    // legal interest on a B2B file. The version's own line keeps the mandate's list, as the mandate's clause writes it.
    const B2C = "b2c_invoice.consumer_b2c";
    const B2B = "b2b_invoice.commercial_b2b";
    const ALL = ["legal_interest", "late_penalty", "b2b_flat_indemnity"];
    const none = (clause: string) =>
      `Avant la date de reprise (01/03/2026) : seuls les montants déclarés par le cédant (ce barème ne calcule aucun des accessoires réclamés avant elle : mandat, ${clause}).`;
    it.each([
      {
        case: "golden pack-claim-policy-at-start-other-components (B2C)",
        pack: B2C,
        rows: [
          row(2, "2026-06-01", ["legal_interest", "late_penalty"], "art. 4.3", "from_servicing_start", "account"),
          row(1, "2026-01-01", ["late_penalty"], "art. 4.2", "from_legal_start", "account"),
        ],
        seller: [],
        policy: "Accessoires réclamés depuis le 01/06/2026 : intérêts au taux légal, pénalités de retard (mandat, art. 4.3).",
        before: none("art. 4.2"),
      },
      {
        case: "B2B, the penalties and the €40 from their legal start (file-calculation.spec.ts)",
        pack: B2B,
        rows: [row(1, "2026-01-01", ["late_penalty", "b2b_flat_indemnity"], "art. 4.2", "from_legal_start")],
        seller: [],
        policy: "Accessoires réclamés depuis le 01/01/2026 : pénalités de retard, indemnité forfaitaire pour frais de recouvrement (mandat, art. 4.2).",
        before:
          "Avant la date de reprise (01/03/2026) : pénalités de retard, indemnité forfaitaire pour frais de recouvrement, depuis leur point de départ légal (mandat, art. 4.2).",
      },
      {
        case: "B2B, legal interest only",
        pack: B2B,
        rows: [row(1, "2026-01-01", ["legal_interest"], "art. 4.2", "from_legal_start")],
        seller: [],
        policy: "Accessoires réclamés depuis le 01/01/2026 : intérêts au taux légal (mandat, art. 4.2).",
        before: none("art. 4.2"),
      },
      {
        case: "mixed mandate on a B2C file",
        pack: B2C,
        rows: [row(1, "2026-01-01", ALL, "art. 4.2", "from_legal_start")],
        seller: [],
        policy:
          "Accessoires réclamés depuis le 01/01/2026 : intérêts au taux légal, pénalités de retard, indemnité forfaitaire pour frais de recouvrement (mandat, art. 4.2).",
        before: "Avant la date de reprise (01/03/2026) : intérêts au taux légal, depuis leur point de départ légal (mandat, art. 4.2).",
      },
      {
        case: "mixed mandate on a B2B file",
        pack: B2B,
        rows: [row(1, "2026-01-01", ALL, "art. 4.2", "from_legal_start")],
        seller: [],
        policy:
          "Accessoires réclamés depuis le 01/01/2026 : intérêts au taux légal, pénalités de retard, indemnité forfaitaire pour frais de recouvrement (mandat, art. 4.2).",
        before:
          "Avant la date de reprise (01/03/2026) : pénalités de retard, indemnité forfaitaire pour frais de recouvrement, depuis leur point de départ légal (mandat, art. 4.2).",
      },
      {
        case: "mixed mandate on a B2C file, the €40 billed by the seller (a component the pack does not compute)",
        pack: B2C,
        rows: [row(1, "2026-01-01", ALL, "art. 4.2", "from_legal_start")],
        seller: ["b2b_flat_indemnity"],
        policy:
          "Accessoires réclamés depuis le 01/01/2026 : intérêts au taux légal, pénalités de retard, indemnité forfaitaire pour frais de recouvrement (mandat, art. 4.2).",
        before: "Avant la date de reprise (01/03/2026) : intérêts au taux légal, depuis leur point de départ légal (mandat, art. 4.2).",
      },
      // review round 12 (new:before-start-pack-computes-none-hides-the-waiver-that-decided): a component the pack
      // computes, claimed from its legal start by the version at our start and removed by a waiver from origin, is named
      // with that waiver's clause, whatever else the line says; 40cd488 cited art. 4.2 alone, and art. 4.9 stood nowhere
      // on the card once a later version was in force. A waiver that removed only what the pack never computes is not
      // cited there.
      {
        case: "B2C, a waiver removed legal interest, a later version in force",
        pack: B2C,
        rows: [
          row(3, "2026-06-01", ["legal_interest", "late_penalty"], "art. 4.3", "from_servicing_start"),
          waiver(2, ["late_penalty"], "art. 4.9"),
          row(1, "2026-01-01", ["legal_interest", "late_penalty"], "art. 4.2", "from_legal_start"),
        ],
        seller: [],
        policy: "Accessoires réclamés depuis le 01/06/2026 : intérêts au taux légal, pénalités de retard (mandat, art. 4.3).",
        before:
          "Avant la date de reprise (01/03/2026) : seuls les montants déclarés par le cédant (ce barème ne calcule aucun des accessoires restant réclamés avant elle : mandat, art. 4.2) ; non réclamés depuis l'origine (renonciation, mandat, art. 4.9) : intérêts au taux légal.",
      },
      {
        case: "B2B, a waiver removed the penalties, legal interest left",
        pack: B2B,
        rows: [
          waiver(2, ["legal_interest"], "art. 4.9"),
          row(1, "2026-01-01", ["legal_interest", "late_penalty"], "art. 4.2", "from_legal_start"),
        ],
        seller: [],
        policy:
          "Accessoires réclamés depuis le 01/01/2026 : intérêts au taux légal (mandat, art. 4.2) ; non réclamés depuis l'origine (renonciation, mandat, art. 4.9) : pénalités de retard.",
        before:
          "Avant la date de reprise (01/03/2026) : seuls les montants déclarés par le cédant (ce barème ne calcule aucun des accessoires restant réclamés avant elle : mandat, art. 4.2) ; non réclamés depuis l'origine (renonciation, mandat, art. 4.9) : pénalités de retard.",
      },
      {
        case: "B2B, a waiver removed the €40, the penalties still counted, a later version in force",
        pack: B2B,
        rows: [
          row(3, "2026-06-01", ["late_penalty", "b2b_flat_indemnity"], "art. 4.3", "from_servicing_start"),
          waiver(2, ["late_penalty"], "art. 4.9"),
          row(1, "2026-01-01", ["late_penalty", "b2b_flat_indemnity"], "art. 4.2", "from_legal_start"),
        ],
        seller: [],
        policy: "Accessoires réclamés depuis le 01/06/2026 : pénalités de retard, indemnité forfaitaire pour frais de recouvrement (mandat, art. 4.3).",
        before:
          "Avant la date de reprise (01/03/2026) : pénalités de retard, depuis leur point de départ légal (mandat, art. 4.2) ; non réclamés depuis l'origine (renonciation, mandat, art. 4.9) : indemnité forfaitaire pour frais de recouvrement.",
      },
      {
        // a component both removed by a waiver and billed by the seller is said once, by its waiver
        case: "B2B, a waiver removed the €40, the seller billed both",
        pack: B2B,
        rows: [
          waiver(2, ["late_penalty"], "art. 4.9"),
          row(1, "2026-01-01", ["late_penalty", "b2b_flat_indemnity"], "art. 4.2", "from_legal_start"),
        ],
        seller: ["late_penalty", "b2b_flat_indemnity"],
        policy:
          "Accessoires réclamés depuis le 01/01/2026 : pénalités de retard (mandat, art. 4.2) ; non réclamés depuis l'origine (renonciation, mandat, art. 4.9) : indemnité forfaitaire pour frais de recouvrement.",
        before:
          "Avant la date de reprise (01/03/2026) : seuls les montants déclarés par le cédant (déjà facturés par le cédant : pénalités de retard) ; non réclamés depuis l'origine (renonciation, mandat, art. 4.9) : indemnité forfaitaire pour frais de recouvrement.",
      },
      {
        case: "B2C, two waivers: only the one that removed legal interest is cited",
        pack: B2C,
        rows: [waiver(3, ["late_penalty"], "art. 4.9"), waiver(2, ["legal_interest", "late_penalty"], "art. 4.8"), row(1, "2026-01-01", ALL, "art. 4.2", "from_legal_start")],
        seller: [],
        policy:
          "Accessoires réclamés depuis le 01/01/2026 : pénalités de retard (mandat, art. 4.2) ; non réclamés depuis l'origine (renonciation, mandat, art. 4.8, art. 4.9) : intérêts au taux légal, indemnité forfaitaire pour frais de recouvrement.",
        before:
          "Avant la date de reprise (01/03/2026) : seuls les montants déclarés par le cédant (ce barème ne calcule aucun des accessoires restant réclamés avant elle : mandat, art. 4.2) ; non réclamés depuis l'origine (renonciation, mandat, art. 4.9) : intérêts au taux légal.",
      },
      {
        case: "B2B, the same two waivers: both removed the €40, both are cited",
        pack: B2B,
        rows: [waiver(3, ["late_penalty"], "art. 4.9"), waiver(2, ["legal_interest", "late_penalty"], "art. 4.8"), row(1, "2026-01-01", ALL, "art. 4.2", "from_legal_start")],
        seller: [],
        policy:
          "Accessoires réclamés depuis le 01/01/2026 : pénalités de retard (mandat, art. 4.2) ; non réclamés depuis l'origine (renonciation, mandat, art. 4.8, art. 4.9) : intérêts au taux légal, indemnité forfaitaire pour frais de recouvrement.",
        before:
          "Avant la date de reprise (01/03/2026) : pénalités de retard, depuis leur point de départ légal (mandat, art. 4.2) ; non réclamés depuis l'origine (renonciation, mandat, art. 4.8, art. 4.9) : indemnité forfaitaire pour frais de recouvrement.",
      },
      {
        case: "B2C, a waiver removed only the €40, which the pack does not compute, legal interest counted",
        pack: B2C,
        rows: [waiver(2, ["legal_interest"], "art. 4.9"), row(1, "2026-01-01", ["legal_interest", "b2b_flat_indemnity"], "art. 4.2", "from_legal_start")],
        seller: [],
        policy:
          "Accessoires réclamés depuis le 01/01/2026 : intérêts au taux légal (mandat, art. 4.2) ; non réclamés depuis l'origine (renonciation, mandat, art. 4.9) : indemnité forfaitaire pour frais de recouvrement.",
        before: "Avant la date de reprise (01/03/2026) : intérêts au taux légal, depuis leur point de départ légal (mandat, art. 4.2).",
      },
      {
        case: "B2C, a waiver removed only the €40, the pack computing neither",
        pack: B2C,
        rows: [waiver(2, ["late_penalty"], "art. 4.9"), row(1, "2026-01-01", ["late_penalty", "b2b_flat_indemnity"], "art. 4.2", "from_legal_start")],
        seller: [],
        policy:
          "Accessoires réclamés depuis le 01/01/2026 : pénalités de retard (mandat, art. 4.2) ; non réclamés depuis l'origine (renonciation, mandat, art. 4.9) : indemnité forfaitaire pour frais de recouvrement.",
        before: none("art. 4.2"),
      },
    ])("names only the components the file's pack computes (review rounds 11 and 12): $case", (c) => {
      const html = render({
        ...withPack(c.rows, "2026-09-30", c.pack),
        contract_terms:
          c.seller.length > 0 ? [{ id: "t-1", claim_item_id: null, terms: { seller_included: c.seller }, source: "tape" }] : [],
      });
      expect(item(html, "calc-policy")).toBe(c.policy);
      expect(allItems(html, "calc-policy-before")).toEqual([c.before]);
    });

    // review round 13 (new:golden-comment-quotes-the-before-start-line-the-card-no-longer-prints): the golden's comment
    // quotes the line its rows give above (54d9954 still quoted « pénalités de retard, depuis leur point de départ légal »)
    it("is quoted as it reads by the golden's comment (review round 13)", () => {
      const golden = readFileSync(
        join(__dirname, "../../../../../../../worker/tests/golden/b2c_invoice/pack-claim-policy-at-start-other-components.yaml"),
        "utf8",
      );
      const comment = golden.slice(0, golden.indexOf("\nschema:")).replace(/\n#\s*/g, " ");
      expect([...comment.matchAll(/« (Avant la date de reprise [^»]*) »/g)].map((m) => m[1])).toEqual([none("art. 4.2")]);
    });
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
