/**
 * M3b-1 follow-up (found in M3b-2's review rounds 10 and 11): « Conditions » of a file says once, from the claim-policy
 * version in force at our servicing start, what is counted before it — the components the file's pack computes, as the
 * engine claims them (before-start.fixture.json, held to the loader and rules.claims by worker/tests/test_card_wiring.py; the
 * B2B pack, or the case's own: M3b-2's consumers' invoices, M3b-3's professional loan).
 * Each version's line said « ; avant la reprise, depuis leur point de départ légal » whenever that version claimed from
 * the legal start: a version from after our start, components no pack computes, or a file with no pack.
 */
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import cases from "@/lib/calc/before-start.fixture.json";
import { type ClaimPolicyVersion, type PreCutoff, beforeStartWords } from "@/lib/calc/card";
import packComponents from "@/lib/calc/pack-components.fixture.json";

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: () => undefined }) }));
vi.mock("./calc-actions", () => ({ recordAccountEvent: vi.fn(), voidAccountEvent: vi.fn() }));

const { CalcCards } = await import("./calc-cards");
type CalcCard = import("./calc-cards").CalcCard;

const B2B = "b2b_invoice.commercial_b2b";
const COMPONENTS: Record<string, string[]> = packComponents;
/** the invoice packs' (both rule_packs/ files), as public.account_calc_card gives it; a loan's pack declares none (held by
 * worker/tests/test_card_wiring.py) */
const PRE_CUTOFF: PreCutoff = { by_claim_policy: true, base: "cutoff_principal", skip_if_seller_included: true };
const preCutoff = (code: string): PreCutoff | null => (code.includes("_invoice.") ? PRE_CUTOFF : null);
const START = "2026-05-04";
const HEAD = "Avant la date de reprise (04/05/2026) : ";
const BOTH = "pénalités de retard, indemnité forfaitaire pour frais de recouvrement";
const LEGAL = "depuis leur point de départ légal";
const ONLY = "seuls les montants déclarés par le cédant";
const WAIVED = "non réclamés depuis l'origine (renonciation, mandat, art. 8)";
const WORDS: Record<string, string> = {
  "legal-start": `${BOTH}, ${LEGAL} (mandat, art. 4.2).`,
  "our-start": `${ONLY} (non réclamés avant elle : mandat, art. 4.2).`,
  "a-later-version-never-changes-them": `${BOTH}, ${LEGAL} (mandat, art. 4.2).`,
  "a-later-version-never-adds-them": `${ONLY} (non réclamés avant elle : mandat, art. 4.2).`,
  "the-day-of-our-start": `pénalités de retard, ${LEGAL} (mandat, art. 5).`,
  "no-version-at-our-start": `${ONLY} (aucun mandat ne liste d'accessoires à cette date).`,
  "nothing-claimed": `${ONLY} (aucun accessoire réclamé à cette date : mandat, art. 4.2).`,
  "claimed-ones-the-pack-does-not-compute": `${ONLY} (ce barème ne calcule aucun des accessoires réclamés avant elle : mandat, art. 4.2).`,
  "one-the-pack-computes-of-two": `pénalités de retard, ${LEGAL} (mandat, art. 4.2).`,
  "one-billed-by-the-seller": `pénalités de retard, ${LEGAL} (mandat, art. 4.2) ; déjà facturés par le cédant : indemnité forfaitaire pour frais de recouvrement.`,
  "all-billed-by-the-seller": `${ONLY} (déjà facturés par le cédant : ${BOTH}).`,
  "the-files-own-version-only-later": `${BOTH}, ${LEGAL} (mandat, art. 4.2).`,
  "the-files-own-version-at-our-start": `indemnité forfaitaire pour frais de recouvrement, ${LEGAL} (mandat, art. 9).`,
  // M3b-2 review round 12: the line ends with what the waiver removed
  "a-waiver-on-the-file-removes-one": `pénalités de retard, ${LEGAL} (mandat, art. 4.2) ; non réclamés depuis l'origine (renonciation, mandat, art. 8) : indemnité forfaitaire pour frais de recouvrement.`,
  "a-waiver-on-the-file-removes-all": `${ONLY} (aucun accessoire réclamé à cette date : renonciation depuis l'origine, mandat, art. 8).`,
  // M3b-1 follow-up verification (new:waiver-from-origin-misses-later-dated-versions,
  // new:waiver-from-origin-pre-cutoff-raises-days-before-start, new:before-start-words-mutants-survive)
  "a-waiver-from-the-day-of-our-start": `pénalités de retard, ${LEGAL} (mandat, art. 4.2) ; ${WAIVED} : indemnité forfaitaire pour frais de recouvrement.`,
  "a-waiver-dated-as-the-command": `pénalités de retard, ${LEGAL} (mandat, art. 5) ; ${WAIVED} : indemnité forfaitaire pour frais de recouvrement.`,
  "a-waiver-that-removes-nothing": `${ONLY} (aucun accessoire réclamé à cette date : mandat, art. 4.2).`,
  "a-waiver-never-adds-them": `${ONLY} (non réclamés avant elle : mandat, art. 4.2).`,
  "a-waiver-removes-the-days": `${ONLY} (non réclamés avant elle : renonciation depuis l'origine, mandat, art. 8).`,
  "a-waiver-leaves-one-the-pack-does-not-compute": `${ONLY} (ce barème ne calcule aucun des accessoires restant réclamés avant elle : mandat, art. 4.2) ; ${WAIVED} : pénalités de retard.`,
  "a-waiver-leaves-one-billed-by-the-seller": `${ONLY} (déjà facturés par le cédant : indemnité forfaitaire pour frais de recouvrement) ; ${WAIVED} : pénalités de retard.`,
  "a-waiver-removes-one-the-pack-does-not-compute": `${BOTH}, ${LEGAL} (mandat, art. 4.2).`,
  "two-versions-from-one-day": `pénalités de retard, ${LEGAL} (mandat, art. 5).`,
  "one-billed-the-pack-does-not-compute": `${BOTH}, ${LEGAL} (mandat, art. 4.2).`,
  "a-waiver-from-a-date-removes-none": `${BOTH}, ${LEGAL} (mandat, art. 4.2).`,
  // M3b-1 follow-up verification, third round (new:before-start-clause-of-a-broader-or-second-waiver-untested): every
  // waiver that made a removal is cited, a portfolio's dated after the mandate's version included
  "waivers-of-the-mandate-and-of-the-portfolio-remove-the-days": `${ONLY} (non réclamés avant elle : renonciation depuis l'origine, mandat, art. 8, art. 9).`,
  "two-waivers-remove-one": `pénalités de retard, ${LEGAL} (mandat, art. 4.2) ; non réclamés depuis l'origine (renonciation, mandat, art. 8, art. 9) : indemnité forfaitaire pour frais de recouvrement.`,
  "two-waivers-remove-all": `${ONLY} (aucun accessoire réclamé à cette date : renonciation depuis l'origine, mandat, art. 8, art. 9).`,
  // fourth round (new:file-card-lines-citing-several-waivers-still-untested): the waiver that removed only a component the
  // pack does not compute is cited when nothing is left to claim, never for a component it left
  "a-waiver-of-one-the-pack-does-not-compute-is-not-cited-for-the-other": `pénalités de retard, ${LEGAL} (mandat, art. 4.2) ; non réclamés depuis l'origine (renonciation, mandat, art. 9) : indemnité forfaitaire pour frais de recouvrement.`,
  "two-waivers-remove-all-one-the-pack-does-not-compute": `${ONLY} (aucun accessoire réclamé à cette date : renonciation depuis l'origine, mandat, art. 8, art. 9).`,
  "a-waiver-removes-all-the-pack-computing-none": `${ONLY} (aucun accessoire réclamé à cette date : renonciation depuis l'origine, mandat, art. 8).`,
  // fifth round (new:clauses-of-the-two-kinds-of-removal-can-be-mixed-untested): each removal cites the waivers that made
  // it, never those that made the other one, and names every component removed; « restant » only beside one it names
  "one-waiver-removes-the-days-another-a-component": `${ONLY} (non réclamés avant elle : renonciation depuis l'origine, mandat, art. 9).`,
  "one-waiver-removes-all-another-the-days": `${ONLY} (aucun accessoire réclamé à cette date : renonciation depuis l'origine, mandat, art. 8).`,
  "a-waiver-removes-both-the-pack-computes": `${ONLY} (ce barème ne calcule aucun des accessoires restant réclamés avant elle : mandat, art. 4.2) ; ${WAIVED} : ${BOTH}.`,
  "a-waiver-removes-and-leaves-only-ones-the-pack-does-not-compute": `${ONLY} (ce barème ne calcule aucun des accessoires réclamés avant elle : mandat, art. 4.2).`,
  "a-waiver-removes-one-from-a-version-that-claims-none-of-the-days": `${ONLY} (non réclamés avant elle : mandat, art. 4.2).`,
  "a-waiver-removes-the-days-of-a-version-that-claims-nothing": `${ONLY} (aucun accessoire réclamé à cette date : mandat, art. 4.2).`,
  "a-consumers-invoice": `intérêts au taux légal, ${LEGAL} (mandat, art. 4.2).`,
  "a-consumers-invoice-the-b2b-components": `${ONLY} (ce barème ne calcule aucun des accessoires réclamés avant elle : mandat, art. 4.2).`,
  "a-consumers-invoice-billed-by-the-seller": `${ONLY} (déjà facturés par le cédant : intérêts au taux légal).`,
  // the follow-up's third round on a consumer's file: every waiver that removed legal interest is cited, never one that
  // removed only a component this pack does not compute (the €40 of art. 8 in the second); nothing left at all, both are
  "a-consumers-invoice-two-waivers-remove-legal-interest": `${ONLY} (ce barème ne calcule aucun des accessoires restant réclamés avant elle : mandat, art. 4.2) ; non réclamés depuis l'origine (renonciation, mandat, art. 8, art. 9) : intérêts au taux légal.`,
  "a-consumers-invoice-the-portfolios-waiver-after-the-files-version": `${ONLY} (ce barème ne calcule aucun des accessoires restant réclamés avant elle : mandat, art. 4.2) ; non réclamés depuis l'origine (renonciation, mandat, art. 9) : intérêts au taux légal.`,
  "a-consumers-invoice-two-waivers-remove-all": `${ONLY} (aucun accessoire réclamé à cette date : renonciation depuis l'origine, mandat, art. 8, art. 9).`,
  // M3b-3: a loan's pack counts nothing before our start, whatever the mandate claims or a waiver removed: no clause cited
  "a-professional-loan-claimed-from-its-legal-start": `${ONLY} (ce barème ne compte aucun accessoire avant elle).`,
  "a-professional-loan-two-waivers-remove-its-late-interest": `${ONLY} (ce barème ne compte aucun accessoire avant elle).`,
  "a-professional-loan-the-portfolios-waiver-after-the-files-version": `${ONLY} (ce barème ne compte aucun accessoire avant elle).`,
  // M3b-4: the consumer instalment loan's two packs, the same
  "a-consumer-loan-claimed-from-its-legal-start": `${ONLY} (ce barème ne compte aucun accessoire avant elle).`,
  "a-consumer-loan-two-waivers-remove-its-late-interest-and-indemnity": `${ONLY} (ce barème ne compte aucun accessoire avant elle).`,
  "a-consumer-loan-the-portfolios-waiver-after-the-files-version": `${ONLY} (ce barème ne compte aucun accessoire avant elle).`,
};
const LABEL: Record<string, string> = {
  legal_interest: "intérêts au taux légal",
  late_penalty: "pénalités de retard",
  b2b_flat_indemnity: "indemnité forfaitaire pour frais de recouvrement",
};

function conditions(o: { claim_policy: ClaimPolicyVersion[]; pack?: string | null; start?: string | null; seller?: string[] }): string {
  const code = o.pack === undefined ? B2B : o.pack;
  const card = {
    account: { id: "a", currency: "EUR", rule_pack_code: code, servicing_start: o.start === undefined ? START : o.start },
    today: "2026-11-30",
    can_act: false,
    dirty: false,
    pack:
      code === null
        ? null
        : { code, effective_from: "2019-04-26", revision: 1, state: "to_validate", limitation: [], pre_cutoff: preCutoff(code), components: COMPONENTS[code] },
    summary: null,
    items: [],
    events: [],
    last_event_id: null,
    documents: [],
    contract_terms: o.seller ? [{ id: "t", claim_item_id: null, terms: { seller_included: o.seller }, source: "ops" }] : [],
    creditor_terms: [],
    floor_micro: null,
    claim_policy: o.claim_policy,
    schedule: [],
    refused_direct_payments: [],
  } as unknown as CalcCard;
  const html = renderToStaticMarkup(createElement(CalcCards, { card }));
  return html
    .slice(html.indexOf("calc-terms"))
    .replace(/<[^>]+>/g, "|")
    .replace(/&#x27;/g, "'");
}

describe("« Conditions »: the days before our start, said once", () => {
  it("has the words of every case of the fixture", () => {
    expect(cases.map((c) => c.case).sort()).toEqual(Object.keys(WORDS).sort());
  });

  it.each(cases)("says what the engine counts before our start: $case", (c) => {
    const pack = c.pack ?? B2B;
    const words = beforeStartWords({
      code: pack,
      limitation: [],
      servicing_start: START,
      claim_policy: c.rows,
      pre_cutoff: preCutoff(pack),
      seller_included: c.seller_included,
      components: COMPONENTS[pack],
    });
    expect(words).toBe(HEAD + WORDS[c.case]);
    const said = words?.includes(LEGAL) ? words.slice(HEAD.length, words.indexOf(`, ${LEGAL}`)) : "";
    expect(said).toBe(c.counted.map((x) => LABEL[x]).join(", "));
    const text = conditions({ claim_policy: c.rows, pack, seller: c.seller_included });
    expect(text).toContain(`|${HEAD}${WORDS[c.case]}|`);
    // once: no version's own line says it
    expect(text.split("avant la reprise").length + text.split("Avant la date de reprise").length).toBe(3);
    expect(text.split(LEGAL).length - 1).toBe(c.counted.length > 0 ? 1 : 0);
  });

  it("says nothing of it without a pack, or without that start", () => {
    for (const o of [{ pack: null }, { start: null }]) {
      const text = conditions({ claim_policy: cases[0].rows, ...o });
      expect(text).toContain(`Accessoires réclamés depuis le 01/01/2026 : ${BOTH} (mandat, art. 4.2).`);
      expect(text).not.toMatch(/avant la (date de )?reprise|point de départ légal/i);
    }
  });
});
