/**
 * M3b-2 review round 9: the client's « Accessoires réclamés » rendered (renderToStaticMarkup), so what the page lists is
 * tested on the page itself, not only in accessories.ts: every version that will be in force, each on its own « À partir
 * du » block in the order they take over (new:client-accessories-upcoming-list-untested, mutant MW1: the blocks cut to
 * the first), never a version cancelled by one recorded from its day (new:scheduled-version-cancelled-same-day-still-listed),
 * and each removal a waiver from origin made with its own clauses (new:waiver-clause-refs-mix-components-and-days-before-start).
 * On the M3b-1 follow-up: what an admin reads and submits in the form — the choice before our start, each option's value
 * with its words, and its help.
 */
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { ClaimPolicy } from "@/lib/calc/accessories";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ refresh: () => undefined, push: () => undefined, replace: () => undefined }),
  usePathname: () => "/",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("../../actions", () => ({ setClaimPolicy: vi.fn(), recordCreditorTerms: vi.fn() }));

const { MandateAccessories } = await import("./accessories-section");

const labels = new Map([
  ["legal_interest", "Intérêts au taux légal"],
  ["late_penalty", "Pénalités de retard"],
  ["b2b_flat_indemnity", "Indemnité forfaitaire pour frais de recouvrement"],
]);

const row = (version: number, effective_from: string, claimed: string[], clause: string, over: Partial<ClaimPolicy> = {}): ClaimPolicy => ({
  id: `p${version}`,
  mandate_id: "m1",
  portfolio_id: null,
  account_id: null,
  claim_item_id: null,
  version,
  effective_from,
  claimed_components: claimed,
  pre_cutoff: "from_servicing_start",
  waiver_scope: null,
  mandate_clause_ref: clause,
  recorded_at: "2026-12-01T10:00:00Z",
  ...over,
});

const render = (policies: ClaimPolicy[], today: string) =>
  renderToStaticMarkup(
    createElement(MandateAccessories, {
      mandateId: "m1",
      clientId: "c1",
      policies,
      labels,
      mandateDocs: [],
      isAdmin: false,
      today,
      firstStart: "2026-12-21",
    }),
  );

const decode = (html: string) =>
  html
    .replace(/<[^>]+>/g, "")
    .replace(/&#x27;/g, "'")
    .replace(/&quot;/g, '"')
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&amp;/g, "&");

/** Each « À partir du » block: its heading and its lines. */
function nextBlocks(html: string): string[][] {
  return [...html.matchAll(/<div data-testid="accessories-next"[^>]*>(.*?)<\/div>/g)].map((m) => [
    decode(/<p[^>]*>(.*?)<\/p>/.exec(m[1])?.[1] ?? ""),
    ...[...m[1].matchAll(/<li[^>]*>(.*?)<\/li>/g)].map((x) => decode(x[1])),
  ]);
}

/** The lines of the version in force. */
function current(html: string): string[] {
  const m = /<ul[^>]*data-testid="accessories-current"[^>]*>(.*?)<\/ul>/.exec(html);
  return m ? [...m[1].matchAll(/<li[^>]*>(.*?)<\/li>/g)].map((x) => decode(x[1])) : [];
}

const NOT = "Non réclamés : contractual_interest, late_interest";
const BEFORE = "Avant la date de reprise (dossiers repris pendant que ce choix est en vigueur) : seuls les montants déclarés par le cédant.";

describe("« Accessoires réclamés » rendered (review round 9)", () => {
  it("lists every version scheduled after today, each in its own block, in the order they take over (mutant MW1)", () => {
    const html = render(
      [row(3, "2027-06-01", ["legal_interest"], "art. 4.4"), row(2, "2027-03-01", [], "art. 4.3"), row(1, "2026-01-01", ["late_penalty"], "art. 4.2")],
      "2026-12-20",
    );
    expect(current(html)[0]).toBe("Accessoires réclamés selon le mandat, art. 4.2 : Pénalités de retard.");
    const blocks = nextBlocks(html);
    expect(blocks.map((b) => b.slice(0, 2))).toEqual([
      ["À partir du 01/03/2027 :", "Aucun accessoire réclamé selon le mandat, art. 4.3 : principal et montants déclarés par le cédant seulement."],
      ["À partir du 01/06/2027 :", "Accessoires réclamés selon le mandat, art. 4.4 : Intérêts au taux légal."],
    ]);
  });

  it("never lists a scheduled version cancelled by one recorded from its day", () => {
    const html = render(
      [row(3, "2027-03-01", [], "art. 4.4"), row(2, "2027-03-01", ["legal_interest"], "art. 4.3"), row(1, "2026-01-01", ["late_penalty"], "art. 4.2")],
      "2026-12-20",
    );
    expect(nextBlocks(html)).toEqual([
      [
        "À partir du 01/03/2027 :",
        "Aucun accessoire réclamé selon le mandat, art. 4.4 : principal et montants déclarés par le cédant seulement.",
        BEFORE,
      ],
    ]);
  });

  it("names for each removal only the waivers from origin that made it", () => {
    const both = ["legal_interest", "late_penalty"];
    const html = render(
      [
        row(3, "2026-01-01", ["legal_interest"], "art. 9", { waiver_scope: "from_origin", pre_cutoff: "from_legal_start" }),
        row(2, "2026-01-01", both, "art. 8", { waiver_scope: "from_origin" }),
        row(1, "2026-01-01", both, "art. 4.2", { pre_cutoff: "from_legal_start" }),
      ],
      "2026-06-01",
    );
    const lines = current(html);
    expect(lines[1].startsWith(NOT)).toBe(true);
    expect([lines[0], ...lines.slice(2)]).toEqual([
      "Accessoires réclamés selon le mandat, art. 4.2 : Intérêts au taux légal.",
      "Non réclamés depuis l'origine (renonciation, art. 9) : Pénalités de retard.",
      "Avant la date de reprise (dossiers repris pendant que ce choix est en vigueur) : seuls les montants déclarés par le cédant (renonciation depuis l'origine, art. 8).",
    ]);
    expect(nextBlocks(html)).toEqual([]);
  });

  // M3b-1 follow-up verification, fourth round: the version in force and the one to come each cite every waiver that
  // removed a component, and every one that removed the days before our start (no line of this page as rendered cited two);
  // fifth round: each its own, a waiver recorded before the version to come reaching only the one in force
  it("cites every waiver from origin that made each removal, on the version in force and on the one to come", () => {
    const all = ["legal_interest", "late_penalty", "b2b_flat_indemnity"];
    const waiver = (version: number, claimed: string[], clause: string, pre_cutoff: string) =>
      row(version, "2026-01-01", claimed, clause, { waiver_scope: "from_origin", pre_cutoff });
    const html = render(
      [
        waiver(6, all, "art. 10", "from_servicing_start"),
        waiver(5, ["late_penalty", "b2b_flat_indemnity"], "art. 9", "from_servicing_start"),
        waiver(4, ["legal_interest", "late_penalty"], "art. 8", "from_legal_start"),
        row(3, "2027-03-01", all, "art. 5", { pre_cutoff: "from_legal_start" }),
        waiver(2, ["legal_interest", "late_penalty"], "art. 7", "from_servicing_start"), // recorded before version 3
        row(1, "2026-01-01", all, "art. 4.2", { pre_cutoff: "from_legal_start" }),
      ],
      "2026-12-20",
    );
    const removed = (components: string, days: string) => [
      `Non réclamés depuis l'origine (renonciation, ${components}) : Intérêts au taux légal, Indemnité forfaitaire pour frais de recouvrement.`,
      `Avant la date de reprise (dossiers repris pendant que ce choix est en vigueur) : seuls les montants déclarés par le cédant (renonciation depuis l'origine, ${days}).`,
    ];
    expect([current(html)[0], ...current(html).slice(2)]).toEqual([
      "Accessoires réclamés selon le mandat, art. 4.2 : Pénalités de retard.",
      ...removed("art. 7, art. 8, art. 9", "art. 7, art. 9, art. 10"),
    ]);
    expect(nextBlocks(html).map((b) => [...b.slice(0, 2), ...b.slice(3)])).toEqual([
      [
        "À partir du 01/03/2027 :",
        "Accessoires réclamés selon le mandat, art. 5 : Pénalités de retard.",
        ...removed("art. 8, art. 9", "art. 9, art. 10"),
      ],
    ]);
  });

  // fifth round (new:clauses-of-the-two-kinds-of-removal-can-be-mixed-untested): four versions that waivers from origin
  // lower differently, of their components and of the days before our start; sixth round
  // (new:client-page-pre-cutoff-of-another-version-untested): only the last one claims those days once they apply
  it("says of each version to come what it says of it once in force, never what the waivers did to another one", () => {
    const all = ["legal_interest", "late_penalty", "b2b_flat_indemnity"];
    const legal = { pre_cutoff: "from_legal_start" };
    const waiver = (version: number, claimed: string[], over: Partial<ClaimPolicy> = {}) =>
      row(version, "2026-01-01", claimed, `art. ${version}`, { waiver_scope: "from_origin", ...over });
    const rows = [
      waiver(8, ["late_penalty", "b2b_flat_indemnity"], legal),
      row(7, "2027-09-01", ["late_penalty"], "art. 7", legal),
      waiver(6, all),
      row(5, "2027-06-01", all, "art. 5", legal),
      waiver(4, ["late_penalty", "b2b_flat_indemnity"], legal),
      row(3, "2027-03-01", all, "art. 3"),
      waiver(2, ["legal_interest", "late_penalty"]),
      row(1, "2026-01-01", ["late_penalty", "b2b_flat_indemnity"], "art. 1", legal), // never claimed what 4 and 8 remove
    ];
    const days = ["2026-12-20", "2027-03-01", "2027-06-01", "2027-09-01"];
    const inForce = days.map((day) => current(render(rows, day)));
    const waived = (lines: string[]) => lines.filter((l) => l.includes("renonciation")).map((l) => /\(renonciation.*?\)/.exec(l)?.[0]);
    expect(inForce.map(waived)).toEqual([
      ["(renonciation, art. 2)", "(renonciation depuis l'origine, art. 2, art. 6)"],
      ["(renonciation, art. 4, art. 8)"],
      ["(renonciation, art. 8)", "(renonciation depuis l'origine, art. 6)"],
      [],
    ]);
    days.forEach((day, i) => expect(nextBlocks(render(rows, day)).map((b) => b.slice(1)), day).toEqual(inForce.slice(i + 1)));
  });

  // the follow-up's sixth round on this slice's own row: a consumer's invoice counts legal interest before our start, a
  // business one the penalties, so two versions that both claim those days may differ on the kinds of invoice they name
  it("says of each version, in force or to come, the kinds of invoice its own days before our start count for", () => {
    const legal = { pre_cutoff: "from_legal_start" };
    const rows = [
      row(4, "2027-09-01", ["legal_interest", "late_penalty"], "art. 4", legal),
      row(3, "2027-06-01", ["legal_interest", "late_penalty"], "art. 3"),
      row(2, "2027-03-01", ["late_penalty"], "art. 2", legal),
      row(1, "2026-01-01", ["legal_interest"], "art. 1", legal),
    ];
    const head = "Avant la date de reprise (dossiers repris pendant que ce choix est en vigueur) : ";
    const consumers = "pour les factures de particuliers, intérêts au taux légal, seulement depuis une mise en demeure prouvée ; ";
    const business = "pour les factures professionnelles, pénalités de retard, depuis leur point de départ légal ; ";
    const rest =
      "pour toute autre créance, dont les prêts, seuls les montants déclarés par le cédant. Intérêts et pénalités portent sur le principal à la date de reprise ; un accessoire déjà facturé par le cédant n'est pas recalculé.";
    const days = [head + consumers + rest, head + business + rest, BEFORE, head + business + consumers + rest];
    ["2026-12-20", "2027-03-01", "2027-06-01", "2027-09-01"].forEach((day, i) => {
      const html = render(rows, day);
      expect([current(html), ...nextBlocks(html)].map((lines) => lines.at(-1)), day).toEqual(days.slice(i));
    });
  });

  // review round 10 (new:conditions-pre-start-words-not-from-the-version-at-start): the engine reads a file's days before
  // its servicing start from the version in force AT that start, so a version's « avant la date de reprise » choice
  // concerns the files taken over while it is in force, on the page's lines (BEFORE above) and in the form (below)
  it("says the choice before the cut-off concerns the files taken over while it is in force (review round 10)", () => {
    const html = render([row(1, "2026-01-01", ["late_penalty"], "art. 4.2", { pre_cutoff: "from_legal_start" })], "2026-12-20");
    expect(current(html).at(-1)).toMatch(
      /^Avant la date de reprise \(dossiers repris pendant que ce choix est en vigueur\) : pour les factures professionnelles, pénalités de retard, depuis leur point de départ légal ; pour toute autre créance,/,
    );
  });
});

const HELP =
  "Avec « Oui », s'ils sont réclamés : pour les factures professionnelles, pénalités de retard, indemnité forfaitaire pour frais de recouvrement, depuis leur point de départ légal ; pour les factures de particuliers, intérêts au taux légal, seulement depuis une mise en demeure prouvée ; pour toute autre créance, dont les prêts, seuls les montants déclarés par le cédant. Intérêts et pénalités portent sur le principal à la date de reprise ; un accessoire déjà facturé par le cédant n'est pas recalculé.";

describe("« Accessoires réclamés » rendered: the choice before our start", () => {
  // the option said « Oui : factures professionnelles depuis le point de départ légal […] ; factures de particuliers
  // depuis une mise en demeure prouvée » before the accessories are chosen, whatever they are; it now says it concerns
  // the claimed ones the file's pack computes, and its help names them by kind of invoice (policyInWords' own words),
  // the same whatever version is in force: the form replaces it
  it.each([
    { case: "no version yet", policies: [] },
    { case: "a version claiming what no pack computes", policies: [row(1, "2026-01-01", ["procedure_cost"], "art. 4.2")] },
    {
      case: "a version claiming the penalties from their legal start, another to come",
      policies: [
        row(2, "2027-03-01", [], "art. 4.3"),
        row(1, "2026-01-01", ["late_penalty"], "art. 4.2", { pre_cutoff: "from_legal_start" }),
      ],
    },
  ])("says which accessories « Oui » concerns, by kind of invoice, and submits what each option says: $case", ({ policies }) => {
    const html = renderToStaticMarkup(
      createElement(MandateAccessories, {
        mandateId: "m1",
        clientId: "c1",
        policies,
        labels,
        mandateDocs: [{ id: "d1", file_name: "Mandat.pdf" }],
        isAdmin: true,
        today: "2026-12-20",
        firstStart: "2026-12-21",
      }),
    );
    // the choice concerns the files taken over while it is in force (the version at their start decides; card.ts)
    expect(/<label[^>]*>([^<]*)<select name="pre_cutoff"/.exec(html)?.[1]).toBe(
      "Calcul avant la date de reprise des dossiers repris pendant que ce choix est en vigueur",
    );
    const select = /<select name="pre_cutoff"([^>]*)>(.*?)<\/select>/.exec(html);
    const options = [...(select?.[2] ?? "").matchAll(/<option value="([^"]*)"([^>]*)>(.*?)<\/option>/g)];
    // each option's value with its words, « Non » selected: public.set_claim_policy reads the value
    expect(options.map((m) => [m[1], m[2].includes("selected"), decode(m[3])])).toEqual([
      ["from_servicing_start", true, "Non : seuls les montants déclarés par le cédant"],
      ["from_legal_start", false, "Oui : les accessoires réclamés que le barème du dossier calcule"],
    ]);
    const help = /aria-describedby="([^"]*)"/.exec(select?.[1] ?? "")?.[1];
    expect(help).toBe("pre-cutoff-help-m1");
    expect(decode(new RegExp(`<p id="${help}"[^>]*>(.*?)</p>`).exec(html)?.[1] ?? "")).toBe(HELP);
  });
});
