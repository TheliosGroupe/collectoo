import { describe, expect, it } from "vitest";
import { CHECK_LABEL, checkLabel, checkSubjectLink } from "./payments/debits";
import {
  RATE_INDEX_LABEL,
  type RateRow,
  correctionLine,
  formatRateMicro,
  missingBanner,
  nextSemester,
  otherObservations,
  parisToday,
  semesterLabel,
  semesterOf,
  semesterStart,
  semesterTable,
} from "./rates";

function row(over: Partial<RateRow> & Pick<RateRow, "rate_index" | "valid_from" | "rate">): RateRow {
  const observation = over.rate_index === "ecb_mro";
  const [y, m] = over.valid_from.split("-").map(Number);
  const to = observation
    ? `${over.valid_from.slice(0, 8)}02`
    : m === 1
      ? `${y}-07-01`
      : `${y + 1}-01-01`;
  return {
    id: `${over.rate_index}-${over.valid_from}-${over.revision ?? 1}`,
    valid_to: to,
    revision: 1,
    source_title: "Arrêté",
    source_url: "https://librejustice.fr/norm/fr/x",
    source_article: "1",
    source_reference: null,
    source_published_on: null,
    source_quote: "Pour le premier semestre …",
    corrigendum_title: null,
    corrigendum_url: null,
    corrigendum_reference: null,
    corrigendum_published_on: null,
    corrigendum_quote: null,
    note: null,
    read_on: "2026-11-29",
    supersedes_id: null,
    reason: null,
    recorded_at: "2026-12-05T09:00:00+00:00",
    ...over,
  };
}

describe("rates: numbers and semesters", () => {
  it("formats integer micro-percent text, never through a float", () => {
    expect(formatRateMicro("6840000")).toBe("6,84 %");
    expect(formatRateMicro("0")).toBe("0,00 %");
    expect(formatRateMicro("930000")).toBe("0,93 %");
    expect(formatRateMicro("10000000")).toBe("10,00 %");
    expect(formatRateMicro("4061250")).toBe("4,06125 %");
    expect(() => formatRateMicro("6.84")).toThrow();
  });
  it("names semesters in French", () => {
    expect(semesterOf("2026-11-30")).toBe("2026-H2");
    expect(semesterOf("2027-06-30")).toBe("2027-H1");
    expect(semesterLabel("2027-H1")).toBe("1ᵉʳ semestre 2027");
    expect(semesterLabel("2026-H2")).toBe("2ᵉ semestre 2026");
    expect(semesterStart("2026-H2")).toBe("2026-07-01");
    expect(nextSemester("2026-H2")).toBe("2027-H1");
    expect(nextSemester("2027-H1")).toBe("2027-H2");
  });
  it("reads today in Paris", () => {
    expect(parisToday(new Date("2026-11-30T23:30:00Z"))).toBe("2026-12-01");
    expect(parisToday(new Date("2026-06-30T21:59:00Z"))).toBe("2026-06-30");
  });
  it("labels the three indices", () => {
    expect(RATE_INDEX_LABEL).toEqual({
      legal_rate_consumer_creditor:
        "Taux de l'intérêt légal — créancier personne physique n'agissant pas pour des besoins professionnels",
      legal_rate_other: "Taux de l'intérêt légal — autres cas",
      ecb_mro: "Taux de la BCE (opérations principales de refinancement)",
    });
  });
});

describe("rates: the per-index table", () => {
  const legal = [
    row({ rate_index: "legal_rate_other", valid_from: "2025-07-01", rate: "2760000" }),
    row({ rate_index: "legal_rate_other", valid_from: "2026-07-01", rate: "2750000" }),
    row({ rate_index: "legal_rate_other", valid_from: "2026-01-01", rate: "2620000" }),
  ];
  it("lists every semester from the first loaded through today's, latest first", () => {
    const t = semesterTable("legal_rate_other", legal, "2026-11-30", []);
    expect(t.map((s) => [s.semester, s.status, s.row?.rate])).toEqual([
      ["2026-H2", "loaded", "2750000"],
      ["2026-H1", "loaded", "2620000"],
      ["2025-H2", "loaded", "2760000"],
    ]);
  });
  it("shows a gap and the next semester as « Non chargé », never filled", () => {
    const gap = legal.filter((r) => r.valid_from !== "2026-01-01");
    const t = semesterTable("legal_rate_other", gap, "2026-12-01", [
      { rate_index: "legal_rate_other", semester: "2027-H1", first_day: "2027-01-01", p0: false },
    ]);
    expect(t.map((s) => [s.semester, s.status])).toEqual([
      ["2027-H1", "missing"],
      ["2026-H2", "loaded"],
      ["2026-H1", "missing"],
      ["2025-H2", "loaded"],
    ]);
    expect(t[0].row).toBeUndefined();
  });
  it("shows today's semester as missing once it has begun without a row", () => {
    const t = semesterTable("legal_rate_other", legal, "2027-01-02", []);
    expect(t[0]).toMatchObject({ semester: "2027-H1", status: "missing" });
  });
  it("shows the current row of a corrected value, with its history", () => {
    const first = row({ rate_index: "legal_rate_other", valid_from: "2026-07-01", rate: "2750000" });
    const fixed = row({
      rate_index: "legal_rate_other",
      valid_from: "2026-07-01",
      rate: "2770000",
      revision: 2,
      supersedes_id: first.id,
      reason: "Correction",
    });
    const t = semesterTable("legal_rate_other", [first, fixed], "2026-11-30", []);
    expect(t).toHaveLength(1);
    expect(t[0].row?.rate).toBe("2770000");
    expect(t[0].history.map((h) => h.row.rate)).toEqual(["2750000"]);
    expect(t[0].history.map(correctionLine)).toEqual(["Révision 1 (2,75 %) corrigée par la révision 2 — motif : Correction"]);
  });
  it("names, on each history line, the reason of the row that corrected it (review CDU-2)", () => {
    const r1 = row({ rate_index: "legal_rate_other", valid_from: "2026-07-01", rate: "2750000" });
    const r2 = row({
      rate_index: "legal_rate_other",
      valid_from: "2026-07-01",
      rate: "2770000",
      revision: 2,
      supersedes_id: r1.id,
      reason: "Motif A",
    });
    const r3 = row({
      rate_index: "legal_rate_other",
      valid_from: "2026-07-01",
      rate: "2780000",
      revision: 3,
      supersedes_id: r2.id,
      reason: "Motif B",
    });
    const t = semesterTable("legal_rate_other", [r3, r1, r2], "2026-11-30", []);
    expect(t[0].row?.rate).toBe("2780000");
    expect(t[0].history.map(correctionLine)).toEqual([
      "Révision 2 (2,77 %) corrigée par la révision 3 — motif : Motif B",
      "Révision 1 (2,75 %) corrigée par la révision 2 — motif : Motif A",
    ]);
  });
  it("reads the ECB index at 1 January and 1 July only; the other notices apart", () => {
    const ecb = [
      row({ rate_index: "ecb_mro", valid_from: "2026-07-01", rate: "2400000" }),
      row({ rate_index: "ecb_mro", valid_from: "2026-10-01", rate: "2650000" }),
      row({ rate_index: "ecb_mro", valid_from: "2026-01-01", rate: "2150000" }),
    ];
    const t = semesterTable("ecb_mro", ecb, "2026-11-30", []);
    expect(t.map((s) => [s.semester, s.row?.rate])).toEqual([
      ["2026-H2", "2400000"],
      ["2026-H1", "2150000"],
    ]);
    expect(otherObservations(ecb).map((r) => r.valid_from)).toEqual(["2026-10-01"]);
  });
  it("is empty for an index with no row", () => {
    expect(semesterTable("ecb_mro", legal, "2026-11-30", [])).toEqual([]);
  });
});

describe("rates: the banner", () => {
  it("says nothing when nothing is missing", () => {
    expect(missingBanner([])).toBeNull();
  });
  it("warns from 1 December for the next semester", () => {
    const b = missingBanner([
      { rate_index: "legal_rate_other", semester: "2027-H1", first_day: "2027-01-01", p0: false },
      { rate_index: "ecb_mro", semester: "2027-H1", first_day: "2027-01-01", p0: false },
    ]);
    expect(b?.priority).toBe(false);
    expect(b?.text).toContain(
      `Pas encore chargés pour le 1ᵉʳ semestre 2027 : ${RATE_INDEX_LABEL.legal_rate_other} ; ${RATE_INDEX_LABEL.ecb_mro}.`,
    );
  });
  it("names the one index missing, not the whole semester (review CDU-4)", () => {
    const b = missingBanner([{ rate_index: "ecb_mro", semester: "2027-H1", first_day: "2027-01-01", p0: true }]);
    expect(b?.priority).toBe(true);
    expect(b?.text).toBe(
      `Prioritaire : non chargé pour le 1ᵉʳ semestre 2027 : ${RATE_INDEX_LABEL.ecb_mro}. Les intérêts qui en dépendent ne peuvent pas être calculés au-delà du dernier jour connu tant que la valeur publiée n'est pas chargée.`,
    );
    expect(b?.text).not.toContain("aucun taux");
  });
  it("is a priority once the semester has begun", () => {
    const b = missingBanner([
      { rate_index: "legal_rate_other", semester: "2027-H1", first_day: "2027-01-01", p0: true },
      { rate_index: "legal_rate_other", semester: "2027-H2", first_day: "2027-07-01", p0: false },
    ]);
    expect(b?.priority).toBe(true);
    expect(b?.text).toMatch(/^Prioritaire/);
    expect(b?.text).toContain(`Prioritaire : non chargé pour le 1ᵉʳ semestre 2027 : ${RATE_INDEX_LABEL.legal_rate_other}.`);
    expect(b?.text).toContain(`Non chargé pour le 2ᵉ semestre 2027 : ${RATE_INDEX_LABEL.legal_rate_other}.`);
  });
});

describe("rates: the alert on « Contrôles »", () => {
  it("has a label, worded from its details, P0 marked « prioritaire »", () => {
    expect(CHECK_LABEL.rate_next_semester_missing.label).toBeTruthy();
    const warn = checkLabel("rate_next_semester_missing", {
      details: { index: "legal_rate_other", semester: "2027-H1", first_day: "2027-01-01", p0: false },
    });
    expect(warn.label).toBe("Taux du 1ᵉʳ semestre 2027 non chargé");
    expect(warn.help).toContain(RATE_INDEX_LABEL.legal_rate_other);
    expect(warn.help).toContain("01/01/2027");
    const p0 = checkLabel("rate_next_semester_missing", {
      details: { index: "ecb_mro", semester: "2027-H1", first_day: "2027-01-01", p0: true },
    });
    expect(p0.label).toBe("Taux du 1ᵉʳ semestre 2027 non chargé (prioritaire)");
    expect(p0.help).toContain(RATE_INDEX_LABEL.ecb_mro);
  });
  it("leads to « Taux »", () => {
    expect(checkSubjectLink({ code: "rate_next_semester_missing", subject_type: "servicer", subject_id: null })).toBe(
      "/backoffice/taux",
    );
  });
});
