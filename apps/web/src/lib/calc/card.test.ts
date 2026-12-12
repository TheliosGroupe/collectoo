import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { componentLabel } from "@/lib/payments/allocation";
import { creditorTermsInWords, type CreditorTerms } from "./accessories";
import {
  EVENT_KINDS,
  INTEREST_COMPONENTS,
  NOTE_CODES,
  type ClaimPolicyVersion,
  type FormPack,
  type LimitationLine,
  type Note,
  type PreCutoff,
  type Reason,
  type Summary,
  beforeStart,
  beforeStartWords,
  cardLines,
  cgvWithoutEffect,
  claimPolicyChain,
  claimPolicyInForce,
  claimRuns,
  contractTermsWords,
  eventDateLabel,
  eventDetailsFromForm,
  eventEffect,
  eventKindLabel,
  floorWords,
  headline,
  limitationEffect,
  multipleFloorWords,
  sellerIncluded,
  noteText,
  packNotice,
  reasonText,
  statusChip,
  summaryRows,
  unallocatedWords,
} from "./card";

import chainCases from "./claim-policy-chain.fixture.json";
import noticeEffect from "./notice-effect.fixture.json";
import packComponents from "./pack-components.fixture.json";
import packLimitation from "./pack-limitation.fixture.json";
import summaryRows_ from "./summary-rows.fixture.json";

/** The file's pack as public.account_calc_card gives it (the worker's DB test compares its `limitation` with this
 * fixture, `test_engine_summary_integration`). */
const LINES = packLimitation as Record<string, LimitationLine[]>;
/** The components each committed pack computes, as public.account_calc_card gives them (`pack.components`; review round
 * 11: the worker's test_card_wiring writes them from the packs and holds them to the golden cases). */
const COMPONENTS = packComponents as Record<string, string[]>;
/** The file the form is on (review round 1, LAW-4): its servicing start and claim policy (legal interest claimed from
 * the start, nothing before it), as pack-notice-before-cutoff.not-claimed's. */
const POLICY: ClaimPolicyVersion[] = [
  {
    version: 1,
    effective_from: "2026-03-01",
    claimed_components: ["legal_interest"],
    pre_cutoff: "from_servicing_start",
    waiver_scope: null,
    // review round 11 (new:docs-before-start-quote-without-clause-never-shown): never null, as public.claim_policy
    // requires (mandate_clause_ref text not null) — the docs guard below quotes a real card's words
    mandate_clause_ref: "art. 4.2",
    scope: "account",
  },
];
/** The committed B2C pack's `pre_cutoff` (worker/rule_packs/b2c_invoice.consumer_b2c/2016-10-01.r1.yaml), as
 * public.account_calc_card gives it (review round 2). */
const PRE_CUTOFF: PreCutoff = { by_claim_policy: true, base: "cutoff_principal", skip_if_seller_included: true };
const FILE = { servicing_start: "2026-03-01", claim_policy: POLICY, pre_cutoff: PRE_CUTOFF, seller_included: [] as string[] };
const b2b: FormPack = {
  code: "b2b_invoice.commercial_b2b",
  limitation: LINES["b2b_invoice.commercial_b2b"],
  components: COMPONENTS["b2b_invoice.commercial_b2b"],
  ...FILE,
};
const b2c: FormPack = {
  code: "b2c_invoice.consumer_b2c",
  limitation: LINES["b2c_invoice.consumer_b2c"],
  components: COMPONENTS["b2c_invoice.consumer_b2c"],
  ...FILE,
};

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
    expect(noteText({ code: "payment_value_date", date: "2026-06-05", detail: "2026-06-15:2026-06-05:value" }, refs)).toBe(
      "paiement comptabilisé le 15/06/2026, de date de valeur antérieure (05/06/2026) : retenu à sa date de valeur, à vérifier (question ouverte OQ-62).",
    );
  });

  it("names the value date and why another day was read (M3b-1 follow-up review round 2, new:card-note-retained-reason)", () => {
    const refs = new Map<string, string>();
    // our servicing start after the value date: the replay counts the payment from our start
    expect(noteText({ code: "payment_value_date", date: "2026-06-10", detail: "2026-06-15:2026-06-05:start" }, refs)).toBe(
      "paiement comptabilisé le 15/06/2026, de date de valeur antérieure (05/06/2026) : retenu au 10/06/2026, date de reprise du dossier, à vérifier (question ouverte OQ-62).",
    );
    // a cause the page does not know (review round 5 removed the rises and held causes): the day read, never called the
    // value date
    for (const cause of ["netting_returned", "payment_returned", "own_return", "other"]) {
      expect(
        noteText({ code: "payment_value_date", date: "2026-06-12", detail: `2026-06-15:2026-06-05:${cause}` }, refs),
        cause,
      ).toBe(
        "paiement comptabilisé le 15/06/2026, de date de valeur antérieure (05/06/2026) : retenu au 12/06/2026, à vérifier (question ouverte OQ-62).",
      );
    }
    for (const cause of ["start", "other"]) {
      const text = noteText({ code: "payment_value_date", date: "2026-06-12", detail: `2026-06-15:2026-06-05:${cause}` }, refs);
      expect(text).toContain("(05/06/2026)");
      expect(text).not.toContain("sa date de valeur");
    }
  });

  it("says once why a file's payments are counted at their booking dates (M3b-1 follow-up review round 5)", () => {
    const refs = new Map<string, string>();
    expect(NOTE_CODES).toContain("payment_booking_date");
    // one payment: the first day its value date would claim more, both claims that day (value_dates.choose)
    expect(noteText({ code: "payment_booking_date", date: "2026-05-21", detail: "1:5205660:5205659:EUR" }, refs)).toBe(
      "paiement compté à sa date de comptabilisation, pas à sa date de valeur antérieure : à sa date de valeur, le montant réclamé serait plus élevé le 21/05/2026 (52\u202f056,60\u00a0€ au lieu de 52\u202f056,59\u00a0€), à vérifier (question ouverte OQ-62).",
    );
    // several payments: one note for the file
    expect(noteText({ code: "payment_booking_date", date: "2026-07-31", detail: "2:5033904:5000000:EUR" }, refs)).toBe(
      "2 paiements comptés à leur date de comptabilisation, pas à leur date de valeur antérieure : à leur date de valeur, le montant réclamé serait plus élevé le 31/07/2026 (50\u202f339,04\u00a0€ au lieu de 50\u202f000,00\u00a0€), à vérifier (question ouverte OQ-62).",
    );
    // the file's currency
    expect(noteText({ code: "payment_booking_date", date: "2026-07-31", detail: "1:2:1:CHF" }, refs)).toContain(
      "(0,02\u00a0CHF au lieu de 0,01\u00a0CHF)",
    );
    // figures the page cannot read (an amount, or the currency): none shown, never « – »
    for (const detail of ["1:x:1:EUR", "1:2:1", "1:2:1:eur"]) {
      expect(noteText({ code: "payment_booking_date", date: "2026-07-31", detail }, refs), detail).not.toContain("au lieu de");
    }
    expect(noteText({ code: "payment_booking_date", date: "2026-07-31", detail: "1:x:" }, refs)).toBe(
      "paiement compté à sa date de comptabilisation, pas à sa date de valeur antérieure : à sa date de valeur, le montant réclamé serait plus élevé le 31/07/2026, à vérifier (question ouverte OQ-62).",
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
      waiver_scope: null,
      mandate_clause_ref: "art. 4.2",
      scope,
    });
    // review round 7: a version as it applies, no waiver from origin reaching it (nothing removed)
    const applied = (p: ClaimPolicyVersion) => ({ ...p, waived: [], waived_before_start: false, waiver_clause_refs: [], before_start_clause_refs: [] });
    const v1 = v(1, "2026-01-01", ["late_penalty", "b2b_flat_indemnity"]);
    const v2 = v(2, "2026-12-02", []);
    expect(claimPolicyInForce([v2, v1], "2026-12-01")).toEqual({ current: applied(v1), upcoming: [applied(v2)] });
    expect(claimPolicyInForce([v2, v1], "2026-12-02")).toEqual({ current: applied(v2), upcoming: [] });
    // a file's own policy from its first version; the portfolio's before it
    const own = v(1, "2026-06-01", ["late_penalty"], "account");
    expect(claimPolicyInForce([v1, own], "2026-05-31")).toEqual({ current: applied(v1), upcoming: [applied(own)] });
    expect(claimPolicyInForce([v1, own], "2026-12-01").current).toEqual(applied(own));
    expect(claimPolicyInForce([], "2026-12-01")).toEqual({ current: null, upcoming: [] });
    // review round 8: every scheduled version, in the order they take over (4e8e780 gave the first one only, so « À
    // partir du 01/03/2027 : aucun » hid version 1's legal interest from 01/06/2027)
    const later = v(1, "2027-06-01", ["legal_interest"], "mandate");
    const sooner = v(2, "2027-03-01", [], "mandate");
    expect(claimPolicyInForce([later, sooner], "2027-01-15")).toEqual({ current: null, upcoming: [applied(sooner), applied(later)] });
    expect(claimPolicyInForce([later, sooner], "2027-07-01")).toEqual({ current: applied(later), upcoming: [] });
  });

  // review round 9 (new:scheduled-version-cancelled-same-day-still-listed): to cancel a scheduled version, record one
  // from its day (founder question 7); of several versions from one day only the highest number is ever in force
  // (rules.claims), so only it is listed. 0aea598 listed both: « À partir du 01/03/2027 : intérêts au taux légal (mandat,
  // art. 4.3) » and « À partir du 01/03/2027 : aucun (mandat, art. 4.4) », though no legal interest is claimed.
  it("lists only the scheduled versions that will be in force on some day (review round 9)", () => {
    const v = (version: number, effective_from: string, claimed: string[], clause: string): ClaimPolicyVersion => ({
      version,
      effective_from,
      claimed_components: claimed,
      pre_cutoff: "from_servicing_start",
      waiver_scope: null,
      mandate_clause_ref: clause,
      scope: "mandate",
    });
    const applied = (p: ClaimPolicyVersion) => ({ ...p, waived: [], waived_before_start: false, waiver_clause_refs: [], before_start_clause_refs: [] });
    const now = v(1, "2026-01-01", ["late_penalty"], "art. 4.2");
    const cancelled = v(2, "2027-03-01", ["legal_interest"], "art. 4.3");
    const cancelling = v(3, "2027-03-01", [], "art. 4.4");
    const rows = [cancelling, cancelled, now]; // the card's order
    expect(claimPolicyInForce(rows, "2026-12-20")).toEqual({ current: applied(now), upcoming: [applied(cancelling)] });
    expect(claimPolicyInForce(rows, "2027-03-01")).toEqual({ current: applied(cancelling), upcoming: [] });
    // several days, each with versions recorded in any order: the highest number of each day, in the order of the days
    const again = v(5, "2027-06-01", ["late_penalty"], "art. 4.6");
    const before = v(4, "2027-06-01", ["legal_interest"], "art. 4.5");
    const last = v(6, "2027-09-01", ["legal_interest"], "art. 4.7");
    const many = [last, again, before, cancelling, cancelled, now];
    expect(claimPolicyInForce(many, "2026-12-20").upcoming).toEqual([applied(cancelling), applied(again), applied(last)]);
    expect(claimPolicyInForce(many, "2027-03-01").upcoming).toEqual([applied(again), applied(last)]);
    // each one listed is the version in force on its own day
    for (const next of claimPolicyInForce(many, "2026-12-20").upcoming) {
      expect(claimPolicyInForce(many, next.effective_from).current).toEqual(next);
    }
  });

  // review round 9 (new:waiver-clause-refs-mix-components-and-days-before-start): each thing a waiver from origin removed
  // is cited with the clauses of the waivers that removed it — a component (`waiver_clause_refs`) or the days before our
  // start (`before_start_clause_refs`). 0aea598 kept one list, so « art. 8 » (which removed only the days before our
  // start) was cited for the late-payment penalties and « art. 9 » (which removed only those) for the days.
  it("cites for each removal only the waivers that made it (review round 9)", () => {
    const v = (version: number, claimed: string[], pre: string, clause: string, waiver: string | null = null): ClaimPolicyVersion => ({
      version,
      effective_from: "2026-01-01",
      claimed_components: claimed,
      pre_cutoff: pre,
      waiver_scope: waiver,
      mandate_clause_ref: clause,
      scope: "account",
    });
    const both = ["legal_interest", "late_penalty"];
    const v1 = v(1, both, "from_legal_start", "art. 4.2");
    const days = v(2, both, "from_servicing_start", "art. 8", "from_origin");
    const component = v(3, ["legal_interest"], "from_legal_start", "art. 9", "from_origin");
    expect(claimPolicyInForce([component, days, v1], "2026-06-01").current).toEqual({
      ...v1,
      claimed_components: ["legal_interest"],
      pre_cutoff: "from_servicing_start",
      waived: ["late_penalty"],
      waived_before_start: true,
      waiver_clause_refs: ["art. 9"],
      before_start_clause_refs: ["art. 8"],
    });
    // one waiver removing both is cited for both
    const each = v(2, ["legal_interest"], "from_servicing_start", "art. 8", "from_origin");
    const current = claimPolicyInForce([each, v1], "2026-06-01").current;
    expect([current?.waiver_clause_refs, current?.before_start_clause_refs]).toEqual([["art. 8"], ["art. 8"]]);
  });

  // review round 7 (new:waiver-from-origin-dated-at-first-version-misses-later-dated-versions): public.set_claim_policy
  // dates a waiver from origin from its scope's first version, so the file's version 2 (from 2026-05-01) is in force
  // after the waiver (version 3, dated 2026-01-01); it shows what it claims once the waiver is applied, and why, never
  // the legal interest it lists (65ae754 showed version 2 claiming it). A later version (4) the waiver does not reach.
  it("shows the version in force with what a waiver from origin removed from it (review round 7)", () => {
    const v = (version: number, effective_from: string, claimed: string[], clause: string, waiver: string | null = null) =>
      ({
        version,
        effective_from,
        claimed_components: claimed,
        pre_cutoff: "from_servicing_start",
        waiver_scope: waiver,
        mandate_clause_ref: clause,
        scope: "account",
      }) as ClaimPolicyVersion;
    const both = ["legal_interest", "late_penalty"];
    const v1 = v(1, "2026-01-01", both, "art. 4.2");
    const v2 = v(2, "2026-05-01", both, "art. 4.3");
    const waiver = v(3, "2026-01-01", ["late_penalty"], "art. 8", "from_origin");
    const again = v(4, "2027-06-01", both, "art. 4.4");
    const rows = [again, v2, waiver, v1]; // the card's order
    const lowered = (p: ClaimPolicyVersion) => ({
      ...p,
      claimed_components: ["late_penalty"],
      waived: ["legal_interest"],
      waived_before_start: false,
      waiver_clause_refs: ["art. 8"],
      before_start_clause_refs: [],
    });
    // review round 8: the waiver is no version of its own; before version 2 starts, version 1 is in force, lowered
    // (65ae754 to 4e8e780: the waiver itself, « aucun (mandat, art. 8, renonciation depuis l'origine) »)
    expect(claimPolicyInForce(rows, "2026-03-01")).toEqual({
      current: lowered(v1),
      upcoming: [lowered(v2), { ...again, waived: [], waived_before_start: false, waiver_clause_refs: [], before_start_clause_refs: [] }],
    });
    expect(claimPolicyInForce(rows, "2026-12-14")).toEqual({
      current: lowered(v2),
      upcoming: [{ ...again, waived: [], waived_before_start: false, waiver_clause_refs: [], before_start_clause_refs: [] }],
    });
    // a later waiver keeping legal interest removes only what it no longer claims (mutant V3: everything)
    const keeps = v(3, "2026-01-01", ["legal_interest"], "art. 8", "from_origin");
    expect(claimPolicyInForce([v2, keeps, v1], "2026-12-14").current).toEqual({
      ...v2,
      claimed_components: ["legal_interest"],
      waived: ["late_penalty"],
      waived_before_start: false,
      waiver_clause_refs: ["art. 8"],
      before_start_clause_refs: [],
    });
  });

  // review round 8 (new:claim-policy-two-waivers-mutants-survive): two waivers from origin reaching one version, as
  // public.set_claim_policy records them (each a subset of every earlier version, waivers included). Version 2 claims
  // what every waiver reaching it still claims (mutant M2, `some` for `every`: legal interest kept, which waiver 3 still
  // claims); its clauses are those of the waivers that removed something (mutant M3: waiver 3's « art. 8 » too, which
  // kept legal interest), each once (mutant M4: « art. 8, art. 8 »).
  it("lowers a version by every waiver from origin reaching it, and cites those that removed something (review round 8)", () => {
    const v = (version: number, effective_from: string, claimed: string[], clause: string, waiver: string | null = null) =>
      ({
        version,
        effective_from,
        claimed_components: claimed,
        pre_cutoff: "from_servicing_start",
        waiver_scope: waiver,
        mandate_clause_ref: clause,
        scope: "account",
      }) as ClaimPolicyVersion;
    // probe P-e: waiver art. 8 keeps legal interest, waiver art. 9 removes it
    const pe = [
      v(2, "2026-05-01", ["legal_interest"], "art. 4.3"),
      v(4, "2026-01-01", [], "art. 9", "from_origin"),
      v(3, "2026-01-01", ["legal_interest"], "art. 8", "from_origin"),
      v(1, "2026-01-01", ["legal_interest"], "art. 4.2"),
    ];
    const current = claimPolicyInForce(pe, "2026-12-14").current;
    expect(current?.version).toBe(2);
    expect(current?.claimed_components).toEqual([]);
    expect(current?.waived).toEqual(["legal_interest"]);
    expect(current?.waiver_clause_refs).toEqual(["art. 9"]);
    const pack: FormPack = {
      code: "b2c_invoice.consumer_b2c",
      limitation: [],
      components: COMPONENTS["b2c_invoice.consumer_b2c"],
      servicing_start: "2026-01-01",
      claim_policy: pe,
      pre_cutoff: { by_claim_policy: true, base: "cutoff_principal", skip_if_seller_included: true },
      seller_included: [],
    };
    expect(claimRuns("legal_interest", "2026-01-21", pack)).toEqual([{ from: "2026-01-21", to: null, why: "mandate" }]);
    // probe P-f: two waivers under one clause, each removing one component
    const pf = [
      v(2, "2026-05-01", ["legal_interest", "late_penalty"], "art. 4.3"),
      v(4, "2026-01-01", [], "art. 8", "from_origin"),
      v(3, "2026-01-01", ["legal_interest"], "art. 8", "from_origin"),
      v(1, "2026-01-01", ["legal_interest", "late_penalty"], "art. 4.2"),
    ];
    expect(claimPolicyInForce(pf, "2026-12-14").current?.waiver_clause_refs).toEqual(["art. 8"]);
    expect(claimPolicyInForce(pf, "2026-12-14").current?.waived).toEqual(["legal_interest", "late_penalty"]);
    // across scopes the waivers are not nested: the portfolio's keeps legal interest, the file's late-payment
    // penalties; the mandate's version, which both reach, claims neither, citing both
    const scoped = (scope: string, version: number, day: string, claimed: string[], clause: string, waiver: string | null = null) =>
      ({ ...v(version, day, claimed, clause, waiver), scope }) as ClaimPolicyVersion;
    const across = [
      scoped("account", 2, "2026-03-01", ["late_penalty"], "art. 12", "from_origin"),
      scoped("account", 1, "2026-03-01", ["late_penalty"], "art. 11"),
      scoped("portfolio", 2, "2026-02-01", ["legal_interest"], "art. 10", "from_origin"),
      scoped("portfolio", 1, "2026-02-01", ["legal_interest", "late_penalty"], "art. 5"),
      scoped("mandate", 1, "2026-01-01", ["legal_interest", "late_penalty"], "art. 4"),
    ];
    const mandate = claimPolicyInForce(across, "2026-01-15").current;
    expect([mandate?.scope, mandate?.claimed_components, mandate?.waiver_clause_refs]).toEqual(["mandate", [], ["art. 10", "art. 12"]]);
  });

  // review round 8 (new:waiver-from-origin-pre-cutoff-raises-days-before-start): a waiver from origin only lowers, its
  // `pre_cutoff` too: a version it reaches keeps its days before our start only when the waiver says
  // `from_legal_start` as well; the waiver's own `from_legal_start` never gives a version days it did not claim.
  it("reads a waiver's pre-cut-off only as lowering (review round 8)", () => {
    const v = (version: number, effective_from: string, pre: string, clause: string, waiver: string | null = null) =>
      ({
        version,
        effective_from,
        claimed_components: ["legal_interest"],
        pre_cutoff: pre,
        waiver_scope: waiver,
        mandate_clause_ref: clause,
        scope: "account",
      }) as ClaimPolicyVersion;
    const pack = (rows: ClaimPolicyVersion[]): FormPack => ({
      code: "b2c_invoice.consumer_b2c",
      limitation: [],
      components: COMPONENTS["b2c_invoice.consumer_b2c"],
      servicing_start: "2026-03-01",
      claim_policy: rows,
      pre_cutoff: { by_claim_policy: true, base: "cutoff_principal", skip_if_seller_included: true },
      seller_included: [],
    });
    // probe P-a: version 1 from our start only, the waiver « from_legal_start »: never raised (4e8e780:
    // [{2026-01-21, claimed}])
    const raising = [v(2, "2026-01-01", "from_legal_start", "art. 8", "from_origin"), v(1, "2026-01-01", "from_servicing_start", "art. 4.2")];
    const fromStart = [
      { from: "2026-01-21", to: "2026-03-01", why: "before_start" },
      { from: "2026-03-01", to: null, why: "claimed" },
    ];
    expect(claimRuns("legal_interest", "2026-01-21", pack(raising))).toEqual(fromStart);
    expect(claimPolicyInForce(raising, "2026-03-01").current).toEqual({
      ...raising[1],
      waived: [],
      waived_before_start: false,
      waiver_clause_refs: [],
      before_start_clause_refs: [],
    });
    // lowering: version 2, in force at our start, « from_legal_start », lowered by the waiver's « from_servicing_start »
    const lowering = [
      v(2, "2026-02-01", "from_legal_start", "art. 4.3"),
      v(3, "2026-01-01", "from_servicing_start", "art. 8", "from_origin"),
      v(1, "2026-01-01", "from_legal_start", "art. 4.2"),
    ];
    expect(claimRuns("legal_interest", "2026-01-21", pack(lowering))).toEqual(fromStart);
    expect(claimPolicyInForce(lowering, "2026-03-01").current).toEqual({
      ...lowering[0],
      pre_cutoff: "from_servicing_start",
      waived: [],
      waived_before_start: true,
      // review round 9: the waiver removed the days before our start only, so it is cited for them, not for a
      // component (0aea598: one list, « art. 8 » cited for both)
      waiver_clause_refs: [],
      before_start_clause_refs: ["art. 8"],
    });
    // every one « from_legal_start »: the days before our start stay counted
    const keeping = lowering.map((p) => ({ ...p, pre_cutoff: "from_legal_start" }));
    expect(claimRuns("legal_interest", "2026-01-21", pack(keeping))).toEqual([{ from: "2026-01-21", to: null, why: "claimed" }]);
    expect(claimPolicyInForce(keeping, "2026-03-01").current?.waiver_clause_refs).toEqual([]);
    expect(claimPolicyInForce(keeping, "2026-03-01").current?.before_start_clause_refs).toEqual([]);
  });

  // review round 8: a waiver from origin never makes the form count a day the engine would not count without it — any
  // chain of scopes, any days, components and pre-cut-off choices, the waiver as public.set_claim_policy records it or
  // any other (a seeded search; the engine's own property is test_engine_properties' « never raises any day »)
  it("never counts a day more once a waiver from origin is added (review round 8)", () => {
    let seed = 20261214;
    const rand = (n: number) => {
      // exact 31-bit arithmetic, read from its high bits (review round 8: `seed * 1103515245` overflowed a double's 53
      // bits and `% n` read the low bits, so rand(2) was 0 in more than 99 draws of 100)
      seed = (Math.imul(seed, 1103515245) + 12345) & 0x7fffffff;
      return Math.floor((seed / 0x80000000) * n);
    };
    const day = (offset: number) => {
      const d = new Date(Date.UTC(2026, 0, 1 + offset));
      return d.toISOString().slice(0, 10);
    };
    const comps = ["legal_interest", "late_penalty"];
    const pres = ["from_servicing_start", "from_legal_start"];
    const pick = () => comps.filter(() => rand(2) === 0);
    const counted = (rows: ClaimPolicyVersion[], start: string) =>
      claimRuns("legal_interest", day(-20), {
        code: "b2c_invoice.consumer_b2c",
        limitation: [],
        components: COMPONENTS["b2c_invoice.consumer_b2c"],
        servicing_start: start,
        claim_policy: rows,
        pre_cutoff: { by_claim_policy: true, base: "cutoff_principal", skip_if_seller_included: true },
        seller_included: [],
      }).filter((r) => r.why === "claimed");
    const covered = (runs: { from: string; to: string | null }[], d: string) => runs.some((r) => r.from <= d && (r.to === null || d < r.to));
    for (let n = 0; n < 400; n += 1) {
      const rows: ClaimPolicyVersion[] = [];
      for (const scope of ["mandate", "portfolio", "account"]) {
        const count = rand(4);
        for (let k = 1; k <= count; k += 1) {
          rows.push({
            version: k,
            effective_from: day(rand(200)),
            claimed_components: pick(),
            pre_cutoff: pres[rand(2)],
            waiver_scope: rand(4) === 0 ? "from_date" : null,
            mandate_clause_ref: `art. ${k}`,
            scope,
          });
        }
      }
      const scope = ["mandate", "portfolio", "account"][rand(3)];
      const mine = rows.filter((r) => r.scope === scope);
      const waiver: ClaimPolicyVersion = {
        version: Math.max(0, ...mine.map((r) => r.version)) + 1,
        effective_from: mine.length > 0 && rand(2) === 0 ? mine.map((r) => r.effective_from).sort()[0] : day(rand(220) - 20),
        claimed_components: pick(),
        pre_cutoff: pres[rand(2)],
        waiver_scope: "from_origin",
        mandate_clause_ref: "art. 99",
        scope,
      };
      const start = day(rand(230) - 10);
      const without = counted(rows, start);
      const withIt = counted([...rows, waiver], start);
      for (let d = -20; d < 260; d += 1) {
        if (covered(withIt, day(d))) expect(covered(without, day(d)), JSON.stringify({ rows, waiver, start, d })).toBe(true);
      }
    }
  });

  // review round 5 (new:claim-policy-chain-same-day-scope-mutant-survives, mutant A14): the version number is per scope
  // (claim_policy_version_uq), so a broader scope's version can start on the specific scope's first day; the loader
  // keeps a broader scope's versions strictly before that day (collectoo_worker.engine_db `_policies`, `r[5] <
  // cutoff`; test_engine_summary_integration has the same rows), never one from that day, whatever its version
  it("drops a broader scope's version from the specific scope's first day, whatever its version (review round 5)", () => {
    const v = (version: number, effective_from: string, claimed: string[], scope: string): ClaimPolicyVersion => ({
      version,
      effective_from,
      claimed_components: claimed,
      pre_cutoff: "from_servicing_start",
      waiver_scope: null,
      mandate_clause_ref: "art. 4.2",
      scope,
    });
    const own = v(1, "2026-03-01", ["legal_interest"], "account");
    const mandate1 = v(1, "2026-01-01", ["legal_interest"], "mandate");
    const mandate2 = v(2, "2026-03-01", [], "mandate");
    expect(claimPolicyChain([mandate2, own, mandate1])).toEqual([mandate1, own]);
    // no waiver (review round 7); every scheduled version (review round 8)
    const applied = (p: ClaimPolicyVersion) => ({ ...p, waived: [], waived_before_start: false, waiver_clause_refs: [], before_start_clause_refs: [] });
    expect(claimPolicyInForce([mandate2, own, mandate1], "2026-03-01")).toEqual({ current: applied(own), upcoming: [] });
    expect(claimPolicyInForce([mandate2, own, mandate1], "2026-02-28")).toEqual({
      current: applied(mandate1),
      upcoming: [applied(own)],
    });
    // the notice effect reads the same chain: the file's own version claims legal interest from our start on
    const pack: FormPack = {
      code: "b2c_invoice.consumer_b2c",
      limitation: [],
      components: COMPONENTS["b2c_invoice.consumer_b2c"],
      servicing_start: "2026-03-01",
      claim_policy: [mandate2, own, mandate1],
      pre_cutoff: { by_claim_policy: true, base: "cutoff_principal", skip_if_seller_included: true },
      seller_included: [],
    };
    expect(eventEffect("formal_notice", "2026-03-20", {}, pack)).toBe(
      "Intérêts au taux légal (C. civ. 1231-6) : à partir du lendemain de la réception, pour les factures échues avant elle (question ouverte OQ-102). Recalcul automatique.",
    );
    // a portfolio's version on that day is dropped too; one the day before is kept
    const portfolio = v(1, "2026-02-28", [], "portfolio");
    expect(claimPolicyChain([v(1, "2026-03-01", [], "portfolio"), own])).toEqual([own]);
    expect(claimPolicyChain([portfolio, own])).toEqual([portfolio, own]);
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
    noteText({ code: "payment_value_date", date: "2026-06-05", detail: "2026-06-15:2026-06-05:value" }, new Map()),
    noteText({ code: "payment_value_date", date: "2026-06-10", detail: "2026-06-15:2026-06-05:start" }, new Map()),
    noteText({ code: "payment_booking_date", date: "2026-05-21", detail: "1:5205660:5205659:EUR" }, new Map()),
    noteText({ code: "payment_booking_date", date: "2026-07-31", detail: "2:5033904:5000000:EUR" }, new Map()),
    // M3b-2 review round 2: a notice under two claim-policy versions (golden pack-claim-policy-stops)
    eventEffect("formal_notice", "2026-03-20", {}, {
      ...b2c,
      claim_policy: [POLICY[0], { ...POLICY[0], version: 2, effective_from: "2026-06-01", claimed_components: [] }],
    }),
    // review round 3: a pack without `pre_cutoff` (golden notice-before-cutoff.pack-without-pre-cutoff)
    eventEffect("formal_notice", "2026-02-20", {}, { ...b2c, pre_cutoff: null }),
    // review round 10: the days before our start, from the version in force at it (golden pack-claim-policy-at-start)
    beforeStartWords({
      ...b2c,
      claim_policy: [POLICY[0], { ...POLICY[0], version: 2, effective_from: "2026-06-01", pre_cutoff: "from_legal_start" }],
    }) ?? "",
    beforeStartWords({ ...b2c, claim_policy: [{ ...POLICY[0], pre_cutoff: "from_legal_start" }] }) ?? "",
    // review round 11: only the components the file's pack computes (golden pack-claim-policy-at-start-other-components)
    beforeStartWords({ ...b2c, claim_policy: [{ ...POLICY[0], claimed_components: ["late_penalty"], pre_cutoff: "from_legal_start" }] }) ??
      "",
  ];
  // the page's own text (a card's title)
  const page = readFileSync(join(__dirname, "../../app/backoffice/dossiers/[id]/calc-cards.tsx"), "utf8");
  it.each([
    ["docs/CALCULATION_RULES.md", "| CGV rate (`cgv_rate`) |"],
    ["docs/CALCULATION_RULES.md", "| Payment date (every pack) |"],
    ["docs/CALCULATION_RULES.md", "| Claimed days (every pack; review round 2) |"],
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
      "N° FAC-D : intérêts au taux légal non comptés : une mise en demeure enregistrée n'a pas de date de réception (C. civ. 1231-6).",
    ]);
    // review round 1 (ENG-1): beside a notice received before the due date, the one without its receipt is the reason
    expect(rendered("pack-notice-without-receipt-beside-an-early-one").notes).toEqual([
      "N° FAC-R : intérêts au taux légal non comptés : une mise en demeure enregistrée n'a pas de date de réception (C. civ. 1231-6).",
    ]);
    expect(rendered("pack-notice-before-due-date").notes).toEqual([
      "N° FAC-2026-481 : intérêts au taux légal non comptés : aucune mise en demeure enregistrée n'a été reçue après le jour de son échéance (question ouverte OQ-102).",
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

  it("words a consumer's payment counted from its value date (rebased on the M3b-1 follow-up's review round 5)", () => {
    expect(rendered("pack-payment-value-date")).toEqual({
      chip: "Calcul à jour",
      reasons: [],
      notes: [
        "paiement comptabilisé le 15/06/2026, de date de valeur antérieure (05/06/2026) : retenu à sa date de valeur, à vérifier (question ouverte OQ-62).",
      ],
    });
  });

  it("lists the reasons after the chip's, from a row the summary writes with two (review round 1, UI-5)", () => {
    expect(rendered("example-3.d1+two_reasons")).toEqual({
      chip: "Bloqué : date légale à saisir (procédure collective ou surendettement)",
      reasons: ["date d'émission de la facture N° F-2026-118 inconnue"],
      notes: [],
    });
  });

  it("words a notice note by its component and its item, never legal interest's words on another (review round 1, UI-7)", () => {
    const refs = new Map([["i-1", "F-1"]]);
    const note = (code: string, component: string) => noteText({ code, item_id: "i-1", component }, refs);
    expect(note("notice_missing", "late_interest")).toBe("F-1 : intérêts de retard non comptés : aucune mise en demeure saisie avec sa pièce.");
    expect(note("notice_without_receipt", "late_interest")).toBe(
      "F-1 : intérêts de retard non comptés : une mise en demeure enregistrée n'a pas de date de réception.",
    );
    expect(note("notice_before_due_date", "late_penalty")).toBe(
      "F-1 : pénalités de retard non comptées : aucune mise en demeure enregistrée n'a été reçue après le jour de son échéance (question ouverte OQ-102).",
    );
    expect(note("notice_before_due_date", "legal_interest")).toBe(
      "F-1 : intérêts au taux légal non comptés : aucune mise en demeure enregistrée n'a été reçue après le jour de son échéance (question ouverte OQ-102).",
    );
    for (const component of INTEREST_COMPONENTS.filter((c) => c !== "legal_interest")) {
      for (const code of ["notice_missing", "notice_without_receipt", "notice_before_due_date"]) {
        expect(note(code, component), `${code} ${component}`).not.toMatch(/taux légal|1231-6|facture/);
      }
    }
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
    expect(said("notice_before_due_date")).toBe("aucune mise en demeure reçue après le jour de l'échéance (F-1) (question ouverte OQ-102)");
    expect(said("surendettement_measures")).toBe("mesures de surendettement du 01/07/2026");
    for (const reason of [
      // review round 1 (ENG-5): the rate's own blocks (RateBlock), which test_card_wiring now finds
      "owner_category_missing",
      "rate_precision",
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
    // review round 1 (LAW-3): C. civ. 1343-5 al. 4 quoted, never paraphrased; whether legal interest is one of its
    // « majorations d'intérêts ou […] pénalités » is OQ-59, à vérifier
    expect(eventEffect("judicial_delay", "2026-04-01", { from: "2026-04-01", to: "2026-09-30", reduced_rate: false, capital_first: false }, b2c)).toBe(
      "Intérêts au taux légal : comptés pendant le délai du 01/04/2026 au 30/09/2026 ; C. civ. 1343-5 al. 4 : « Les majorations d'intérêts ou les pénalités prévues en cas de retard ne sont pas encourues pendant le délai fixé par le juge. » — l'intérêt au taux légal n'est pas traité comme tel, à vérifier (question ouverte OQ-59). Recalcul automatique.",
    );
    for (const pack of [b2b, b2c]) {
      for (const kind of EVENT_KINDS) {
        const delay = { from: "2026-04-01", to: "2026-09-30", reduced_rate: false, capital_first: false };
        expect(eventEffect(kind, "2026-04-01", delay, pack), `${pack.code} ${kind}`).not.toMatch(/ne suspend que/);
      }
    }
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

describe("M3b-2 review round 1: what the card and the form say on an invoice pack", () => {
  const delay = (to: string) => ({ from: "2026-04-01", to, reduced_rate: false, capital_first: false });

  it("never words a judge's delay with an empty end date (UI-4)", () => {
    expect(eventEffect("judicial_delay", "2026-04-01", delay(""), b2c)).toBe(
      "Intérêts au taux légal : comptés pendant le délai du 01/04/2026 à sa fin (à saisir) ; C. civ. 1343-5 al. 4 : « Les majorations d'intérêts ou les pénalités prévues en cas de retard ne sont pas encourues pendant le délai fixé par le juge. » — l'intérêt au taux légal n'est pas traité comme tel, à vérifier (question ouverte OQ-59). Recalcul automatique.",
    );
    expect(eventEffect("judicial_delay", "2026-04-01", delay(""), b2b)).toBe(
      "Les pénalités et majorations ne courent pas du 01/04/2026 à la fin du délai (à saisir) (C. civ. 1343-5 al. 4). Recalcul automatique.",
    );
    for (const pack of [b2b, b2c]) {
      for (const to of ["", "2026-09", "x"]) expect(eventEffect("judicial_delay", "2026-04-01", delay(to), pack)).not.toMatch(/au [,.;]|au $|au \(/);
    }
  });

  it("says a consumer's notice from the claim policy and the servicing start, as the engine claims (LAW-4)", () => {
    const today = "Intérêts au taux légal (C. civ. 1231-6) : à partir du lendemain de la réception, pour les factures échues avant elle (question ouverte OQ-102). Recalcul automatique.";
    const head = "Intérêts au taux légal (C. civ. 1231-6), pour les factures échues avant la réception (question ouverte OQ-102) :";
    // received after our start: the day after its receipt
    expect(eventEffect("formal_notice", "2026-03-20", {}, b2c)).toBe(today);
    // received 2026-02-20, before our start (2026-03-01), the policy without « from_legal_start »: from our start, as
    // golden pack-notice-before-cutoff.not-claimed computes (lines from 2026-03-01)
    expect(eventEffect("formal_notice", "2026-02-20", {}, b2c)).toBe(
      `${head} non comptés du 21/02/2026 au 28/02/2026, avant la date de reprise (le mandat ne les réclame pas avant elle) ; comptés à partir du 01/03/2026. Recalcul automatique.`,
    );
    // its next day 28/02 is before our start: one day not counted
    expect(eventEffect("formal_notice", "2026-02-27", {}, b2c)).toBe(
      `${head} non comptés le 28/02/2026, avant la date de reprise (le mandat ne les réclame pas avant elle) ; comptés à partir du 01/03/2026. Recalcul automatique.`,
    );
    expect(eventEffect("formal_notice", "2026-02-28", {}, b2c)).toBe(today); // its next day is our start
    // the policy at our start claims from the legal start: golden pack-notice-before-cutoff (lines from 2026-02-21)
    const legal = { ...b2c, claim_policy: [{ ...POLICY[0], pre_cutoff: "from_legal_start" }] };
    expect(eventEffect("formal_notice", "2026-02-20", {}, legal)).toBe(today);
    // legal interest claimed by no policy, on no day: nothing is computed
    const none = "Intérêts au taux légal non réclamés selon le mandat : la mise en demeure est enregistrée, rien n'est calculé.";
    expect(eventEffect("formal_notice", "2026-03-20", {}, { ...b2c, claim_policy: [] })).toBe(none);
    expect(eventEffect("formal_notice", "2026-03-20", {}, { ...b2c, claim_policy: [{ ...POLICY[0], claimed_components: ["late_penalty"] }] })).toBe(none);
    // review round 2: a policy that starts claiming it after today counts it from that day, whatever today is (the form
    // states the days the engine will count, every scheduled version read)
    expect(eventEffect("formal_notice", "2026-03-20", {}, { ...b2c, claim_policy: [{ ...POLICY[0], effective_from: "2026-12-01" }] })).toBe(
      `${head} non réclamés selon le mandat du 21/03/2026 au 30/11/2026 ; comptés à partir du 01/12/2026. Recalcul automatique.`,
    );
    // no servicing start known: each day reads the version in force that day (none before 01/03/2026), never a
    // pre-start rule
    expect(eventEffect("formal_notice", "2026-02-20", {}, { ...b2c, servicing_start: null })).toBe(
      `${head} non réclamés selon le mandat du 21/02/2026 au 28/02/2026 ; comptés à partir du 01/03/2026. Recalcul automatique.`,
    );
    const early = [{ ...POLICY[0], effective_from: "2026-01-01" }];
    expect(eventEffect("formal_notice", "2026-02-20", {}, { ...b2c, servicing_start: null, claim_policy: early })).toBe(today);
    // two versions from one day: the higher `version` is in force (collectoo_worker.engine.facts.ClaimPolicy)
    const sameDay = [POLICY[0], { ...POLICY[0], version: 2, claimed_components: [] }];
    expect(eventEffect("formal_notice", "2026-03-20", {}, { ...b2c, claim_policy: sameDay })).toBe(none);
    expect(eventEffect("formal_notice", "2026-03-20", {}, { ...b2c, claim_policy: [...sameDay].reverse() })).toBe(none);
    // the seller's billing skips only the days before our start, and only with the pack's `skip_if_seller_included`
    const billed = { ...legal, seller_included: ["legal_interest"] };
    expect(eventEffect("formal_notice", "2026-03-20", {}, billed)).toBe(today);
    expect(eventEffect("formal_notice", "2026-02-20", {}, { ...billed, pre_cutoff: { by_claim_policy: true } })).toBe(today);
    // review round 3 (new:before-start-reason-without-pack-pre-cutoff): a pack without `pre_cutoff` counts nothing
    // before our start whatever the mandate (replay `_stream`): the reason is the pack, never the mandate — here the
    // version at our start claims it from its legal start (golden notice-before-cutoff.pack-without-pre-cutoff)
    const packWords = `${head} non comptés du 21/02/2026 au 28/02/2026, avant la date de reprise (ce barème ne les compte pas avant elle) ; comptés à partir du 01/03/2026. Recalcul automatique.`;
    expect(eventEffect("formal_notice", "2026-02-20", {}, { ...legal, pre_cutoff: null })).toBe(packWords);
    // the pack's reason first, whatever the version at our start (none in force, or one without « from_legal_start »)
    expect(eventEffect("formal_notice", "2026-02-20", {}, { ...b2c, pre_cutoff: null })).toBe(packWords);
    expect(eventEffect("formal_notice", "2026-02-20", {}, { ...b2c, pre_cutoff: null, claim_policy: [{ ...POLICY[0], effective_from: "2026-03-02" }] })).toBe(
      `${head} non comptés du 21/02/2026 au 28/02/2026, avant la date de reprise (ce barème ne les compte pas avant elle) ; non réclamés selon le mandat le 01/03/2026 ; comptés à partir du 02/03/2026. Recalcul automatique.`,
    );
  });

  it("reads the components the seller billed from the file's own terms, as the engine (review round 2)", () => {
    const head = (terms: Record<string, unknown>, item: string | null = null) => ({ claim_item_id: item, terms });
    expect(sellerIncluded([head({ seller_included: ["legal_interest"] })])).toEqual(["legal_interest"]);
    expect(sellerIncluded([head({ seller_included: ["legal_interest"] }, "i-1")])).toEqual([]); // an item's terms block the file
    expect(sellerIncluded([head({ contract_rate_percent: "5" })])).toEqual([]);
    expect(sellerIncluded([])).toEqual([]);
  });

  // review round 2 (new:notice-effect-claim-policy-versions): the engine claims day by day (rules.claims): before our
  // start the version in force AT the start, its « from_legal_start » and the pack's seller skip; from it the version in
  // force that day, a waiver from origin lowering every earlier one. notice-effect.fixture.json holds, for golden cases,
  // the inputs the form reads and the days the engine counts (test_card_wiring regenerates it from the engine).
  type NoticeCase = {
    case: string;
    receipt: string;
    as_of: string;
    pack: Omit<FormPack, "limitation" | "components">;
    counted: [string, string][];
  };
  const NOTICE_CASES = noticeEffect as unknown as NoticeCase[];
  const formPack = (c: NoticeCase): FormPack => ({
    ...c.pack,
    limitation: LINES["b2c_invoice.consumer_b2c"],
    components: COMPONENTS[c.pack.code],
  });
  const nextDay = (iso: string) => {
    const d = new Date(`${iso}T00:00:00Z`);
    d.setUTCDate(d.getUTCDate() + 1);
    return d.toISOString().slice(0, 10);
  };

  it("counts a consumer's notice on the days the engine counts, every claim rule (review round 2)", () => {
    expect(NOTICE_CASES.map((c) => c.case)).toEqual([
      "pack-example-4.d1",
      "pack-notice-before-cutoff",
      "pack-notice-before-cutoff.not-claimed",
      "pack-claim-policy-stops",
      "pack-claim-policy-starts",
      "pack-claim-policy-waiver",
      "pack-claim-policy-at-start",
      "pack-seller-included-before-start",
      // review round 3 (new:claim-runs-mutants-survive, new:before-start-reason-without-pack-pre-cutoff)
      "pack-claim-policy-from-before-start",
      "pack-claim-policy-claims-again",
      "pack-claim-policy-waiver-before-start",
      "notice-before-cutoff.pack-without-pre-cutoff",
      // review round 4 (new:claim-runs-seller-and-from-date-mutants-survive)
      "pack-seller-included-other-before-start",
      "pack-claim-policy-waiver-from-date",
      // review round 5 (new:claim-runs-version-at-start-mutants-survive, new:engine-seller-skip-flag-mutant-survives)
      "pack-claim-policy-changed-before-start",
      "seller-included-before-start.skip-false",
      // review round 6 (new:waiver-from-origin-every-earlier-version-mutants-survive)
      "pack-claim-policy-waiver-third-version",
      // review round 7 (new:waiver-from-origin-dated-at-first-version-misses-later-dated-versions,
      // new:claim-runs-waiver-keeping-the-component-mutant-survives)
      "pack-claim-policy-waiver-dated-as-the-command",
      "pack-claim-policy-waiver-keeps-legal-interest",
      // review round 8 (new:waiver-from-origin-pre-cutoff-raises-days-before-start,
      // new:claim-policy-two-waivers-mutants-survive)
      "pack-claim-policy-waiver-never-raises-before-start",
      "pack-claim-policy-waiver-lowers-before-start",
      "pack-claim-policy-waiver-keeps-before-start",
      "pack-claim-policy-two-waivers",
      // review round 9 (new:prestart-waived-component-mutant-survives)
      "pack-claim-policy-waiver-removes-before-start",
      // review round 10 (new:prestart-version-at-start-not-pinned-mutant-survives)
      "pack-claim-policy-at-start-other-components",
    ]);
    for (const c of NOTICE_CASES) {
      // the form's counted runs, through the case's as_of (the engine's `through`, exclusive)
      const got = claimRuns("legal_interest", nextDay(c.receipt), formPack(c))
        .filter((r) => r.why === "claimed" && r.from < c.as_of)
        .map((r) => [r.from, r.to === null || r.to > c.as_of ? c.as_of : r.to]);
      expect(got, c.case).toEqual(c.counted);
    }
  });

  it("words a consumer's notice as the engine counts it, every claim rule (review round 2)", () => {
    const head = "Intérêts au taux légal (C. civ. 1231-6), pour les factures échues avant la réception (question ouverte OQ-102) :";
    const fromNext = "Intérêts au taux légal (C. civ. 1231-6) : à partir du lendemain de la réception, pour les factures échues avant elle (question ouverte OQ-102). Recalcul automatique.";
    const beforeStart = `${head} non comptés du 21/02/2026 au 28/02/2026, avant la date de reprise (le mandat ne les réclame pas avant elle) ; comptés à partir du 01/03/2026. Recalcul automatique.`;
    const words: Record<string, string> = {
      "pack-example-4.d1": fromNext,
      "pack-notice-before-cutoff": fromNext,
      "pack-notice-before-cutoff.not-claimed": beforeStart,
      "pack-claim-policy-stops": `${head} comptés du 21/03/2026 au 31/05/2026 ; non réclamés selon le mandat à partir du 01/06/2026. Recalcul automatique.`,
      "pack-claim-policy-starts": `${head} non réclamés selon le mandat du 21/03/2026 au 31/05/2026 ; comptés à partir du 01/06/2026. Recalcul automatique.`,
      "pack-claim-policy-waiver": "Intérêts au taux légal non réclamés selon le mandat : la mise en demeure est enregistrée, rien n'est calculé.",
      // the version at our start, never a later one with « from_legal_start » (mutant O5)
      "pack-claim-policy-at-start": beforeStart,
      "pack-seller-included-before-start": `${head} non comptés du 21/02/2026 au 28/02/2026, avant la date de reprise (déjà facturés par le cédant) ; comptés à partir du 01/03/2026. Recalcul automatique.`,
      // review round 3: our start breaks the runs though no version starts on it (mutant M8)
      "pack-claim-policy-from-before-start": beforeStart,
      // a waiver from origin lowers only the earlier versions (mutant M2)
      "pack-claim-policy-claims-again": `${head} non réclamés selon le mandat du 21/03/2026 au 31/08/2026 ; comptés à partir du 01/09/2026. Recalcul automatique.`,
      // a waiver from origin lowers the version at our start for the days before it too (mutant M14)
      "pack-claim-policy-waiver-before-start": "Intérêts au taux légal non réclamés selon le mandat : la mise en demeure est enregistrée, rien n'est calculé.",
      // a pack without `pre_cutoff`: the pack's reason, not the mandate's
      "notice-before-cutoff.pack-without-pre-cutoff": `${head} non comptés du 21/02/2026 au 28/02/2026, avant la date de reprise (ce barème ne les compte pas avant elle) ; comptés à partir du 01/03/2026. Recalcul automatique.`,
      // review round 4: the seller's skip is per component — other components billed, legal interest still counted
      // before our start (mutant V7: « déjà facturés par le cédant » whenever the seller billed anything)
      "pack-seller-included-other-before-start": fromNext,
      // only a waiver from origin reaches back; one from a date is prospective (mutant V12: « rien n'est calculé »)
      "pack-claim-policy-waiver-from-date": `${head} comptés du 21/03/2026 au 31/05/2026 ; non réclamés selon le mandat à partir du 01/06/2026. Recalcul automatique.`,
      // review round 5: before our start the version in force AT it (from our start only), never the day's own (from
      // the legal start until 14/02/2026; mutant A6: « comptés du 02/02/2026 au 14/02/2026 ; non comptés du 15/02/2026
      // au 28/02/2026 […] »)
      "pack-claim-policy-changed-before-start": `${head} non comptés du 02/02/2026 au 28/02/2026, avant la date de reprise (le mandat ne les réclame pas avant elle) ; comptés à partir du 01/03/2026. Recalcul automatique.`,
      // the pack's `skip_if_seller_included` false: the seller's billing does not stop the days before our start
      // (mutant A1: « déjà facturés par le cédant »)
      "seller-included-before-start.skip-false": fromNext,
      // review round 6: a waiver from origin at the third version lowers both earlier ones (mutant W14, the one before it
      // only: « comptés du 21/01/2026 au 31/01/2026 ; non réclamés selon le mandat à partir du 01/02/2026 »)
      "pack-claim-policy-waiver-third-version":
        "Intérêts au taux légal non réclamés selon le mandat : la mise en demeure est enregistrée, rien n'est calculé.",
      // review round 7: the waiver dated from the scope's first version, as public.set_claim_policy dates it, lowers
      // version 2 dated after it (65ae754: « non réclamés selon le mandat du 21/01/2026 au 31/01/2026 ; comptés à partir
      // du 01/02/2026 »); a waiver still claiming legal interest keeps it (mutant V3, clearing every component of the
      // versions it reaches: « comptés du 21/01/2026 au 31/01/2026 ; non réclamés selon le mandat à partir du 01/02/2026 »)
      "pack-claim-policy-waiver-dated-as-the-command":
        "Intérêts au taux légal non réclamés selon le mandat : la mise en demeure est enregistrée, rien n'est calculé.",
      "pack-claim-policy-waiver-keeps-legal-interest": fromNext,
      // review round 8: a waiver from origin's « from_legal_start » never gives version 1 the days before our start
      // (4e8e780: « à partir du lendemain de la réception »); its « from_servicing_start » takes them from version 2, in
      // force at our start (4e8e780 the same); every one « from_legal_start » keeps them
      "pack-claim-policy-waiver-never-raises-before-start": `${head} non comptés du 21/01/2026 au 28/02/2026, avant la date de reprise (le mandat ne les réclame pas avant elle) ; comptés à partir du 01/03/2026. Recalcul automatique.`,
      "pack-claim-policy-waiver-lowers-before-start": `${head} non comptés du 21/01/2026 au 28/02/2026, avant la date de reprise (le mandat ne les réclame pas avant elle) ; comptés à partir du 01/03/2026. Recalcul automatique.`,
      "pack-claim-policy-waiver-keeps-before-start": fromNext,
      // two waivers reaching versions 1 and 2: each keeps only what both still claim (mutant M2, `some` for `every`:
      // legal interest kept in both, « à partir du lendemain de la réception »; review round 9: since round 8 a waiver
      // is no version of its own, so M2 keeps version 1 too)
      "pack-claim-policy-two-waivers":
        "Intérêts au taux légal non réclamés selon le mandat : la mise en demeure est enregistrée, rien n'est calculé.",
      // review round 9: a waiver claiming nothing removes legal interest from the days before our start too, though it
      // says « from_legal_start » (the engine's mutant MP7 counted 21/01/2026 → 28/02/2026)
      "pack-claim-policy-waiver-removes-before-start":
        "Intérêts au taux légal non réclamés selon le mandat : la mise en demeure est enregistrée, rien n'est calculé.",
      // review round 10: before our start the components of the version in force at it (late-payment penalties only),
      // never a later version's (mutant O21, the latest version's components: « comptés du 21/01/2026 au 28/02/2026 ;
      // non réclamés selon le mandat du 01/03/2026 au 31/05/2026 ; comptés à partir du 01/06/2026 »)
      "pack-claim-policy-at-start-other-components": `${head} non comptés du 21/01/2026 au 28/02/2026, avant la date de reprise (le mandat ne les réclame pas avant elle) ; non réclamés selon le mandat du 01/03/2026 au 31/05/2026 ; comptés à partir du 01/06/2026. Recalcul automatique.`,
    };
    for (const c of NOTICE_CASES) expect(eventEffect("formal_notice", c.receipt, {}, formPack(c)), c.case).toBe(words[c.case]);
  });

  // review round 6 (new:claim-policy-chain-scope-mutants-survive): the versions the loader chooses among the file's own,
  // its portfolio's and its mandate's (collectoo_worker.engine_db `_policies`) — the most specific scope from its first
  // version, each broader one strictly before the first day kept so far. claim-policy-chain.fixture.json holds the rows
  // (as public.account_calc_card gives them, every scope), the chain, the version in force on some days and the days
  // counted; test_engine_summary_integration loads the same rows through the database and replays the loader's chain
  // through rules.claims, so the form and the loader are held to one oracle.
  //
  // review round 7 (new:claim-policy-chain-card-row-order-mutant-survives): the rows are in the card's own order
  // (`effective_from desc, version desc`), the order the page passes them in (calc-cards.tsx) and the integration test
  // checks; (new:waiver-from-origin-dated-at-first-version-misses-later-dated-versions) a row may be a waiver from
  // origin, and the version in force on a day shows what it claims once the waivers are applied.
  type ChainCase = {
    case: string;
    servicing_start: string;
    receipt: string;
    as_of: string;
    rows: {
      scope: string;
      version: number;
      effective_from: string;
      claimed_components: string[];
      waiver_scope?: string;
      pre_cutoff?: string;
    }[];
    chain: [string, number][];
    in_force: [string, string, number, string[]][];
    counted: [string, string][];
  };
  const CHAIN_CASES = chainCases as unknown as ChainCase[];
  const chainRows = (c: ChainCase): ClaimPolicyVersion[] =>
    c.rows.map((r) => ({
      ...r,
      pre_cutoff: r.pre_cutoff ?? "from_servicing_start", // review round 8: a row may say « from_legal_start »
      waiver_scope: r.waiver_scope ?? null,
      mandate_clause_ref: "art. 4.2",
    }));
  const chainPack = (c: ChainCase): FormPack => ({
    ...formPack(NOTICE_CASES[0]),
    servicing_start: c.servicing_start,
    claim_policy: chainRows(c),
    seller_included: [],
  });

  it("chooses the claim-policy versions as the loader does, scope by scope (review round 6)", () => {
    expect(CHAIN_CASES.map((c) => c.case)).toEqual([
      "nested-cutoffs",
      "portfolio-before-mandate",
      "first-version-cutoff",
      "same-day-broader-version",
      // review round 7
      "waiver-dated-as-the-command",
      "waiver-reaches-the-mandate",
      "portfolio-waiver-spares-the-file",
      "versions-scheduled-out-of-order",
      // review round 8
      "mandate-versions-scheduled-out-of-order",
      "mandate-waiver-then-an-earlier-dated-version",
      "waiver-from-a-date",
      "waiver-never-raises-before-start",
      "waiver-lowers-the-mandate-before-start",
      "two-waivers-across-scopes",
      "broader-version-recorded-after-the-waiver",
      "waiver-alone-sets-no-cutoff",
      // review round 9
      "waiver-from-a-date-first-version",
    ]);
    const key = (v: ClaimPolicyVersion | null) => (v === null ? null : [v.scope, v.version]);
    const cardOrder = (a: { effective_from: string; version: number }, b: { effective_from: string; version: number }) =>
      a.effective_from === b.effective_from ? b.version - a.version : a.effective_from > b.effective_from ? -1 : 1;
    for (const c of CHAIN_CASES) {
      // the rows as public.account_calc_card orders them (mutant V1, the cutoff read from the scope's first row)
      expect(c.rows, c.case).toEqual([...c.rows].sort(cardOrder));
      expect(claimPolicyChain(chainRows(c)).map(key), c.case).toEqual(c.chain);
      for (const [day, scope, version, claimed] of c.in_force) {
        const current = claimPolicyInForce(chainRows(c), day).current;
        expect(key(current), `${c.case} ${day}`).toEqual([scope, version]);
        expect(current?.claimed_components, `${c.case} ${day}`).toEqual(claimed);
      }
      const got = claimRuns("legal_interest", nextDay(c.receipt), chainPack(c))
        .filter((r) => r.why === "claimed" && r.from < c.as_of)
        .map((r) => [r.from, r.to === null || r.to > c.as_of ? c.as_of : r.to]);
      expect(got, c.case).toEqual(c.counted);
    }
    const head = "Intérêts au taux légal (C. civ. 1231-6), pour les factures échues avant la réception (question ouverte OQ-102) :";
    const fromNext = "Intérêts au taux légal (C. civ. 1231-6) : à partir du lendemain de la réception, pour les factures échues avant elle (question ouverte OQ-102). Recalcul automatique.";
    const words: Record<string, string> = {
      // mutants W1, W12: « comptés du 21/01/2026 au 14/02/2026 ; non réclamés selon le mandat du 15/02/2026 au
      // 28/02/2026 ; comptés à partir du 01/03/2026 »
      "nested-cutoffs": fromNext,
      // mutant W2: « à partir du lendemain de la réception », the mandate's version 1 in force on 13/12/2026
      "portfolio-before-mandate": `${head} comptés du 02/02/2026 au 28/02/2026 ; non réclamés selon le mandat à partir du 01/03/2026. Recalcul automatique.`,
      // mutant W13: « comptés du 21/01/2026 au 31/03/2026 ; non réclamés selon le mandat du 01/04/2026 au 31/05/2026 ;
      // comptés à partir du 01/06/2026 »
      "first-version-cutoff": fromNext,
      "same-day-broader-version": fromNext,
      // review round 7: the waiver dated from the file's first version lowers version 2 dated after it (65ae754:
      // « non réclamés selon le mandat du 21/01/2026 au 30/04/2026 ; comptés à partir du 01/05/2026 »)
      "waiver-dated-as-the-command":
        "Intérêts au taux légal non réclamés selon le mandat : la mise en demeure est enregistrée, rien n'est calculé.",
      "waiver-reaches-the-mandate":
        "Intérêts au taux légal non réclamés selon le mandat : la mise en demeure est enregistrée, rien n'est calculé.",
      "portfolio-waiver-spares-the-file": `${head} non réclamés selon le mandat du 21/01/2026 au 28/02/2026 ; comptés à partir du 01/03/2026. Recalcul automatique.`,
      // mutant V1: « comptés du 21/01/2026 au 14/03/2026 ; non réclamés selon le mandat du 15/03/2026 au 31/03/2026 ;
      // comptés à partir du 01/04/2026 »
      "versions-scheduled-out-of-order": fromNext,
      // review round 8: versions read by their days (the client's page too: accessories.test.ts)
      "mandate-versions-scheduled-out-of-order": `${head} non réclamés selon le mandat du 21/01/2027 au 31/05/2027 ; comptés à partir du 01/06/2027. Recalcul automatique.`,
      "mandate-waiver-then-an-earlier-dated-version": `${head} non réclamés selon le mandat du 11/12/2026 au 19/12/2026 ; comptés du 20/12/2026 au 31/12/2026 ; non réclamés selon le mandat à partir du 01/01/2027. Recalcul automatique.`,
      // a waiver from a date is prospective (mutant LD3 in the loader: nothing counted)
      "waiver-from-a-date": `${head} comptés du 21/03/2026 au 31/05/2026 ; non réclamés selon le mandat à partir du 01/06/2026. Recalcul automatique.`,
      // a waiver's « from_legal_start » never raises; its « from_servicing_start » lowers the mandate's version at our start
      "waiver-never-raises-before-start": `${head} non comptés du 21/01/2026 au 28/02/2026, avant la date de reprise (le mandat ne les réclame pas avant elle) ; comptés à partir du 01/03/2026. Recalcul automatique.`,
      "waiver-lowers-the-mandate-before-start": `${head} non comptés du 21/01/2026 au 28/02/2026, avant la date de reprise (le mandat ne les réclame pas avant elle) ; comptés à partir du 01/03/2026. Recalcul automatique.`,
      "two-waivers-across-scopes":
        "Intérêts au taux légal non réclamés selon le mandat : la mise en demeure est enregistrée, rien n'est calculé.",
      // the file's waiver lowers the mandate's version whenever it was recorded (founder question 6)
      "broader-version-recorded-after-the-waiver":
        "Intérêts au taux légal non réclamés selon le mandat : la mise en demeure est enregistrée, rien n'est calculé.",
      // a waiver from origin never sets its scope's first day: the portfolio's version from 01/03/2026 stays in force
      // (read as setting it, the waiver gave « comptés à partir du 21/01/2026 »)
      "waiver-alone-sets-no-cutoff": `${head} comptés du 21/01/2026 au 28/02/2026 ; non réclamés selon le mandat à partir du 01/03/2026. Recalcul automatique.`,
      // review round 9: a waiver from a date, the file's first version, sets the file's first day (mutant MW17, the
      // cutoff from versions without a waiver only: « comptés du 21/01/2026 au 28/02/2026 ; non réclamés selon le mandat
      // du 01/03/2026 au 31/05/2026 ; comptés à partir du 01/06/2026 »)
      "waiver-from-a-date-first-version": `${head} comptés du 21/01/2026 au 28/02/2026 ; non réclamés selon le mandat à partir du 01/03/2026. Recalcul automatique.`,
    };
    for (const c of CHAIN_CASES) expect(eventEffect("formal_notice", c.receipt, {}, chainPack(c)), c.case).toBe(words[c.case]);
  });

  // review round 10 (new:conditions-pre-start-words-not-from-the-version-at-start): « Avant la date de reprise » on the
  // card's « Conditions » (beforeStart, beforeStartWords) states the days before our start as the form counts them
  // (claimRuns, held to the engine by the notice and chain fixtures): a component is listed exactly when the form counts
  // it on the day before our start, a billed one only when the form says « déjà facturés par le cédant » — on every
  // notice case, every chain case and 400 seeded chains (scopes, waivers, the seller's billing, the pack's `pre_cutoff`).
  it("says the days before our start as the form counts them (review round 10)", () => {
    const comps = ["legal_interest", "late_penalty"];
    const named = (c: string) => componentLabel(c).toLowerCase();
    const check = (pack: FormPack, label: string) => {
      const b = beforeStart(pack);
      if (pack.servicing_start === null) {
        expect(b, label).toBeNull();
        return;
      }
      expect(b?.start, label).toBe(pack.servicing_start);
      const dayBefore = new Date(`${pack.servicing_start}T00:00:00Z`);
      dayBefore.setUTCDate(dayBefore.getUTCDate() - 1);
      const words = beforeStartWords(pack) ?? "";
      for (const c of comps) {
        const [run] = claimRuns(c, dayBefore.toISOString().slice(0, 10), pack);
        // review round 11 (new:before-start-line-states-components-the-pack-never-computes): only a component the file's
        // pack computes (56b3c4e listed every component the mandate claims, computed or not)
        const computed = pack.components.includes(c);
        expect(b?.claimed.includes(c), `${label} ${c}`).toBe(run.why === "claimed" && computed);
        if (b?.billed.includes(c)) expect([run.why, computed], `${label} ${c}`).toEqual(["seller_included", true]);
        if (!computed) expect(words.includes(named(c)), `${label} ${c}`).toBe(false);
      }
      expect(words.startsWith(`Avant la date de reprise (${pack.servicing_start.split("-").reverse().join("/")}) : `), label).toBe(true);
      expect(words.includes("depuis leur point de départ légal"), label).toBe((b?.claimed.length ?? 0) > 0);
    };
    for (const c of NOTICE_CASES) check(formPack(c), c.case);
    for (const c of CHAIN_CASES) check(chainPack(c), c.case);
    let seed = 20261221;
    const rand = (n: number) => {
      seed = (Math.imul(seed, 1103515245) + 12345) & 0x7fffffff;
      return Math.floor((seed / 0x80000000) * n);
    };
    const day = (offset: number) => new Date(Date.UTC(2026, 0, 1 + offset)).toISOString().slice(0, 10);
    const pres = ["from_servicing_start", "from_legal_start"];
    const pick = () => comps.filter(() => rand(2) === 0);
    const seen = { claimed: 0, billed: 0, none: 0 };
    for (let n = 0; n < 400; n += 1) {
      const rows: ClaimPolicyVersion[] = [];
      for (const scope of ["mandate", "portfolio", "account"]) {
        const count = rand(4);
        for (let k = 1; k <= count; k += 1) {
          rows.push({
            version: k,
            effective_from: day(rand(200)),
            claimed_components: pick(),
            pre_cutoff: pres[rand(2)],
            waiver_scope: rand(5) === 0 ? "from_origin" : rand(4) === 0 ? "from_date" : null,
            mandate_clause_ref: `art. ${k}`,
            scope,
          });
        }
      }
      const pack: FormPack = {
        code: "b2c_invoice.consumer_b2c",
        limitation: [],
        // review round 11: the pack's components drawn too (the committed packs compute one or two of them)
        components: pick(),
        servicing_start: rand(10) === 0 ? null : day(rand(230) - 10),
        claim_policy: rows,
        pre_cutoff: rand(5) === 0 ? null : { by_claim_policy: true, base: "cutoff_principal", skip_if_seller_included: rand(3) !== 0 },
        seller_included: pick(),
      };
      check(pack, JSON.stringify(pack));
      const b = beforeStart(pack);
      if (b !== null) {
        if (b.claimed.length > 0) seen.claimed += 1;
        else seen.none += 1;
        if (b.billed.length > 0) seen.billed += 1;
      }
    }
    // the draws reach each answer
    expect(Math.min(seen.claimed, seen.billed, seen.none)).toBeGreaterThan(10);
  });

  it("says that an invoice pack reads no money pending (LAW-8, founder question 21 b)", () => {
    const words = "Paiements rattachés au dossier mais non encore imputés : ce barème ne les lit pas, ils ne figurent dans aucun montant.";
    expect(unallocatedWords("b2b_invoice.commercial_b2b")).toBe(words);
    expect(unallocatedWords("b2c_invoice.consumer_b2c")).toBe(words);
    expect(unallocatedWords("consumer_instalment_loan.consumer_credit_pre_ccd2")).toBeNull();
    expect(unallocatedWords(null)).toBeNull();
  });

  it("says the CGV have no effect on a pack that does not read them (UI-1)", () => {
    expect(cgvWithoutEffect("b2b_invoice.commercial_b2b")).toBeNull();
    expect(cgvWithoutEffect(null)).toBeNull();
    expect(cgvWithoutEffect("b2c_invoice.consumer_b2c")).toBe(
      "CGV du client : sans effet sur ce barème (intérêts au taux légal à partir du lendemain de la réception de la mise en demeure, C. civ. 1231-6).",
    );
    expect(cgvWithoutEffect("consumer_instalment_loan.consumer_credit_pre_ccd2")).toBe("CGV du client : sans effet sur ce barème.");
  });
});
