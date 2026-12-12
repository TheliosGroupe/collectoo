import { describe, expect, it } from "vitest";
import { claimPolicyInForce, type ClaimPolicyVersion } from "./card";
import chainCases from "./claim-policy-chain.fixture.json";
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
    expect(lines[2]).toBe("Avant la date de reprise (dossiers repris pendant que ce choix est en vigueur) : seuls les montants déclarés par le cédant.");
  });

  it("says before the cut-off what each kind of claim gets (design §8.5): the legal start for business invoices only", () => {
    const lines = policyInWords(policy({ pre_cutoff: "from_legal_start" }), labels);
    expect(lines[2]).toBe(
      "Avant la date de reprise (dossiers repris pendant que ce choix est en vigueur) : factures professionnelles, calculés depuis leur point de départ légal, sur le principal à la date de reprise, s'ils ne sont pas déjà dans les montants du cédant ; factures de particuliers, seulement depuis une mise en demeure prouvée ; prêts, seuls les montants déclarés par le cédant.",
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
    // review round 8: as it applies (no waiver here: nothing removed), every scheduled version
    const applied = (p: ClaimPolicy) => ({
      ...p,
      scope: "mandate",
      waived: [],
      waived_before_start: false,
      waiver_clause_refs: [],
      before_start_clause_refs: [],
    });
    expect(policyState(versions, "2026-11-30")).toEqual({ current: applied(v1), upcoming: [applied(v2)] });
    expect(policyState(versions, "2026-12-15")).toEqual({ current: applied(v2), upcoming: [] });
  });

  // review round 8 (new:claim-policy-out-of-order-versions-client-page-vs-engine): the client's page read the version in
  // force by its number (the latest recorded whose start has come), the engine and the dossier's card by its day. One
  // rule now, by day (of two from one day, the higher number), a waiver from origin lowering the versions it reaches:
  // policyState gives what claimPolicyInForce gives on the same rows, and so what rules.claims claims
  // (claim-policy-chain.fixture.json, loaded through the database by test_engine_summary_integration).
  it("states the policy the dossier's card and the engine state, on the same rows (review round 8)", () => {
    const asRow = (r: ClaimPolicyVersion, i: number): ClaimPolicy =>
      policy({
        id: `r${i}`,
        version: r.version,
        effective_from: r.effective_from,
        claimed_components: r.claimed_components,
        pre_cutoff: r.pre_cutoff,
        waiver_scope: r.waiver_scope,
        mandate_clause_ref: r.mandate_clause_ref ?? "art. 4.2",
      });
    type Key = { version: number; claimed_components: string[]; pre_cutoff: string; waiver_clause_refs: string[]; before_start_clause_refs: string[] };
    const key = (p: Key | null) =>
      p === null ? null : [p.version, p.claimed_components, p.pre_cutoff, p.waiver_clause_refs, p.before_start_clause_refs];
    const same = (rows: ClaimPolicyVersion[], day: string, label: string) => {
      const card = claimPolicyInForce(rows, day);
      const page = policyState(mandateVersions(rows.map(asRow), "m1"), day);
      expect(key(page.current), `${label} ${day}`).toEqual(key(card.current));
      expect(page.upcoming.map(key), `${label} ${day}`).toEqual(card.upcoming.map(key));
      // review round 9 (new:scheduled-version-cancelled-same-day-still-listed): each version listed to come is the one
      // in force on its own day, the days strictly in order (0aea598 listed a version cancelled from its day too)
      for (const next of page.upcoming) {
        expect(key(policyState(mandateVersions(rows.map(asRow), "m1"), next.effective_from).current), `${label} ${next.effective_from}`).toEqual(key(next));
      }
      const days = page.upcoming.map((p) => p.effective_from);
      expect(days, `${label} ${day}`).toEqual([...new Set(days)].sort());
    };
    // probe P-b: the mandate's version 1 scheduled from 2027-06-01, then version 2 from 2027-03-01 claiming nothing;
    // on 2027-07-01 version 1 is in force (4e8e780's page: version 2, « Aucun accessoire réclamé »)
    const v = (version: number, effective_from: string, claimed: string[], waiver: string | null = null): ClaimPolicyVersion => ({
      version,
      effective_from,
      claimed_components: claimed,
      pre_cutoff: "from_servicing_start",
      waiver_scope: waiver,
      mandate_clause_ref: "art. 4.2",
      scope: "mandate",
    });
    const pb = [v(1, "2027-06-01", ["legal_interest"]), v(2, "2027-03-01", [])];
    const july = policyState(mandateVersions(pb.map(asRow), "m1"), "2027-07-01");
    expect([july.current?.version, july.current?.claimed_components]).toEqual([1, ["legal_interest"]]);
    const january = policyState(mandateVersions(pb.map(asRow), "m1"), "2027-01-15");
    expect([january.current, january.upcoming.map((p) => p.version)]).toEqual([null, [2, 1]]);
    // probe P-b2: a waiver dated from version 1 (2027-01-01), then version 3 from 2026-12-20 recorded after it; on
    // 2027-02-01 version 1 is in force, lowered by the waiver (4e8e780's page: version 3, claiming legal interest)
    const pb2 = [v(1, "2027-01-01", ["legal_interest"]), v(2, "2027-01-01", [], "from_origin"), v(3, "2026-12-20", ["legal_interest"])];
    const feb = policyState(mandateVersions(pb2.map(asRow), "m1"), "2027-02-01");
    expect([feb.current?.version, feb.current?.claimed_components, feb.current?.waived]).toEqual([1, [], ["legal_interest"]]);
    // every case of the chain fixture whose rows are the mandate's, on each of its days and every day of 2026-2027's
    // first of the month
    type Row = { scope: string; version: number; effective_from: string; claimed_components: string[]; waiver_scope?: string; pre_cutoff?: string };
    const cases = (chainCases as unknown as { case: string; rows: Row[]; in_force: [string, string, number, string[]][] }[]).filter((c) =>
      c.rows.every((r) => r.scope === "mandate"),
    );
    expect(cases.map((c) => c.case)).toEqual(["mandate-versions-scheduled-out-of-order", "mandate-waiver-then-an-earlier-dated-version"]);
    const months = Array.from({ length: 24 }, (_, i) => `${2026 + Math.floor(i / 12)}-${String((i % 12) + 1).padStart(2, "0")}-01`);
    for (const c of cases) {
      const rows = c.rows.map((r) => ({ ...r, waiver_scope: r.waiver_scope ?? null, pre_cutoff: r.pre_cutoff ?? "from_servicing_start", mandate_clause_ref: "art. 4.2" }));
      for (const [day, , version, claimed] of c.in_force) {
        const page = policyState(mandateVersions(rows.map(asRow), "m1"), day);
        expect([page.current?.version, page.current?.claimed_components], `${c.case} ${day}`).toEqual([version, claimed]);
      }
      for (const day of months) same(rows, day, c.case);
    }
    // and on rows drawn at random (a seeded search): versions in any order of days, waivers from origin as
    // public.set_claim_policy records them (dated from the first version, a subset of every earlier one)
    let seed = 8;
    const rand = (n: number) => {
      // exact 31-bit arithmetic, read from its high bits (review round 8: `seed * 1103515245` overflowed a double's 53
      // bits and `% n` read the low bits, so rand(2) was 0 in more than 99 draws of 100)
      seed = (Math.imul(seed, 1103515245) + 12345) & 0x7fffffff;
      return Math.floor((seed / 0x80000000) * n);
    };
    const day = (offset: number) => new Date(Date.UTC(2026, 0, 1 + offset)).toISOString().slice(0, 10);
    const comps = ["legal_interest", "late_penalty"];
    for (let n = 0; n < 300; n += 1) {
      const rows: ClaimPolicyVersion[] = [];
      const count = 1 + rand(5);
      for (let k = 1; k <= count; k += 1) {
        if (k > 1 && rand(3) === 0) {
          const first = rows.map((r) => r.effective_from).sort()[0];
          const allowed = comps.filter((c) => rows.every((r) => r.claimed_components.includes(c)));
          rows.push({ ...v(k, first, allowed.filter(() => rand(2) === 0), "from_origin"), pre_cutoff: ["from_servicing_start", "from_legal_start"][rand(2)] });
        } else {
          // review round 9: in a third of the draws a day of ten, so two versions often share one (a scheduled version
          // cancelled by one recorded from its day)
          const offset = rand(3) === 0 ? 30 * rand(10) : rand(300);
          rows.push({ ...v(k, day(offset), comps.filter(() => rand(2) === 0)), pre_cutoff: ["from_servicing_start", "from_legal_start"][rand(2)] });
        }
      }
      for (let d = 0; d < 330; d += 15) same(rows, day(d), JSON.stringify(rows));
    }
  });

  it("says what a waiver from origin removed from the version in force (review round 8)", () => {
    const lowered = {
      ...policy({ claimed_components: ["b2b_flat_indemnity"], pre_cutoff: "from_servicing_start" }),
      waived: ["late_penalty"],
      waived_before_start: true,
      waiver_clause_refs: ["art. 8"],
      before_start_clause_refs: ["art. 8"],
    };
    expect(policyInWords(lowered, labels)).toEqual([
      "Accessoires réclamés selon le mandat, art. 4.2 : Indemnité forfaitaire pour frais de recouvrement.",
      expect.stringMatching(/^Non réclamés : contractual_interest, late_interest/),
      "Non réclamés depuis l'origine (renonciation, art. 8) : Pénalités de retard.",
      "Avant la date de reprise (dossiers repris pendant que ce choix est en vigueur) : seuls les montants déclarés par le cédant (renonciation depuis l'origine, art. 8).",
    ]);
    // nothing left to claim: the days before our start are not worded apart
    const none = { ...lowered, claimed_components: [], waived: ["late_penalty", "b2b_flat_indemnity"] };
    expect(policyInWords(none, labels)).toEqual([
      "Aucun accessoire réclamé selon le mandat, art. 4.2 : principal et montants déclarés par le cédant seulement.",
      "Non réclamés depuis l'origine (renonciation, art. 8) : Pénalités de retard, Indemnité forfaitaire pour frais de recouvrement.",
      "Avant la date de reprise (dossiers repris pendant que ce choix est en vigueur) : seuls les montants déclarés par le cédant.",
    ]);
  });

  // review round 9 (new:scheduled-version-cancelled-same-day-still-listed): a scheduled version cancelled by one recorded
  // from its day is never in force, so the page does not list it (0aea598 listed « Accessoires réclamés selon le mandat,
  // art. 4.3 : Intérêts au taux légal. » from 01/03/2027 beside version 3's « Aucun accessoire réclamé »)
  it("lists only the scheduled versions that will be in force (review round 9)", () => {
    const rows = [
      policy({ id: "a", version: 1, effective_from: "2026-01-01", claimed_components: ["late_penalty"], mandate_clause_ref: "art. 4.2" }),
      policy({ id: "b", version: 2, effective_from: "2027-03-01", claimed_components: ["legal_interest"], mandate_clause_ref: "art. 4.3" }),
      policy({ id: "c", version: 3, effective_from: "2027-03-01", claimed_components: [], mandate_clause_ref: "art. 4.4" }),
    ];
    const state = policyState(mandateVersions(rows, "m1"), "2026-12-20");
    expect([state.current?.id, state.upcoming.map((p) => p.id)]).toEqual(["a", ["c"]]);
    expect(policyInWords(state.upcoming[0], labels)[0]).toBe(
      "Aucun accessoire réclamé selon le mandat, art. 4.4 : principal et montants déclarés par le cédant seulement.",
    );
  });

  // review round 9 (new:waiver-clause-refs-mix-components-and-days-before-start): each removal names the waivers that
  // made it — art. 8 removed the days before our start only, art. 9 the late-payment penalties only (0aea598: « art. 8,
  // art. 9 » on both lines)
  it("names for each removal only the waivers that made it (review round 9)", () => {
    const both = ["legal_interest", "late_penalty"];
    const rows = [
      policy({ id: "a", version: 1, effective_from: "2026-01-01", claimed_components: both, pre_cutoff: "from_legal_start" }),
      policy({ id: "b", version: 2, effective_from: "2026-01-01", claimed_components: both, waiver_scope: "from_origin", mandate_clause_ref: "art. 8" }),
      policy({
        id: "c",
        version: 3,
        effective_from: "2026-01-01",
        claimed_components: ["legal_interest"],
        pre_cutoff: "from_legal_start",
        waiver_scope: "from_origin",
        mandate_clause_ref: "art. 9",
      }),
    ];
    const { current } = policyState(mandateVersions(rows, "m1"), "2026-06-01");
    expect(current).not.toBeNull();
    const words = new Map([...labels, ["legal_interest", "Intérêts au taux légal"]]);
    expect(policyInWords(current as NonNullable<typeof current>, words)).toEqual([
      "Accessoires réclamés selon le mandat, art. 4.2 : Intérêts au taux légal.",
      expect.stringMatching(/^Non réclamés : contractual_interest, late_interest, Pénalités de retard/),
      "Non réclamés depuis l'origine (renonciation, art. 9) : Pénalités de retard.",
      "Avant la date de reprise (dossiers repris pendant que ce choix est en vigueur) : seuls les montants déclarés par le cédant (renonciation depuis l'origine, art. 8).",
    ]);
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
