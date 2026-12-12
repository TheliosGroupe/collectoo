import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { money } from "@/lib/payments/statements";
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
  evidenceLabel,
  floorWords,
  headline,
  limitationEffect,
  multipleFloorWords,
  noteText,
  noticeChoices,
  noticeLabel,
  packNotice,
  pendingWords,
  reasonText,
  statusChip,
  summaryRows,
  ACCELERATION_CAUSES,
  READING_TOKENS,
  accelerationCause,
  readingToken,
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

  it("words a loan's terms in French, the indemnity clause with its base (M3b-3: never a code or « [object Object] »)", () => {
    const words = contractTermsWords(
      {
        terms: {
          rate_type: "fixed",
          payment_frequency: "monthly",
          principal_minor: "5000000",
          contractual_indemnity: { percent: "5", base: ["principal", "contractual_interest"] },
        },
        source: "ops",
      },
      "EUR",
    );
    expect(words).toBe(
      "type de taux : fixe ; périodicité : mensuelle ; capital emprunté : 50\u202f000,00\u00a0€ ; indemnité contractuelle : " +
        "5 % (assiette : principal, intérêts conventionnels échus) (source : saisie)",
    );
    for (const [k, v, w] of [
      ["rate_type", "variable", "type de taux : variable"],
      ["rate_type", "actuarial", "type de taux : actuariel"],
      ["payment_frequency", "quarterly", "périodicité : trimestrielle"],
      ["payment_frequency", "semiannual", "périodicité : semestrielle"],
      ["payment_frequency", "annual", "périodicité : annuelle"],
    ]) {
      expect(contractTermsWords({ terms: { [k]: v }, source: "ops" }, "EUR")).toBe(`${w} (source : saisie)`);
    }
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
    // M3b-4 review round 10
    noteText({ code: "allocation_outside_engine", date: "2025-08-05", detail: "2025-08-15:2025-08-20:payment:VIR-1" }, new Map()),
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
    // never « non enregistrée » for what is recorded (B6); a term the contract terms lack is said so (`term_missing`)
    for (const r of rows.filter((x) => !x.notes.some((n) => n.code === "term_missing")))
      expect(JSON.stringify(rendered(r.case)), r.case).not.toMatch(/non enregistrée/);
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
    expect(page).toContain("cardLines(s, refs, cur)");
    expect(page).not.toMatch(/\b(?:reasonText|noteText)\(/);
    expect(page).not.toMatch(/\bs\.(?:reasons|notes)\.(?:map|slice)/);
  });
});

describe("M3b-3: the professional loan on the card and the fact form (brief B2, B3, B6, B7)", () => {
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
  const rows = summaryRows_ as unknown as Row[];
  const rendered = (name: string) => {
    const r = rows.find((x) => x.case === name);
    if (!r) throw new Error(name);
    const refs = new Map(r.items.map((i) => [i.id, i.ref]));
    const s = summary({
      status: r.status,
      computable: r.computable,
      interest_minor: r.interest_minor === null ? null : String(r.interest_minor),
      total_minor: r.total_minor === null ? null : String(r.total_minor),
      reasons: r.reasons,
      notes: r.notes,
    });
    return { chip: statusChip(s, refs).label, ...cardLines(s, refs) };
  };
  const pro: FormPack = { code: "professional_loan.professional_credit", limitation: [] };

  it("words each cause of an acceleration not counted as what ops should do, each once", () => {
    expect(rendered("pack-notice-none")).toEqual({
      chip: "Bloqué : déchéance du terme (N° PRO-2022-7) non retenue : aucune mise en demeure préalable n'y est rattachée ; corrigez la déchéance et rattachez la mise en demeure restée sans effet (Cass. 1re civ. 3 juin 2015).",
      reasons: [],
      notes: [`N° PRO-2022-7 : dont capital non échu ${money("1611487", "EUR")} : retenu jusqu'à la déchéance du terme, aucun paiement ne l'impute avant elle.`],
    });
    expect(rendered("pack-notice-not-expired").chip).toBe(
      "Bloqué : déchéance du terme (N° PRO-2022-7) non retenue : la mise en demeure reçue le 25/09/2025 laissait jusqu'au 03/10/2025 pour régulariser ; une déchéance n'est retenue qu'après ce jour : enregistrez-la à une date postérieure (question ouverte OQ-106).",
    );
    expect(rendered("pack-later-notice").chip).toContain("reçue le 10/10/2025 laissait jusqu'au 25/10/2025");
    for (const cause of ACCELERATION_CAUSES) {
      const text = accelerationCause(cause === "delay_not_expired" ? `${cause}:2025-09-15:2025-09-23` : cause);
      expect(text, cause).not.toMatch(/\b[a-z]+_[a-z_]+\b/);
      expect(text, cause).toMatch(/\.$/);
    }
  });

  it("names what decides an undetermined acceleration, and counts every payment not yet allocated", () => {
    const pending = rendered("pack-pending-matched");
    expect(pending.chip).toBe(
      "Bloqué : déchéance du terme (N° PRO-2022-7) indéterminée : selon la lecture, l'arriéré a été réglé ou non dans le délai de la mise en demeure (paiement non imputé du 20/09/2025 (rapproché, non imputé)) ; à trancher, rien n'est compté d'elle d'ici là (question ouverte OQ-108)",
    );
    expect(pending.notes[0]).toBe(
      "1 paiement non imputé au dossier, du 20/09/2025 (rapproché, non imputé) : chacun des paiements non imputés peut changer la déchéance du terme et n'entre dans aucun montant ci-dessus.",
    );
    // a refused direct payment is one of them (B6)
    expect(rendered("pack-pending-direct-refused").notes[0]).toContain("(paiement direct refusé à la comptabilisation, à classer)");
    const s = summary({
      notes: [
        { code: "payment_pending", date: "2025-09-20", detail: "matched" },
        { code: "payment_pending", date: "2025-09-21", detail: "direct_refused" },
      ],
    });
    expect(cardLines(s, new Map()).notes).toEqual([
      "2 paiements non imputés au dossier, du 20/09/2025 (rapproché, non imputé), du 21/09/2025 (paiement direct refusé à la comptabilisation, à classer) : chacun des paiements non imputés peut changer la déchéance du terme et n'entre dans aucun montant ci-dessus.",
    ]);
    for (const token of READING_TOKENS) expect(readingToken(`${token}:2025-09-20:matched`), token).not.toMatch(/\b[a-z]+_[a-z_]+\b/);
    expect(rendered("pack-two-loans-pending").chip).toContain("plusieurs prêts au dossier et un paiement non imputé daté dans le délai");
    expect(rendered("pack-two-loans-pending").reasons).toEqual([
      "déchéance du terme (N° PRO-2023-8) indéterminée : selon la lecture, l'arriéré a été réglé ou non dans le délai de la mise en demeure (plusieurs prêts au dossier et un paiement non imputé daté dans le délai) ; à trancher, rien n'est compté d'elle d'ici là (question ouverte OQ-108)",
    ]);
  });

  it("says a regularised notice and a payment moved between imputations, with their dates", () => {
    expect(rendered("pack-regularised").notes).toEqual([
      "N° PRO-2022-7 : déchéance du terme non retenue : l'arriéré réclamé par la mise en demeure reçue le 15/09/2025 a été réglé au plus tard le 23/09/2025, dernier jour de son délai ; le prêt continue selon son tableau. À vérifier (question ouverte OQ-108).",
      `N° PRO-2022-7 : dont capital non échu ${money("1611487", "EUR")} : retenu jusqu'à la déchéance du terme, aucun paiement ne l'impute avant elle.`,
    ]);
    expect(rendered("pack-taken-back-reallocated").notes).toContain(
      "N° PRO-2022-7 : paiement du 20/09/2025 réimputé le 28/09/2025 : lu tel qu'il est imputé aujourd'hui.",
    );
    expect(rendered("pack-moves-beyond-three").notes).toContain(
      "N° PRO-2022-7 : paiement du 20/09/2025 réimputé le 21/09/2025, le 22/09/2025, le 23/09/2025, le 24/09/2025 : lu tel qu'il est imputé aujourd'hui.",
    );
  });

  it("tells a term recorded « non » from a term not recorded (B6)", () => {
    expect(rendered("pack-capitalisation-clause-false").notes).toEqual([
      "N° PRO-2022-7 : Clause de capitalisation des intérêts enregistrée « non » dans les conditions du contrat : pas de capitalisation des intérêts (C. civ. 1343-2 : « […] si le contrat l'a prévu […] »).",
    ]);
    expect(rendered("pack-capitalisation-clause-absent").notes).toEqual([
      "N° PRO-2022-7 : Clause de capitalisation des intérêts non enregistrée dans les conditions du contrat : pas de capitalisation des intérêts (C. civ. 1343-2 : « […] si le contrat l'a prévu […] »).",
    ]);
    expect(noteText({ code: "term_false", item_id: "i", detail: "contract_terms.contractual_indemnity" }, new Map([["i", "P-1"]]))).toBe(
      "P-1 : Clause d'indemnité contractuelle enregistrée « non » dans les conditions du contrat : accessoire non compté.",
    );
  });

  it("says the invoice packs read no money not yet allocated, the loan packs count it (founder question 21 b)", () => {
    expect(pendingWords("b2b_invoice.commercial_b2b")).toBe(
      "Les paiements reçus mais pas encore imputés ne sont pas lus par ce barème : ils comptent une fois imputés.",
    );
    expect(pendingWords("b2c_invoice.consumer_b2c")).not.toBeNull();
    expect(pendingWords("professional_loan.professional_credit")).toBeNull();
    expect(pendingWords("consumer_instalment_loan.consumer_credit_pre_ccd2")).toBeNull();
  });

  const notices = [
    { id: "a1b2c3d4-0000-4000-8000-000000000001", event_date: "2025-09-15", received_on: "2025-09-15", sent_on: "2025-09-12", regularisation_days: 8 },
    { id: "a1b2c3d4-0000-4000-8000-000000000002", event_date: "2025-09-12", received_on: null, sent_on: "2025-09-12", regularisation_days: null },
    { id: "a1b2c3d4-0000-4000-8000-000000000003", event_date: "2025-10-10", received_on: "2025-10-10", sent_on: null, regularisation_days: 1 },
  ];

  it("offers the notices dated on or before the acceleration, each with its receipt and delay (B7)", () => {
    expect(noticeChoices(notices, "")).toEqual([]);
    expect(noticeChoices(notices, "2025-09-30").map(noticeLabel)).toEqual([
      "Mise en demeure reçue le 15/09/2025, délai de 8 jours",
      "Mise en demeure envoyée le 12/09/2025 (réception non enregistrée), sans délai",
    ]);
    expect(noticeChoices(notices, "2025-10-10").map((n) => n.id)).toContain("a1b2c3d4-0000-4000-8000-000000000003");
    expect(noticeLabel(notices[2])).toBe("Mise en demeure reçue le 10/10/2025, délai de 1 jour");
  });

  it("reads the delay and the notice from the form, « Aucune » records none (B7)", () => {
    const form = (entries: Record<string, string>) => {
      const fd = new FormData();
      for (const [k, v] of Object.entries(entries)) fd.set(k, v);
      return fd;
    };
    expect(
      eventDetailsFromForm("formal_notice", form({ event_date: "2025-09-15", method: "lrar", regularisation_days: "8" })),
    ).toEqual({ received_on: "2025-09-15", method: "lrar", regularisation_days: 8 });
    expect(eventDetailsFromForm("formal_notice", form({ event_date: "2025-09-15", method: "lrar", regularisation_days: "366" }))).toBeNull();
    expect(eventDetailsFromForm("formal_notice", form({ event_date: "2025-09-15", method: "lrar", regularisation_days: "-1" }))).toBeNull();
    expect(eventDetailsFromForm("formal_notice", form({ event_date: "2025-09-15", method: "lrar", regularisation_days: "1.5" }))).toBeNull();
    expect(eventDetailsFromForm("acceleration", form({ notice_event_id: notices[0].id }))).toEqual({ notice_event_id: notices[0].id });
    expect(eventDetailsFromForm("acceleration", form({ notice_event_id: "none" }))).toEqual({});
    expect(eventDetailsFromForm("acceleration", form({ notice_event_id: "" }))).toBeNull();
    expect(eventDetailsFromForm("acceleration", form({}))).toEqual({}); // an invoice pack's form asks for none
  });

  it("states a loan notice's and acceleration's effect: no delay, no déchéance counted (B7)", () => {
    expect(eventEffect("formal_notice", "2025-09-15", { regularisation_days: 8 }, pro)).toBe(
      "Délai de régularisation de 8 jours à partir de la réception : une déchéance du terme n'est retenue qu'après son dernier jour, si l'arriéré n'a pas été réglé dans ce délai. Recalcul automatique.",
    );
    for (const details of [{}, { regularisation_days: 0 }])
      expect(eventEffect("formal_notice", "2025-09-15", details, pro)).toBe(
        "Sans délai de régularisation, aucune déchéance du terme ne pourra être retenue sur cette mise en demeure (Cass. 1re civ. 3 juin 2015). Recalcul automatique.",
      );
    expect(eventEffect("acceleration", "2025-09-30", {}, pro)).toBe(
      "Sans mise en demeure préalable, la déchéance du terme ne sera pas comptée (Cass. 1re civ. 3 juin 2015). Recalcul automatique.",
    );
    expect(eventEffect("acceleration", "2025-09-30", { notice_event_id: notices[0].id }, pro)).toBe(
      "Le capital restant devient exigible au 30/09/2025 si le délai de la mise en demeure choisie a expiré avant cette date sans que l'arriéré soit réglé ; sinon la déchéance n'est pas comptée. Recalcul automatique.",
    );
  });

  it("the fact form starts the notice at « Choisissez… » and re-filters it when the date changes (B7)", () => {
    const form = readFileSync(join(__dirname, "../../app/backoffice/dossiers/[id]/fact-form.tsx"), "utf-8");
    expect(form).toContain('const [notice, setNotice] = useState("");');
    expect(form).toContain('<option value="">Choisissez…</option>');
    expect(form).toContain('<option value="none">Aucune — la déchéance ne sera pas comptée</option>');
    expect(form).toMatch(/name="regularisation_days"\s+min=\{0\}\s+max=\{365\}/);
    expect(form).toContain("noticeChoices(notices, value).some((n) => n.id === notice)");
  });
});


describe("M3b-4: the consumer instalment loan on the card and the fact form (brief B6, B7; OQ-112, OQ-113, OQ-115, OQ-118)", () => {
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
  const rows = summaryRows_ as unknown as Row[];
  const rendered = (name: string, over: Partial<Summary> = {}) => {
    const r = rows.find((x) => x.case === name);
    if (!r) throw new Error(name);
    const refs = new Map(r.items.map((i) => [i.id, i.ref]));
    const s = summary({
      as_of: "2026-03-10",
      pack: { code: "consumer_instalment_loan.consumer_credit_pre_ccd2", effective_from: "2016-10-01", revision: 1 },
      status: r.status,
      computable: r.computable,
      interest_minor: r.interest_minor === null ? null : String(r.interest_minor),
      total_minor: r.total_minor === null ? null : String(r.total_minor),
      reasons: r.reasons,
      notes: r.notes,
      ...over,
    });
    return { chip: statusChip(s, refs).label, ...cardLines(s, refs) };
  };
  const consumer: FormPack = {
    code: "consumer_instalment_loan.consumer_credit_pre_ccd2",
    limitation: LINES["consumer_instalment_loan.consumer_credit_pre_ccd2"],
  };
  const NOT_ASSESSED =
    "N° L-2023-001 : déchéance du terme retenue après une mise en demeure laissant 15 jours pour régulariser : le calcul n'apprécie pas si ce délai est raisonnable (Cass. 1re civ. 29 mai 2024), à vérifier (question ouverte OQ-61).";
  /** A rescheduling's effect on a consumer loan (review rounds 1, 4, 5, 6 and 7). */
  const RESCHEDULING_EFFECT =
    "Seul le premier réaménagement ou rééchelonnement conclu entre les intéressés, avant toute déchéance du terme, reporte le point de départ de la forclusion (C. conso R312-35) au premier incident non régularisé qui le suit, si elle n'est pas déjà acquise (questions ouvertes OQ-112, OQ-113), lu sur le tableau d'amortissement qu'il met en place : importez ce tableau (« Importer le tableau d'amortissement », dans « Conditions »). Tant qu'il ne l'est pas, rien n'est plus calculé du prêt à partir du 20/10/2025, sinon l'imputation des paiements sur ce qui était échu la veille (calcul provisoire), et la date indicative part du premier incident non régularisé que nos données datent avant lui s'il en est un, sinon aucune n'est calculée, à vérifier. Un tableau importé dont la première échéance tombe le jour même de l'avenant peut être le sien comme celui qu'il remplace, nos données ne le disent pas : le calcul reste provisoire à partir de ce jour et aucune date indicative n'est calculée, à vérifier. Quand nos données ne permettent pas d'écarter une forclusion acquise avant le réaménagement (daté au plus tard du jour de la reprise, ou le tableau d'avant n'étant plus lu une fois le sien importé), aucune date indicative n'est calculée, à vérifier. Joignez l'avenant signé. Recalcul automatique.";

  it("says a counted acceleration's notice delay is not judged, with its days", () => {
    expect(rendered("pack-example-1.d1").notes).toEqual([NOT_ASSESSED]);
    expect(noteText({ code: "notice_delay_not_assessed", item_id: "i", date: "2027-04-20", detail: "1" }, new Map([["i", "L-1"]]))).toBe(
      "L-1 : déchéance du terme retenue après une mise en demeure laissant 1 jour pour régulariser : le calcul n'apprécie pas si ce délai est raisonnable (Cass. 1re civ. 29 mai 2024), à vérifier (question ouverte OQ-61).",
    );
  });

  it("hides a stale delay note: the acceleration no longer counted, the file hors calcul, a note after the date shown", () => {
    const note: Note = { code: "notice_delay_not_assessed", item_id: "L-1", date: "2025-12-10", detail: "15" };
    const refs = new Map([["L-1", "N° L-1"]]);
    const lines = (over: Partial<Summary>) => cardLines(summary({ as_of: "2026-03-10", notes: [note], ...over }), refs).notes;
    expect(lines({})).toHaveLength(1);
    expect(
      lines({ status: "blocked", reasons: [{ state: "blocked", reason: "acceleration_undetermined", item_id: "L-1", component: "late_interest", detail: "payment_date:2025-12-01:2025-12-08" }] }),
    ).toEqual([]);
    expect(lines({ status: "hors_calcul", reasons: [{ state: "hors_calcul", reason: "judgment", since: "2026-01-02" }] })).toEqual([]);
    expect(lines({ as_of: "2025-12-01" })).toEqual([]);
    // another loan's blocked acceleration hides nothing of this one
    expect(
      lines({ status: "blocked", reasons: [{ state: "blocked", reason: "acceleration_not_justified", item_id: "L-2", component: "late_interest", detail: "no_notice" }] }),
    ).toHaveLength(1);
  });

  it("words the D312-16 indemnity's notes as its own, never the B2B €40's", () => {
    expect(rendered("pack-seller-included").notes).toEqual([
      NOT_ASSESSED,
      "N° L-2023-001 : indemnité légale de défaillance (C. conso D312-16) déjà comprise dans les montants du cédant : non réclamée une seconde fois.",
    ]);
    expect(rendered("pack-clause-false").notes).toEqual([
      NOT_ASSESSED,
      "N° L-2023-001 : Clause d'indemnité légale enregistrée « non » dans les conditions du contrat : indemnité légale de défaillance (C. conso D312-16) non comptée.",
    ]);
    expect(rendered("pack-clause-absent").notes[1]).toBe(
      "N° L-2023-001 : Clause d'indemnité légale non enregistrée dans les conditions du contrat : indemnité légale de défaillance (C. conso D312-16) non comptée.",
    );
    expect(rendered("pack-d312-16-base-nil", { as_of: "2027-05-10" }).notes[0]).toBe(
      "N° L-2023-001 : indemnité légale de défaillance (C. conso D312-16) non comptée : aucun capital ne restait dû après la dernière échéance échue à la déchéance du terme.",
    );
    const refs = new Map([["L-1", "L-1"]]);
    expect(noteText({ code: "barred", item_id: "L-1", component: "statutory_indemnity", detail: "surendettement_admissible" }, refs)).toBe(
      "L-1 : indemnité légale de défaillance (C. conso D312-16) non due : recevabilité en surendettement au plus tard à la déchéance du terme (C. conso L722-14).",
    );
    expect(noteText({ code: "barred", item_id: "F-1", component: "b2b_flat_indemnity", detail: "collective_proceeding_opened" }, new Map())).toBe(
      "F-1 : indemnité forfaitaire non due : procédure collective ouverte au plus tard à l'échéance (C. com. L441-10 II).",
    );
    expect(noteText({ code: "seller_included", item_id: "F-1", component: "b2b_flat_indemnity" }, new Map())).toBe(
      "F-1 : indemnité forfaitaire déjà facturée par le cédant : non réclamée une seconde fois.",
    );
  });

  it("says nothing is added without a notice, and the indemnity is never charged for a seller's acceleration", () => {
    const none = rendered("pack-no-acceleration-notice");
    expect(none.chip).toBe(
      "Bloqué : déchéance du terme (N° L-2023-001) non retenue : aucune mise en demeure préalable n'y est rattachée ; corrigez la déchéance et rattachez la mise en demeure restée sans effet (Cass. 1re civ. 3 juin 2015).",
    );
    expect(none.reasons).toEqual([]);
    expect(rendered("pack-before-cutoff").notes).toEqual([
      "N° L-2023-001 : déchéance du terme antérieure à la reprise : accessoire non compté.",
      "N° L-2023-001 : déchéance du terme retenue après une mise en demeure laissant 15 jours pour régulariser : le calcul n'apprécie pas si ce délai est raisonnable (Cass. 1re civ. 29 mai 2024), à vérifier (question ouverte OQ-61).",
    ]);
  });

  it("words what the forclusion's restarts did, each with its date and what the facts are (review round 1)", () => {
    const refs = new Map([["L-1", "L-1"]]);
    const say = (code: string, date: string, detail: string) => noteText({ code, item_id: "L-1", date, detail }, refs);
    expect(say("forclusion_second_rescheduling", "2026-01-10", "rescheduling")).toBe(
      "L-1 : réaménagement ou rééchelonnement du 10/01/2026 : seul le premier reporte le point de départ de la forclusion (C. conso R312-35 ; CA Paris 1er déc. 2022).",
    );
    // ENG-4: the first is known from the seller's file only
    expect(say("forclusion_second_rescheduling", "2025-09-20", "rescheduling:tape")).toBe(
      "L-1 : réaménagement ou rééchelonnement du 20/09/2025 : un réaménagement antérieur est connu du fichier du cédant et seul le premier reporte le point de départ de la forclusion (C. conso R312-35 ; CA Paris 1er déc. 2022) : tenu sans effet par défaut, à vérifier (question ouverte OQ-120).",
    );
    // LAW-4, UI-2: after the acceleration the run counts, on its day, after one it does not count or the tape's
    expect(say("forclusion_restart_after_acceleration", "2026-01-15", "surendettement_measures:2025-12-10:counted")).toBe(
      "L-1 : plan ou mesures de surendettement du 15/01/2026, postérieurs à la déchéance du terme du 10/12/2025 : sans effet sur la forclusion (Cass. 1re civ. 1er oct. 2014 ; question ouverte OQ-112).",
    );
    const sameDay = say("forclusion_restart_after_acceleration", "2025-12-10", "rescheduling:2025-12-10:counted");
    expect(sameDay).toBe(
      "L-1 : réaménagement ou rééchelonnement du 10/12/2025, du même jour que la déchéance du terme : tenu sans effet sur la forclusion par défaut, à vérifier (question ouverte OQ-112).",
    );
    expect(sameDay).not.toContain("postérieur");
    expect(say("forclusion_restart_after_acceleration", "2026-01-15", "rescheduling:2025-12-10:not_counted")).toBe(
      "L-1 : réaménagement ou rééchelonnement du 15/01/2026, postérieur à la déchéance du terme du 10/12/2025, que le calcul ne retient pas : tenu sans effet sur la forclusion par défaut, à vérifier (question ouverte OQ-112).",
    );
    expect(say("forclusion_restart_after_acceleration", "2025-10-20", "rescheduling:2025-10-01:tape")).toBe(
      "L-1 : réaménagement ou rééchelonnement du 20/10/2025, postérieur à la déchéance du terme du 01/10/2025, connue du seul fichier du cédant : tenu sans effet sur la forclusion par défaut, à vérifier (question ouverte OQ-112).",
    );
    expect(say("forclusion_restart_after_acquired", "2025-09-01", "rescheduling:2025-06-05")).toBe(
      "L-1 : réaménagement ou rééchelonnement du 01/09/2025, le délai de forclusion indicatif ayant expiré le 05/06/2025 : tenu sans effet sur la forclusion par défaut, à vérifier (question ouverte OQ-112).",
    );
    // LAW-6: a last day on a Sunday (05/09/2027) is never prorogued to the Monday: OQ-119 too
    expect(say("forclusion_restart_after_acquired", "2027-09-06", "rescheduling:2027-09-05")).toBe(
      "L-1 : réaménagement ou rééchelonnement du 06/09/2027, le délai de forclusion indicatif ayant expiré le 05/09/2027 : tenu sans effet sur la forclusion par défaut, à vérifier (questions ouvertes OQ-112, OQ-119).",
    );
    // review round 2 (CM11): the kind of the restart, measures as measures
    expect(say("forclusion_restart_after_acquired", "2025-10-15", "surendettement_measures:2025-06-05")).toBe(
      "L-1 : plan ou mesures de surendettement du 15/10/2025, le délai de forclusion indicatif ayant expiré le 05/06/2025 : tenus sans effet sur la forclusion par défaut, à vérifier (question ouverte OQ-112).",
    );
    // review round 2 (LAW-2): a court claim interrupted it, the instance's end not recorded (C. civ. 2241-2243)
    expect(say("forclusion_restart_during_instance", "2026-03-01", "rescheduling:2025-06-05:2024-01-10")).toBe(
      "L-1 : réaménagement ou rééchelonnement du 01/03/2026 : le délai de forclusion indicatif, qui expirait le 05/06/2025 sans interruption, a été interrompu par la demande en justice du 10/01/2024 jusqu'à l'extinction de l'instance (C. civ. 2241, 2242), et cette interruption est non avenue en cas de désistement, de péremption ou de rejet définitif (C. civ. 2243) : la fin de l'instance n'étant pas enregistrée, nos données ne disent pas si la forclusion était acquise avant lui ; la forclusion indicative garde le point de départ précédent, à vérifier (question ouverte OQ-112).",
    );
    expect(say("forclusion_restart_during_instance", "2025-10-15", "surendettement_measures:2027-09-05:2026-01-15")).toContain(
      "plan ou mesures de surendettement du 15/10/2025 : le délai de forclusion indicatif, qui expirait le 05/09/2027 sans interruption,",
    );
    expect(say("forclusion_restart_during_instance", "2025-10-15", "surendettement_measures:2027-09-05:2026-01-15")).toContain(
      "si la forclusion était acquise avant eux ; la forclusion indicative garde le point de départ précédent, à vérifier (questions ouvertes OQ-112, OQ-119).",
    );
    // UI-4, UI-5: the cause, and whether a date is kept
    expect(say("forclusion_restart_unread", "2025-10-20", "rescheduling:not_recorded:kept")).toBe(
      "L-1 : réaménagement ou rééchelonnement du 20/10/2025 : le premier incident non régularisé qui le suit n'est pas daté (le tableau d'amortissement qu'il met en place n'est pas enregistré) ; la forclusion indicative (C. conso R312-35) garde le point de départ précédent, à vérifier.",
    );
    expect(say("forclusion_restart_unread", "2025-10-20", "rescheduling:not_recorded:none")).toBe(
      "L-1 : réaménagement ou rééchelonnement du 20/10/2025 : le premier incident non régularisé qui le suit n'est pas daté (le tableau d'amortissement qu'il met en place n'est pas enregistré) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    expect(say("forclusion_restart_unread", "2025-09-20", "surendettement_measures:hors_calcul:kept")).toBe(
      "L-1 : plan ou mesures de surendettement du 20/09/2025 : le premier incident non régularisé qui les suit n'est pas daté (le dossier est hors calcul) ; la forclusion indicative (C. conso R312-35) garde le point de départ précédent, à vérifier.",
    );
    expect(say("forclusion_restart_unread", "2025-09-20", "rescheduling:replaced:kept")).toContain(
      "(le tableau d'amortissement qu'il met en place a été remplacé depuis par un tableau non enregistré)",
    );
    expect(say("forclusion_restart_unread", "2025-09-20", "rescheduling:servicing_end:kept")).toContain("(la gestion du dossier a pris fin)");
    // LAW-3: no date when the start before a restart cannot be read
    expect(say("forclusion_start_unread", "2025-09-01", "rescheduling:not_recorded")).toBe(
      "L-1 : réaménagement ou rééchelonnement du 01/09/2025 : le premier incident non régularisé avant lui n'est pas daté (le tableau d'amortissement en vigueur avant lui n'est pas celui enregistré) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    expect(say("forclusion_start_unread", "2025-09-20", "surendettement_measures:replaced")).toBe(
      "L-1 : plan ou mesures de surendettement du 20/09/2025 : le premier incident non régularisé avant eux n'est pas daté (le tableau d'amortissement lu par le calcul a été remplacé avant eux) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    expect(say("forclusion_start_unread", "2025-09-20", "rescheduling:hors_calcul")).toContain("(le dossier est hors calcul avant lui)");
    // ENG-1: read from the restart, before our start; review round 2: written only for a contract at most two years
    // old at the restart, whose date the note carries (a summary written before it, without the date, keeps its words)
    expect(say("forclusion_restart_before_start", "2025-06-20", "rescheduling:2023-09-01")).toBe(
      "L-1 : réaménagement ou rééchelonnement du 20/06/2025, antérieur à la reprise et au plus deux ans après le contrat du 01/09/2023 : la forclusion ne pouvait être acquise avant lui ; le premier incident non régularisé qui le suit est lu sur le tableau d'amortissement qu'il met en place, à vérifier.",
    );
    expect(say("forclusion_restart_before_start", "2025-06-20", "surendettement_measures:2023-09-01")).toBe(
      "L-1 : plan ou mesures de surendettement du 20/06/2025, antérieurs à la reprise et au plus deux ans après le contrat du 01/09/2023 : la forclusion ne pouvait être acquise avant eux ; le premier incident non régularisé qui les suit est lu sur le tableau d'amortissement qu'ils mettent en place, à vérifier.",
    );
    expect(say("forclusion_restart_before_start", "2025-06-20", "rescheduling")).toBe(
      "L-1 : réaménagement ou rééchelonnement du 20/06/2025, antérieur à la reprise : le premier incident non régularisé qui le suit est lu sur le tableau d'amortissement qu'il met en place ; nos données ne disent pas si la forclusion était acquise avant lui, à vérifier (question ouverte OQ-112).",
    );
    // UI-6: the tape's restarts, a returned payment
    expect(say("forclusion_tape_fact", "2024-03-01", "rescheduling")).toBe(
      "L-1 : réaménagement ou rééchelonnement du 01/03/2024 connu du seul fichier du cédant : il ne reporte pas le point de départ de la forclusion indicative tant qu'il n'est pas enregistré avec l'avenant signé (question ouverte OQ-113), à vérifier.",
    );
    expect(say("forclusion_tape_fact", "2025-10-01", "surendettement_measures")).toBe(
      "L-1 : plan ou mesures de surendettement du 01/10/2025 connus du seul fichier du cédant : ils ne reportent pas le point de départ de la forclusion indicative tant qu'ils ne sont pas enregistrés avec leur pièce (question ouverte OQ-113), à vérifier.",
    );
    // review round 2: the instalment the payment was imputed on (oldest first), or the first and the last of them
    expect(say("forclusion_returned_payment", "2025-10-05", "2025-10-05:2026-01-16")).toBe(
      "L-1 : échéance du 05/10/2025, sur laquelle s'imputait le paiement du 05/10/2025 rejeté ou repris le 16/01/2026 : lue comme jamais réglée par lui (C. conso R312-35 ; CA Paris 26 oct. 2023 ; question ouverte OQ-118), à vérifier.",
    );
    expect(say("forclusion_returned_payment", "2025-09-05", "2025-10-05:2026-01-15:2025-10-05")).toBe(
      "L-1 : échéances du 05/09/2025 au 05/10/2025, sur lesquelles s'imputait le paiement du 05/10/2025 rejeté ou repris le 15/01/2026 : lues comme jamais réglées par lui (C. conso R312-35 ; CA Paris 26 oct. 2023 ; question ouverte OQ-118), à vérifier.",
    );
    // ENG-6: never a line of 0,00
    expect(noteText({ code: "indemnity_rounds_to_nil", item_id: "L-1", component: "statutory_indemnity", date: "2026-03-01", detail: "5" }, refs)).toBe(
      `L-1 : indemnité légale de défaillance (C. conso D312-16) non comptée : son pourcentage de ${money("5", "EUR")} arrondi au centime donne 0,00 €.`,
    );
    expect(noteText({ code: "indemnity_rounds_to_nil", item_id: "L-1", component: "contractual_indemnity", date: "2026-03-01", detail: "5" }, refs)).toBe(
      `L-1 : indemnité non comptée : son pourcentage de ${money("5", "EUR")} arrondi au centime donne 0,00 €.`,
    );
  });

  it("names OQ-119 when the forclusion's last day is a Saturday, a Sunday or a holiday (CPC 642 al. 2; review round 2)", () => {
    const refs = new Map([["L-1", "L-1"]]);
    const questions = (expired: string) =>
      noteText({ code: "forclusion_restart_after_acquired", item_id: "L-1", date: "2028-01-10", detail: `rescheduling:${expired}` }, refs).includes(
        "questions ouvertes OQ-112, OQ-119",
      );
    // a Saturday (CM1), a Sunday
    expect(questions("2027-09-04")).toBe(true);
    expect(questions("2027-09-05")).toBe(true);
    // C. trav. L3133-1: 1 January, Easter Monday, 1 and 8 May, Ascension, Whit Monday, 14 July, 15 August, 1 and
    // 11 November, Christmas (each on a weekday in 2027 or 2028)
    for (const day of ["2027-01-01", "2027-03-29", "2028-05-01", "2028-05-08", "2027-05-06", "2027-05-17", "2027-07-14", "2028-08-15", "2027-11-01", "2027-11-11", "2028-12-25"]) {
      expect([day, questions(day)]).toEqual([day, true]);
    }
    // C. trav. L3134-13 (Moselle, Bas-Rhin, Haut-Rhin): Good Friday where chômé and 26 December — the file's court is not
    // known, so they are named everywhere
    expect(questions("2027-03-26")).toBe(true);
    expect(questions("2028-12-26")).toBe(true);
    // a working weekday: OQ-112 only
    expect(questions("2027-10-05")).toBe(false);
    expect(questions("2027-03-30")).toBe(false);
    expect(questions("2027-05-07")).toBe(false);
  });

  it("words a missing rate type in a reason as what is missing (CM10)", () => {
    expect(reasonText({ state: "blocked", reason: "input_missing", detail: "contract_terms.rate_type" }, new Map())).toBe(
      "nature du taux du contrat (fixe ou variable) non enregistrée",
    );
  });

  it("renders the forclusion's notes the summary writes, each saying what the facts are (review round 1)", () => {
    // review round 5: its table not imported, nothing is computed from that day — the acceleration of that day is not
    // counted, never « postérieur »
    expect(rendered("pack-forclusion-same-day-rescheduling").notes).toEqual([
      "N° L-2023-001 : réaménagement ou rééchelonnement du 10/12/2025, du même jour que la déchéance du terme, que le calcul ne retient pas : tenu sans effet sur la forclusion par défaut, à vérifier (question ouverte OQ-112).",
      `N° L-2023-001 : dont capital non échu la veille du réaménagement ou rééchelonnement du 10/12/2025, ${money("338576", "EUR")} : retenu, aucun paiement ne l'impute tant que le tableau d'amortissement qu'il met en place n'est pas importé.`,
    ]);
    const uncounted = rendered("pack-forclusion-restart-after-uncounted-acceleration");
    expect(uncounted.chip).toContain("déchéance du terme (N° L-2023-001) non retenue");
    expect(uncounted.notes[0]).toBe(
      "N° L-2023-001 : réaménagement ou rééchelonnement du 15/01/2026, postérieur à la déchéance du terme du 10/12/2025, que le calcul ne retient pas : tenu sans effet sur la forclusion par défaut, à vérifier (question ouverte OQ-112).",
    );
    expect(rendered("pack-forclusion-start-unread").notes[0]).toBe(
      "N° L-2023-001 : réaménagement ou rééchelonnement du 01/09/2025 : le premier incident non régularisé avant lui n'est pas daté (le tableau d'amortissement en vigueur avant lui n'est pas celui enregistré) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    expect(rendered("pack-forclusion-measures").notes[0]).toBe(
      "N° L-2023-001 : plan ou mesures de surendettement du 20/09/2025 : le premier incident non régularisé qui les suit n'est pas daté (le dossier est hors calcul) ; la forclusion indicative (C. conso R312-35) garde le point de départ précédent, à vérifier.",
    );
    expect(rendered("pack-forclusion-replaced-schedule").notes[0]).toBe(
      "N° L-2023-001 : réaménagement ou rééchelonnement du 20/10/2025 : le premier incident non régularisé qui le suit n'est pas daté (le tableau d'amortissement qu'il met en place n'est pas enregistré) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    expect(rendered("pack-forclusion-returned-payment").notes).toEqual([
      "N° L-2023-001 : échéance du 05/09/2025, sur laquelle s'imputait le paiement du 05/09/2025 rejeté ou repris le 15/01/2026 : lue comme jamais réglée par lui (C. conso R312-35 ; CA Paris 26 oct. 2023 ; question ouverte OQ-118), à vérifier.",
      NOT_ASSESSED,
    ]);
    // review round 2: each returned payment on the instalment it paid
    expect(rendered("pack-forclusion-two-returned-payments").notes).toEqual([
      "N° L-2023-001 : échéance du 05/09/2025, sur laquelle s'imputait le paiement du 05/09/2025 rejeté ou repris le 15/01/2026 : lue comme jamais réglée par lui (C. conso R312-35 ; CA Paris 26 oct. 2023 ; question ouverte OQ-118), à vérifier.",
      "N° L-2023-001 : échéance du 05/10/2025, sur laquelle s'imputait le paiement du 05/10/2025 rejeté ou repris le 16/01/2026 : lue comme jamais réglée par lui (C. conso R312-35 ; CA Paris 26 oct. 2023 ; question ouverte OQ-118), à vérifier.",
      NOT_ASSESSED,
    ]);
    // review round 2 (LAW-2): never « expirait le 10/01/2026 » while the claim's instance may run
    const claim = rendered("pack-forclusion-claim-then-rescheduling").notes.join(" ");
    expect(claim).toContain(
      "N° L-2023-001 : réaménagement ou rééchelonnement du 01/03/2026 : le délai de forclusion indicatif, qui expirait le 05/06/2025 sans interruption, a été interrompu par la demande en justice du 10/01/2024 jusqu'à l'extinction de l'instance",
    );
    expect(claim).not.toContain("expirait le 10/01/2026");
    // review round 2: a restart before our start, the contract more than two years old: no date, never « acquise » unsaid
    expect(rendered("pack-forclusion-restart-before-start").notes[0]).toBe(
      "N° L-2023-001 : réaménagement ou rééchelonnement du 20/06/2025 : le premier incident non régularisé avant lui n'est pas daté (le tableau d'amortissement en vigueur avant lui n'est pas celui enregistré) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    expect(rendered("pack-forclusion-restart-before-start-recent").notes[0]).toBe(
      "N° L-2023-001 : réaménagement ou rééchelonnement du 20/06/2025, antérieur à la reprise et au plus deux ans après le contrat du 01/09/2023 : la forclusion ne pouvait être acquise avant lui ; le premier incident non régularisé qui le suit est lu sur le tableau d'amortissement qu'il met en place, à vérifier.",
    );
  });

  it("gives no forclusion date without a schedule, never a table said read (review round 3)", () => {
    // new:before-start-note-without-schedule: no schedule, a rescheduling before our start, a contract more than two years
    // old then: never « au plus deux ans après le contrat », never « lu sur le tableau d'amortissement qu'il met en place »
    // review round 4 (new:schedule-missing-note-remedy): the table in force, and what the contract's rebuild needs
    const none =
      "premier incident non régularisé non daté : le tableau d'amortissement du prêt manque (importez le tableau en vigueur ; à défaut, celui du contrat n'est reconstitué de ses conditions que pour un prêt seul au dossier, à échéances mensuelles sans différé, avec le capital emprunté, le taux du contrat, la durée et la première échéance) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.";
    const missing = rendered("pack-forclusion-schedule-missing");
    expect(missing.notes).toEqual([`N° L-2023-001 : ${none}`]);
    expect(JSON.stringify(missing)).not.toContain("au plus deux ans après le contrat");
    expect(noteText({ code: "forclusion_start_unread", item_id: "L-1", date: null, detail: "schedule_missing" }, new Map([["L-1", "L-1"]]))).toBe(
      `L-1 : ${none}`,
    );
  });

  it("gives no forclusion date after an unread restart when no incident is read before it (review round 4)", () => {
    // new:kept-start-is-a-later-acceleration: #30 paid, a rescheduling whose table is not recorded, the acceleration after
    // it — never « garde le point de départ précédent » (no start precedes it), never the acceleration's date
    const unread = rendered("pack-forclusion-restart-unread-no-incident");
    expect(unread.notes[0]).toBe(
      "N° L-2023-001 : réaménagement ou rééchelonnement du 20/09/2025 : le premier incident non régularisé qui le suit n'est pas daté (le tableau d'amortissement qu'il met en place n'est pas enregistré) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    expect(JSON.stringify(unread)).not.toContain("point de départ précédent");
    // new:schedule-missing-note-remedy: never « importez celui du contrat » alone, nor the capital as the only term
    const missing = noteText({ code: "forclusion_start_unread", item_id: "L-1", date: null, detail: "schedule_missing" }, new Map());
    expect(missing).toContain("importez le tableau en vigueur");
    for (const term of ["prêt seul au dossier", "mensuelles", "sans différé", "capital emprunté", "taux du contrat", "la durée", "première échéance"]) {
      expect([term, missing.includes(term)]).toEqual([term, true]);
    }
    expect(missing).not.toContain("importez celui du contrat ou enregistrez le capital emprunté dans ses conditions");
  });

  it("names the contract term to record and the contract's date outside the pack's span (UI-7, UI-8)", () => {
    expect(rendered("pack-rate-missing").chip).toBe("À compléter : enregistrer le taux du contrat dans ses conditions");
    const blocked = (detail: string) =>
      statusChip(summary({ status: "blocked", reasons: [{ state: "blocked", reason: "input_missing", detail }] })).label;
    expect(blocked("contract_terms.rate_type")).toBe(
      "À compléter : enregistrer la nature du taux (fixe ou variable) dans les conditions du contrat",
    );
    expect(reasonText({ state: "blocked", reason: "input_missing", detail: "contract_terms.contract_rate_percent" }, new Map())).toBe(
      "taux du contrat non enregistré",
    );
    expect(rendered("pack-cutoff-ccd2-before").chip).toBe(
      "Hors calcul : contrat conclu le 19/11/2026, hors du champ de ce barème (contrats conclus à partir du 20/11/2026) : vérifiez la date du contrat et le régime du dossier",
    );
    expect(rendered("pack-cutoff-pre-on-ccd2-date").chip).toBe(
      "Hors calcul : contrat conclu le 20/11/2026, hors du champ de ce barème (contrats conclus avant le 20/11/2026) : vérifiez la date du contrat et le régime du dossier",
    );
    expect(reasonText({ state: "hors_calcul", reason: "outside_coverage", detail: "contract_date_before:2026-11-20:2026-11-20" }, new Map())).toBe(
      "contrat conclu le 20/11/2026, hors du champ de ce barème (contrats conclus avant le 20/11/2026) : vérifiez la date du contrat et le régime du dossier",
    );
    expect(reasonText({ state: "hors_calcul", reason: "outside_coverage" }, new Map())).toBe("période hors du champ du barème");
  });

  it("shows a delay note dated on the summary's day (UI-12, C2)", () => {
    const note: Note = { code: "notice_delay_not_assessed", item_id: "L-1", date: "2026-03-10", detail: "15" };
    expect(cardLines(summary({ as_of: "2026-03-10", notes: [note] }), new Map()).notes).toHaveLength(1);
  });

  it("states a rescheduling's and measures' effect on a consumer loan, with the pièce they need (OQ-113, OQ-115; UI-3, UI-9)", () => {
    expect(eventKindLabel("rescheduling")).toBe("Rééchelonnement");
    expect(eventDateLabel("rescheduling", consumer)).toBe("Date de conclusion de l'avenant entre les intéressés");
    expect(eventDateLabel("rescheduling", null)).toBe("Date du réaménagement ou rééchelonnement");
    expect(eventDateLabel("surendettement_measures", consumer)).toBe(
      "Date à laquelle les mesures s'imposent (adoption du plan, mesures imposées ou décision du juge leur conférant force exécutoire)",
    );
    expect(eventDateLabel("surendettement_measures", null)).toBe("Date des mesures de surendettement");
    expect(evidenceLabel("rescheduling", consumer)).toBe("Avenant signé entre les intéressés (pièce du dossier)");
    expect(evidenceLabel("rescheduling", null)).toBe("Pièce du dossier");
    expect(evidenceLabel("formal_notice", consumer)).toBe("Pièce du dossier");
    expect(eventEffect("rescheduling", "2025-10-20", {}, consumer)).toBe(RESCHEDULING_EFFECT);
    expect(eventEffect("surendettement_measures", "2026-01-15", { kind: "plan" }, consumer)).toBe(
      "Le dossier passe hors calcul à partir du 15/01/2026 (mesures de surendettement : non calculées) : plus rien n'est calculé après cette date. La date est celle de l'adoption du plan, des mesures imposées ou de la décision du juge leur conférant force exécutoire, jamais la recommandation de la commission (Cass. 2e civ. 8 juin 2023 ; question ouverte OQ-115). Recalcul automatique.",
    );
    // UI-12 (C5, C6): no other pack dates the measures for a forclusion; review round 5: every loan pack stops the
    // loan's figures at a rescheduling whose table is not imported
    const professional: FormPack = { code: "professional_loan.professional_credit", limitation: [] };
    expect(eventEffect("rescheduling", "2025-10-20", {}, professional)).toBe(
      "Le tableau d'amortissement qu'il met en place remplace le précédent à partir de sa date : importez-le (« Importer le tableau d'amortissement », dans « Conditions ») ; tant qu'il ne l'est pas, rien n'est plus calculé du prêt à partir du 20/10/2025, sinon l'imputation des paiements sur ce qui était échu la veille (calcul provisoire). Un tableau importé dont la première échéance tombe le jour même du réaménagement peut être le sien comme celui qu'il remplace, nos données ne le disent pas : le calcul reste provisoire à partir de ce jour, à vérifier. Recalcul automatique.",
    );
    expect(eventEffect("rescheduling", "2025-10-20", {}, b2b)).toBe("Recalcul automatique.");
    expect(eventEffect("surendettement_measures", "2026-01-15", { kind: "plan" }, professional)).toBe(
      "Le dossier passe hors calcul à partir du 15/01/2026 (mesures de surendettement : non calculées) : plus rien n'est calculé après cette date. Recalcul automatique.",
    );
    expect(limitationEffect("acknowledgement", "2026-01-15", consumer.limitation)).toBe(
      "Forclusion de deux ans (C. conso R312-35) : date indicative inchangée, la reconnaissance n'est pas retenue pour ce délai (question ouverte OQ-67).",
    );
    expect(limitationEffect("court_claim_filed", "2026-01-15", consumer.limitation)).toBe(
      "Forclusion de deux ans (C. conso R312-35) : interrompue par la demande en justice du 15/01/2026 si son délai court ce jour-là, jusqu'à l'extinction de l'instance (C. civ. 2241, 2242).",
    );
  });

  it("stops a loan's figures at a rescheduling whose table is not imported, and says why no forclusion date is given (review round 5)", () => {
    // new:figures-read-a-replaced-table: provisional, the figures until the rescheduling only, what to import named
    const replaced = rendered("pack-schedule-replaced");
    expect(replaced.chip).toBe(
      "Provisoire : réaménagement ou rééchelonnement du 20/10/2025 (N° L-2023-001) : le tableau d'amortissement qu'il met en place n'est pas importé ; rien n'est plus calculé du prêt à partir de cette date, sinon l'imputation des paiements sur ce qui était échu la veille : importez ce tableau (« Importer le tableau d'amortissement », dans « Conditions »)",
    );
    expect(replaced.notes).toEqual([
      "N° L-2023-001 : réaménagement ou rééchelonnement du 20/10/2025 : le premier incident non régularisé qui le suit n'est pas daté (le tableau d'amortissement qu'il met en place n'est pas enregistré) ; la forclusion indicative (C. conso R312-35) garde le point de départ précédent, à vérifier.",
      `N° L-2023-001 : dont capital non échu la veille du réaménagement ou rééchelonnement du 20/10/2025, ${money("381836", "EUR")} : retenu, aucun paiement ne l'impute tant que le tableau d'amortissement qu'il met en place n'est pas importé.`,
    ]);
    const row = rows.find((x) => x.case === "pack-schedule-replaced");
    expect([row?.status, row?.interest_minor, row?.total_minor]).toEqual(["provisional", 4140, 428806]);
    expect(
      reasonText({ state: "provisional", reason: "schedule_replaced", item_id: "L-1", since: "2026-01-15", detail: "surendettement_measures" }, new Map([["L-1", "L-1"]])),
    ).toBe(
      "plan ou mesures de surendettement du 15/01/2026 (L-1) : le tableau d'amortissement qu'ils mettent en place n'est pas importé ; rien n'est plus calculé du prêt à partir de cette date, sinon l'imputation des paiements sur ce qui était échu la veille : importez ce tableau (« Importer le tableau d'amortissement », dans « Conditions »)",
    );
    // new:pre-start-restart-keeps-opening-estimate: before our start, the contract more than two years old: no date
    expect(rendered("pack-forclusion-restart-before-start-unread").notes).toEqual([
      "N° L-2023-001 : réaménagement ou rééchelonnement du 20/06/2025 : le premier incident non régularisé avant lui n'est pas daté (il date au plus tard du jour de la reprise, et la première échéance du tableau d'amortissement du contrat, le 05/04/2023, le précède de plus de deux ans : nos données ne disent pas si la forclusion était acquise avant lui) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
      `N° L-2023-001 : dont capital non échu la veille du réaménagement ou rééchelonnement du 20/06/2025, ${money("467071", "EUR")} : retenu, aucun paiement ne l'impute tant que le tableau d'amortissement qu'il met en place n'est pas importé.`,
    ]);
    expect(
      noteText({ code: "forclusion_start_unread", item_id: null, date: "2025-08-20", detail: "surendettement_measures:before_start:2023-04-05" }, new Map()),
    ).toBe(
      "plan ou mesures de surendettement du 20/08/2025 : le premier incident non régularisé avant eux n'est pas daté (ils datent au plus tard du jour de la reprise, et la première échéance du tableau d'amortissement du contrat, le 05/04/2023, les précède de plus de deux ans : nos données ne disent pas si la forclusion était acquise avant eux) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    // new:forclusion-note-on-non-loan-items: a line that is not a loan, never « importez le tableau »
    const line = noteText({ code: "forclusion_start_unread", item_id: "J-1", date: null, detail: "not_a_loan" }, new Map([["J-1", "N° J-1"]]));
    expect(line).toBe(
      "N° J-1 : premier incident non régularisé non daté : cette ligne n'est pas un prêt, et seul le tableau d'amortissement d'un prêt le date ; aucune date de forclusion indicative n'est calculée pour elle (C. conso R312-35), à vérifier.",
    );
    expect(line).not.toContain("importez");
    // new:rescheduling-effect-incident-unread: an incident our data date before it, never any incident before it
    expect(RESCHEDULING_EFFECT).toContain("que nos données datent avant lui");
    expect(RESCHEDULING_EFFECT).not.toContain("part du premier incident non régularisé avant lui");
  });

  it("holds the capital not yet due on a replacement's eve and words each pre-start reason (review rounds 6 and 7)", () => {
    // new:payment-after-replacement-imputes-capital-not-yet-due: the payment takes what was due the day before, the rest
    // held, and the card says which capital is held and since when — never « rien n'est plus calculé » alone
    const paid = rendered("pack-schedule-replaced-payment");
    expect(paid.chip).toBe(
      "Provisoire : réaménagement ou rééchelonnement du 20/09/2025 (N° L-2023-001) : le tableau d'amortissement qu'il met en place n'est pas importé ; rien n'est plus calculé du prêt à partir de cette date, sinon l'imputation des paiements sur ce qui était échu la veille : importez ce tableau (« Importer le tableau d'amortissement », dans « Conditions »)",
    );
    expect(paid.notes).toEqual([
      "N° L-2023-001 : réaménagement ou rééchelonnement du 20/09/2025 : le premier incident non régularisé qui le suit n'est pas daté (le tableau d'amortissement qu'il met en place n'est pas enregistré) ; la forclusion indicative (C. conso R312-35) garde le point de départ précédent, à vérifier.",
      `N° L-2023-001 : dont capital non échu la veille du réaménagement ou rééchelonnement du 20/09/2025, ${money("403304", "EUR")} : retenu, aucun paiement ne l'impute tant que le tableau d'amortissement qu'il met en place n'est pas importé.`,
    ]);
    const row = rows.find((x) => x.case === "pack-schedule-replaced-payment");
    expect([row?.status, row?.interest_minor, row?.total_minor]).toEqual(["provisional", 0, 403304]);
    // the measures' kind in the held note; an old row's amount alone keeps the earlier words
    expect(
      noteText({ code: "not_yet_due_capital", item_id: null, component: "principal", date: "2026-01-15", detail: "120000:surendettement_measures" }, new Map()),
    ).toBe(
      `dont capital non échu la veille du plan ou mesures de surendettement du 15/01/2026, ${money("120000", "EUR")} : retenu, aucun paiement ne l'impute tant que le tableau d'amortissement qu'ils mettent en place n'est pas importé.`,
    );
    expect(noteText({ code: "not_yet_due_capital", item_id: null, component: "principal", date: "2026-03-10", detail: "120000" }, new Map())).toBe(
      `dont capital non échu ${money("120000", "EUR")} : retenu jusqu'à la déchéance du terme, aucun paiement ne l'impute avant elle.`,
    );
    // review round 7: the table starting on its rescheduling's day is read both ways — provisional, the date conflict
    // named, never « n'est pas importé »
    const sameDay = rendered("pack-forclusion-same-day-table");
    expect(sameDay.chip).toBe(
      "Provisoire : réaménagement ou rééchelonnement du 20/10/2025 (N° L-2024-001), jour de la première échéance du tableau d'amortissement enregistré : nos données ne disent pas si ce tableau est celui qu'il met en place ou celui qu'il remplace ; rien n'est plus calculé du prêt à partir de cette date, sinon l'imputation des paiements sur ce qui était échu la veille, à vérifier : s'il est celui qu'il remplace, importez celui qu'il met en place (« Importer le tableau d'amortissement », dans « Conditions »)",
    );
    expect(JSON.stringify(sameDay)).not.toContain("n'est pas importé");
    // new:second-pre-start-restart-reason-wrong: measures after a rescheduling read on its own table, both before our
    // start — the reason is that rescheduling's, never the contract's age
    const say = (detail: string) => noteText({ code: "forclusion_start_unread", item_id: null, date: "2025-06-01", detail }, new Map());
    // review round 7 (new:pre-start-bound-counts-from-the-restart-not-its-first-instalment): the two years run from the
    // first instalment of the table in force before them (`<kind>:<cause>:<its first due date>[:<restart>:<kind>]`)
    expect(say("surendettement_measures:incident_before_start:2024-07-01:2024-06-01:rescheduling")).toBe(
      "plan ou mesures de surendettement du 01/06/2025 : le premier incident non régularisé avant eux n'est pas daté (ils datent au plus tard du jour de la reprise, comme le réaménagement ou rééchelonnement du 01/06/2024, et la première échéance du tableau d'amortissement qu'il met en place, le 01/07/2024, les précède d'au plus deux ans : la forclusion ne pouvait être acquise avant eux, mais nos données ne lisent aucun jour avant la reprise) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    expect(say("surendettement_measures:before_start:2023-07-01:2023-06-01:rescheduling")).toBe(
      "plan ou mesures de surendettement du 01/06/2025 : le premier incident non régularisé avant eux n'est pas daté (ils datent au plus tard du jour de la reprise, et la première échéance du tableau d'amortissement que met en place le réaménagement ou rééchelonnement du 01/06/2023, le 01/07/2023, les précède de plus de deux ans : nos données ne disent pas si la forclusion était acquise avant eux) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    expect(say("surendettement_measures:incident_before_start:2024-07-01:2024-06-01:rescheduling")).not.toContain("contrat");
    // an earlier restart of measures, named in the plural
    expect(say("surendettement_measures:before_start:2023-07-01:2023-06-01:surendettement_measures")).toContain(
      "ils datent au plus tard du jour de la reprise, et la première échéance du tableau d'amortissement que mettent en place le plan ou les mesures de surendettement du 01/06/2023, le 01/07/2023, les précède de plus de deux ans",
    );
    expect(say("rescheduling:incident_before_start:2024-07-01:2024-06-01:surendettement_measures")).toContain(
      "il date au plus tard du jour de la reprise, comme le plan ou les mesures de surendettement du 01/06/2024, et la première échéance du tableau d'amortissement qu'ils mettent en place, le 01/07/2024, le précède d'au plus deux ans : la forclusion ne pouvait être acquise avant lui",
    );
    // the reviewer's K1 (round 6): measures before our start, the contract's table recorded (plural)
    expect(say("surendettement_measures:before_start:2023-04-05")).toBe(
      "plan ou mesures de surendettement du 01/06/2025 : le premier incident non régularisé avant eux n'est pas daté (ils datent au plus tard du jour de la reprise, et la première échéance du tableau d'amortissement du contrat, le 05/04/2023, les précède de plus de deux ans : nos données ne disent pas si la forclusion était acquise avant eux) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
  });

  it("reads a table due first on its rescheduling's day both ways and says so (review round 7)", () => {
    // new:contract-table-replaced-on-its-first-due-date-read-as-put-in-place: an imported table whose first instalment
    // falls on a rescheduling's day — provisional, the date conflict named, never « Calcul à jour »; review round 8
    // (new:rebuilt-contract-table-read-both-ways-card-says-data-cannot-tell): the reviewer's file, the contract's table
    // rebuilt from its terms, is the contract's — read as replaced only, never « nos données ne disent pas »
    const contract = rendered("pack-schedule-same-day-contract-table");
    expect(contract.chip).toBe(
      "Provisoire : réaménagement ou rééchelonnement du 05/04/2023 (N° L-2023-001) : le tableau d'amortissement qu'il met en place n'est pas importé ; rien n'est plus calculé du prêt à partir de cette date, sinon l'imputation des paiements sur ce qui était échu la veille : importez ce tableau (« Importer le tableau d'amortissement », dans « Conditions »)",
    );
    expect(contract.notes).toEqual([
      "N° L-2023-001 : réaménagement ou rééchelonnement du 05/04/2023 : le premier incident non régularisé qui le suit n'est pas daté (le tableau d'amortissement qu'il met en place n'est pas enregistré) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
      `N° L-2023-001 : dont capital non échu la veille du réaménagement ou rééchelonnement du 05/04/2023, ${money("424666", "EUR")} : retenu, aucun paiement ne l'impute tant que le tableau d'amortissement qu'il met en place n'est pas importé.`,
    ]);
    expect(JSON.stringify(contract)).not.toContain("nos données ne disent pas");
    expect(JSON.stringify(contract)).not.toContain("enregistré a sa première échéance");
    expect(JSON.stringify(contract)).not.toContain("lu sur le tableau");
    const row = rows.find((x) => x.case === "pack-schedule-same-day-contract-table");
    expect([row?.status, row?.interest_minor, row?.total_minor]).toEqual(["provisional", 0, 424666]);
    // the same words on the rescheduling's own table (the mirror reading) and for measures
    expect(rendered("pack-forclusion-same-day-table").notes).toEqual([
      "N° L-2024-001 : réaménagement ou rééchelonnement du 20/10/2025 : le premier incident non régularisé n'est pas daté (le tableau d'amortissement enregistré a sa première échéance ce jour-là, et nos données ne disent pas s'il est celui qu'il met en place ou celui qu'il remplace) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
      `N° L-2024-001 : dont capital non échu la veille du réaménagement ou rééchelonnement du 20/10/2025, ${money("424666", "EUR")} : retenu, aucun paiement ne l'impute tant que nos données ne disent pas si le tableau d'amortissement enregistré est celui qu'il met en place, à vérifier.`,
    ]);
    expect(
      reasonText({ state: "provisional", reason: "schedule_same_day_replacement", item_id: "L-1", since: "2026-01-15", detail: "surendettement_measures" }, new Map([["L-1", "L-1"]])),
    ).toBe(
      "plan ou mesures de surendettement du 15/01/2026 (L-1), jour de la première échéance du tableau d'amortissement enregistré : nos données ne disent pas si ce tableau est celui qu'ils mettent en place ou celui qu'ils remplacent ; rien n'est plus calculé du prêt à partir de cette date, sinon l'imputation des paiements sur ce qui était échu la veille, à vérifier : s'il est celui qu'ils remplacent, importez celui qu'ils mettent en place (« Importer le tableau d'amortissement », dans « Conditions »)",
    );
    expect(
      noteText({ code: "forclusion_start_unread", item_id: null, date: "2026-01-15", detail: "surendettement_measures:same_day" }, new Map()),
    ).toBe(
      "plan ou mesures de surendettement du 15/01/2026 : le premier incident non régularisé n'est pas daté (le tableau d'amortissement enregistré a sa première échéance ce jour-là, et nos données ne disent pas s'il est celui qu'ils mettent en place ou celui qu'ils remplacent) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    expect(
      noteText({ code: "not_yet_due_capital", item_id: null, component: "principal", date: "2026-01-15", detail: "120000:surendettement_measures:same_day" }, new Map()),
    ).toBe(
      `dont capital non échu la veille du plan ou mesures de surendettement du 15/01/2026, ${money("120000", "EUR")} : retenu, aucun paiement ne l'impute tant que nos données ne disent pas si le tableau d'amortissement enregistré est celui qu'ils mettent en place, à vérifier.`,
    );
    // the rescheduling's effect no longer says the first instalment is read when it falls on the agreement's day
    expect(RESCHEDULING_EFFECT).not.toContain("sa première échéance comprise");
    expect(RESCHEDULING_EFFECT).toContain("peut être le sien comme celui qu'il remplace");
  });

  it("says what our data cannot read before the forclusion's start, never a later start (review round 8)", () => {
    // new:first-instalment-bound-trusts-a-table-after-a-tape-rescheduling: an imported table names no agreement, so
    // before any restart the two years run from the contract's date, never from the imported table's first instalment
    expect(rendered("pack-forclusion-restart-before-start-imported").notes).toEqual([
      "N° L-2023-001 : réaménagement ou rééchelonnement du 20/06/2025 : le premier incident non régularisé avant lui n'est pas daté (il date au plus tard du jour de la reprise, et le contrat du 01/03/2023 le précède de plus de deux ans : le tableau d'amortissement importé peut être celui d'un autre accord que le contrat, et nos données ne disent pas si la forclusion était acquise avant lui) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
      `N° L-2023-001 : dont capital non échu la veille du réaménagement ou rééchelonnement du 20/06/2025, ${money("467071", "EUR")} : retenu, aucun paiement ne l'impute tant que le tableau d'amortissement qu'il met en place n'est pas importé.`,
    ]);
    // a replacement the tape alone reports before the recorded table's first due date: which table was in force is not
    // read; the tape's fact never moves the start (« sans effet » no longer said: it leaves the start unread)
    const tape = rendered("pack-forclusion-tape-before-table").notes;
    expect(tape).toContain(
      "N° L-2023-001 : réaménagement ou rééchelonnement du 20/03/2023 : le premier incident non régularisé avant lui n'est pas daté (le réaménagement ou rééchelonnement du 20/03/2023, connu du seul fichier du cédant, date au plus tard du jour de la première échéance du tableau d'amortissement lu par le calcul : nos données ne disent pas quel tableau était alors en vigueur) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    expect(tape).toContain(
      "N° L-2023-001 : réaménagement ou rééchelonnement du 20/03/2023 connu du seul fichier du cédant : il ne reporte pas le point de départ de la forclusion indicative tant qu'il n'est pas enregistré avec l'avenant signé (question ouverte OQ-113), à vérifier.",
    );
    expect(JSON.stringify(tape)).not.toContain("sans effet sur la forclusion");
    // new:professional-prescription-start-from-a-cut-reading, the forclusion's base reading: cut by a replacement that
    // restarts nothing, no incident read before it — no date, never the acceleration's
    expect(rendered("pack-forclusion-incident-unread").notes).toContain(
      "N° L-2023-001 : réaménagement ou rééchelonnement du 20/09/2025 : le premier incident non régularisé n'est pas daté (aucun n'est lu avant lui, et le tableau d'amortissement qu'il met en place n'est pas importé) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    const say = (date: string, code: string, detail: string) => noteText({ code, item_id: null, date, detail }, new Map());
    expect(say("2025-09-20", "forclusion_incident_unread", "hors_calcul")).toBe(
      "dossier hors calcul depuis le 20/09/2025 : le premier incident non régularisé n'est pas daté (aucun n'est lu avant cette date, et rien n'est lu depuis) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    expect(say("2025-09-20", "forclusion_incident_unread", "servicing_end")).toBe(
      "gestion du dossier terminée le 20/09/2025 : le premier incident non régularisé n'est pas daté (aucun n'est lu avant cette date, et rien n'est lu depuis) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    expect(say("2025-09-20", "forclusion_incident_unread", "replaced:surendettement_measures")).toBe(
      "plan ou mesures de surendettement du 20/09/2025 : le premier incident non régularisé n'est pas daté (aucun n'est lu avant eux, et le tableau d'amortissement qu'ils mettent en place n'est pas importé) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    // a recorded restart, then a replacement the tape alone reports before the recorded table's first due date
    expect(say("2023-06-01", "forclusion_restart_unread", "rescheduling:tape:none:2023-06-15:rescheduling")).toBe(
      "réaménagement ou rééchelonnement du 01/06/2023 : le premier incident non régularisé qui le suit n'est pas daté (le réaménagement ou rééchelonnement du 15/06/2023, connu du seul fichier du cédant, date au plus tard du jour de la première échéance du tableau d'amortissement enregistré : nos données ne disent pas si ce tableau est celui qu'il met en place) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    expect(say("2023-06-01", "forclusion_restart_unread", "surendettement_measures:tape:kept:2023-06-15:surendettement_measures")).toBe(
      "plan ou mesures de surendettement du 01/06/2023 : le premier incident non régularisé qui les suit n'est pas daté (le plan ou les mesures de surendettement du 15/06/2023, connus du seul fichier du cédant, datent au plus tard du jour de la première échéance du tableau d'amortissement enregistré : nos données ne disent pas si ce tableau est celui qu'ils mettent en place) ; la forclusion indicative (C. conso R312-35) garde le point de départ précédent, à vérifier.",
    );
    // the tape's fact worded by its own kind, the restart by its own (mutant K10)
    expect(say("2023-06-01", "forclusion_restart_unread", "rescheduling:tape:none:2023-06-15:surendettement_measures")).toContain(
      "(le plan ou les mesures de surendettement du 15/06/2023, connus du seul fichier du cédant, datent au plus tard du jour de la première échéance du tableau d'amortissement enregistré : nos données ne disent pas si ce tableau est celui qu'il met en place)",
    );
    expect(say("2025-05-01", "forclusion_start_unread", "surendettement_measures:tape:2023-06-01:rescheduling")).toBe(
      "plan ou mesures de surendettement du 01/05/2025 : le premier incident non régularisé avant eux n'est pas daté (le réaménagement ou rééchelonnement du 01/06/2023, connu du seul fichier du cédant, date au plus tard du jour de la première échéance du tableau d'amortissement lu par le calcul : nos données ne disent pas quel tableau était alors en vigueur) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    // the contract's date not recorded (the consumer packs require it: never on their rows, worded all the same)
    expect(say("2025-06-20", "forclusion_start_unread", "rescheduling:contract_before_start")).toBe(
      "réaménagement ou rééchelonnement du 20/06/2025 : le premier incident non régularisé avant lui n'est pas daté (il date au plus tard du jour de la reprise, et la date du contrat n'est pas enregistrée : le tableau d'amortissement importé peut être celui d'un autre accord que le contrat, et nos données ne disent pas si la forclusion était acquise avant lui) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    // the rescheduling's effect: only an imported table may be the agreement's own (a rebuilt one is the contract's)
    expect(RESCHEDULING_EFFECT).toContain("Un tableau importé dont la première échéance tombe le jour même de l'avenant");
    expect(RESCHEDULING_EFFECT).not.toContain("Un tableau enregistré dont");
    // before any restart, the first instalment named is the contract's own table's (rebuilt from its terms)
    expect(say("2025-06-20", "forclusion_start_unread", "rescheduling:before_start:2023-04-05")).toContain(
      "il date au plus tard du jour de la reprise, et la première échéance du tableau d'amortissement du contrat, le 05/04/2023, le précède de plus de deux ans",
    );
  });

  it("words a date on its bound's own day as on or before it, the table as the one read (review round 9)", () => {
    const say = (date: string, code: string, detail: string) => noteText({ code, item_id: null, date, detail }, new Map());
    // new:card-says-a-restart-on-our-start-s-day-precedes-the-reprise: the engine's three pre-start causes hold on our
    // start's own day (the reviewer's file: « Reprise au 20/08/2025 », a rescheduling of 2025-08-20): never « précède »
    const imported = say("2025-08-20", "forclusion_start_unread", "rescheduling:contract_before_start:2023-03-01");
    expect(imported).toBe(
      "réaménagement ou rééchelonnement du 20/08/2025 : le premier incident non régularisé avant lui n'est pas daté (il date au plus tard du jour de la reprise, et le contrat du 01/03/2023 le précède de plus de deux ans : le tableau d'amortissement importé peut être celui d'un autre accord que le contrat, et nos données ne disent pas si la forclusion était acquise avant lui) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    for (const [kind, words] of [
      ["rescheduling", "il date"],
      ["surendettement_measures", "ils datent"],
    ] as const)
      for (const detail of [
        `${kind}:before_start:2023-04-05`,
        `${kind}:before_start:2023-07-01:2023-06-01:rescheduling`,
        `${kind}:incident_before_start:2024-07-01:2024-06-01:rescheduling`,
        `${kind}:contract_before_start:2023-03-01`,
      ]) {
        const note = say("2025-08-20", "forclusion_start_unread", detail);
        expect(note, detail).toContain(`(${words} au plus tard du jour de la reprise, `);
        expect(note, detail).not.toMatch(/précède(?:nt)? la reprise/);
      }
    expect(RESCHEDULING_EFFECT).toContain("(daté au plus tard du jour de la reprise, ou le tableau d'avant");
    // new:tape-note-says-precede-on-the-same-day-and-names-a-recorded-table-when-rebuilt: a tape's fact on the table's
    // first due date; the table read may be rebuilt from the contract's terms, none recorded (measures: the plural, Q2)
    expect(say("2023-07-05", "forclusion_start_unread", "surendettement_measures:tape:2023-07-05:surendettement_measures")).toBe(
      "plan ou mesures de surendettement du 05/07/2023 : le premier incident non régularisé avant eux n'est pas daté (le plan ou les mesures de surendettement du 05/07/2023, connus du seul fichier du cédant, datent au plus tard du jour de la première échéance du tableau d'amortissement lu par le calcul : nos données ne disent pas quel tableau était alors en vigueur) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    for (const cause of ["tape:2023-04-05:rescheduling", "replaced"])
      expect(say("2023-04-05", "forclusion_start_unread", `rescheduling:${cause}`), cause).not.toContain("enregistré");
    // a restart after the forclusion ran out: it is the restart that has no effect on the forclusion (measures: never
    // « sans effet sur eux »); one before our start: how the incident after it is read, never where the forclusion starts
    // (an acceleration may come before any incident, a later restart may move it)
    expect(say("2025-10-15", "forclusion_restart_after_acquired", "surendettement_measures:2025-06-05")).toContain(
      "ayant expiré le 05/06/2025 : tenus sans effet sur la forclusion",
    );
    expect(say("2025-06-20", "forclusion_restart_before_start", "rescheduling:2023-09-01")).not.toContain("part du premier");
    expect(say("2025-06-20", "forclusion_restart_before_start", "rescheduling")).not.toContain("part du premier");
    // the same words where the file was already hors calcul, or our servicing ended, before the restart
    for (const cause of ["hors_calcul", "servicing_end"])
      expect(say("2025-10-01", "forclusion_restart_unread", `rescheduling:${cause}:none`), cause).not.toContain("depuis");
  });

  it("names a payment a file hors calcul does not impute by its own date, never « postérieur » (review round 10)", () => {
    // new:hors-calcul-day-payment-called-posterieur, on every pack: `<hors calcul from>:<counted from>:<kind>:<id>`
    expect(rendered("pack-payments-hors-calcul").notes.slice(0, 4)).toEqual([
      // made before the measures of 15/08 and our start of 20/08; then between them: the day it is counted from is said
      "paiement du 05/08/2025, que le calcul date du 20/08/2025 : non imputé par le calcul (dossier hors calcul depuis le 15/08/2025).",
      "paiement du 16/08/2025, que le calcul date du 20/08/2025 : non imputé par le calcul (dossier hors calcul depuis le 15/08/2025).",
      "paiement du 20/08/2025 : non imputé par le calcul (dossier hors calcul depuis le 15/08/2025).",
      "paiement du 08/09/2025 : non imputé par le calcul (dossier hors calcul depuis le 15/08/2025).",
    ]);
    const say = (date: string, detail: string) => noteText({ code: "allocation_outside_engine", date, detail }, new Map());
    // on the measures' very day
    expect(say("2025-10-20", "2025-10-20:2025-10-20:payment:VIR-1")).toBe(
      "paiement du 20/10/2025 : non imputé par le calcul (dossier hors calcul depuis le 20/10/2025).",
    );
    // allocated again on a bank return's day, the file hors calcul since
    expect(say("2025-10-10", "2025-10-20:2025-11-03:payment:VIR-1")).toBe(
      "paiement du 10/10/2025, que le calcul date du 03/11/2025 : non imputé par le calcul (dossier hors calcul depuis le 20/10/2025).",
    );
    expect(say("2025-10-25", "2025-10-20:2025-10-25:direct_payment:DIR")).toBe(
      "paiement du 25/10/2025 : non imputé par le calcul (dossier hors calcul depuis le 20/10/2025).",
    );
    // a credit note applied is no payment
    expect(say("2026-05-11", "2026-05-04:2026-05-11:netting:AV")).toBe(
      "avoir appliqué le 11/05/2026 : non imputé par le calcul (dossier hors calcul depuis le 04/05/2026).",
    );
    // a row written before: its id alone, dated on the day the calculation counts it from
    expect(say("2025-08-20", "6f1b6d6e-0f0a-4c53-9d0e-0b8f3f6f2a11")).toBe(
      "paiement que le calcul date du 20/08/2025 : non imputé par le calcul (dossier hors calcul).",
    );
  });

  it("the fact form names the date and the pièce by the kind and the file's pack (UI-9)", () => {
    const form = readFileSync(join(__dirname, "../../app/backoffice/dossiers/[id]/fact-form.tsx"), "utf-8");
    expect(form).toContain("{evidenceLabel(kind, pack)}");
    expect(form).toContain("eventDateLabel(kind, pack)");
    const cards = readFileSync(join(__dirname, "../../app/backoffice/dossiers/[id]/calc-cards.tsx"), "utf-8");
    // a fact row names its kind only: a tape's rescheduling is never « conclu entre les intéressés »
    expect(cards).not.toContain("conclu entre les intéressés");
  });

  it("quotes a text with its cuts written « […] », never « … », in every string of the card (UI-11, LAW-9)", () => {
    const source = readFileSync(join(__dirname, "card.ts"), "utf-8").replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "");
    const quotes = source.match(/«[^»]*»/g) ?? [];
    const cuts = quotes.filter((q) => /(?:\s|«)…(?=\s|»|$)/.test(q));
    expect(quotes).toContain("« […] si le contrat l'a prévu […] »");
    expect(cuts).toEqual([]);
    // a UI ellipsis follows a word: no cut
    expect(/(?:\s|«)…(?=\s|»|$)/.test("« Choisissez… »")).toBe(false);
  });
});
