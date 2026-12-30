/**
 * M3b-3, on the stack (new:mutant-survivors-schedules-of-a-file-of-several-loans-on-the-page): the schedules of
 * « Conditions » on a file of two loans, rendered — each loan's own table, its next instalments from today's on, the
 * version its import form sends — and the notices the fact form is handed, in the order of the file's facts.
 */
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { type FactEvent, type NoticeChoice, type Summary, noticeChoices } from "@/lib/calc/card";
import { money } from "@/lib/payments/statements";

const received = vi.hoisted(() => ({ notices: [] as unknown[] }));

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: () => undefined }) }));
vi.mock("./calc-actions", () => ({ importSchedule: vi.fn(), settleRefusedDirectPayment: vi.fn() }));
vi.mock("./fact-form", () => ({
  FactForm: (props: { notices: unknown[] }) => {
    received.notices.push(...props.notices);
    return null;
  },
  VoidFact: () => null,
}));

const { CalcCards } = await import("./calc-cards");
type CalcCard = import("./calc-cards").CalcCard;
type Schedule = CalcCard["schedule"][number];

const LOAN = "professional_loan.professional_credit";
const line = (seq: number, due_date: string, capital: string, interest: string, after: string) => ({
  seq,
  due_date,
  capital_minor: capital,
  interest_minor: interest,
  insurance_minor: "0",
  crd_after_minor: after,
});

/** PRO-A's table, imported second (version 2): #41 fell due yesterday, #42 today. */
const A: Schedule = {
  item_id: "a",
  version: 2,
  source: "imported",
  recorded_at: "2025-08-22T09:00:00Z",
  lines: [
    line(41, "2025-11-09", "86001", "6245", "1698079"),
    line(42, "2025-11-10", "86302", "5943", "1611777"),
    line(43, "2025-12-10", "86604", "5641", "1525173"),
    line(44, "2026-01-10", "86907", "5338", "1438266"),
    line(45, "2026-02-10", "87211", "5034", "1351055"),
  ],
};
/** PRO-B's, imported first (version 1): nothing falls due before its #2. */
const B: Schedule = {
  item_id: "b",
  version: 1,
  source: "imported",
  recorded_at: "2025-08-21T09:00:00Z",
  lines: [line(1, "2025-10-05", "50000", "500", "50000"), line(2, "2025-12-05", "50000", "250", "0")],
};

/** A fact of the file recorded with its document on 10/11/2025, after both tables were imported. */
const fact = (id: string, kind: string, event_date: string): CalcCard["events"][number] => ({
  id,
  kind,
  event_date,
  details: {},
  source: "ops",
  recorded_at: "2025-11-10T01:00:00Z",
  reason: null,
  account_hold_id: null,
  evidence: { id: "d-1", file_name: "tableau.pdf" },
  voided: null,
});

const notice = (id: string, event_date: string): FactEvent => ({
  id,
  kind: "formal_notice",
  event_date,
  details: { received_on: event_date, method: "lrar", regularisation_days: 8 },
  source: "ops",
  voided: null,
});

function card(schedule: Schedule[], over: Partial<CalcCard> = {}): CalcCard {
  const events = [notice("n-3", "2025-09-15"), notice("n-2", "2025-09-15"), notice("n-1", "2025-08-14")];
  return {
    account: { id: "acc-1", currency: "EUR", rule_pack_code: LOAN, servicing_start: "2025-08-20" },
    today: "2025-11-10",
    can_act: true,
    dirty: false,
    pack: { code: LOAN, effective_from: "2016-10-01", revision: 2, state: "to_validate", limitation: [], pre_cutoff: null, components: [] },
    summary: null,
    items: [
      { id: "a", ref: "PRO-A", kind: "loan_principal", issue_date: "2022-06-01", due_date: null },
      { id: "f", ref: "FRAIS-1", kind: "other", issue_date: null, due_date: null },
      { id: "b", ref: "PRO-B", kind: "loan_principal", issue_date: "2023-01-15", due_date: null },
    ],
    events: events.map((e) => ({ ...e, reason: null, account_hold_id: null, evidence: null })),
    last_event_id: "n-3",
    documents: [{ id: "d-1", kind: "contract", file_name: "tableau.pdf" }],
    contract_terms: [],
    creditor_terms: [],
    floor_micro: null,
    claim_policy: [],
    schedule,
    refused_direct_payments: [],
    ...over,
  } as unknown as CalcCard;
}

/** A reason as the engine writes it: a judgment is the whole file's and names no loan, the others are PRO-A's. */
const REASONS: Record<string, { state: string; item_id: string | null; detail: string }> = {
  judgment: { state: "hors_calcul", item_id: null, detail: "" },
  acceleration_not_justified: { state: "blocked", item_id: "a", detail: "no_notice" },
};
const reasonOf = (reason: string, since?: string) => ({
  ...(REASONS[reason] ?? { state: "provisional", item_id: "a", detail: "rescheduling" }),
  reason,
  since,
});

/** PRO-A's figures at 10/11/2025, 1 123,22 € not booked: with these reasons, up to date without any. */
function summary(reasons: string[], since?: string): Summary {
  const minor = { principal_minor: "1", interest_minor: "0", indemnity_minor: "0", other_minor: "0", total_minor: "1" };
  return {
    ...minor,
    ...Object.fromEntries(Object.entries(minor).map(([k, v]) => [`ledger_${k}`, v])),
    as_of: "2025-11-10",
    status: reasons.length > 0 ? reasonOf(reasons[0]).state : "ok",
    computable: true,
    final: false,
    pack_state: "to_validate",
    pack: { code: LOAN, effective_from: "2016-10-01", revision: 2 },
    pending_minor: "112322",
    frozen_from: null,
    reasons: reasons.map((reason) => reasonOf(reason, since)),
    notes: [],
    computed_at: "2025-11-10T02:00:00Z",
  } as unknown as Summary;
}

/** Each loan's block: its sentence, its instalments, the loan and the version its form sends. */
function blocks(schedule: Schedule[], over?: Partial<CalcCard>) {
  const html = renderToStaticMarkup(createElement(CalcCards, { card: card(schedule, over) })).replace(/&#x27;/g, "'");
  const text = (s: string) => s.replace(/<[^>]+>/g, "").trim();
  const field = (s: string, name: string) => new RegExp(`<input type="hidden"[^>]* name="${name}" value="([^"]*)"`).exec(s)?.[1];
  return html
    .split('data-testid="calc-schedule"')
    .slice(1)
    .map((s) => ({
      says: text(/<p>(.*?)<\/p>/.exec(s)?.[1] ?? ""),
      next: [...s.matchAll(/<li>(n° .*?)<\/li>/g)].map((m) => text(m[1])),
      loan: field(s, "claim_item_id"),
      version: field(s, "expected_version"),
    }));
}

const said = (l: Schedule["lines"][number], day: string) =>
  `n° ${l.seq} au ${day} : capital ${money(l.capital_minor, "EUR")}, intérêts ${money(l.interest_minor, "EUR")}, capital restant dû ${money(l.crd_after_minor, "EUR")}`;

describe("« Conditions » of a file of two loans: each one's schedule", () => {
  beforeEach(() => {
    received.notices.length = 0;
  });

  it("shows each loan its own table and its next three instalments, the one due today first", () => {
    expect(blocks([A, B]).map(({ says, next }) => ({ says, next }))).toEqual([
      {
        says: "Tableau d'amortissement (PRO-A) : importé, version 2, 5 échéances.",
        next: [said(A.lines[1], "10/11/2025"), said(A.lines[2], "10/12/2025"), said(A.lines[3], "10/01/2026")],
      },
      {
        says: "Tableau d'amortissement (PRO-B) : importé, version 1, 2 échéances.",
        next: [said(B.lines[1], "05/12/2025")],
      },
    ]);
  });

  it("sends the file's latest version whichever loan's table is imported: an older one is a stale page", () => {
    for (const schedule of [[A, B], [B, A]]) {
      expect(blocks(schedule).map(({ loan, version }) => [loan, version])).toEqual([
        ["a", "2"],
        ["b", "2"],
      ]);
    }
    expect(blocks([]).map(({ loan, version }) => [loan, version])).toEqual([
      ["a", ""],
      ["b", ""],
    ]);
  });

  it("says of a loan without a table that several share the file, and only then", () => {
    const [a, b] = blocks([B]);
    expect(a.says).toBe(
      "Tableau d'amortissement (PRO-A) : aucun importé ; reconstitué à partir des conditions du contrat pour un seul prêt au dossier (ce dossier en a plusieurs : importez le tableau de chacun), à échéances mensuelles sans différé, quand elles donnent le capital emprunté, le taux, la durée et la première échéance.",
    );
    expect(a.next).toEqual([]);
    expect(b.says).toBe("Tableau d'amortissement (PRO-B) : importé, version 1, 2 échéances.");
    const one = blocks([], { items: [{ id: "a", ref: "PRO-A", kind: "loan_principal", issue_date: null, due_date: null }] });
    expect(one.map((x) => x.says)).toEqual([
      "Tableau d'amortissement (PRO-A) : aucun importé ; reconstitué à partir des conditions du contrat pour un seul prêt au dossier, à échéances mensuelles sans différé, quand elles donnent le capital emprunté, le taux, la durée et la première échéance.",
    ]);
    // a loan and a fee: one loan
    const items = card([]).items.filter((i) => i.id !== "b");
    expect(items.map((i) => i.kind)).toEqual(["loan_principal", "other"]);
    expect(blocks([], { items }).map((x) => x.says)).toEqual(one.map((x) => x.says));
  });

  it("says a table was replaced by a rescheduling, asks for its own only when the calculation does, and announces none of its instalments", () => {
    // recorded since both tables were imported, the file's: PRO-A's #41 fell due the day before, PRO-B's #1 in October
    // listed after notices: whatever its place among the file's facts
    const notices = ["2025-11-09", "2025-11-08", "2025-11-07", "2025-11-06"].map((day) => fact(day, "formal_notice", day));
    const events = [...notices, fact("r-1", "rescheduling", "2025-11-05")];
    const by = "lu comme remplacé le 05/11/2025 par un rééchelonnement ;";
    const [asked, not] = ["le tableau du dernier rééchelonnement enregistré est à importer.", "ses prochaines échéances ne sont plus affichées."];
    // the new table is asked for only when the calculation asks for it, of that loan: of a file whose figures stop at a
    // judgment before it (its only reason), it would take the interest the replaced one gives (fix round 5,
    // new:conditions-asks-for-the-new-table-on-a-file-judged-before-its-loan-was-rescheduled)
    for (const [reasons, since, end] of [
      [["schedule_replaced"], "2025-11-05", asked],
      [["schedule_replaced", "acceleration_undetermined"], "2025-11-05", asked],
      [["rate_missing", "schedule_replaced"], "2025-11-05", asked],
      [["judgment"], "2025-10-01", not],
      [["judgment", "acceleration_undetermined"], "2025-10-01", not],
      [null, "", not],
    ] as const) {
      const [a, b] = blocks([A, B], { events, last_event_id: "r-1", summary: reasons && summary([...reasons], since) });
      expect(a.says).toBe(`Tableau d'amortissement (PRO-A) : importé, version 2, 5 échéances, ${by} ${end}`);
      expect(b.says).toBe(`Tableau d'amortissement (PRO-B) : importé, version 1, 2 échéances, ${by} ${not}`);
      expect([a.next, b.next]).toEqual([[], []]);
    }
    // the import form says which table to import, and how it is read
    const html = renderToStaticMarkup(createElement(CalcCards, { card: card([A]) })).replace(/&#x27;/g, "'");
    expect(html).toContain(
      "Après un rééchelonnement, importez le tableau du dernier enregistré : un tableau importé est lu comme celui du dernier rééchelonnement, plan ou mesures de surendettement enregistré avant lui et daté avant sa première échéance. Si le calcul du dossier s'arrête avant ce rééchelonnement ou le même jour, à un jugement par exemple, n'importez pas son tableau : le calcul perdrait ce que le tableau précédent y compte.",
    );
    // which table it is, when it starts that very day, the fact recorded before the import, our data do not say: shown
    // as it is
    const sameDay = { ...fact("r-1", "rescheduling", "2025-11-09"), recorded_at: "2025-08-20T09:00:00Z" };
    expect(blocks([A], { events: [sameDay], summary: summary(["schedule_same_day_replacement"], "2025-11-09") })).toEqual(blocks([A]));
  });

  it("reads each loan's table by its own import: a rescheduling recorded between the two", () => {
    // recorded once PRO-B's table was imported, it replaces it; before PRO-A's, it put that one in place. Not computed yet
    const between = { ...fact("r-1", "rescheduling", "2025-08-21"), recorded_at: "2025-08-21T15:00:00Z" };
    const [a, b] = blocks([A, B], { events: [between] });
    expect(a).toEqual(blocks([A, B])[0]);
    expect([b.says, b.next]).toEqual([
      "Tableau d'amortissement (PRO-B) : importé, version 1, 2 échéances, lu comme remplacé le 21/08/2025 par un rééchelonnement ; ses prochaines échéances ne sont plus affichées.",
      [],
    ]);
  });

  it("says so whatever stopped the file's figures before: a judgment, then a rescheduling or surendettement measures", () => {
    // new:replaced-table-still-announced-when-the-file-was-hors-calcul-before: the summary names the judgment, and an
    // acceleration of PRO-A before it, never the table replaced since; it does not ask for the new one, which, imported,
    // would take from the figures at the judgment the interest the replaced one gives
    const reasons = [reasonOf("judgment", "2025-10-01"), reasonOf("acceleration_not_justified", "2025-09-30")];
    const judged = (...events: CalcCard["events"]) =>
      blocks([A, B], {
        events: [...events, fact("j-1", "judgment", "2025-10-01")],
        summary: { ...summary(["judgment"]), reasons } as Summary,
      }).map(({ says, next }) => [says, next]);
    const by = (words: string) => `lu comme remplacé le 05/11/2025 par ${words} ; ses prochaines échéances ne sont plus affichées.`;
    for (const [kind, words] of [["rescheduling", "un rééchelonnement"], ["surendettement_measures", "un plan ou des mesures de surendettement"]]) {
      expect(judged(fact("e-1", kind, "2025-11-05"))).toEqual([
        [`Tableau d'amortissement (PRO-A) : importé, version 2, 5 échéances, ${by(words)}`, []],
        [`Tableau d'amortissement (PRO-B) : importé, version 1, 2 échéances, ${by(words)}`, []],
      ]);
    }
    // the judgment itself replaces no table
    expect(judged()).toEqual(blocks([A, B]).map(({ says, next }) => [says, next]));
  });

  it("asks for the last rescheduling's table when an earlier one was dated on the recorded table's first due date", () => {
    // fix round 6 (new:same-day-reason-asks-for-the-superseded-table): a table due first on 05/10/2025, a rescheduling of
    // that day recorded before its import: it put the table in place or replaced it. A later one replaced it either way
    const table = { ...B, item_id: "a" };
    const same = { ...fact("r-1", "rescheduling", "2025-10-05"), recorded_at: "2025-08-20T09:00:00+00:00" };
    const later = fact("r-2", "rescheduling", "2025-11-05");
    const says = (events: CalcCard["events"], reasons: string[]) =>
      blocks([table], { events, last_event_id: events[0].id, summary: summary(reasons, "2025-10-05") })[0].says;
    const by = "Tableau d'amortissement (PRO-A) : importé, version 1, 2 échéances, lu comme remplacé le 05/11/2025 par un rééchelonnement ;";
    expect(says([later, same], ["schedule_same_day_replacement"])).toBe(`${by} le tableau du dernier rééchelonnement enregistré est à importer.`);
    expect(says([later, same], ["judgment"])).toBe(`${by} ses prochaines échéances ne sont plus affichées.`);
    // alone, it may have put the table in place: its instalments stay announced, and the reason says what to verify
    expect(says([same], ["schedule_same_day_replacement"])).toBe("Tableau d'amortissement (PRO-A) : importé, version 1, 2 échéances.");
  });

  it("asks for the table of the last rescheduling before the day the file's figures stop, never a later one's", () => {
    // fix round 7 (new:last-table-asked-for-on-a-file-stopped-before-the-last-rescheduling): a table due first on
    // 05/10/2025, two reschedulings, a judgment. The second one's table, imported on a file judged before it, takes from the
    // figures what the first one's gives (worker/tests/test_professional_loan_rescheduled.py)
    const table = { ...B, item_id: "a" };
    const before = (id: string, kind: string, day: string) => ({ ...fact(id, kind, day), recorded_at: "2025-08-20T09:00:00+00:00" });
    const says = (first: string, judged: string, reason: string) =>
      blocks([table], {
        events: [before("r-2", "rescheduling", "2025-11-05"), before("j", "judgment", judged), before("r-1", "rescheduling", first)],
        last_event_id: "r-2",
        summary: { ...summary(["judgment", reason], first), frozen_from: judged },
      })[0].says;
    const by = (day: string, what = "un rééchelonnement") =>
      `Tableau d'amortissement (PRO-A) : importé, version 1, 2 échéances, lu comme remplacé le ${day} par ${what} ;`;
    const asked = (day: string) => `le tableau du dernier rééchelonnement daté avant le ${day}, jour où le calcul s'arrête, est à importer.`;
    const not = "ses prochaines échéances ne sont plus affichées.";
    expect(says("2025-10-20", "2025-11-01", "schedule_replaced")).toBe(`${by("20/10/2025")} ${asked("01/11/2025")}`);
    // the first one dated on the table's first due date: the recorded table may be its own already, which the reason says;
    // the second one replaced it either way, but only one dated before the file stops puts in place a table to import
    expect(says("2025-10-05", "2025-11-01", "schedule_same_day_replacement")).toBe(`${by("05/11/2025")} ${not}`);
    expect(says("2025-10-05", "2025-11-05", "schedule_same_day_replacement")).toBe(`${by("05/11/2025")} ${not}`);
    expect(says("2025-10-05", "2025-11-06", "schedule_same_day_replacement")).toBe(`${by("05/11/2025")} ${asked("06/11/2025")}`);
    // M3b-4: a surendettement plan or measures replace a consumer loan's table too, and stop the file's figures that very
    // day: the table asked for is the last rescheduling's before them, none when they alone replaced the recorded one
    const measured = (first: string, reason: string) =>
      blocks([table], {
        events: [before("m", "surendettement_measures", "2025-11-05"), before("r-1", "rescheduling", first)],
        last_event_id: "m",
        summary: { ...summary(["surendettement_measures", reason], first), frozen_from: "2025-11-05" },
      })[0].says;
    const measures = "un plan ou des mesures de surendettement";
    expect(measured("2025-10-20", "schedule_replaced")).toBe(`${by("20/10/2025")} ${asked("05/11/2025")}`);
    expect(measured("2025-10-05", "schedule_same_day_replacement")).toBe(`${by("05/11/2025", measures)} ${not}`);
  });

  it("says that the days before today are counted only where no reason stops a figure before it", () => {
    const pending = (over: Partial<CalcCard>) =>
      /data-testid="calc-pending">(.*?)<\/p>/.exec(renderToStaticMarkup(createElement(CalcCards, { card: card([A, B], over) })))?.[1];
    const amount = `Couru, non comptabilisé : ${money("112322", "EUR")}.`;
    expect(pending({ summary: summary([]) })).toBe(`${amount} Les jours avant le 10/11/2025 sont comptés.`);
    // the summary's own day, not the page's
    expect(pending({ summary: { ...summary([]), as_of: "2025-11-08" } })).toBe(`${amount} Les jours avant le 08/11/2025 sont comptés.`);
    // each state alone: one loan's figures provisional or blocked, the whole file hors calcul
    for (const reasons of [["schedule_replaced"], ["rate_missing", "schedule_replaced"], ["rate_missing"], ["acceleration_not_justified"], ["judgment"]]) {
      // whether the reason is dated or not
      for (const since of ["2025-10-20", undefined]) expect(pending({ summary: summary(reasons, since) }), reasons.join()).toBe(amount);
    }
  });

  it("offers the import only to a user who may act", () => {
    for (const can_act of [true, false]) {
      const shown = blocks([A], { can_act });
      expect(shown.map(({ loan, version }) => [loan, version])).toEqual(
        can_act ? [["a", "2"], ["b", "2"]] : [[undefined, undefined], [undefined, undefined]],
      );
      expect(shown.map((x) => x.next.length)).toEqual([3, 0]);
    }
  });

  it("hands the fact form the notices in the order of the file's facts, kept for those of one day", () => {
    blocks([A, B]);
    const handed = received.notices as NoticeChoice[];
    expect(handed.map((n) => n.id)).toEqual(["n-3", "n-2", "n-1"]);
    expect(noticeChoices(handed, "2025-09-30").map((n) => n.id)).toEqual(["n-3", "n-2", "n-1"]);
    expect(noticeChoices([...handed].reverse(), "2025-09-30").map((n) => n.id)).toEqual(["n-2", "n-3", "n-1"]);
  });
});
