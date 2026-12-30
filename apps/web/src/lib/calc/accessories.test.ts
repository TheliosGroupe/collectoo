import { describe, expect, it } from "vitest";
import { beforeStart, claimPolicyInForce, type ClaimPolicyVersion } from "./card";
import beforeStartCases from "./before-start.fixture.json";
import chainCases from "./claim-policy-chain.fixture.json";
import packComponents from "./pack-components.fixture.json";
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

  // design §8.5; review round 13 (new:client-page-before-start-says-computed-where-the-pack-computes-none-of-the-claimed):
  // each kind of invoice is said only with the claimed components its pack computes (B2B: the penalties and the €40; B2C:
  // legal interest), everything else « seuls les montants déclarés par le cédant ». 54d9954 said « factures
  // professionnelles, calculés depuis leur point de départ légal » and « factures de particuliers, seulement depuis une
  // mise en demeure prouvée » whatever was claimed.
  const all = new Map([...labels, ["legal_interest", "Intérêts au taux légal"], ["procedure_cost", "Frais de procédure"]]);
  const head = "Avant la date de reprise (dossiers repris pendant que ce choix est en vigueur) : ";
  const other = "pour toute autre créance, dont les prêts, seuls les montants déclarés par le cédant.";
  const rule = "Intérêts et pénalités portent sur le principal à la date de reprise ; un accessoire déjà facturé par le cédant n'est pas recalculé.";
  const sellerOnly = `${head}seuls les montants déclarés par le cédant.`;
  const business = (names: string) => `pour les factures professionnelles, ${names}, depuis leur point de départ légal`;
  const consumer = "pour les factures de particuliers, intérêts au taux légal, seulement depuis une mise en demeure prouvée";
  const both = "pénalités de retard, indemnité forfaitaire pour frais de recouvrement";
  it.each([
    { case: "(a) legal interest only", claimed: ["legal_interest"], before: `${head}${consumer} ; ${other} ${rule}` },
    { case: "(b) the penalties and the €40", claimed: ["late_penalty", "b2b_flat_indemnity"], before: `${head}${business(both)} ; ${other} ${rule}` },
    { case: "the penalties only", claimed: ["late_penalty"], before: `${head}${business("pénalités de retard")} ; ${other} ${rule}` },
    {
      case: "the €40 only",
      claimed: ["b2b_flat_indemnity"],
      before: `${head}${business("indemnité forfaitaire pour frais de recouvrement")} ; ${other} ${rule}`,
    },
    { case: "(c) procedure costs only, which no pack computes", claimed: ["procedure_cost"], before: sellerOnly },
    {
      case: "all of them",
      claimed: ["procedure_cost", "b2b_flat_indemnity", "legal_interest", "late_penalty"],
      before: `${head}${business(both)} ; ${consumer} ; ${other} ${rule}`,
    },
  ])("says before the cut-off only what each kind of invoice's pack computes of what is claimed: $case", (c) => {
    expect(policyInWords(policy({ pre_cutoff: "from_legal_start", claimed_components: c.claimed }), all).at(-1)).toBe(c.before);
    // the version starting the calculation at our start says none of it, whatever it claims
    expect(policyInWords(policy({ claimed_components: c.claimed }), all).at(-1)).toBe(sellerOnly);
  });

  // M3b-2 review round 13 (new:client-page-waiver-keeping-a-component-mutant-survives, mutant M15): a waiver from origin that
  // keeps components from their legal start leaves their days before our start, and removes the others' only
  it.each([
    {
      case: "legal interest waived, the penalties and the €40 kept",
      kept: ["late_penalty", "b2b_flat_indemnity"],
      waived: "Intérêts au taux légal",
      before: `${head}${business(both)} ; ${other} ${rule}`,
    },
    {
      case: "the €40 waived",
      kept: ["legal_interest", "late_penalty"],
      waived: "Indemnité forfaitaire pour frais de recouvrement",
      before: `${head}${business("pénalités de retard")} ; ${consumer} ; ${other} ${rule}`,
    },
    {
      case: "the penalties and the €40 waived",
      kept: ["legal_interest"],
      waived: "Pénalités de retard, Indemnité forfaitaire pour frais de recouvrement",
      before: `${head}${consumer} ; ${other} ${rule}`,
    },
  ])("says the days before the cut-off a waiver from origin leaves: $case", (c) => {
    const rows = [
      policy({ id: "a", version: 1, claimed_components: ["legal_interest", "late_penalty", "b2b_flat_indemnity"], pre_cutoff: "from_legal_start" }),
      policy({ id: "b", version: 2, claimed_components: c.kept, pre_cutoff: "from_legal_start", waiver_scope: "from_origin", mandate_clause_ref: "art. 4.9" }),
    ];
    const { current } = policyState(mandateVersions(rows, "m1"), "2026-12-20");
    const lines = policyInWords(current as NonNullable<typeof current>, all);
    expect(lines.slice(2)).toEqual([`Non réclamés depuis l'origine (renonciation, art. 4.9) : ${c.waived}.`, c.before]);
  });

  // the reason of a waiver of the days before our start is said whatever the version claims, a component no pack computes
  // included (review round 13, new:client-page-day-waiver-reason-none-computed-mutant-survives, mutant V4)
  it.each([
    { case: "procedure costs, which no pack computes", claimed: ["procedure_cost"] },
    { case: "the penalties", claimed: ["late_penalty"] },
  ])("names the waiver from origin that removed the days before the cut-off: $case", ({ claimed }) => {
    const rows = [
      policy({ id: "a", version: 1, claimed_components: claimed, pre_cutoff: "from_legal_start" }),
      policy({ id: "b", version: 2, claimed_components: claimed, waiver_scope: "from_origin", mandate_clause_ref: "art. 4.9" }),
    ];
    const { current } = policyState(mandateVersions(rows, "m1"), "2026-12-20");
    const lines = policyInWords(current as NonNullable<typeof current>, all);
    expect(lines.slice(2)).toEqual([`${head}seuls les montants déclarés par le cédant (renonciation depuis l'origine, art. 4.9).`]);
  });

  // M3b-1 follow-up verification, third round: two waivers from origin that removed the same thing are both cited, on the
  // components' line and on the days' (no test checked the clauses of a line with two)
  it("names every waiver from origin that removed a component, or the days before the cut-off", () => {
    const rows = [
      policy({ id: "a", version: 1, claimed_components: ["legal_interest", "late_penalty", "b2b_flat_indemnity"], pre_cutoff: "from_legal_start" }),
      policy({ id: "b", version: 2, claimed_components: ["legal_interest", "late_penalty"], waiver_scope: "from_origin", mandate_clause_ref: "art. 4.8" }),
      policy({ id: "c", version: 3, claimed_components: ["late_penalty"], waiver_scope: "from_origin", mandate_clause_ref: "art. 4.9" }),
    ];
    const { current } = policyState(mandateVersions(rows, "m1"), "2026-12-20");
    const lines = policyInWords(current as NonNullable<typeof current>, all);
    expect(lines.slice(2)).toEqual([
      "Non réclamés depuis l'origine (renonciation, art. 4.8, art. 4.9) : Intérêts au taux légal, Indemnité forfaitaire pour frais de recouvrement.",
      `${head}seuls les montants déclarés par le cédant (renonciation depuis l'origine, art. 4.8, art. 4.9).`,
    ]);
  });

  /** This page's lines for the rows of a case of before-start.fixture.json, « Non réclamés : » apart. */
  const mandateLines = (name: string): string[] => {
    const rows = beforeStartCases
      .find((x) => x.case === name)
      ?.rows.map((r) =>
        policy({
          ...r,
          id: `${r.scope}-${r.version}`,
          portfolio_id: r.scope === "mandate" ? null : "p",
          account_id: r.scope === "account" ? "a" : null,
        }),
      );
    const { current } = policyState(mandateVersions(rows ?? [], "m1"), "2026-05-04");
    return policyInWords(current as NonNullable<typeof current>, all).filter((x) => !x.startsWith("Non réclamés :"));
  };

  // the same on the consumers' component, on the rows of before-start.fixture.json's three consumer cases with two waivers
  // (their file's card: calc-cards-before-start.test.ts): this page reads the mandate's versions only, so a portfolio's
  // waiver, which lowers its own files, leaves the mandate's line as it is
  it.each([
    {
      case: "a-consumers-invoice-two-waivers-remove-legal-interest",
      lines: [
        "Accessoires réclamés selon le mandat, art. 4.2 : Pénalités de retard.",
        "Non réclamés depuis l'origine (renonciation, art. 8, art. 9) : Intérêts au taux légal, Indemnité forfaitaire pour frais de recouvrement.",
        `${head}${business("pénalités de retard")} ; ${other} ${rule}`,
      ],
    },
    {
      case: "a-consumers-invoice-the-portfolios-waiver-after-the-files-version",
      lines: [
        "Accessoires réclamés selon le mandat, art. 4.2 : Intérêts au taux légal, Pénalités de retard.",
        "Non réclamés depuis l'origine (renonciation, art. 8) : Indemnité forfaitaire pour frais de recouvrement.",
        `${head}${business("pénalités de retard")} ; ${consumer} ; ${other} ${rule}`,
      ],
    },
    {
      case: "a-consumers-invoice-two-waivers-remove-all",
      lines: [
        "Aucun accessoire réclamé selon le mandat, art. 4.2 : principal et montants déclarés par le cédant seulement.",
        "Non réclamés depuis l'origine (renonciation, art. 8, art. 9) : Intérêts au taux légal, Pénalités de retard.",
        sellerOnly,
      ],
    },
  ])("cites every waiver from origin of the consumers' component: $case", (c) => {
    expect(mandateLines(c.case)).toEqual(c.lines);
  });

  // M3b-3: the same on the professional loan's components, on the rows of before-start.fixture.json's two loan cases with
  // waivers: every waiver that removed one is cited; before the cut-off a loan has the seller's figures only (its pack
  // counts nothing there: worker/tests/test_card_wiring.py), and the consumers' invoices the legal interest still claimed
  it.each([
    {
      case: "a-professional-loan-two-waivers-remove-its-late-interest",
      lines: [
        "Accessoires réclamés selon le mandat, art. 4.2 : contractual_interest, contractual_indemnity.",
        "Non réclamés depuis l'origine (renonciation, art. 8, art. 9) : late_interest, Intérêts au taux légal, capitalised_interest.",
        sellerOnly,
      ],
    },
    {
      case: "a-professional-loan-the-portfolios-waiver-after-the-files-version",
      lines: [
        "Accessoires réclamés selon le mandat, art. 4.2 : contractual_interest, late_interest.",
        "Non réclamés depuis l'origine (renonciation, art. 8) : Intérêts au taux légal, capitalised_interest, contractual_indemnity.",
        sellerOnly,
      ],
    },
    // M3b-4: a consumer instalment loan's, D312-16's indemnity among them, its pack counting nothing there either
    {
      case: "a-consumer-loan-two-waivers-remove-its-late-interest-and-indemnity",
      lines: [
        "Accessoires réclamés selon le mandat, art. 4.2 : contractual_interest.",
        "Non réclamés depuis l'origine (renonciation, art. 8, art. 9) : late_interest, statutory_indemnity.",
        sellerOnly,
      ],
    },
    {
      case: "a-consumer-loan-the-portfolios-waiver-after-the-files-version",
      lines: [
        "Accessoires réclamés selon le mandat, art. 4.2 : contractual_interest, late_interest.",
        "Non réclamés depuis l'origine (renonciation, art. 8) : statutory_indemnity.",
        sellerOnly,
      ],
    },
  ])("cites every waiver from origin of a loan's components: $case", (c) => {
    expect(mandateLines(c.case)).toEqual(c.lines);
  });

  it("cites every waiver from origin that removed a loan's days before the cut-off, and no other", () => {
    const loan = ["contractual_interest", "late_interest"];
    const rows = [
      policy({ id: "a", version: 1, claimed_components: loan, pre_cutoff: "from_legal_start" }),
      policy({ id: "b", version: 2, claimed_components: loan, waiver_scope: "from_origin", mandate_clause_ref: "art. 4.7" }),
      policy({
        id: "c",
        version: 3,
        claimed_components: ["contractual_interest"],
        pre_cutoff: "from_legal_start",
        waiver_scope: "from_origin",
        mandate_clause_ref: "art. 4.8",
      }),
      policy({ id: "d", version: 4, claimed_components: loan, waiver_scope: "from_origin", mandate_clause_ref: "art. 4.9" }),
    ];
    const { current } = policyState(mandateVersions(rows, "m1"), "2026-12-20");
    expect(policyInWords(current as NonNullable<typeof current>, all).slice(2)).toEqual([
      "Non réclamés depuis l'origine (renonciation, art. 4.8) : late_interest.",
      `${head}seuls les montants déclarés par le cédant (renonciation depuis l'origine, art. 4.7, art. 4.9).`,
    ]);
  });

  // review round 13: what the page says of each kind of invoice is what the dossier's card counts before the start of a
  // file of that kind taken over while the version is in force (card.ts beforeStart, held to the engine), with the
  // components the committed packs compute (pack-components.fixture.json, written from the packs by test_card_wiring):
  // each component alone, then 600 seeded chains of the mandate's versions and waivers from origin.
  it("says of each kind of invoice what its file's card counts before the start (review round 13)", () => {
    const packs = packComponents as Record<string, string[]>;
    const B2B = "b2b_invoice.commercial_b2b";
    const B2C = "b2c_invoice.consumer_b2c";
    // a third invoice pack would need its own words
    expect(Object.keys(packs).filter((code) => /^[a-z0-9]+_invoice\./.test(code)).sort()).toEqual([B2B, B2C]);
    const said = (words: string, code: string): string[] => {
      const kind =
        code === B2B
          ? /pour les factures professionnelles, (.*?), depuis leur point de départ légal/
          : /pour les factures de particuliers, (.*?), seulement depuis une mise en demeure prouvée/;
      return kind.exec(words)?.[1].split(", ") ?? [];
    };
    const seen: Record<string, number> = { [B2B]: 0, [B2C]: 0, both: 0, none: 0, waived: 0, days: 0 };
    const check = (rows: ClaimPolicy[], start: string, label: string) => {
      const { current } = policyState(mandateVersions(rows, "m1"), start);
      const words = current === null ? "" : (policyInWords(current, new Map()).at(-1) ?? "");
      const counted = [B2B, B2C].map((code) => {
        const b = beforeStart({
          code,
          limitation: [],
          components: packs[code],
          servicing_start: start,
          claim_policy: rows.map((r) => ({ ...r, scope: "mandate" })),
          pre_cutoff: { by_claim_policy: true, base: "cutoff_principal", skip_if_seller_included: true },
          seller_included: [],
        });
        expect(said(words, code).sort(), `${label} ${start} ${code}`).toEqual([...(b?.claimed ?? [])].sort());
        if ((b?.claimed.length ?? 0) > 0) seen[code] += 1;
        return b?.claimed.length ?? 0;
      });
      if (counted.every((n) => n > 0)) seen.both += 1;
      if (current !== null && counted.every((n) => n === 0)) {
        seen.none += 1;
        // « (renonciation depuis l'origine, …) » when a waiver removed the days themselves
        expect(words.includes("seuls les montants déclarés par le cédant") && !words.includes("pour les factures"), `${label} ${start}`).toBe(true);
      }
      if (counted.some((n) => n > 0) && (current?.waived.length ?? 0) > 0) seen.waived += 1;
      if (current?.waived_before_start) seen.days += 1;
    };
    for (const c of ENGINE_COMPONENTS) check([policy({ claimed_components: [c], pre_cutoff: "from_legal_start" })], "2026-12-01", c);
    let seed = 13;
    const rand = (n: number) => {
      seed = (Math.imul(seed, 1103515245) + 12345) & 0x7fffffff;
      return Math.floor((seed / 0x80000000) * n);
    };
    const comps = ["legal_interest", "late_penalty", "b2b_flat_indemnity", "procedure_cost"];
    const day = (offset: number) => new Date(Date.UTC(2026, 0, 1 + offset)).toISOString().slice(0, 10);
    for (let n = 0; n < 600; n += 1) {
      const rows: ClaimPolicy[] = [];
      const count = 1 + rand(4);
      for (let k = 1; k <= count; k += 1) {
        const waiver = k > 1 && rand(3) === 0;
        rows.push(
          policy({
            id: `p${k}`,
            version: k,
            effective_from: waiver ? rows.map((r) => r.effective_from).sort()[0] : day(rand(200)),
            claimed_components: comps.filter(() => rand(3) > 0),
            pre_cutoff: rand(4) > 0 ? "from_legal_start" : "from_servicing_start",
            waiver_scope: waiver ? "from_origin" : null,
            mandate_clause_ref: `art. ${k}`,
          }),
        );
      }
      for (let d = 0; d <= 210; d += 30) check(rows, day(d), JSON.stringify(rows));
    }
    expect(Math.min(...Object.values(seen)), JSON.stringify(seen)).toBeGreaterThan(50);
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
    // M3b-2 review round 8: as it applies (no waiver here: nothing removed), every scheduled version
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

  // review round 12 (found while fixing the dossier's « Avant la date de reprise »): nothing claimed, nothing is computed
  // before the cut-off either, though the version, or the waiver from origin that removed every component, says
  // « from_legal_start » (40cd488: « factures professionnelles, calculés depuis leur point de départ légal, […] »)
  it("never says accessories are computed before the cut-off when none is claimed (review round 12)", () => {
    const before = "Avant la date de reprise (dossiers repris pendant que ce choix est en vigueur) : seuls les montants déclarés par le cédant.";
    expect(policyInWords(policy({ claimed_components: [], pre_cutoff: "from_legal_start" }), labels).at(-1)).toBe(before);
    const rows = [
      policy({ id: "a", version: 1, effective_from: "2026-01-01", claimed_components: ["late_penalty"], pre_cutoff: "from_legal_start" }),
      policy({
        id: "b",
        version: 2,
        effective_from: "2026-01-01",
        claimed_components: [],
        pre_cutoff: "from_legal_start",
        waiver_scope: "from_origin",
        mandate_clause_ref: "art. 4.9",
      }),
    ];
    const { current } = policyState(mandateVersions(rows, "m1"), "2026-06-01");
    expect(policyInWords(current as NonNullable<typeof current>, labels)).toEqual([
      "Aucun accessoire réclamé selon le mandat, art. 4.2 : principal et montants déclarés par le cédant seulement.",
      "Non réclamés depuis l'origine (renonciation, art. 4.9) : Pénalités de retard.",
      before,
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
