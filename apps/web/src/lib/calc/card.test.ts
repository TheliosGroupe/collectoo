import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { creditorTermsInWords, type CreditorTerms } from "./accessories";
import {
  EVENT_KINDS,
  INTEREST_COMPONENTS,
  NOTE_CODES,
  type ClaimPolicyVersion,
  type FormPack,
  type LimitationLine,
  type Note,
  type Reason,
  type Summary,
  cardLines,
  claimPolicyInForce,
  contractTermsWords,
  eventDateLabel,
  eventDetailsFromForm,
  eventEffect,
  eventKindLabel,
  floorWords,
  headline,
  limitationEffect,
  multipleFloorWords,
  noteText,
  packNotice,
  reasonText,
  statusChip,
  summaryRows,
} from "./card";

import packLimitation from "./pack-limitation.fixture.json";
import summaryRows_ from "./summary-rows.fixture.json";

/** The file's pack as public.account_calc_card gives it (the worker's DB test compares its `limitation` with this
 * fixture, `test_engine_summary_integration`). */
const LINES = packLimitation as Record<string, LimitationLine[]>;
const b2b: FormPack = { code: "b2b_invoice.commercial_b2b", limitation: LINES["b2b_invoice.commercial_b2b"] };
const b2c: FormPack = { code: "b2c_invoice.consumer_b2c", limitation: LINES["b2c_invoice.consumer_b2c"] };

function summary(over: Partial<Summary>): Summary {
  return {
    as_of: "2026-11-30",
    status: "ok",
    computable: true,
    final: false,
    pack_state: "to_validate",
    pack: { code: "b2b_invoice.commercial_b2b", effective_from: "2019-04-26", revision: 1 },
    principal_minor: "723122",
    interest_minor: "27336",
    indemnity_minor: "0",
    other_minor: "0",
    total_minor: "750458",
    ledger_principal_minor: "700000",
    ledger_interest_minor: "0",
    ledger_indemnity_minor: "0",
    ledger_other_minor: "0",
    ledger_total_minor: "700000",
    pending_minor: "50458",
    frozen_from: null,
    reasons: [],
    notes: [],
    computed_at: "2026-11-30T09:12:00Z",
    ...over,
  };
}

describe("« Solde et calcul »: never a figure to validate shown as owed", () => {
  it("heads a pack to validate as an indicative calculation, never « Solde dû »", () => {
    expect(headline(summary({}))).toBe("Calcul indicatif au 30/11/2026");
    expect(headline(summary({ final: true, pack_state: "active" }))).toBe("Solde dû au 30/11/2026");
    expect(packNotice(summary({}))).toBe(
      "Barème b2b_invoice.commercial_b2b du 26/04/2019 (r1) à valider : ces montants sont indicatifs et ne sont pas un solde dû.",
    );
    expect(packNotice(summary({ pack_state: "validated" }))).toBe(
      "Barème b2b_invoice.commercial_b2b du 26/04/2019 (r1) validé, pas encore activé pour le cabinet : ces montants sont indicatifs et ne sont pas un solde dû.",
    );
    // activated, but the file is not « à jour » (provisional): still not a balance owed
    expect(packNotice(summary({ pack_state: "active", status: "provisional" }))).toBe(
      "Barème b2b_invoice.commercial_b2b du 26/04/2019 (r1) activé, calcul non à jour : ces montants sont indicatifs et ne sont pas un solde dû.",
    );
    expect(packNotice(summary({ pack_state: null, pack: null }))).toBe("Aucun barème pour ce type de créance : rien n'est calculé.");
    expect(packNotice(summary({ final: true, pack_state: "active" }))).toBeNull();
  });

  it("formats integer cents as text, in fr-FR, beside the ledger's figure", () => {
    const rows = summaryRows(summary({}), "EUR");
    expect(rows[0]).toEqual({ label: "Principal", computed: "7 231,22 €", ledger: "7 000,00 €" });
    expect(rows[1]).toEqual({ label: "Intérêts et pénalités", computed: "273,36 €", ledger: "0,00 €" });
    expect(rows.at(-1)).toEqual({ label: "Total", computed: "7 504,58 €", ledger: "7 000,00 €" });
    // beyond 2^53 cents, still exact (BigInt from the text, never a JS number)
    const big = summaryRows(summary({ total_minor: "900719925474099312", principal_minor: "900719925474099312" }), "EUR");
    expect(big[0].computed).toBe("9 007 199 254 740 993,12 €");
  });

  it("shows no computed figure where nothing is computed", () => {
    const rows = summaryRows(summary({ computable: false, status: "blocked", total_minor: null, principal_minor: null }), "EUR");
    expect(rows[0]).toEqual({ label: "Principal", computed: "–", ledger: "7 000,00 €" });
  });

  it("words each status", () => {
    expect(statusChip(summary({}))).toEqual({ label: "Calcul à jour", tone: "ok" });
    expect(
      statusChip(
        summary({
          status: "provisional",
          reasons: [{ state: "provisional", reason: "rate_missing", since: "2027-01-01", detail: "ecb_mro 2027-H1" }],
        }),
      ),
    ).toEqual({ label: "Provisoire : taux BCE du 1ᵉʳ semestre 2027 non chargé", tone: "warn" });
    expect(
      statusChip(
        summary({
          status: "blocked",
          computable: false,
          reasons: [{ state: "blocked", reason: "input_missing", detail: "creditor_terms.penalty_clause" }],
        }),
      ),
    ).toEqual({ label: "À compléter : enregistrer la clause de pénalités des CGV du client", tone: "warn" });
    // an expected state, not a fault: no pack yet for the claim type (rent, loans)
    expect(
      statusChip(
        summary({
          status: "blocked",
          computable: false,
          reasons: [{ state: "blocked", reason: "pack_version_missing", detail: "rent.residential_lease" }],
        }),
      ),
    ).toEqual({ label: "Non calculé : pas encore de barème pour ce type de créance", tone: "neutral" });
    expect(
      statusChip(summary({ status: "blocked", computable: false, reasons: [{ state: "blocked", reason: "ledger_unsupported" }] })),
    ).toEqual({ label: "Bloqué : écriture comptable non prise en charge par le calcul", tone: "error" });
    expect(
      statusChip(
        summary({
          status: "hors_calcul",
          reasons: [{ state: "hors_calcul", reason: "judgment", since: "2026-03-12" }],
        }),
      ),
    ).toEqual({ label: "Hors calcul : jugement du 12/03/2026", tone: "neutral" });
  });

  it("names an item by its reference", () => {
    const refs = new Map([["i-1", "F-2026-118"]]);
    expect(reasonText({ state: "blocked", reason: "input_missing", item_id: "i-1", detail: "item.due_date" }, refs)).toBe(
      "échéance de la facture F-2026-118 inconnue",
    );
    expect(reasonText({ state: "blocked", reason: "legal_date_missing" }, refs)).toBe(
      "date légale à saisir (procédure collective ou surendettement)",
    );
    expect(reasonText({ state: "blocked", reason: "never_heard_of" }, refs)).toBe("never_heard_of");
    expect(reasonText({ state: "hors_calcul", reason: "public_body", since: "2026-04-15" }, refs)).toBe(
      "débiteur personne publique (intérêts moratoires de la commande publique)",
    );
    expect(reasonText({ state: "blocked", reason: "facts_refused", detail: "x" }, refs)).toBe("faits du dossier incohérents (à corriger)");
  });

  it("words the notes the page shows without blocking", () => {
    const refs = new Map([["i-1", "F-1"]]);
    expect(noteText({ code: "below_floor", item_id: "i-1", date: "2026-07-01", detail: "5.00 % < 8.25 %" }, refs)).toBe(
      "F-1 : taux des CGV 5,00 % inférieur au plancher légal du 2ᵈ semestre 2026 (8,25 %) : appliqué tel quel, à vérifier.",
    );
    expect(noteText({ code: "stopped", item_id: "i-1", date: "2026-06-01", detail: "collective_proceeding_opened" }, refs)).toBe(
      "F-1 : intérêts arrêtés le 01/06/2026 (procédure collective).",
    );
    expect(noteText({ code: "seller_included", item_id: "i-1", date: "2026-05-02" }, refs)).toBe(
      "F-1 : indemnité forfaitaire déjà facturée par le cédant : non réclamée une seconde fois.",
    );
    expect(noteText({ code: "charge_held", item_id: "i-1", date: "2026-05-02" }, refs)).toBe(
      "F-1 : indemnité forfaitaire suspendue tant que la facture est contestée.",
    );
    expect(
      noteText({ code: "barred", item_id: "i-1", component: "b2b_flat_indemnity", date: "2026-05-02", detail: "collective_proceeding_opened" }, refs),
    ).toBe("F-1 : indemnité forfaitaire non due : procédure collective ouverte au plus tard à l'échéance (C. com. L441-10 II).");
    expect(noteText({ code: "charge_in_stop", item_id: "i-1", component: "b2b_flat_indemnity", date: "2026-05-02" }, refs)).toBe(
      "F-1 : indemnité non comptée : procédure collective, surendettement ou délai de grâce en cours à sa date.",
    );
    expect(noteText({ code: "not_claimed", item_id: "i-1" }, refs)).toBe("F-1 : accessoire non réclamé selon le mandat.");
    expect(noteText({ code: "before_cutoff", item_id: "i-1" }, refs)).toBe("F-1 : avant la date de reprise : montants du cédant seulement.");
    expect(noteText({ code: "stopped", item_id: "i-1", date: "2026-06-01", detail: "collective_proceeding_opened,judgment" }, refs)).toBe(
      "F-1 : intérêts arrêtés le 01/06/2026 (procédure collective, jugement).",
    );
  });

  it("words a payment read at its value date, earlier than its booking (M3b-1 follow-up, B4; OQ-62)", () => {
    const refs = new Map<string, string>();
    expect(NOTE_CODES).toContain("payment_value_date");
    expect(noteText({ code: "payment_value_date", date: "2026-06-05", detail: "2026-06-15" }, refs)).toBe(
      "paiement comptabilisé le 15/06/2026, retenu au 05/06/2026, sa date de valeur étant antérieure : à vérifier (question ouverte OQ-62).",
    );
  });

  it("words every note the replay writes in French, never its code (LM-2)", () => {
    const refs = new Map([["i-1", "F-1"]]);
    for (const code of NOTE_CODES) {
      const text = noteText({ code, item_id: "i-1", date: "2026-05-02", detail: "x" }, refs);
      expect(text, code).not.toContain(code);
      expect(text.startsWith("F-1 : "), code).toBe(true);
    }
  });
});

describe("« Faits de calcul »", () => {
  it("labels each kind and its date", () => {
    expect(EVENT_KINDS).not.toContain("collective_proceeding_opened"); // comes with its hold
    expect(EVENT_KINDS).not.toContain("surendettement_admissible");
    expect(eventKindLabel("formal_notice")).toBe("Mise en demeure");
    expect(eventDateLabel("formal_notice")).toBe("Date de réception de la mise en demeure");
    expect(eventDateLabel("judgment")).toBe("Date du jugement");
    expect(eventDateLabel("judicial_delay")).toBe("Début du délai accordé par le juge");
  });

  it("reads the details of each kind from the form", () => {
    const form = (entries: Record<string, string>) => {
      const fd = new FormData();
      for (const [k, v] of Object.entries(entries)) fd.set(k, v);
      return fd;
    };
    expect(eventDetailsFromForm("formal_notice", form({ event_date: "2026-03-20", sent_on: "2026-03-17", method: "lrar" }))).toEqual({
      sent_on: "2026-03-17",
      received_on: "2026-03-20",
      method: "lrar",
    });
    expect(eventDetailsFromForm("judgment", form({ court: "TC Lyon", case_ref: "2026F001" }))).toEqual({
      court: "TC Lyon",
      case_ref: "2026F001",
    });
    expect(eventDetailsFromForm("judgment", form({ court: "TC Lyon" }))).toBeNull();
    expect(
      eventDetailsFromForm("judicial_delay", form({ event_date: "2026-04-01", delay_to: "2026-09-30", reduced_rate: "on" })),
    ).toEqual({ from: "2026-04-01", to: "2026-09-30", reduced_rate: true, capital_first: false });
    expect(eventDetailsFromForm("judicial_delay", form({ event_date: "2026-04-01", delay_to: "2026-03-01" }))).toBeNull();
    expect(eventDetailsFromForm("acknowledgement", form({}))).toEqual({});
    expect(eventDetailsFromForm("jex_decision", form({ majoration_pp: "2,5" }))).toEqual({ majoration_pp: "2.5" });
  });

  it("states the effect before sending, as the engine computes it", () => {
    expect(eventEffect("judgment", "2026-03-12", { court: "x", case_ref: "y" }, b2b)).toBe(
      "Le dossier passe hors calcul à partir du 12/03/2026 : plus rien n'est calculé après cette date. Recalcul automatique.",
    );
    expect(
      eventEffect("judicial_delay", "2026-04-01", { from: "2026-04-01", to: "2026-09-30", reduced_rate: false, capital_first: false }, b2b),
    ).toBe("Les pénalités et majorations ne courent pas du 01/04/2026 au 30/09/2026 (C. civ. 1343-5 al. 4). Recalcul automatique.");
    // the pack's notice: no effect on the B2B penalties, nothing about legal interest the pack does not compute
    expect(eventEffect("formal_notice", "2026-03-20", {}, b2b)).toBe(
      "Pénalités B2B : sans effet, elles sont dues sans rappel (C. com. L441-10 II). Recalcul automatique.",
    );
    expect(eventEffect("formal_notice", "2026-03-20", {}, b2c)).toBe(
      "Intérêts au taux légal (C. civ. 1231-6) : à partir du lendemain de la réception, pour les factures échues avant elle (question ouverte OQ-102). Recalcul automatique.",
    );
    // M3b-1 review round 2: a B2B invoice has two prescriptions (the pack's lines); an acknowledgement interrupts
    // L110-4's five years only, if they run that day (C. civ. 2240, 2231), never L34-2's year (OQ-105); a court claim
    // interrupts both until the proceedings end (C. civ. 2241, 2242): no new period is said to run from its date
    expect(eventEffect("acknowledgement", "2026-11-02", {}, b2b)).toBe(
      "Prescription de cinq ans (C. com. L110-4 ou C. civ. 2224) : interrompue par la reconnaissance du 02/11/2026 si son délai court ce jour-là ; un nouveau délai de cinq ans court alors de cette date (C. civ. 2240, 2231). Prescription d'un an des prestations de communications électroniques d'un opérateur (C. postes et comm. électr. L34-2) : date indicative inchangée, la reconnaissance n'est pas retenue pour ce délai (question ouverte OQ-105). Recalcul automatique.",
    );
    expect(eventEffect("court_claim_filed", "2026-11-02", {}, b2b)).toBe(
      "Prescriptions de cinq ans (C. com. L110-4 ou C. civ. 2224) et d'un an des prestations de communications électroniques d'un opérateur (C. postes et comm. électr. L34-2) : interrompues par la demande en justice du 02/11/2026 si leur délai court ce jour-là, jusqu'à l'extinction de l'instance (C. civ. 2241, 2242). Recalcul automatique.",
    );
    // a court claim's interruption lasts until the proceedings end (C. civ. 2242): no new period runs from its date
    expect(eventEffect("court_claim_filed", "2026-11-02", {}, b2b)).not.toMatch(/nouveau délai|repart|court du/);
    for (const kind of ["acknowledgement", "court_claim_filed"]) {
      // never « repart », never the bare « CPCE » (the Code des procédures civiles d'exécution in this repository)
      expect(eventEffect(kind, "2026-11-02", {}, b2b)).not.toMatch(/repart|CPCE/);
      // the B2C pack's own lines name its texts, never the B2B pack's (M3b-2, brief B8)
      expect(eventEffect(kind, "2026-11-02", {}, b2c)).not.toMatch(/L110-4|2224/);
    }
    expect(eventEffect("acceleration", "2026-11-02", {}, b2b)).toBe(
      "Sans effet sur les pénalités d'une facture (la déchéance du terme vise un prêt). Recalcul automatique.",
    );
    expect(eventEffect("judgment", "2026-03-12", {}, null)).toBe(
      "Aucun barème pour ce type de créance : le fait est enregistré, rien n'est calculé.",
    );
  });

  it("says a judge's delay with a reduced rate or payments on capital first makes the file hors calcul (LM-1)", () => {
    const delay = { from: "2026-07-01", to: "2026-08-31" };
    expect(eventEffect("judicial_delay", "2026-07-01", { ...delay, reduced_rate: true, capital_first: false }, b2b)).toBe(
      "Le dossier passe hors calcul à partir du 01/07/2026 (délai de grâce avec taux réduit par le juge : non calculé) : plus rien n'est calculé après cette date. Recalcul automatique.",
    );
    expect(eventEffect("judicial_delay", "2026-07-01", { ...delay, reduced_rate: false, capital_first: true }, b2b)).toBe(
      "Le dossier passe hors calcul à partir du 01/07/2026 (délai de grâce avec paiements imputés d'abord sur le capital : non calculé) : plus rien n'est calculé après cette date. Recalcul automatique.",
    );
    expect(eventEffect("judicial_delay", "2026-07-01", { ...delay, reduced_rate: true, capital_first: true }, b2b)).toContain(
      "taux réduit par le juge et paiements imputés d'abord sur le capital",
    );
    expect(eventEffect("surendettement_measures", "2026-07-01", { kind: "x" }, b2b)).toBe(
      "Le dossier passe hors calcul à partir du 01/07/2026 (mesures de surendettement : non calculées) : plus rien n'est calculé après cette date. Recalcul automatique.",
    );
    expect(eventEffect("interest_forfeiture", "2026-07-01", {}, b2b)).toContain("hors calcul à partir du 01/07/2026");
  });
});

describe("« Conditions »", () => {
  it("compares the CGV rate with this semester's floor (3 × the legal rate)", () => {
    expect(floorWords("10.000000", "8250000")).toBe("plancher légal ce semestre 8,25 % : conforme");
    expect(floorWords("5.000000", "8250000")).toBe("plancher légal ce semestre 8,25 % : inférieur au plancher, appliqué tel quel, à vérifier");
    expect(floorWords("8.25", "8250000")).toBe("plancher légal ce semestre 8,25 % : conforme");
    expect(floorWords("10", null)).toBe("plancher légal de ce semestre non chargé");
  });

  it("words the clause « multiple du taux légal »", () => {
    const t: CreditorTerms = {
      id: "t",
      portfolio_id: null,
      applies_to_invoices_issued_from: "2026-01-01",
      penalty_clause: "legal_rate_multiple",
      cgv_rate_percent: null,
      cgv_legal_multiple: "3.000000",
      supersedes_id: null,
      recorded_at: "2026-11-30T10:00:00Z",
    };
    expect(creditorTermsInWords(t)).toBe(
      "Pénalités : 3 fois le taux d'intérêt légal selon les CGV, celui de chaque semestre (factures émises à partir du 01/01/2026).",
    );
    // N ≥ 3 complies with L441-10 II's floor; below it, applied as written and flagged (UIO-7)
    expect(multipleFloorWords("3.000000")).toBe("plancher légal : 3 fois le taux d'intérêt légal : conforme");
    expect(multipleFloorWords("3.5")).toBe("plancher légal : 3 fois le taux d'intérêt légal : conforme");
    expect(multipleFloorWords("2.999999")).toBe(
      "plancher légal : 3 fois le taux d'intérêt légal : inférieur au plancher, appliqué tel quel, à vérifier",
    );
    expect(multipleFloorWords("2.5")).toContain("inférieur au plancher");
  });

  it("shows the claim policy in force today, the scheduled one apart (UIO-2)", () => {
    const v = (version: number, effective_from: string, claimed: string[], scope = "portfolio"): ClaimPolicyVersion => ({
      version,
      effective_from,
      claimed_components: claimed,
      pre_cutoff: "from_legal_start",
      mandate_clause_ref: "art. 4.2",
      scope,
    });
    const v1 = v(1, "2026-01-01", ["late_penalty", "b2b_flat_indemnity"]);
    const v2 = v(2, "2026-12-02", []);
    expect(claimPolicyInForce([v2, v1], "2026-12-01")).toEqual({ current: v1, next: v2 });
    expect(claimPolicyInForce([v2, v1], "2026-12-02")).toEqual({ current: v2, next: null });
    // a file's own policy from its first version; the portfolio's before it
    const own = v(1, "2026-06-01", ["late_penalty"], "account");
    expect(claimPolicyInForce([v1, own], "2026-05-31")).toEqual({ current: v1, next: own });
    expect(claimPolicyInForce([v1, own], "2026-12-01").current).toEqual(own);
    expect(claimPolicyInForce([], "2026-12-01")).toEqual({ current: null, next: null });
  });

  it("lists the contract terms with their source (UIO-10)", () => {
    expect(
      contractTermsWords({ terms: { seller_included: ["b2b_flat_indemnity"], contract_rate_percent: "4.5" }, source: "ops" }, "EUR"),
    ).toBe("déjà facturé par le cédant : indemnité forfaitaire pour frais de recouvrement ; taux du contrat : 4,5 % (source : saisie)");
    expect(contractTermsWords({ terms: { instalment_minor: "123456", first_due_date: "2026-02-01" }, source: "tape" }, "EUR")).toBe(
      "échéance : 1\u202f234,56\u00a0€ ; première échéance : 01/02/2026 (source : fichier du cédant)",
    );
  });
});

describe("the docs quote the card's own words (M3b-1 follow-up, brief C item 3)", () => {
  const root = join(__dirname, "../../../../..");
  const quotes = (line: string) => [...line.matchAll(/« ([^»]+) »/g)].map((m) => m[1]);
  const lineOf = (file: string, marker: string) => {
    const found = readFileSync(join(root, file), "utf8")
      .split("\n")
      .filter((l) => l.includes(marker));
    expect(found, `${file}: ${marker}`).toHaveLength(1);
    return found[0];
  };
  const refs = new Map([["i-1", "F-1"]]);
  const said = [
    noteText({ code: "below_floor", item_id: "i-1", date: "2026-07-01", detail: "5.00 % < 8.25 %" }, refs),
    floorWords("5.000000", "8250000"),
    floorWords("10.000000", "8250000"),
    multipleFloorWords("2.5"),
    creditorTermsInWords({
      id: "t-1",
      portfolio_id: null,
      applies_to_invoices_issued_from: "2026-09-01",
      penalty_clause: "cgv_rate",
      cgv_rate_percent: "10.000000",
      supersedes_id: null,
      recorded_at: "2026-09-01T08:00:00Z",
    }),
    noteText({ code: "payment_value_date", date: "2026-06-05", detail: "2026-06-15" }, new Map()),
  ];
  // the page's own text (a card's title)
  const page = readFileSync(join(__dirname, "../../app/backoffice/dossiers/[id]/calc-cards.tsx"), "utf8");
  it.each([
    ["docs/CALCULATION_RULES.md", "| CGV rate (`cgv_rate`) |"],
    ["docs/CALCULATION_RULES.md", "| Payment date (every pack) |"],
    ["docs/design/m3-calculation.md", "  - creditor terms (« Pénalités : taux des CGV"],
  ])("%s %s", (file, marker) => {
    const line = lineOf(file, marker);
    expect(quotes(line).length).toBeGreaterThan(0);
    for (const q of quotes(line)) expect(said.some((s) => s.includes(q)) || page.includes(`title="${q}"`), q).toBe(true);
  });
});

describe("M3b-2: the B2C pack on the card and the fact form (brief B6, B8)", () => {
  type Row = {
    case: string;
    items: { id: string; ref: string }[];
    status: string;
    computable: boolean;
    interest_minor: number | null;
    total_minor: number | null;
    reasons: Reason[];
    notes: Note[];
  };
  // the rows engine.summary writes for golden cases (worker/tests/test_card_wiring.py regenerates and checks them)
  const rows = summaryRows_ as unknown as Row[];
  const asSummary = (r: Row) =>
    summary({
      status: r.status,
      computable: r.computable,
      interest_minor: r.interest_minor === null ? null : String(r.interest_minor),
      total_minor: r.total_minor === null ? null : String(r.total_minor),
      reasons: r.reasons,
      notes: r.notes,
    });
  const rendered = (name: string) => {
    const r = rows.find((x) => x.case === name);
    if (!r) throw new Error(name);
    const refs = new Map(r.items.map((i) => [i.id, i.ref]));
    const s = asSummary(r);
    return { chip: statusChip(s, refs).label, ...cardLines(s, refs) };
  };

  it("renders every row the summary writes in French: no code, each item by its reference, each sentence once", () => {
    expect(rows.length).toBeGreaterThanOrEqual(10);
    for (const r of rows) {
      const { chip, reasons, notes } = rendered(r.case);
      for (const text of [chip, ...reasons, ...notes]) {
        expect(text, r.case).not.toMatch(/\b[a-z]+_[a-z_]+\b/);
        for (const i of r.items) expect(text, r.case).not.toMatch(new RegExp(`(?<!N° )${i.id}\\b`));
      }
      expect(new Set([chip, ...reasons, ...notes]).size, r.case).toBe(1 + reasons.length + notes.length);
    }
  });

  it("says why a consumer's invoice bears no legal interest, from what the facts are (« 0 with the reason »)", () => {
    expect(rendered("pack-no-notice")).toEqual({
      chip: "Calcul à jour",
      reasons: [],
      notes: ["N° FAC-C : intérêts au taux légal non comptés : aucune mise en demeure saisie avec sa pièce (C. civ. 1231-6)."],
    });
    expect(rendered("pack-notice-without-receipt").notes).toEqual([
      "N° FAC-D : intérêts au taux légal non comptés : la mise en demeure enregistrée n'a pas de date de réception (C. civ. 1231-6).",
    ]);
    expect(rendered("pack-notice-before-due-date").notes).toEqual([
      "N° FAC-2026-481 : intérêts au taux légal non comptés : la mise en demeure enregistrée a été reçue au plus tard le jour de l'échéance de la facture (question ouverte OQ-102).",
    ]);
    // the tape's notice is listed in « Faits de calcul »: never said « non enregistrée »
    const tape = rendered("pack-tape-notice");
    expect(tape.notes).toEqual([
      "N° FAC-T : fait du fichier du cédant non retenu comme point de départ : enregistrez-le avec sa pièce.",
      "N° FAC-T : intérêts au taux légal non comptés : aucune mise en demeure saisie avec sa pièce (C. civ. 1231-6).",
    ]);
    for (const r of rows) expect(JSON.stringify(rendered(r.case)), r.case).not.toMatch(/non enregistrée/);
    expect(rendered("pack-l722-14").notes).toEqual(["N° FAC-E : intérêts arrêtés le 15/05/2026 (surendettement)."]);
  });

  it("names the items a sentence concerns together, and lists a reason once whatever its components", () => {
    expect(rendered("pack-prescriptions").notes).toEqual(["N° FAC-P1, N° FAC-P2 : accessoire non réclamé selon le mandat."]);
    expect(rendered("cgv-below-floor").notes).toHaveLength(2); // two semesters, two sentences
    const refs = new Map([
      ["i-1", "F-1"],
      ["i-2", "F-2"],
    ]);
    const rate = (item: string, component: string): Reason => ({
      state: "provisional",
      reason: "rate_missing",
      item_id: item,
      component,
      detail: "legal_rate_other 2027-H1",
    });
    const provisional = summary({ status: "provisional", reasons: [rate("i-1", "legal_interest"), rate("i-1", "late_penalty"), rate("i-2", "legal_interest")] });
    expect(statusChip(provisional, refs).label).toBe("Provisoire : taux d'intérêt légal du 1ᵉʳ semestre 2027 non chargé");
    expect(cardLines(provisional, refs).reasons).toEqual([]);
    const blocked = summary({
      status: "blocked",
      reasons: [
        { state: "blocked", reason: "legal_date_missing" },
        { state: "blocked", reason: "input_missing", item_id: "i-1", component: "legal_interest", detail: "item.due_date" },
        { state: "blocked", reason: "input_missing", item_id: "i-1", component: "late_penalty", detail: "item.due_date" },
        rate("i-2", "legal_interest"),
      ],
    });
    expect(cardLines(blocked, refs).reasons).toEqual([
      "échéance de la facture F-1 inconnue",
      "taux d'intérêt légal du 1ᵉʳ semestre 2027 non chargé",
    ]);
    const notes: Note[] = [
      { code: "not_claimed", item_id: "i-1", component: "legal_interest" },
      { code: "not_claimed", item_id: "i-1", component: "late_penalty" },
      { code: "not_claimed", item_id: "i-2", component: "legal_interest" },
    ];
    expect(cardLines(summary({ notes }), refs).notes).toEqual(["F-1, F-2 : accessoire non réclamé selon le mandat."]);
  });

  it("words a charge's missing notice apart from legal interest's", () => {
    const refs = new Map([["i-1", "F-1"]]);
    expect(INTEREST_COMPONENTS).toContain("legal_interest");
    expect(noteText({ code: "notice_missing", item_id: "i-1", component: "contractual_indemnity", date: "2026-05-02" }, refs)).toBe(
      "F-1 : accessoire non compté : aucune mise en demeure saisie avec sa pièce au 02/05/2026.",
    );
    expect(noteText({ code: "notice_missing", item_id: "i-1", component: "legal_interest" }, refs)).toBe(
      "F-1 : intérêts au taux légal non comptés : aucune mise en demeure saisie avec sa pièce (C. civ. 1231-6).",
    );
  });

  it("words every reason the engine can write, never its code (test_card_wiring lists them)", () => {
    const refs = new Map([["i-1", "F-1"]]);
    const said = (reason: string) => reasonText({ state: "blocked", reason, item_id: "i-1", since: "2026-07-01", detail: "x" }, refs);
    expect(said("notice_missing")).toBe("aucune mise en demeure saisie avec sa pièce (F-1)");
    expect(said("notice_without_receipt")).toBe("mise en demeure enregistrée sans date de réception (F-1)");
    expect(said("notice_before_due_date")).toBe("mise en demeure reçue au plus tard le jour de l'échéance (F-1) (question ouverte OQ-102)");
    expect(said("surendettement_measures")).toBe("mesures de surendettement du 01/07/2026");
    for (const reason of [
      "acceleration_missing",
      "acceleration_not_justified",
      "contract_date_missing",
      "currency",
      "interest_forfeiture",
      "judicial_delay",
      "pack_versions_differ",
      "rate_type",
    ]) {
      expect(said(reason), reason).not.toContain(reason);
      expect(said(reason), reason).not.toMatch(/\b[a-z]+_[a-z_]+\b/);
    }
  });

  it("words the prescriptions of the file's pack from its lines, the B2B texts unchanged (brief B8)", () => {
    expect(eventEffect("acknowledgement", "2026-11-02", {}, b2c)).toBe(
      "Prescription de deux ans (C. conso L218-2) : interrompue par la reconnaissance du 02/11/2026 si son délai court ce jour-là ; un nouveau délai de deux ans court alors de cette date (C. civ. 2240, 2231). Prescription d'un an des prestations de communications électroniques d'un opérateur (C. postes et comm. électr. L34-2) : date indicative inchangée, la reconnaissance n'est pas retenue pour ce délai (question ouverte OQ-105). Recalcul automatique.",
    );
    expect(eventEffect("court_claim_filed", "2026-11-02", {}, b2c)).toBe(
      "Prescriptions de deux ans (C. conso L218-2) et d'un an des prestations de communications électroniques d'un opérateur (C. postes et comm. électr. L34-2) : interrompues par la demande en justice du 02/11/2026 si leur délai court ce jour-là, jusqu'à l'extinction de l'instance (C. civ. 2241, 2242). Recalcul automatique.",
    );
    // a forclusion is never interrupted by an acknowledgement (C. civ. 2220); one line interrupted alone is singular
    const forclusion: LimitationLine = {
      kind: "forclusion",
      period: "P2Y",
      interrupted_by: ["court_claim_filed"],
      scope_fr: null,
      basis: ["C. conso art. R312-35"],
      open_questions: [],
    };
    expect(limitationEffect("acknowledgement", "2026-11-02", [forclusion])).toBe(
      "Forclusion de deux ans (C. conso R312-35) : date indicative inchangée, la reconnaissance n'est pas retenue pour ce délai.",
    );
    expect(limitationEffect("court_claim_filed", "2026-11-02", [forclusion])).toBe(
      "Forclusion de deux ans (C. conso R312-35) : interrompue par la demande en justice du 02/11/2026 si son délai court ce jour-là, jusqu'à l'extinction de l'instance (C. civ. 2241, 2242).",
    );
    expect(limitationEffect("court_claim_filed", "2026-11-02", [])).toBe(
      "Le barème du dossier ne calcule aucune date de prescription ou de forclusion.",
    );
  });

  it("states a consumer invoice's other effects", () => {
    expect(eventEffect("acceleration", "2026-11-02", {}, b2c)).toBe(
      "Sans effet sur les intérêts d'une facture (la déchéance du terme vise un prêt). Recalcul automatique.",
    );
    expect(eventEffect("judicial_delay", "2026-04-01", { from: "2026-04-01", to: "2026-09-30", reduced_rate: false, capital_first: false }, b2c)).toBe(
      "Intérêts au taux légal : comptés pendant le délai du 01/04/2026 au 30/09/2026, qui ne suspend que les majorations d'intérêts et les pénalités (C. civ. 1343-5 al. 4 ; question ouverte OQ-59). Recalcul automatique.",
    );
    expect(eventEffect("judgment", "2026-03-12", {}, b2c)).toBe(
      "Le dossier passe hors calcul à partir du 12/03/2026 : plus rien n'est calculé après cette date. Recalcul automatique.",
    );
  });

  it("the page lists only cardLines' lines, never a raw reason or note", () => {
    const page = readFileSync(join(__dirname, "../../app/backoffice/dossiers/[id]/calc-cards.tsx"), "utf8");
    expect(page).toContain("cardLines(s, refs)");
    expect(page).not.toMatch(/\b(?:reasonText|noteText)\(/);
    expect(page).not.toMatch(/\bs\.(?:reasons|notes)\.(?:map|slice)/);
  });
});
