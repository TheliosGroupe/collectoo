/**
 * M3b-1 follow-up: « Solde et calcul » rendered (renderToStaticMarkup) while a step that changes the figures is still to
 * run — a payment matched and not allocated yet (`pending`), or the file marked to be computed again (`dirty`): the
 * wiring of lib/calc/recalculating.ts on the card itself.
 */
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { Summary } from "@/lib/calc/card";

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: () => undefined }) }));
vi.mock("./calc-actions", () => ({ recordAccountEvent: vi.fn(), voidAccountEvent: vi.fn() }));

const { CalcCards } = await import("./calc-cards");
type CalcCard = import("./calc-cards").CalcCard;

const PACK = { code: "b2b_invoice.commercial_b2b", effective_from: "2019-04-26", revision: 1 };
const FINAL: Summary = {
  as_of: "2026-11-30",
  status: "ok",
  computable: true,
  final: true,
  pack_state: "active",
  pack: PACK,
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
  computed_at: "2026-11-30T02:00:00Z",
};

function html(o: { summary?: Partial<Summary> | null; dirty?: boolean; pending?: boolean }): string {
  const card: CalcCard = {
    account: { id: "a", currency: "EUR", rule_pack_code: PACK.code, servicing_start: "2026-01-01" },
    today: "2026-11-30",
    can_act: false,
    dirty: o.dirty ?? false,
    pack: { ...PACK, state: "active" },
    summary: o.summary === null ? null : { ...FINAL, ...o.summary },
    items: [],
    events: [],
    last_event_id: null,
    documents: [],
    contract_terms: [],
    creditor_terms: [],
    floor_micro: null,
    claim_policy: [],
  } as unknown as CalcCard;
  const text = renderToStaticMarkup(createElement(CalcCards, { card, pending: o.pending }));
  return text.slice(text.indexOf("calc-card"), text.indexOf("calc-facts"));
}
const count = (text: string, words: string) => text.split(words).length - 1;

describe("the card's status while the figures are to change", () => {
  it("says « Calcul à jour » and « Solde dû » only when nothing is pending", () => {
    expect(html({})).toContain("Calcul à jour");
    expect(html({})).toContain("Solde dû au 30/11/2026");
    expect(html({})).not.toContain("Recalcul en cours…");
  });

  it.each([{ pending: true }, { dirty: true }, { dirty: true, pending: true }])("says « Recalcul en cours… » once: %o", (o) => {
    const text = html(o);
    expect(count(text, "Recalcul en cours…")).toBe(1);
    expect(text).not.toContain("Calcul à jour");
    expect(text).not.toContain("Solde dû");
    expect(text).toContain("Calcul indicatif au 30/11/2026");
    expect(text).toContain("activé, calcul non à jour : ces montants sont indicatifs et ne sont pas un solde dû.");
  });

  it("keeps a provisional status, « Recalcul en cours… » beside it", () => {
    const text = html({ summary: { status: "provisional", final: false }, pending: true });
    expect(text).toContain("Provisoire");
    expect(count(text, "Recalcul en cours…")).toBe(1);
  });

  it("says « Calcul en cours… » of a file never computed", () => {
    expect(html({ summary: null })).toContain("Pas encore calculé.");
    expect(html({ summary: null, pending: true })).toContain("Calcul en cours…");
  });
});
