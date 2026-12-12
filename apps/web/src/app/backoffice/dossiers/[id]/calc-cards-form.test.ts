/**
 * M3b-2 review round 11 (new:formpack-scheduled-versions-wiring-mutant-survives): what the file page hands the fact form.
 * FactForm is replaced by a stand-in that keeps the `pack` it receives, so a mutant of calc-cards.tsx's `formPack` (mutant
 * V09: the versions scheduled after today dropped) fails here: the form reads every claim-policy version, scheduled ones
 * too (CALCULATION_RULES « Claimed days »), and states a notice's effect from them.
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
const row = (version: number, effective_from: string, claimed: string[], clause: string, pre: string): ClaimPolicyVersion => ({
  version,
  effective_from,
  claimed_components: claimed,
  pre_cutoff: pre,
  waiver_scope: null,
  mandate_clause_ref: clause,
  scope: "mandate",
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

  it("is none on a file without a pack", () => {
    received.packs.length = 0;
    renderToStaticMarkup(createElement(CalcCards, { card: { ...card(), pack: null } }));
    expect(received.packs).toEqual([null]);
  });
});
