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
  type NoticeChoice,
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
  noticeChoices,
  noticeLabel,
  noticesOf,
  factDetail,
  factErrorCode,
  type FactEvent,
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

  // M3b-3 review round 2: what COMPLIANCE says the card notes for a delay moved past a closed day (OQ-109) is the card's
  // sentence, a « […] » standing for a date the card fills in
  it("COMPLIANCE quotes the card's note on a delay extended to the next working day (OQ-109)", () => {
    const extended = noteText(
      { code: "notice_delay_extended", item_id: "i-1", date: "2025-10-27", detail: "2025-10-10:2025-10-25" },
      refs,
    );
    const pattern = (q: string) =>
      new RegExp(q.split("[…]").map((part) => part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join(".+"));
    for (const marker of ["| OQ-109 |", "the note `notice_delay_extended`"]) {
      const line = lineOf("docs/COMPLIANCE.md", marker);
      const card = quotes(line.slice(line.indexOf(marker.startsWith("|") ? "the card notes" : marker)));
      expect(card.length, marker).toBeGreaterThan(0);
      for (const q of card) expect(extended, q).toMatch(pattern(q));
    }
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
  const held = `N° PRO-2022-7 : dont capital non échu ${money("1611487", "EUR")} : retenu jusqu'à la déchéance du terme, aucun paiement ne l'impute avant elle.`;

  it("words each cause of an acceleration not counted as what ops should do, each once, the acceleration by its date", () => {
    expect(rendered("pack-notice-none")).toEqual({
      chip: "Bloqué : déchéance du terme du 30/09/2025 (N° PRO-2022-7) non retenue : aucune mise en demeure préalable n'y est rattachée ; corrigez la déchéance et rattachez la mise en demeure restée sans effet (Cass. 1re civ. 3 juin 2015).",
      reasons: [],
      notes: [held],
    });
    for (const cause of ACCELERATION_CAUSES) {
      const dated = cause === "delay_not_expired" || cause === "later_notice" || cause === "earlier_notice";
      const text = accelerationCause(dated ? `${cause}:2025-09-15:2025-09-23` : cause);
      expect(text, cause).not.toMatch(/\b[a-z]+_[a-z_]+\b/);
      expect(text, cause).toMatch(/\.$/);
    }
  });

  it("tells the notice's own delay (decided law) from a later notice's (OQ-106), never asking to re-date a fact (CARD-2, UI-4)", () => {
    expect(rendered("pack-notice-not-expired").chip).toBe(
      "Bloqué : déchéance du terme du 30/09/2025 (N° PRO-2022-7) non retenue : la mise en demeure reçue le 25/09/2025 laissait jusqu'au 03/10/2025 pour régulariser : une déchéance prononcée au plus tard ce jour-là n'est pas retenue (Cass. 1re civ. 3 juin 2015) ; si une nouvelle déchéance a été notifiée après ce jour, enregistrez-la avec sa pièce et sa date.",
    );
    expect(rendered("pack-later-notice").chip).toBe(
      "Bloqué : déchéance du terme du 30/09/2025 (N° PRO-2022-7) non retenue : une autre mise en demeure, reçue le 10/10/2025, au plus tôt le jour de celle sur laquelle repose la déchéance, laisse jusqu'au 27/10/2025 pour régulariser : déchéance non retenue, à vérifier (question ouverte OQ-106) ; si une nouvelle déchéance a été notifiée après ce jour, enregistrez-la avec sa pièce et sa date, rattachée à cette mise en demeure.",
    );
    expect(accelerationCause("delay_not_expired:2025-09-15:2025-09-23")).not.toContain("OQ-106");
    // review round 3 (new:same-day-later-notice-not-read): a notice received the same day as the acceleration's is read as
    // a later one (the conservative default, OQ-106): the card never calls it « postérieure »
    expect(rendered("pack-later-notice-same-day").chip).toBe(
      "Bloqué : déchéance du terme du 30/09/2025 (N° PRO-2022-7) non retenue : une autre mise en demeure, reçue le 15/09/2025, au plus tôt le jour de celle sur laquelle repose la déchéance, laisse jusqu'au 15/10/2025 pour régulariser : déchéance non retenue, à vérifier (question ouverte OQ-106) ; si une nouvelle déchéance a été notifiée après ce jour, enregistrez-la avec sa pièce et sa date, rattachée à cette mise en demeure.",
    );
    expect(accelerationCause("later_notice:2025-09-15:2025-10-15")).not.toContain("postérieure");
    for (const cause of ["delay_not_expired:2025-10-10:2025-10-25", "later_notice:2025-10-10:2025-10-25"]) {
      expect(accelerationCause(cause)).not.toContain("date postérieure");
      expect(accelerationCause(cause)).toContain("enregistrez-la avec sa pièce et sa date");
    }
  });

  it("says another notice of the loan read for an acceleration, to check (review round 5, OQ-106)", () => {
    // received before the acceleration's notice, its longer delay still running on the acceleration's date
    expect(rendered("pack-earlier-notice-running").chip).toBe(
      "Bloqué : déchéance du terme du 01/10/2025 (N° PRO-2022-7) non retenue : une autre mise en demeure, reçue le 15/09/2025, avant celle sur laquelle repose la déchéance, laisse jusqu'au 15/10/2025 pour régulariser : déchéance non retenue, à vérifier (question ouverte OQ-106) ; si une nouvelle déchéance a été notifiée après ce jour, enregistrez-la avec sa pièce et sa date.",
    );
    // complied with within its delay, which ran past the acceleration's notice's: not counted, the loan on its schedule
    const complied =
      "N° PRO-2022-7 : déchéance du terme non retenue : la mise en demeure sur laquelle elle repose, reçue le 11/09/2025, est restée sans effet, mais l'arriéré réclamé par une autre mise en demeure de ce prêt, reçue le 15/09/2025, a été réglé au plus tard le 23/09/2025, dernier jour de son délai ; le prêt continue selon son tableau. Choix par défaut, à vérifier (question ouverte OQ-106).";
    expect(rendered("pack-other-notice-complied")).toEqual({ chip: "Calcul à jour", reasons: [], notes: [held, complied] });
    // beside an acceleration of the same day on that notice, regularised: each said
    const same = rendered("pack-other-notice-complied-same-day");
    expect(same.chip).toBe("Calcul à jour");
    expect(same.notes).toContain(complied);
    expect(same.notes).toContain(
      "N° PRO-2022-7 : déchéance du terme non retenue : l'arriéré réclamé par la mise en demeure reçue le 15/09/2025 a été réglé au plus tard le 23/09/2025, dernier jour de son délai ; le prêt continue selon son tableau. À vérifier (question ouverte OQ-108).",
    );
    // read both ways: undetermined, the other notice's delay said first
    const lead =
      "la mise en demeure sur laquelle elle repose est restée sans effet, mais une autre mise en demeure de ce prêt, reçue le 15/09/2025, laissait jusqu'au 23/09/2025 pour régulariser : si l'arriéré qu'elle réclamait a été réglé dans ce délai, la déchéance n'est pas retenue (choix par défaut, à vérifier : question ouverte OQ-106) ; ";
    expect(rendered("pack-other-notice-undetermined").chip).toBe(
      `Bloqué : déchéance du terme du 30/09/2025 (N° PRO-2022-7) indéterminée : ${lead}selon la lecture, l'arriéré a été réglé ou non dans ce délai (paiement non imputé du 20/09/2025 (rapproché, non imputé)) ; à trancher, rien n'est compté d'elle d'ici là (question ouverte OQ-108)`,
    );
    // two accelerations of one day, each undetermined: each its own sentence, once
    const two = rendered("pack-same-day-two-notices");
    expect(two.chip).toBe(
      "Bloqué : déchéance du terme du 30/09/2025 (N° PRO-2022-7) indéterminée : selon la lecture, l'arriéré a été réglé ou non dans le délai de la mise en demeure (paiement non imputé du 20/09/2025 (rapproché, non imputé)) ; à trancher, rien n'est compté d'elle d'ici là (question ouverte OQ-108)",
    );
    expect(two.reasons).toEqual([
      `déchéance du terme du 30/09/2025 (N° PRO-2022-7) indéterminée : ${lead}selon la lecture, l'arriéré a été réglé ou non dans ce délai (paiement non imputé du 20/09/2025 (rapproché, non imputé)) ; à trancher, rien n'est compté d'elle d'ici là (question ouverte OQ-108)`,
    ]);
    // a bound or the budget met reading the other notice: the same lead, the bound's own sentence
    expect(
      reasonText(
        { state: "blocked", reason: "acceleration_undetermined", item_id: "i", since: "2025-09-30", detail: "readings_beyond_budget:15,other_notice:2025-09-20:2025-09-25" },
        new Map([["i", "P-1"]]),
      ),
    ).toBe(
      "déchéance du terme du 30/09/2025 (P-1) non comptée : la mise en demeure sur laquelle elle repose est restée sans effet, mais une autre mise en demeure de ce prêt, reçue le 20/09/2025, laissait jusqu'au 25/09/2025 pour régulariser : si l'arriéré qu'elle réclamait a été réglé dans ce délai, la déchéance n'est pas retenue (choix par défaut, à vérifier : question ouverte OQ-106) ; 15 lectures des délais de ces mises en demeure seraient nécessaires, au-delà des 9 qu'un calcul lit pour une déchéance du terme (question fondateur 29) ; à vérifier",
    );
    expect(
      reasonText({ state: "blocked", reason: "acceleration_undetermined", detail: "several_loans_pending,other_notice:2025-09-20:2025-09-25" }, new Map()),
    ).toContain("un paiement non imputé daté dans ce délai ;");
    expect(readingToken("other_notice:2025-09-15:2025-09-23")).toBe(
      "délai d'une autre mise en demeure de ce prêt, reçue le 15/09/2025, jusqu'au 23/09/2025",
    );
    // without another notice, nothing of it is said
    for (const r of rows.filter((x) => !JSON.stringify([x.reasons, x.notes]).includes("other_notice")))
      expect(JSON.stringify(rendered(r.case)), r.case).not.toContain("une autre mise en demeure de ce prêt");
  });

  it("never says « réglé » when no instalment was unpaid at a notice's receipt (review round 6, OQ-106)", () => {
    // the acceleration's own notice, received before #39 fell due: nothing was paid, nothing was due
    const own =
      "N° PRO-2022-7 : déchéance du terme non retenue : selon le tableau d'amortissement et les paiements du dossier, aucune échéance n'était impayée à la réception, le 08/09/2025, de la mise en demeure sur laquelle elle repose ; le prêt continue selon son tableau. Choix par défaut, à vérifier (question ouverte OQ-106).";
    expect(rendered("pack-notice-nothing-due")).toEqual({ chip: "Calcul à jour", reasons: [], notes: [own, held] });
    // another notice of the loan, its delay past the acceleration's notice's, received when nothing was due
    const other = rendered("pack-other-notice-nothing-due");
    expect(other.chip).toBe("Calcul à jour");
    expect(other.notes).toContain(
      "N° PRO-2022-7 : déchéance du terme non retenue : la mise en demeure sur laquelle elle repose, reçue le 12/09/2025, est restée sans effet, mais une autre mise en demeure de ce prêt, reçue le 08/09/2025, laissait jusqu'au 23/09/2025 pour régulariser, et selon le tableau d'amortissement et les paiements du dossier, aucune échéance n'était impayée à sa réception ; le prêt continue selon son tableau. Choix par défaut, à vérifier (question ouverte OQ-106).",
    );
    // received before our start: what the opening shows at our start, never what the file cannot know
    expect(rendered("pack-notice-before-start-nothing-due").notes).toContain(
      "N° PRO-2022-7 : déchéance du terme non retenue : selon le tableau d'amortissement, la reprise du dossier et ses paiements antérieurs à la réception, aucune échéance échue au plus tard à la réception, le 14/08/2025, de la mise en demeure sur laquelle elle repose n'était impayée à la reprise, le 20/08/2025 ; le prêt continue selon son tableau. Choix par défaut, à vérifier (question ouverte OQ-106).",
    );
    expect(
      noteText({ code: "other_notice_nothing_due", item_id: "i", date: "2025-09-23", detail: "2025-08-14:2025-09-12:2025-08-20" }, new Map([["i", "P-1"]])),
    ).toBe(
      "P-1 : déchéance du terme non retenue : la mise en demeure sur laquelle elle repose, reçue le 12/09/2025, est restée sans effet, mais une autre mise en demeure de ce prêt, reçue le 14/08/2025, laissait jusqu'au 23/09/2025 pour régulariser, et selon le tableau d'amortissement, la reprise du dossier et ses paiements antérieurs à la réception, aucune échéance échue au plus tard à sa réception n'était impayée à la reprise, le 20/08/2025 ; le prêt continue selon son tableau. Choix par défaut, à vérifier (question ouverte OQ-106).",
    );
    for (const name of ["pack-notice-nothing-due", "pack-other-notice-nothing-due", "pack-notice-before-start-nothing-due"])
      expect(JSON.stringify(rendered(name)), name).not.toContain("réglé");
  });

  it("says another notice of the loan without a recorded receipt keeps the acceleration undetermined (review round 6, OQ-106)", () => {
    const lead =
      "Bloqué : déchéance du terme du 30/09/2025 (N° PRO-2022-7) indéterminée : une autre mise en demeure de ce prêt, envoyée le 12/09/2025, n'a pas de date de réception enregistrée : reçue, son délai a pu courir encore à la date de la déchéance (choix par défaut, à vérifier : question ouverte OQ-106) ; enregistrez sa date de réception, la déchéance est alors relue";
    expect(rendered("pack-other-notice-no-receipt").chip).toBe(lead);
    expect(rendered("pack-other-notice-no-receipt-complied").chip).toBe(lead);
    expect(readingToken("other_notice_no_receipt:2025-09-12")).toBe(
      "autre mise en demeure de ce prêt envoyée le 12/09/2025, réception non enregistrée",
    );
  });

  it("says what a notice without a recorded receipt sent after the acceleration does, from the dates (review round 7, OQ-106)", () => {
    // sent 05/10, after the acceleration of 30/09: received on 05/10 at the earliest, its delay never ran on 30/09 — a
    // later notice whose delay runs past it (OQ-106's later-notice default)
    const after =
      "Bloqué : déchéance du terme du 30/09/2025 (N° PRO-2022-7) indéterminée : une autre mise en demeure de ce prêt, envoyée le 05/10/2025, après la déchéance, n'a pas de date de réception enregistrée : reçue, elle laisserait au débiteur un délai pour régulariser courant après la date de la déchéance, et celle-ci ne serait pas retenue (choix par défaut, à vérifier : question ouverte OQ-106) ; enregistrez sa date de réception, la déchéance est alors relue";
    expect(rendered("pack-other-notice-no-receipt-sent-after").chip).toBe(after);
    expect(rendered("pack-other-notice-no-receipt-sent-after").chip).not.toContain("a pu courir");
    const reason = (since: string | null) =>
      reasonText(
        { state: "blocked", reason: "acceleration_undetermined", item_id: "i", since, detail: "other_notice_no_receipt:2025-09-30" },
        new Map([["i", "P-1"]]),
      );
    // sent the day of the acceleration: received that day at the earliest, its delay may run on it
    expect(reason("2025-09-30")).toBe(
      "déchéance du terme du 30/09/2025 (P-1) indéterminée : une autre mise en demeure de ce prêt, envoyée le 30/09/2025, n'a pas de date de réception enregistrée : reçue, son délai a pu courir encore à la date de la déchéance (choix par défaut, à vérifier : question ouverte OQ-106) ; enregistrez sa date de réception, la déchéance est alors relue",
    );
    expect(reason("2025-09-29")).toContain("envoyée le 30/09/2025, après la déchéance, n'a pas de date de réception enregistrée : reçue, elle laisserait");
    // without the acceleration's date, neither is said
    expect(reason(null)).toBe(
      "déchéance du terme (P-1) indéterminée : une autre mise en demeure de ce prêt, envoyée le 30/09/2025, n'a pas de date de réception enregistrée : reçue, elle peut empêcher de retenir la déchéance (choix par défaut, à vérifier : question ouverte OQ-106) ; enregistrez sa date de réception, la déchéance est alors relue",
    );
  });

  it("names « aucune échéance impayée à la réception » as a reading of its own, never « réglé ou non » for it (review round 7)", () => {
    const tail = " ; à trancher, rien n'est compté d'elle d'ici là (questions ouvertes OQ-106, OQ-108)";
    const head = "Bloqué : déchéance du terme du 30/09/2025 (N° PRO-2022-7) indéterminée : selon la lecture, ";
    // money pending dated before the receipt: allocated, nothing due at the receipt; rejected, paid in the delay — or not
    expect(rendered("pack-pending-before-receipt-or-paid").chip).toBe(
      `${head}aucune échéance n'était impayée à la réception de la mise en demeure, le 15/09/2025, ou l'arriéré a été réglé dans son délai (paiement non imputé du 12/09/2025 (rapproché, non imputé))${tail}`,
    );
    expect(rendered("pack-pending-before-receipt-or-unpaid").chip).toBe(
      `${head}aucune échéance n'était impayée à la réception de la mise en demeure, le 15/09/2025, ou l'arriéré n'a pas été réglé dans son délai (paiement non imputé du 12/09/2025 (rapproché, non imputé))${tail}`,
    );
    // booked before the receipt, valued inside the delay: rejected, at its booking, at its value date — three outcomes
    expect(rendered("pack-pending-booked-before-receipt-valued-in-delay").chip).toBe(
      `${head}aucune échéance n'était impayée à la réception de la mise en demeure, le 15/09/2025, ou l'arriéré a été réglé ou non dans son délai (paiement non imputé du 12/09/2025 (rapproché, non imputé))${tail}`,
    );
    // received before our start: what the opening showed at our start, the seller's figures deciding
    const start = "aucune échéance échue au plus tard à la réception de la mise en demeure, le 08/08/2025, n'était impayée à la reprise, le 20/08/2025, ou l'arriéré ";
    const seller = " dans son délai (paiements reçus et intérêts échus déclarés par le cédant avant la reprise, délai jusqu'au 25/08/2025)";
    expect(rendered("pack-before-start-interest-either-paid").chip).toBe(`${head}${start}a été réglé${seller}${tail}`);
    expect(rendered("pack-before-start-interest-capital-paid").chip).toBe(`${head}${start}n'a pas été réglé${seller}${tail}`);
    expect(rendered("pack-before-start-interest-partly-paid").chip).toBe(`${head}${start}a été réglé ou non${seller}${tail}`);
    // the delay ended before our start: the seller's payments decide each outcome, nothing due at the receipt included
    expect(rendered("pack-notice-before-start-undetermined").chip).toBe(
      `${head}aucune échéance n'était impayée à la réception de la mise en demeure, le 15/09/2025, ou l'arriéré a été réglé ou non dans son délai (paiements reçus et intérêts échus déclarés par le cédant avant la reprise, délai jusqu'au 23/09/2025)${tail}`,
    );
    // another notice of the loan read for the acceleration: its own receipt
    expect(rendered("pack-other-notice-before-start-interest-capital-paid").chip).toBe(
      "Bloqué : déchéance du terme du 30/09/2025 (N° PRO-2022-7) indéterminée : la mise en demeure sur laquelle elle repose est restée sans effet, mais une autre mise en demeure de ce prêt, reçue le 08/08/2025, laissait jusqu'au 22/09/2025 pour régulariser : si l'arriéré qu'elle réclamait a été réglé dans ce délai, la déchéance n'est pas retenue (choix par défaut, à vérifier : question ouverte OQ-106) ; selon la lecture, aucune échéance échue au plus tard à sa réception n'était impayée à la reprise, le 20/08/2025, ou l'arriéré qu'elle réclamait n'a pas été réglé dans ce délai (paiements reçus et intérêts échus déclarés par le cédant avant la reprise, délai jusqu'au 22/09/2025)" +
        tail,
    );
    expect(
      reasonText({ state: "blocked", reason: "acceleration_undetermined", detail: "payment_date:2025-09-25:2025-09-22,nothing_due:2025-09-15:2025-09-15:paid,other_notice:2025-09-15:2025-09-23" }, new Map()),
    ).toContain("selon la lecture, aucune échéance n'était impayée à sa réception, ou l'arriéré qu'elle réclamait a été réglé dans ce délai (paiement comptabilisé le 25/09/2025, valeur le 22/09/2025)");
    // « réglé ou non » only where both readings are made, « réglé » never beside a reading where nothing was owed alone
    for (const name of ["pack-pending-before-receipt-or-paid", "pack-pending-before-receipt-or-unpaid", "pack-before-start-interest-either-paid", "pack-before-start-interest-capital-paid"])
      expect(rendered(name).chip, name).not.toContain("réglé ou non");
    for (const name of ["pack-pending-before-receipt-or-unpaid", "pack-before-start-interest-capital-paid"])
      expect(rendered(name).chip, name).not.toContain("a été réglé");
    expect(readingToken("nothing_due:2025-09-15:2025-09-15:paid")).toBe("aucune échéance impayée à la réception du 15/09/2025");
    expect(readingToken("nothing_due:2025-08-08:2025-08-20:unpaid")).toBe(
      "aucune échéance échue au plus tard à la réception du 08/08/2025 impayée à la reprise du 20/08/2025",
    );
  });

  it("names the imputation read both ways, of a payment made after a later instalment fell due and of a credit on the interest (review round 8)", () => {
    const head = (on: string) => `Bloqué : déchéance du terme du ${on} (N° PRO-2022-7) indéterminée : selon la lecture, `;
    const imputed = (on: string) =>
      `paiements et crédits jusqu'au ${on} imputés d'abord sur tous les intérêts échus et les autres sommes payées avant le capital, ou d'abord sur les échéances les plus anciennes`;
    // the verifier's P1: VIR-1 paid #40's interest before #39's capital (50,00 € short), or #39 first — on 03cf332 « réglé »,
    // « Calcul à jour »
    const p1 = rendered("pack-later-instalment-interest-paid");
    expect(p1.chip).toBe(
      `${head("20/10/2025")}l'arriéré a été réglé ou non dans le délai de la mise en demeure (${imputed("16/10/2025")}) ; à trancher, rien n'est compté d'elle d'ici là (question ouverte OQ-108)`,
    );
    expect(JSON.stringify(p1)).not.toContain("a été réglé au plus tard");
    // the verifier's Z09: a credit of 31,54 € on the interest, #39's capital 26,89 € short
    expect(rendered("pack-interest-credit-read-both-ways").chip).toBe(
      `${head("30/09/2025")}l'arriéré a été réglé ou non dans le délai de la mise en demeure (${imputed("23/09/2025")}) ; à trancher, rien n'est compté d'elle d'ici là (question ouverte OQ-108)`,
    );
    // the credit covering #39 before the receipt: nothing due then — or unpaid, kept on the interest
    expect(rendered("pack-interest-credit-at-receipt").chip).toBe(
      `${head("30/09/2025")}aucune échéance n'était impayée à la réception de la mise en demeure, le 15/09/2025, ou l'arriéré n'a pas été réglé dans son délai (${imputed("23/09/2025")}) ; à trancher, rien n'est compté d'elle d'ici là (questions ouvertes OQ-106, OQ-108)`,
    );
    expect(readingToken("imputation:2025-10-16")).toBe(imputed("16/10/2025"));
  });

  it("names a sum paid before the capital, a payment naming no loan and the seller's declared interest, each read both ways (review round 9)", () => {
    const head = (on: string, item = "N° PRO-2022-7") => `Bloqué : déchéance du terme du ${on} (${item}) indéterminée : selon la lecture, `;
    const tail = (oqs: string) => ` ; à trancher, rien n'est compté d'elle d'ici là (${oqs})`;
    const imputed =
      "paiements et crédits jusqu'au 16/10/2025 imputés d'abord sur tous les intérêts échus et les autres sommes payées avant le capital, ou d'abord sur les échéances les plus anciennes";
    // the very sum claimed, paid in the delay, on 0,39 € of legal interest or 30,00 € of the seller's late interest first:
    // on d51f10e « Calcul à jour », the acceleration counted
    for (const name of ["pack-legal-interest-paid-first-in-delay", "pack-seller-late-interest-paid-first-in-delay"])
      expect(rendered(name).chip, name).toBe(
        `${head("20/10/2025")}l'arriéré a été réglé ou non dans le délai de la mise en demeure (${imputed})${tail("question ouverte OQ-108")}`,
      );
    // two loans, a payment naming neither: each loan's own row
    const debts =
      "paiements jusqu'au 23/09/2025, ou leur reste, sans indication de la dette payée ou de sa part, imputés d'abord sur ce prêt, ou d'abord sur les autres créances du dossier, dans un ordre ou un autre, ou partagés entre ces dettes";
    expect(readingToken("several_debts_imputation:2025-09-23")).toBe(debts);
    const unnamed = (on: string, item: string) =>
      `${head(on, item)}l'arriéré a été réglé ou non dans le délai de la mise en demeure (${debts})${tail("question ouverte OQ-108")}`;
    const both = rendered("pack-two-loans-undesignated-payment");
    expect(both.chip).toBe(unnamed("30/09/2025", "N° PRO-2022-7"));
    expect(both.reasons).toContain(unnamed("31/10/2025", "N° PRO-2023-8").replace("Bloqué : ", ""));
    expect(JSON.stringify(both)).not.toContain("a été réglé au plus tard");
    expect(rendered("pack-two-loans-undesignated-payment-one-short").chip).toBe(unnamed("31/10/2025", "N° PRO-2023-8"));
    // the interest échu the seller declares: an instalment's, or none's
    expect(rendered("pack-seller-accrued-interest-at-receipt").chip).toBe(
      `${head("30/09/2025")}aucune échéance n'était impayée à la réception de la mise en demeure, le 25/08/2025, ou l'arriéré n'a pas été réglé dans son délai (paiements reçus et intérêts échus déclarés par le cédant avant la reprise, délai jusqu'au 09/09/2025)${tail("questions ouvertes OQ-106, OQ-108")}`,
    );
    // paid before the notice was received, on our start: never « réglé » within its delay
    const early = rendered("pack-notice-on-start-paid-before");
    expect(early).toEqual({
      chip: "Calcul à jour",
      reasons: [],
      notes: [
        "N° PRO-2022-7 : déchéance du terme non retenue : selon le tableau d'amortissement et les paiements du dossier, aucune échéance n'était impayée à la réception, le 15/09/2025, de la mise en demeure sur laquelle elle repose ; le prêt continue selon son tableau. Choix par défaut, à vérifier (question ouverte OQ-106).",
        `N° PRO-2022-7 : dont capital non échu ${money("1611487", "EUR")} : retenu jusqu'à la déchéance du terme, aucun paiement ne l'impute avant elle.`,
      ],
    });
  });

  it("names the other debt paid first and a payment's own dates, never « réglé » nor counted of them (review round 10)", () => {
    const undetermined = (on: string, outcome: string, by: string, oqs: string) =>
      `Bloqué : déchéance du terme du ${on} (N° PRO-2022-7) indéterminée : selon la lecture, ${outcome} (${by}) ; à trancher, rien n'est compté d'elle d'ici là (${oqs})`;
    const nothing = (receipt: string, then: string) =>
      `aucune échéance n'était impayée à la réception de la mise en demeure, le ${receipt}, ou l'arriéré ${then} dans son délai`;
    const debts =
      "paiements jusqu'au 23/09/2025, ou leur reste, sans indication de la dette payée ou de sa part, imputés d'abord sur ce prêt, ou d'abord sur les autres créances du dossier, dans un ordre ou un autre, ou partagés entre ces dettes";
    const both = "questions ouvertes OQ-106, OQ-108";
    // three loans, a payment naming none then one naming another loan: on 216aa1f counted, « Calcul à jour »
    expect(rendered("pack-three-loans-unnamed-payment-then-named").chip).toBe(
      undetermined("30/09/2025", nothing("15/09/2025", "n'a pas été réglé"), debts, both),
    );
    // both inside the delay: on 216aa1f « réglé au plus tard le 23/09/2025 »
    const inDelay = rendered("pack-three-loans-unnamed-payment-then-named-in-delay");
    expect(inDelay.chip).toBe(
      undetermined("30/09/2025", "l'arriéré a été réglé ou non dans le délai de la mise en demeure", debts, "question ouverte OQ-108"),
    );
    expect(JSON.stringify(inDelay)).not.toContain("a été réglé au plus tard");
    // paid inside a delay ended before our start, its allocation dated our start: on 216aa1f counted once allocated
    expect(rendered("pack-delay-before-start-paid-in-it").chip).toBe(
      undetermined(
        "10/09/2025",
        nothing("11/08/2025", "a été réglé ou non"),
        "paiements reçus et intérêts échus déclarés par le cédant avant la reprise, délai jusqu'au 18/08/2025",
        both,
      ),
    );
    // its value date before the receipt, booked after it: on 216aa1f « aucune échéance n'était impayée à la réception »
    expect(rendered("pack-payment-dates-around-the-receipt").chip).toBe(
      undetermined(
        "30/09/2025",
        nothing("15/09/2025", "a été réglé"),
        "paiement comptabilisé le 16/09/2025, valeur le 12/09/2025",
        both,
      ),
    );
  });

  it("says a payment may be shared among the debts, and names its two dates around a due day (review round 11)", () => {
    const undetermined = (outcome: string, by: string, oqs: string) =>
      `Bloqué : déchéance du terme du 30/09/2025 (N° PRO-2022-7) indéterminée : selon la lecture, ${outcome} (${by}) ; à trancher, rien n'est compté d'elle d'ici là (${oqs})`;
    const nothing = "aucune échéance n'était impayée à la réception de la mise en demeure, le 15/09/2025, ou l'arriéré n'a pas été réglé dans son délai";
    const debts =
      "paiements jusqu'au 23/09/2025, ou leur reste, sans indication de la dette payée ou de sa part, imputés d'abord sur ce prêt, ou d'abord sur les autres créances du dossier, dans un ordre ou un autre, ou partagés entre ces dettes";
    const both = "questions ouvertes OQ-106, OQ-108";
    // shared pro rata by the two equal loans, #39 is left 252,50 € short: on a7d9588 « réglé au plus tard le 23/09/2025 »
    const shared = rendered("pack-three-loans-unnamed-payment-shared");
    expect(shared.chip).toBe(
      undetermined("l'arriéré a été réglé ou non dans le délai de la mise en demeure", debts, "question ouverte OQ-108"),
    );
    expect(JSON.stringify(shared)).not.toContain("a été réglé au plus tard");
    // a payment the bank took back, on the loan the next one names: on a7d9588 counted, « Calcul à jour »
    expect(rendered("pack-three-loans-unnamed-payment-returned").chip).toBe(undetermined(nothing, debts, both));
    // booked on #39's due day, valued the day before: on a7d9588 counted, « Calcul à jour »
    expect(rendered("pack-payment-dates-around-due-date").chip).toBe(
      undetermined(nothing, "paiement comptabilisé le 10/09/2025, valeur le 09/09/2025", both),
    );
  });

  it("names once a payment whose two ends differ, whatever its allocations, and counts past three of them (review round 12)", () => {
    const undetermined = (outcome: string, by: string, oqs = "question ouverte OQ-108") =>
      `Bloqué : déchéance du terme du 30/09/2025 (N° PRO-2022-7) indéterminée : selon la lecture, ${outcome} (${by}) ; à trancher, rien n'est compté d'elle d'ici là (${oqs})`;
    const paid = "l'arriéré a été réglé ou non dans le délai de la mise en demeure";
    const debts =
      "paiements jusqu'au 23/09/2025, ou leur reste, sans indication de la dette payée ou de sa part, imputés d'abord sur ce prêt, ou d'abord sur les autres créances du dossier, dans un ordre ou un autre, ou partagés entre ces dettes";
    expect(rendered("pack-taken-back-rest-elsewhere").chip).toBe(undetermined(paid, "paiement du 20/09/2025 désimputé"));
    expect(rendered("pack-rest-pending-cent-returned").chip).toBe(
      undetermined(paid, "paiement non imputé du 20/09/2025 (rapproché, non imputé)"),
    );
    // refunded in part, nothing of it taken back nor waiting, one bank date: never « comptabilisé le X, valeur le X »
    expect(rendered("pack-rest-refunded").chip).toBe(undetermined(paid, "paiement du 20/09/2025, repris par la banque ou remboursé en partie"));
    expect(readingToken("payment_date:2025-09-20:2025-09-22")).toBe("paiement comptabilisé le 20/09/2025, valeur le 22/09/2025");
    // on b753c14 « réglé au plus tard le 23/09/2025 »
    expect(rendered("pack-two-loans-valued-after-the-delay-and-returned").chip).toBe(
      undetermined(paid, `paiement comptabilisé le 16/09/2025, valeur le 24/09/2025 ; ${debts}`),
    );
    // on b753c14 « réglé » too; every outcome its readings leave possible is said, the arrears « réglé ou non »
    const interest = rendered("pack-two-loans-interest-only-claim-late-interest-older");
    expect(interest.chip).toContain(
      "aucune échéance n'était impayée à la réception de la mise en demeure, le 15/09/2025, ou l'arriéré a été réglé ou non dans son délai",
    );
    expect(JSON.stringify(interest)).not.toContain("a été réglé au plus tard");
    // four payments pending, one moved four times: on b753c14 none was read past three
    expect(rendered("pack-four-pending-counted").chip).toBe("Calcul à jour");
    expect(rendered("pack-payment-moved-four-times").chip).toBe("Calcul à jour");
    expect(READING_TOKENS.filter((token) => token.includes("beyond"))).toEqual(["readings_beyond_budget"]);
  });

  it("names what decides an undetermined acceleration, each reading token in full with its dates (UI-13)", () => {
    const pending = rendered("pack-pending-matched");
    expect(pending.chip).toBe(
      "Bloqué : déchéance du terme du 30/09/2025 (N° PRO-2022-7) indéterminée : selon la lecture, l'arriéré a été réglé ou non dans le délai de la mise en demeure (paiement non imputé du 20/09/2025 (rapproché, non imputé)) ; à trancher, rien n'est compté d'elle d'ici là (question ouverte OQ-108)",
    );
    expect(rendered("pack-payment-date-straddles").chip).toBe(
      "Bloqué : déchéance du terme du 30/09/2025 (N° PRO-2022-7) indéterminée : selon la lecture, l'arriéré a été réglé ou non dans le délai de la mise en demeure (paiement comptabilisé le 25/09/2025, valeur le 22/09/2025) ; à trancher, rien n'est compté d'elle d'ici là (question ouverte OQ-108)",
    );
    // review round 7: the seller's payments decide whether anything was unpaid at the receipt too
    expect(rendered("pack-notice-before-start-undetermined").chip).toBe(
      "Bloqué : déchéance du terme du 30/09/2025 (N° PRO-2022-7) indéterminée : selon la lecture, aucune échéance n'était impayée à la réception de la mise en demeure, le 15/09/2025, ou l'arriéré a été réglé ou non dans son délai (paiements reçus et intérêts échus déclarés par le cédant avant la reprise, délai jusqu'au 23/09/2025) ; à trancher, rien n'est compté d'elle d'ici là (questions ouvertes OQ-106, OQ-108)",
    );
    expect(readingToken("payment_taken_back:2025-09-20")).toBe("paiement du 20/09/2025 désimputé");
    for (const token of READING_TOKENS) expect(readingToken(`${token}:2025-09-20:matched`), token).not.toMatch(/\b[a-z]+_[a-z_]+\b/);
  });

  it("words a bound or a missing schedule as its own sentence, never « réglé ou non » (CARD-1, UI-5)", () => {
    expect(rendered("pack-two-loans-pending").reasons).toEqual([
      "déchéance du terme du 30/09/2025 (N° PRO-2023-8) non comptée : plusieurs prêts au dossier et un paiement non imputé daté dans le délai de la mise en demeure ; le prêt qu'il aurait payé n'est jamais deviné : imputez-le, la déchéance est alors relue (question fondateur 24)",
    ]);
    expect(rendered("pack-two-loans-taken-back").chip).toBe(
      "Bloqué : déchéance du terme du 30/09/2025 (N° PRO-2022-7) non comptée : plusieurs prêts au dossier et un paiement désimputé dans le délai de la mise en demeure ; le prêt qu'il aurait payé n'est jamais deviné : imputez-le, la déchéance est alors relue (question fondateur 14)",
    );
    expect(rendered("pack-schedule-missing-not-monthly").chip).toBe(
      "Bloqué : déchéance du terme du 30/09/2025 (N° PRO-2022-7) indéterminée : tableau d'amortissement manquant, l'arriéré ne peut être lu ; importez-le",
    );
    expect(reasonText({ state: "blocked", reason: "acceleration_undetermined", detail: "several_loans_undetermined" }, new Map())).toBe(
      "déchéance du terme indéterminée : la déchéance d'un autre prêt du dossier, antérieure, est elle-même indéterminée et peut changer ce que les paiements ont réglé ; tranchez-la d'abord",
    );
    expect(reasonText({ state: "blocked", reason: "acceleration_undetermined", item_id: "i", since: "2025-09-30", detail: "readings_beyond_budget:27" }, new Map([["i", "P-1"]]))).toBe(
      "déchéance du terme du 30/09/2025 (P-1) non comptée : 27 lectures du délai de la mise en demeure seraient nécessaires, au-delà des 9 qu'un calcul lit pour une déchéance du terme (question fondateur 29) ; à vérifier",
    );
    // review round 2: the budget is each acceleration's, never the file's
    expect(readingToken("readings_beyond_budget:12")).toBe(
      "12 lectures du délai nécessaires, au-delà des 9 qu'un calcul lit pour une déchéance du terme",
    );
    for (const token of ["several_loans_pending", "several_loans_taken_back", "several_loans_undetermined", "readings_beyond_budget:27", "schedule_missing"]) {
      const text = reasonText({ state: "blocked", reason: "acceleration_undetermined", detail: token }, new Map());
      expect(text, token).not.toContain("selon la lecture");
      expect(text, token).not.toContain("réglé ou non");
    }
  });

  it("counts every payment not yet allocated, one per money, and says which may change the acceleration (ENG-7, UI-1, UI-7)", () => {
    expect(rendered("pack-pending-matched").notes[0]).toBe(
      "1 paiement non imputé au dossier : du 20/09/2025 (rapproché, non imputé), qui peut changer la déchéance du terme (N° PRO-2022-7). Il n'entre dans aucun montant ci-dessus.",
    );
    expect(rendered("pack-two-pending-same-day").notes[0]).toBe(
      "2 paiements non imputés au dossier : du 20/09/2025 (rapproché, non imputé), qui peut changer la déchéance du terme (N° PRO-2022-7) ; du 20/09/2025 (rapproché, non imputé), qui peut changer la déchéance du terme (N° PRO-2022-7). Aucun n'entre dans un montant ci-dessus.",
    );
    // after the delay's last day: it never changes the acceleration (counted, « Calcul à jour »)
    const after = rendered("pack-pending-after-delay");
    expect(after.chip).toBe("Calcul à jour");
    expect(after.notes).toEqual(["1 paiement non imputé au dossier : du 05/10/2025 (rapproché, non imputé). Il n'entre dans aucun montant ci-dessus."]);
    // a refused direct payment is one of them (B6)
    expect(rendered("pack-pending-direct-refused").notes[0]).toContain("(paiement direct refusé à la comptabilisation, à classer)");
    const s = summary({
      notes: [
        { code: "payment_pending", date: "2025-09-20", detail: "matched:P-1" },
        { code: "payment_pending", date: "2025-09-20", detail: "matched:P-2" },
        { code: "payment_pending", date: "2025-09-21", detail: "direct_refused:D-1" },
      ],
    });
    expect(cardLines(s, new Map()).notes).toEqual([
      "3 paiements non imputés au dossier : du 20/09/2025 (rapproché, non imputé) ; du 20/09/2025 (rapproché, non imputé) ; du 21/09/2025 (paiement direct refusé à la comptabilisation, à classer). Aucun n'entre dans un montant ci-dessus.",
    ]);
    // one money deciding two loans' accelerations is one payment
    expect(rendered("pack-two-loans-pending").notes[0]).toBe(
      "1 paiement non imputé au dossier : du 20/09/2025 (rapproché, non imputé), qui peut changer la déchéance du terme (N° PRO-2022-7, N° PRO-2023-8). Il n'entre dans aucun montant ci-dessus.",
    );
  });

  it("says a regularised notice and a payment taken back then allocated again, with the dates it knows (UI-8)", () => {
    expect(rendered("pack-regularised").notes).toEqual([
      "N° PRO-2022-7 : déchéance du terme non retenue : l'arriéré réclamé par la mise en demeure reçue le 15/09/2025 a été réglé au plus tard le 23/09/2025, dernier jour de son délai ; le prêt continue selon son tableau. À vérifier (question ouverte OQ-108).",
      held,
    ]);
    expect(rendered("pack-taken-back-reallocated").notes).toContain(
      "N° PRO-2022-7 : paiement du 20/09/2025 désimputé le 28/09/2025 puis imputé de nouveau : lu tel qu'il est imputé aujourd'hui.",
    );
    expect(rendered("pack-payment-moved-four-times").notes).toContain(
      "N° PRO-2022-7 : paiement du 20/09/2025 désimputé le 21/09/2025, le 22/09/2025, le 23/09/2025, le 24/09/2025 puis imputé de nouveau : lu tel qu'il est imputé aujourd'hui.",
    );
    expect(noteText({ code: "payment_moved", item_id: null, date: "2025-09-20", detail: "2025-09-28" }, new Map())).not.toContain("réimputé le");
    // a later acceleration not justified after a regularised one says its cause, by its date (ENG-8)
    expect(rendered("pack-regularised-later-not-justified").chip).toBe(
      "Bloqué : déchéance du terme du 20/11/2025 (N° PRO-2022-7) non retenue : aucune mise en demeure préalable n'y est rattachée ; corrigez la déchéance et rattachez la mise en demeure restée sans effet (Cass. 1re civ. 3 juin 2015).",
    );
  });

  it("tells a term recorded « non » from a term not recorded, in lower case after the item (B6, UI-12), its cut « […] » (QUOTE-1)", () => {
    expect(rendered("pack-capitalisation-clause-false").notes).toEqual([
      "N° PRO-2022-7 : clause de capitalisation des intérêts enregistrée « non » dans les conditions du contrat : pas de capitalisation des intérêts (C. civ. 1343-2 : « […] si le contrat l'a prévu […] »).",
    ]);
    expect(rendered("pack-capitalisation-clause-absent").notes).toEqual([
      "N° PRO-2022-7 : clause de capitalisation des intérêts non enregistrée dans les conditions du contrat : pas de capitalisation des intérêts (C. civ. 1343-2 : « […] si le contrat l'a prévu […] »).",
    ]);
    expect(noteText({ code: "term_false", item_id: "i", detail: "contract_terms.contractual_indemnity" }, new Map([["i", "P-1"]]))).toBe(
      "P-1 : clause d'indemnité contractuelle enregistrée « non » dans les conditions du contrat : accessoire non compté.",
    );
  });

  it("says the opening's and the liquidation's defaults are to check, never the text's rule (LAW-1, LAW-2; OQ-58)", () => {
    expect(rendered("pack-l622-28-liquidation").chip).toBe(
      "Hors calcul : liquidation judiciaire ouverte le 01/03/2026 (C. com. L641-3) : les intérêts du prêt ne sont plus calculés : à vérifier (question ouverte OQ-58)",
    );
    expect(rendered("pack-l622-28-redressement").notes).toEqual([
      "N° PRO-2022-7 : majoration de retard non comptée après l'ouverture de la procédure collective le 01/03/2026 : seul le taux du contrat court sur le capital ; à vérifier (question ouverte OQ-58).",
    ]);
  });

  it("says a contract without a late clause gets legal interest, never a missing input (LAW-3)", () => {
    const r = rendered("pack-no-late-clause");
    expect(r.chip).toBe("Calcul à jour");
    expect(r.notes).toEqual([
      "N° PRO-2022-7 : pas de clause de retard au contrat : à la place, intérêts au taux légal à compter de la réception de la mise en demeure (C. civ. 1231-6).",
    ]);
  });

  it("says a delay ending on a closed day ends on the next working day, to check (LAW-4; OQ-109)", () => {
    const r = rendered("pack-notice-delay-ends-saturday");
    expect(r.chip).toBe(
      "Bloqué : déchéance du terme du 22/09/2025 (N° PRO-2022-7) non retenue : la mise en demeure reçue le 12/09/2025 laissait jusqu'au 22/09/2025 pour régulariser : une déchéance prononcée au plus tard ce jour-là n'est pas retenue (Cass. 1re civ. 3 juin 2015) ; si une nouvelle déchéance a été notifiée après ce jour, enregistrez-la avec sa pièce et sa date.",
    );
    expect(r.notes).toContain(
      "N° PRO-2022-7 : délai de la mise en demeure reçue le 12/09/2025 expirant le samedi 20/09/2025, prorogé au lundi 22/09/2025, premier jour ouvrable (C. proc. civ. 642 par analogie) : à vérifier (question ouverte OQ-109).",
    );
    // review round 2: the note names the later notice of the loan whose acceleration it defeats, never another loan's
    // notice received the same day
    const two = rendered("pack-two-loans-notice-extended");
    expect(two.chip).toBe(
      "Bloqué : déchéance du terme du 30/09/2025 (N° PRO-2022-7) non retenue : une autre mise en demeure, reçue le 10/10/2025, au plus tôt le jour de celle sur laquelle repose la déchéance, laisse jusqu'au 27/10/2025 pour régulariser : déchéance non retenue, à vérifier (question ouverte OQ-106) ; si une nouvelle déchéance a été notifiée après ce jour, enregistrez-la avec sa pièce et sa date, rattachée à cette mise en demeure.",
    );
    expect(two.notes).toContain(
      "N° PRO-2022-7 : délai de la mise en demeure reçue le 10/10/2025 expirant le samedi 25/10/2025, prorogé au lundi 27/10/2025, premier jour ouvrable (C. proc. civ. 642 par analogie) : à vérifier (question ouverte OQ-109).",
    );
  });

  it("says nothing of an acceleration a later one decided on its notice supersedes, and each one that ends the schedule (review round 2)", () => {
    const earlier = rendered("pack-regularised-earlier-not-justified");
    expect(earlier.chip).toBe("Calcul à jour");
    expect(earlier.reasons).toEqual([]);
    expect(earlier.notes[0]).toBe(
      "N° PRO-2022-7 : déchéance du terme non retenue : l'arriéré réclamé par la mise en demeure reçue le 15/09/2025 a été réglé au plus tard le 23/09/2025, dernier jour de son délai ; le prêt continue selon son tableau. À vérifier (question ouverte OQ-108).",
    );
    const between = rendered("pack-regularised-between-not-justified");
    expect(between.chip).toBe(
      "Bloqué : déchéance du terme du 20/11/2025 (N° PRO-2022-7) non retenue : aucune mise en demeure préalable n'y est rattachée ; corrigez la déchéance et rattachez la mise en demeure restée sans effet (Cass. 1re civ. 3 juin 2015).",
    );
    expect([between.chip, ...between.reasons].join(" ")).not.toContain("19/09/2025");
  });

  it("says a seller's acceleration a later one decided on its notice supersedes, to check (review round 3; OQ-106)", () => {
    const tape = rendered("pack-regularised-tape-earlier");
    expect(tape.chip).toBe("Calcul à jour");
    expect(tape.notes).toContain(
      "N° PRO-2022-7 : déchéance du terme du 01/06/2025 connue du seul fichier du cédant, non lue : celle du 30/09/2025, décidée sur sa propre mise en demeure, lui succède ; à vérifier (question ouverte OQ-106) : si le cédant l'a prononcée, enregistrez-la avec sa pièce et sa date, elle est alors lue.",
    );
    // the tape's acceleration of our acceleration's own day is that one, recorded with its document: nothing more is said
    const same = rendered("pack-regularised-same-day-tape-last");
    expect(same.chip).toBe("Calcul à jour");
    expect(same.notes.join(" ")).not.toContain("connue du seul fichier du cédant");
    // an acceleration of ours the same day as the one decided is not superseded, whatever its id: said by its date
    for (const order of ["first", "last"]) {
      expect(rendered(`pack-regularised-same-day-not-justified-${order}`).chip, order).toBe(
        "Bloqué : déchéance du terme du 30/09/2025 (N° PRO-2022-7) non retenue : aucune mise en demeure préalable n'y est rattachée ; corrigez la déchéance et rattachez la mise en demeure restée sans effet (Cass. 1re civ. 3 juin 2015).",
      );
    }
  });

  it("says an indemnity clause on another base is not computed, and why a schedule is missing, never a code (MONEY-1, UI-6)", () => {
    expect(rendered("pack-indemnity-clause-base-outside").chip).toBe(
      "Bloqué : assiette de la clause d'indemnité contractuelle hors de celle du barème (le principal et les intérêts du contrat échus) : indemnité non calculée, à vérifier",
    );
    expect(rendered("pack-schedule-missing-not-monthly").reasons).toEqual([
      "tableau d'amortissement manquant (N° PRO-2022-7) : échéances non mensuelles, il n'est pas reconstitué : importez celui du contrat",
    ]);
    const missing = (detail: string) => reasonText({ state: "blocked", reason: "schedule_missing", item_id: "i", detail }, new Map([["i", "P-1"]]));
    expect(missing("terms_incomplete")).toBe(
      "tableau d'amortissement manquant (P-1) : importez celui du contrat, ou enregistrez dans ses conditions le capital emprunté, le taux, la durée et la première échéance (il est alors reconstitué)",
    );
    for (const detail of ["not_monthly", "deferral", "several_loans", ""]) {
      expect(missing(detail), detail).not.toContain("capital emprunté");
      expect(missing(detail), detail).toContain("importez");
    }
    expect(rendered("pack-example-2.d1+schedule_mismatch").chip).toBe(
      "Bloqué : échéance enregistrée dans les conditions du contrat différente de celle du tableau reconstitué (N° PRO-2022-7) : importez le tableau d'amortissement du contrat",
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

  const notices: NoticeChoice[] = [
    { id: "a1b2c3d4-0000-4000-8000-000000000001", event_date: "2025-09-15", received_on: "2025-09-15", sent_on: "2025-09-12", regularisation_days: 8 },
    { id: "a1b2c3d4-0000-4000-8000-000000000002", event_date: "2025-09-12", received_on: null, sent_on: "2025-09-12", regularisation_days: null },
    { id: "a1b2c3d4-0000-4000-8000-000000000003", event_date: "2025-10-10", received_on: "2025-10-10", sent_on: null, regularisation_days: 1 },
  ];

  it("offers the notices dated on or before the acceleration, each short, its date first (B7, UI-3)", () => {
    expect(noticeChoices(notices, "")).toEqual([]);
    expect(noticeChoices(notices, "2025-09-30").map(noticeLabel)).toEqual([
      "15/09/2025 — reçue, délai 8 j",
      "12/09/2025 — envoyée, réception non enregistrée, sans délai",
    ]);
    expect(noticeChoices(notices, "2025-10-10").map((n) => n.id)).toContain("a1b2c3d4-0000-4000-8000-000000000003");
    expect(noticeLabel(notices[2])).toBe("10/10/2025 — reçue, délai 1 j");
    for (const n of notices) expect(noticeLabel(n).slice(0, 10), n.id).toMatch(/^\d{2}\/\d{2}\/\d{4}$/);
  });

  it("offers only live notices recorded with their document, and shows the notice an acceleration rests on (UI-2, UI-13)", () => {
    const ev = (id: string, kind: string, day: string, details: Record<string, unknown>, extra: Partial<FactEvent> = {}): FactEvent => ({
      id,
      kind,
      event_date: day,
      details,
      source: "ops",
      voided: null,
      ...extra,
    });
    const events = [
      ev("n-live", "formal_notice", "2025-09-15", { received_on: "2025-09-15", regularisation_days: 8 }),
      ev("n-void", "formal_notice", "2025-09-10", { received_on: "2025-09-10", regularisation_days: 8 }, { voided: { reason: "x" } }),
      ev("n-tape", "formal_notice", "2025-02-01", { received_on: "2025-02-01" }, { source: "tape" }),
      ev("a-live", "acceleration", "2025-09-30", { notice_event_id: "n-live" }),
      ev("a-void", "acceleration", "2025-09-30", { notice_event_id: "n-void" }),
      ev("a-tape", "acceleration", "2025-03-01", { notice_event_id: "n-tape" }, { source: "tape" }),
      ev("a-none", "acceleration", "2025-09-30", {}),
    ];
    expect(noticesOf(events).map((n) => n.id)).toEqual(["n-live"]);
    const detail = (id: string) => factDetail(events.find((e) => e.id === id) as FactEvent, events, true);
    expect(detail("a-live")).toBe("sur la mise en demeure reçue le 15/09/2025 (délai de 8 jours)");
    expect(detail("a-void")).toBe("sur une mise en demeure annulée");
    expect(detail("a-tape")).toBe("sur la mise en demeure du fichier du cédant du 01/02/2025");
    expect(detail("a-none")).toBe("sans mise en demeure rattachée");
    expect(detail("n-live")).toBe("délai de 8 jours");
    expect(detail("n-tape")).toBe("sans délai de régularisation");
    expect(factDetail(events[3], events, false)).toBeNull();
  });

  it("maps the database's refusal of a fact to the page's words, a notice after the acceleration its own (UI-13)", () => {
    expect(
      factErrorCode(
        "déchéance du terme : la mise en demeure choisie est postérieure à la déchéance ; une mise en demeure postérieure ne la justifie jamais",
      ),
    ).toBe("fact_notice_after_acceleration");
    expect(factErrorCode("account event: stale page")).toBe("fact_stale");
    expect(factErrorCode("not allowed")).toBe("unknown");
    expect(factErrorCode("something else")).toBe("fact_refused");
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

  it("states a loan notice's and acceleration's effect, the chosen notice's own checks before saving (B7, UI-9)", () => {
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
    const with_ = (n: (typeof notices)[number], day = "2025-09-30") => eventEffect("acceleration", day, { notice_event_id: n.id }, pro, n);
    // review round 7 (new:acceleration-effect-text-ignores-other-notices): a necessary condition only — the engine also
    // reads the loan's other notices and the file's payments
    const effect =
      "Le capital restant ne devient exigible au 30/09/2025 que si une échéance était impayée à la réception de la mise en demeure choisie et que son délai a expiré avant cette date sans que l'arriéré soit réglé ; le calcul lit aussi les autres mises en demeure du prêt et les paiements du dossier, et dit si la déchéance est comptée, non comptée ou indéterminée. Recalcul automatique.";
    expect(with_(notices[0])).toBe(effect);
    expect(with_(notices[1])).toBe(
      "La déchéance du terme ne sera pas comptée : la mise en demeure choisie n'a pas de date de réception, sans laquelle aucun délai ne court. Recalcul automatique.",
    );
    expect(with_({ ...notices[0], regularisation_days: null })).toBe(
      "La déchéance du terme ne sera pas comptée : la mise en demeure choisie n'indique pas de délai de régularisation. Recalcul automatique.",
    );
    expect(with_({ ...notices[0], regularisation_days: 0 })).toBe(
      "La déchéance du terme ne sera pas comptée : la mise en demeure choisie laisse un délai de 0 jour. Recalcul automatique.",
    );
    // received Friday 12/09 with 8 days: Saturday 20/09, moved to Monday 22/09 — an acceleration that Monday is too early
    const friday = { ...notices[0], received_on: "2025-09-12", event_date: "2025-09-12" };
    expect(with_(friday, "2025-09-22")).toBe(
      "La déchéance du terme ne sera pas comptée : le délai de la mise en demeure choisie court jusqu'au 22/09/2025 au moins (prorogé au premier jour ouvrable s'il tombe un samedi, un dimanche ou un jour férié) ; une déchéance n'est retenue qu'après ce jour. Recalcul automatique.",
    );
    expect(with_(friday, "2025-09-23")).toContain("Le capital restant ne devient exigible au 23/09/2025 que si");
    // the notices of golden pack-other-notice-no-receipt: MED-1 received 11/09 with 8 days, its delay over on 19/09 with
    // #39 unpaid; MED-2 sent 12/09 with 30 days, its receipt not recorded — the engine leaves an acceleration of 30/09
    // on MED-1 undetermined, so the text never says it counts once MED-1's delay expired
    const med1: NoticeChoice = { id: "MED-1", event_date: "2025-09-11", received_on: "2025-09-11", sent_on: null, regularisation_days: 8 };
    const med2: NoticeChoice = { id: "MED-2", event_date: "2025-09-12", received_on: null, sent_on: "2025-09-12", regularisation_days: 30 };
    expect(noticeChoices([med1, med2], "2025-09-30").map((n) => n.id)).toEqual(["MED-2", "MED-1"]);
    const chosen = eventEffect("acceleration", "2025-09-30", { notice_event_id: med1.id }, pro, med1);
    expect(chosen).toBe(effect);
    expect(chosen).not.toMatch(/devient exigible au \d{2}\/\d{2}\/\d{4} si /);
    expect(chosen).not.toContain("sinon la déchéance n'est pas comptée");
  });

  it("the fact form starts the notice at « Choisissez… », re-filters it when the date changes, passes the chosen notice (B7)", () => {
    const form = readFileSync(join(__dirname, "../../app/backoffice/dossiers/[id]/fact-form.tsx"), "utf-8");
    expect(form).toContain('const [notice, setNotice] = useState("");');
    expect(form).toContain('<option value="">Choisissez…</option>');
    expect(form).toContain('<option value="none">Aucune — la déchéance ne sera pas comptée</option>');
    expect(form).toMatch(/name="regularisation_days"\s+min=\{0\}\s+max=\{365\}/);
    expect(form).toContain("noticeChoices(notices, value).some((n) => n.id === notice)");
    expect(form).toContain("eventEffect(kind, day, details, pack, chosen)");
  });
});

