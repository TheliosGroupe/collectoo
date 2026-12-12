/**
 * M3b-2 review round 11 (new:formpack-scheduled-versions-wiring-mutant-survives): what the file page hands the fact form.
 * FactForm is replaced by a stand-in that keeps the `pack` it receives, so a mutant of calc-cards.tsx's `formPack` (mutant
 * V09: the versions scheduled after today dropped) fails here: the form reads every claim-policy version, scheduled ones
 * too (CALCULATION_RULES « Claimed days »), and states a notice's effect from them. Review round 12
 * (new:form-pack-wiring-date-waiver-mutant-survives): whatever their scope and their waiver — the versions of a waiver
 * from a date (mutant O20) and the portfolio's (mutant O23) dropped fail here too.
 */
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { type ClaimPolicyVersion, type FormPack, eventEffect } from "@/lib/calc/card";
import packComponents from "@/lib/calc/pack-components.fixture.json";
import packLimitation from "@/lib/calc/pack-limitation.fixture.json";

const received = vi.hoisted(() => ({ packs: [] as unknown[] }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ refresh: () => undefined, push: () => undefined, replace: () => undefined }),
  usePathname: () => "/",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("./calc-actions", () => ({ recordAccountEvent: vi.fn(), voidAccountEvent: vi.fn() }));
vi.mock("./fact-form", () => ({
  FactForm: (props: { pack: unknown }) => {
    received.packs.push(props.pack);
    return null;
  },
  VoidFact: () => null,
}));

const { CalcCards } = await import("./calc-cards");
type CalcCard = import("./calc-cards").CalcCard;

const B2C = "b2c_invoice.consumer_b2c";
const COMPONENTS = packComponents as Record<string, string[]>;
const LINES = packLimitation as Record<string, FormPack["limitation"]>;
const PRE_CUTOFF = { by_claim_policy: true as const, base: "cutoff_principal", skip_if_seller_included: true };
const row = (
  version: number,
  effective_from: string,
  claimed: string[],
  clause: string,
  pre: string,
  over: Partial<ClaimPolicyVersion> = {},
): ClaimPolicyVersion => ({
  version,
  effective_from,
  claimed_components: claimed,
  pre_cutoff: pre,
  waiver_scope: null,
  mandate_clause_ref: clause,
  scope: "mandate",
  ...over,
});

/** A consumer's file the user may act on (`can_act`), today 2026-12-20: version 1 claims legal interest from its legal
 * start since 2026-01-01; version 2, scheduled after today (from 2027-03-01), claims
 * nothing. As public.account_calc_card orders them (effective_from desc, version desc). */
function card(): CalcCard {
  return {
    account: { id: "acc-1", currency: "EUR", rule_pack_code: B2C, servicing_start: "2026-03-01" },
    today: "2026-12-20",
    can_act: true,
    dirty: false,
    pack: {
      code: B2C,
      effective_from: "2016-10-01",
      revision: 1,
      state: "to_validate",
      limitation: LINES[B2C],
      pre_cutoff: PRE_CUTOFF,
      components: COMPONENTS[B2C],
    },
    summary: null,
    items: [],
    events: [],
    last_event_id: null,
    documents: [],
    contract_terms: [{ id: "t-1", claim_item_id: null, terms: { seller_included: ["b2b_flat_indemnity"] }, source: "tape" }],
    creditor_terms: [],
    floor_micro: null,
    claim_policy: [
      row(2, "2027-03-01", [], "art. 4.3", "from_servicing_start"),
      row(1, "2026-01-01", ["legal_interest"], "art. 4.2", "from_legal_start"),
    ],
    schedule: [],
    refused_direct_payments: [],
  };
}

describe("the pack the fact form receives (review round 11, mutant V09)", () => {
  it("is the file's pack with every claim-policy version, the one scheduled after today included", () => {
    received.packs.length = 0;
    const c = card();
    renderToStaticMarkup(createElement(CalcCards, { card: c }));
    expect(received.packs).toHaveLength(1);
    const pack = received.packs[0] as FormPack;
    expect(pack).toEqual({
      code: B2C,
      limitation: LINES[B2C],
      servicing_start: "2026-03-01",
      claim_policy: c.claim_policy,
      pre_cutoff: PRE_CUTOFF,
      seller_included: ["b2b_flat_indemnity"],
      components: ["legal_interest"],
    });
    // the notice's effect reads the scheduled version (V09, without it: « à partir du lendemain de la réception »)
    expect(eventEffect("formal_notice", "2026-11-02", {}, pack)).toBe(
      "Intérêts au taux légal (C. civ. 1231-6), pour les factures échues avant la réception (question ouverte OQ-102) : comptés du 03/11/2026 au 28/02/2027 ; non réclamés selon le mandat à partir du 01/03/2027. Recalcul automatique.",
    );
  });

  // review round 12: every scope and every waiver of public.claim_policy reaches the form, each deciding a notice's effect.
  // Version 1 (the mandate's) claims legal interest from its legal start since 2026-01-01; the notice is received on
  // 10/04/2026, after our start: without the second row (mutants O20, O23, V09's kin) « à partir du lendemain de la
  // réception »
  const HEAD = "Intérêts au taux légal (C. civ. 1231-6), pour les factures échues avant la réception (question ouverte OQ-102) :";
  const FROM_JUNE = `${HEAD} comptés du 11/04/2026 au 31/05/2026 ; non réclamés selon le mandat à partir du 01/06/2026. Recalcul automatique.`;
  const NOTHING = "Intérêts au taux légal non réclamés selon le mandat : la mise en demeure est enregistrée, rien n'est calculé.";
  it.each([
    { case: "a waiver from a date (O20)", second: row(2, "2026-06-01", [], "art. 4.8", "from_servicing_start", { waiver_scope: "from_date" }), effect: FROM_JUNE },
    { case: "the portfolio's version (O23)", second: row(1, "2026-06-01", [], "art. 5.1", "from_servicing_start", { scope: "portfolio" }), effect: FROM_JUNE },
    { case: "the file's version", second: row(1, "2026-06-01", [], "art. 6.1", "from_servicing_start", { scope: "account" }), effect: FROM_JUNE },
    { case: "a waiver from origin", second: row(2, "2026-01-01", [], "art. 4.9", "from_servicing_start", { waiver_scope: "from_origin" }), effect: NOTHING },
  ])("holds every row of the claim policy, and the notice's effect reads it (review round 12): $case", ({ second, effect }) => {
    received.packs.length = 0;
    const rows = [second, row(1, "2026-01-01", ["legal_interest"], "art. 4.2", "from_legal_start")];
    renderToStaticMarkup(createElement(CalcCards, { card: { ...card(), claim_policy: rows } }));
    const pack = received.packs[0] as FormPack;
    expect(pack.claim_policy).toEqual(rows);
    expect(eventEffect("formal_notice", "2026-04-10", {}, pack)).toBe(effect);
  });

  // review round 12: no row is dropped or changed on the way, whatever its scope, its waiver, its day (before, on or after
  // today), what it claims and what it says of the days before our start; nor the pack's `pre_cutoff` (a version whose
  // `skip_if_seller_included` is false or absent, or without one)
  it("holds every kind of row, as the card gives them (review round 12)", () => {
    const rows: ClaimPolicyVersion[] = [];
    for (const scope of ["mandate", "portfolio", "account"])
      for (const waiver_scope of [null, "from_date", "from_origin"])
        for (const day of ["2026-01-01", "2026-12-20", "2027-03-01"])
          for (const claimed of [[], ["legal_interest"], ["late_penalty", "b2b_flat_indemnity"]])
            for (const pre of ["from_servicing_start", "from_legal_start"])
              rows.push(row(rows.length + 1, day, claimed, `art. ${rows.length + 1}`, pre, { scope, waiver_scope }));
    expect(rows).toHaveLength(162);
    received.packs.length = 0;
    renderToStaticMarkup(createElement(CalcCards, { card: { ...card(), claim_policy: rows } }));
    expect((received.packs[0] as FormPack).claim_policy).toEqual(rows);
    const pack = card().pack as NonNullable<CalcCard["pack"]>;
    for (const pre_cutoff of [{ ...PRE_CUTOFF, skip_if_seller_included: false }, { by_claim_policy: true as const }, null]) {
      received.packs.length = 0;
      renderToStaticMarkup(createElement(CalcCards, { card: { ...card(), pack: { ...pack, pre_cutoff } } }));
      expect((received.packs[0] as FormPack).pre_cutoff).toEqual(pre_cutoff);
    }
  });

  it("is none on a file without a pack", () => {
    received.packs.length = 0;
    renderToStaticMarkup(createElement(CalcCards, { card: { ...card(), pack: null } }));
    expect(received.packs).toEqual([null]);
  });
});
