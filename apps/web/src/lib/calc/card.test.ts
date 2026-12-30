import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { componentLabel } from "@/lib/payments/allocation";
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
  evidenceLabel,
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
  reasonText,
  sellerIncluded,
  statusChip,
  summaryRows,
  tableReplacedOn,
  unallocatedWords,
  ACCELERATION_CAUSES,
  READING_TOKENS,
  accelerationCause,
  readingToken,
} from "./card";
import chainCases from "./claim-policy-chain.fixture.json";
import noticeEffect from "./notice-effect.fixture.json";
import packComponents from "./pack-components.fixture.json";
import packLimitation from "./pack-limitation.fixture.json";
import summaryRows_ from "./summary-rows.fixture.json";
import tableReplaced from "./table-replaced.fixture.json";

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

  it("names a payment a file hors calcul does not impute by its own date, never « postérieur » (M3b-4 review round 10)", () => {
    // new:hors-calcul-day-payment-called-posterieur, on every pack: `<hors calcul from>:<counted from>:<kind>:<id>`; the
    // first five are the golden payments-hors-calcul's
    const say = (date: string, detail: string) => noteText({ code: "allocation_outside_engine", date, detail }, new Map());
    expect([
      // made before the judgment of 15/04 and our start of 20/04; then between them: the day it is counted from is said
      say("2026-04-05", "2026-04-15:2026-04-20:payment:VIR-1"),
      say("2026-04-16", "2026-04-15:2026-04-20:payment:VIR-2"),
      say("2026-04-20", "2026-04-15:2026-04-20:payment:VIR-3"),
      say("2026-05-08", "2026-04-15:2026-05-08:payment:VIR-4"),
      say("2026-05-20", "2026-04-15:2026-05-20:direct_payment:DIR-5"),
    ]).toEqual([
      "paiement du 05/04/2026, que le calcul date du 20/04/2026 : non imputé par le calcul (dossier hors calcul depuis le 15/04/2026).",
      "paiement du 16/04/2026, que le calcul date du 20/04/2026 : non imputé par le calcul (dossier hors calcul depuis le 15/04/2026).",
      "paiement du 20/04/2026 : non imputé par le calcul (dossier hors calcul depuis le 15/04/2026).",
      "paiement du 08/05/2026 : non imputé par le calcul (dossier hors calcul depuis le 15/04/2026).",
      "paiement du 20/05/2026 : non imputé par le calcul (dossier hors calcul depuis le 15/04/2026).",
    ]);
    // on the judgment's very day
    expect(say("2025-10-20", "2025-10-20:2025-10-20:payment:VIR-1")).toBe(
      "paiement du 20/10/2025 : non imputé par le calcul (dossier hors calcul depuis le 20/10/2025).",
    );
    // allocated again on a bank return's day, the file hors calcul since
    expect(say("2025-10-10", "2025-10-20:2025-11-03:payment:VIR-1")).toBe(
      "paiement du 10/10/2025, que le calcul date du 03/11/2025 : non imputé par le calcul (dossier hors calcul depuis le 20/10/2025).",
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

  it("says once why a file's payments are counted at their booking dates (M3b-1 follow-up review rounds 5 and 6)", () => {
    const refs = new Map<string, string>();
    expect(NOTE_CODES).toContain("payment_booking_date");
    // one payment: on the calculation date (the note's date) its value date would claim more, both claims that day
    // (value_dates.choose); the last field counts the payments counted from our start, none here
    expect(noteText({ code: "payment_booking_date", date: "2026-12-31", detail: "1:5052824:5052625:EUR:0" }, refs)).toBe(
      "paiement compté à sa date de comptabilisation, pas à sa date de valeur antérieure : à sa date de valeur, le montant réclamé au 31/12/2026 serait plus élevé (50\u202f528,24\u00a0€ au lieu de 50\u202f526,25\u00a0€), à vérifier (question ouverte OQ-62).",
    );
    // several payments: one note for the file
    expect(noteText({ code: "payment_booking_date", date: "2026-08-31", detail: "2:39555:5651:EUR:0" }, refs)).toBe(
      "2 paiements comptés à leur date de comptabilisation, pas à leur date de valeur antérieure : à leur date de valeur, le montant réclamé au 31/08/2026 serait plus élevé (395,55\u00a0€ au lieu de 56,51\u00a0€), à vérifier (question ouverte OQ-62).",
    );
    // the file's currency
    expect(noteText({ code: "payment_booking_date", date: "2026-07-31", detail: "1:2:1:CHF:0" }, refs)).toContain(
      "(0,02\u00a0CHF au lieu de 0,01\u00a0CHF)",
    );
    // figures the page cannot read (an amount, or the currency): none shown, never « – »; the booking dates' claim
    // checked as the earlier dates' is (review round 7, surviving mutant C5: « (0,02 € au lieu de –) »)
    for (const detail of ["1:x:1:EUR:0", "1:2:x:EUR:0", "1:2::EUR:0", "1:2:1.5:EUR:0", "1:2:1", "1:2:1:eur:0"]) {
      expect(noteText({ code: "payment_booking_date", date: "2026-07-31", detail }, refs), detail).not.toContain("au lieu de");
    }
    expect(noteText({ code: "payment_booking_date", date: "2026-07-31", detail: "1:x::EUR:0" }, refs)).toBe(
      "paiement compté à sa date de comptabilisation, pas à sa date de valeur antérieure : à sa date de valeur, le montant réclamé au 31/07/2026 serait plus élevé, à vérifier (question ouverte OQ-62).",
    );
  });

  it("names our start, not the value date, for a payment the earlier date counts from our start (review round 6)", () => {
    // new:fallback-note-says-value-date-when-start-was-read: valued before our servicing start, the payment is counted
    // from our start in the reading compared (value_dates.earlier, cause « start »); the detail's last field counts them
    const refs = new Map<string, string>();
    expect(noteText({ code: "payment_booking_date", date: "2026-06-30", detail: "1:16151:5384:EUR:1" }, refs)).toBe(
      "paiement compté à sa date de comptabilisation, pas à sa date de valeur antérieure : à la date de reprise du dossier, postérieure à sa date de valeur, le montant réclamé au 30/06/2026 serait plus élevé (161,51\u00a0€ au lieu de 53,84\u00a0€), à vérifier (question ouverte OQ-62).",
    );
    expect(noteText({ code: "payment_booking_date", date: "2026-06-30", detail: "2:16151:5384:EUR:2" }, refs)).toBe(
      "2 paiements comptés à leur date de comptabilisation, pas à leur date de valeur antérieure : à la date de reprise du dossier, postérieure à leur date de valeur, le montant réclamé au 30/06/2026 serait plus élevé (161,51\u00a0€ au lieu de 53,84\u00a0€), à vérifier (question ouverte OQ-62).",
    );
    // the verifier's USD file (review round 7, worker test_a_usd_file_s_booking_date_note_is_in_usd): the card prints
    // the file's ISO code, as money() does for any currency but the euro (review round 8,
    // new:usd-note-quoted-as-dollar-sign)
    expect(noteText({ code: "payment_booking_date", date: "2026-06-30", detail: "1:16151:5384:USD:1" }, refs)).toBe(
      "paiement compté à sa date de comptabilisation, pas à sa date de valeur antérieure : à la date de reprise du dossier, postérieure à sa date de valeur, le montant réclamé au 30/06/2026 serait plus élevé (161,51\u00a0USD au lieu de 53,84\u00a0USD), à vérifier (question ouverte OQ-62).",
    );
    // some from our start, some from their value date
    expect(noteText({ code: "payment_booking_date", date: "2026-06-30", detail: "2:16151:5384:EUR:1" }, refs)).toBe(
      "2 paiements comptés à leur date de comptabilisation, pas à leur date de valeur antérieure : à leur date de valeur ou, si elle est postérieure, à la date de reprise du dossier, le montant réclamé au 30/06/2026 serait plus élevé (161,51\u00a0€ au lieu de 53,84\u00a0€), à vérifier (question ouverte OQ-62).",
    );
    // a count the page cannot read (round 5's rows had none): both days named, never the value date alone
    for (const detail of ["1:16151:5384:EUR", "1:16151:5384:EUR:x", "1:16151:5384:EUR:-1", "1:16151:5384:EUR:2", "1:16151:5384:EUR:"]) {
      const text = noteText({ code: "payment_booking_date", date: "2026-06-30", detail }, refs);
      expect(text, detail).toContain(
        ": à sa date de valeur ou, si elle est postérieure, à la date de reprise du dossier, le montant réclamé au 30/06/2026",
      );
    }
  });

  it("shows the figures of a file in credit (review round 6, surviving mutant M-W4)", () => {
    // a file whose claims are below zero (more paid than owed): the figures are shown with their sign, never dropped
    const text = noteText({ code: "payment_booking_date", date: "2026-07-31", detail: "1:-1200:-1300:EUR:0" }, new Map());
    expect(money("-1200", "EUR").startsWith("-") || money("-1200", "EUR").startsWith("\u2212")).toBe(true);
    expect(text).toContain(`(${money("-1200", "EUR")} au lieu de ${money("-1300", "EUR")})`);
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

  // The claim policy as it applies (claim-policy.ts), brought down from M3b-2 with its tests: « review round N » below names
  // its rounds (docs/adr/0015-calculation-engine-and-accrual-posting.md « M3b-1 follow-up »).
  // what the fact form counts on a day of a consumer's file taken over on `start` (claimRuns, M3b-2: the same chain of
  // versions; the seller billed nothing), so every case below holds the form's reading too
  const policyPack = (rows: ClaimPolicyVersion[], start: string | null): FormPack => ({ ...b2c, servicing_start: start, claim_policy: rows });
  const claimedDays = (rows: ClaimPolicyVersion[], start: string, component: string) => {
    const runs = claimRuns(component, "2025-01-01", policyPack(rows, start)).filter((r) => r.why === "claimed");
    return (day: string) => runs.some((r) => r.from <= day && (r.to === null || day < r.to));
  };
  const claimedOn = (rows: ClaimPolicyVersion[], start: string, component: string, day: string) => claimedDays(rows, start, component)(day);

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
    expect([1, 2, 3, 4, 5, 6].map((m) => claimedOn(pe, "2026-01-01", "legal_interest", `2026-0${m}-21`))).toEqual(Array(6).fill(false));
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
    // the day before our start (2026-03-01), and our start
    const claimed = (rows: ClaimPolicyVersion[]) => ["2026-02-28", "2026-03-01"].map((d) => claimedOn(rows, "2026-03-01", "legal_interest", d));
    // probe P-a: version 1 from our start only, the waiver « from_legal_start »: never raised (76d82c6
    // read the waiver's own « from_legal_start »)
    const raising = [v(2, "2026-01-01", "from_legal_start", "art. 8", "from_origin"), v(1, "2026-01-01", "from_servicing_start", "art. 4.2")];
    expect(claimed(raising)).toEqual([false, true]);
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
    expect(claimed(lowering)).toEqual([false, true]);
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
    expect(claimed(keeping)).toEqual([true, true]);
    expect(claimPolicyInForce(keeping, "2026-03-01").current?.waiver_clause_refs).toEqual([]);
    expect(claimPolicyInForce(keeping, "2026-03-01").current?.before_start_clause_refs).toEqual([]);
  });

  // review round 8: a waiver from origin never makes the card claim a day it would not claim without it — any chain of
  // scopes, any days, components and pre-cut-off choices, the waiver as public.set_claim_policy records it or any other
  // (a seeded search; the engine's own property is test_engine_properties' « never raises any day »); and it claims each
  // day exactly what design §5.2 says of all the rows, a waiver from origin read whatever its day (M3b-1 follow-up
  // verification, second round: 98b9bac dropped a broader scope's from the file's own first day on)
  it("claims each day what the design says, never a day more once a waiver from origin is added (review round 8)", () => {
    // the most specific scope with a version from that day (before our start, from our start) or earlier governs, by its
    // version from the latest day (of two, the higher number); the day is claimed when that version and every waiver from
    // origin of a narrower scope, or of its own with a higher number, list the component (before our start, all of them
    // from the legal start)
    const levels = ["account", "portfolio", "mandate"];
    const designed = (rows: ClaimPolicyVersion[], start: string, component: string) => (on: string) => {
      const at = on < start ? start : on;
      const begun = rows
        .filter((p) => p.waiver_scope !== "from_origin" && p.effective_from <= at)
        .sort(
          (a, b) =>
            levels.indexOf(a.scope) - levels.indexOf(b.scope) || b.effective_from.localeCompare(a.effective_from) || b.version - a.version,
        );
      if (begun.length === 0) return false;
      const [inForce] = begun;
      const reaching = rows.filter(
        (w) =>
          w.waiver_scope === "from_origin" &&
          (levels.indexOf(w.scope) < levels.indexOf(inForce.scope) || (w.scope === inForce.scope && w.version > inForce.version)),
      );
      return [inForce, ...reaching].every(
        (p) => p.claimed_components.includes(component) && (on >= start || p.pre_cutoff === "from_legal_start"),
      );
    };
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
      const [without, withIt] = [rows, [...rows, waiver]].map((r) => claimedDays(r, start, "legal_interest"));
      const exact = designed([...rows, waiver], start, "legal_interest");
      const days = Array.from({ length: 280 }, (_, i) => day(i - 20));
      const raised = days.filter((d) => withIt(d) && !without(d));
      const wrong = days.filter((d) => withIt(d) !== exact(d));
      expect({ raised, wrong }, JSON.stringify({ rows, waiver, start })).toEqual({ raised: [], wrong: [] });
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
    expect(eventEffect("formal_notice", "2026-03-20", {}, policyPack([mandate2, own, mandate1], "2026-03-01"))).toBe(
      "Intérêts au taux légal (C. civ. 1231-6) : à partir du lendemain de la réception, pour les factures échues avant elle (question ouverte OQ-102). Recalcul automatique.",
    );
    // a portfolio's version on that day is dropped too; one the day before is kept
    const portfolio = v(1, "2026-02-28", [], "portfolio");
    expect(claimPolicyChain([v(1, "2026-03-01", [], "portfolio"), own])).toEqual([own]);
    expect(claimPolicyChain([portfolio, own])).toEqual([portfolio, own]);
  });

  // M3b-2 review rounds 6 to 9: claim-policy-chain.fixture.json, held to the loader through the database and to
  // rules.claims by test_engine_summary_integration
  it("chooses the claim-policy versions as the loader does, scope by scope (review round 6)", () => {
    const rowsOf = (c: (typeof chainCases)[number]): ClaimPolicyVersion[] =>
      (c.rows as Partial<ClaimPolicyVersion>[]).map(
        (r) => ({ pre_cutoff: "from_servicing_start", waiver_scope: null, mandate_clause_ref: "art. 4.2", ...r }) as ClaimPolicyVersion,
      );
    const key = (v: ClaimPolicyVersion | null) => (v === null ? null : [v.scope, v.version]);
    const cardOrder = (a: { effective_from: string; version: number }, b: { effective_from: string; version: number }) =>
      a.effective_from === b.effective_from ? b.version - a.version : a.effective_from > b.effective_from ? -1 : 1;
    const nextDay = (iso: string) => {
      const d = new Date(`${iso}T00:00:00Z`);
      d.setUTCDate(d.getUTCDate() + 1);
      return d.toISOString().slice(0, 10);
    };
    expect(chainCases).toHaveLength(19);
    for (const c of chainCases) {
      // the rows as public.account_calc_card orders them (mutant V1, the cutoff read from the scope's first row)
      expect(c.rows, c.case).toEqual([...c.rows].sort(cardOrder));
      expect(claimPolicyChain(rowsOf(c)).map(key), c.case).toEqual(c.chain);
      for (const [day, scope, version, claimed] of c.in_force as [string, string, number, string[]][]) {
        const current = claimPolicyInForce(rowsOf(c), day).current;
        expect(key(current), `${c.case} ${day}`).toEqual([scope, version]);
        expect(current?.claimed_components, `${c.case} ${day}`).toEqual(claimed);
      }
      // the days the engine claims legal interest, from the day after `receipt` up to `as_of`
      const claims = claimedDays(rowsOf(c), c.servicing_start, "legal_interest");
      const counted: [string, string][] = [];
      for (let day = nextDay(c.receipt); day < c.as_of; day = nextDay(day)) {
        if (!claims(day)) continue;
        const last = counted.at(-1);
        if (last && last[1] === day) last[1] = nextDay(day);
        else counted.push([day, nextDay(day)]);
      }
      expect(counted, c.case).toEqual(c.counted);
    }
  });

  it("reads the components the seller billed from the file's own terms, as the engine (M3b-2 review round 2)", () => {
    const head = (terms: Record<string, unknown>, item: string | null = null) => ({ claim_item_id: item, terms });
    expect(sellerIncluded([head({ seller_included: ["legal_interest"] })])).toEqual(["legal_interest"]);
    expect(sellerIncluded([head({ seller_included: ["legal_interest"] }, "i-1")])).toEqual([]); // an item's terms block the file
    // the file's own, wherever an item's stand (M3b-1 follow-up verification, new:before-start-words-mutants-survive, W10:
    // the first terms listed)
    const own = head({ seller_included: ["b2b_flat_indemnity"] });
    expect(sellerIncluded([head({ seller_included: ["late_penalty"] }, "i-1"), own])).toEqual(["b2b_flat_indemnity"]);
    expect(sellerIncluded([own, head({ seller_included: ["late_penalty"] }, "i-1")])).toEqual(["b2b_flat_indemnity"]);
    expect(sellerIncluded([head({ contract_rate_percent: "5" })])).toEqual([]);
    expect(sellerIncluded([])).toEqual([]);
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
  // Review round 11 (new:quote-reader-stops-at-nested-close): the quotes of a text, read by a scanner. Each « opens a
  // quote and each » closes the last quote still open; a quote is the text between its « and its », its inner quotes
  // as written, without the whitespace at either end; the quotes come in the order of their «, an outer quote before
  // its inner ones. A » with no quote open, or a « never closed, throws: these guards read balanced texts only. (Round 10's
  // pattern ended a quote at the first » after its «, so the rest of an outer quote was read by no guard.)
  const quotes = (text: string) => {
    const found: string[] = [];
    const open: (readonly [number, number])[] = [];
    for (let at = 0; at < text.length; at += 1) {
      if (text[at] === "«") {
        open.push([found.length, at + 1]);
        found.push("");
      } else if (text[at] === "»") {
        const last = open.pop();
        if (last === undefined) throw new Error(`a » with no quote open: ${text.slice(Math.max(0, at - 60), at + 1)}`);
        found[last[0]] = text.slice(last[1], at).trim();
      }
    }
    if (open.length > 0) throw new Error(`a « never closed: ${text.slice(open[0][1] - 1, open[0][1] + 60)}`);
    return found;
  };
  // Review round 9 (new:quote-guard-substring-passes-wrong-figure): a quote is found in a text only where it cuts no
  // number of that text. A number: a sign (« - » or « − ») or none, then a run of digits and the single whitespace
  // characters, commas, points and slashes between them, read leftmost and longest. `saysWhole` finds the quote at one
  // of its places in the text where every number of the text ends before the quote starts, starts after it ends, or
  // lies inside it. (`s.includes(q)` passed « 61,51 USD au lieu de 53,84 USD » and « 161,51 USD au lieu de 53,8 ».)
  const numbers = (s: string) =>
    [...s.matchAll(/[-−]?\d+(?:[\s,./]\d+)*/g)].map((m) => [m.index ?? 0, (m.index ?? 0) + m[0].length] as const);
  const saysWhole = (s: string, q: string) => {
    const spans = numbers(s);
    for (let at = s.indexOf(q); at >= 0; at = s.indexOf(q, at + 1)) {
      const end = at + q.length;
      if (spans.every(([a, b]) => b <= at || a >= end || (a >= at && b <= end))) return true;
    }
    return false;
  };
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
    noteText({ code: "payment_booking_date", date: "2026-12-31", detail: "1:5052824:5052625:EUR:0" }, new Map()),
    noteText({ code: "payment_booking_date", date: "2026-08-31", detail: "2:39555:5651:EUR:0" }, new Map()),
    noteText({ code: "payment_booking_date", date: "2026-06-30", detail: "1:16151:5384:EUR:1" }, new Map()),
    noteText({ code: "payment_booking_date", date: "2026-06-30", detail: "2:16151:5384:EUR:1" }, new Map()),
    // M3b-4 review round 10
    noteText({ code: "allocation_outside_engine", date: "2025-08-05", detail: "2025-08-15:2025-08-20:payment:VIR-1" }, new Map()),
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
    // review round 12: a waiver from origin (art. 4.9) removed the only component the pack computes
    beforeStartWords({
      ...b2c,
      claim_policy: [
        { ...POLICY[0], claimed_components: ["legal_interest", "late_penalty"], pre_cutoff: "from_legal_start" },
        {
          ...POLICY[0],
          version: 2,
          claimed_components: ["late_penalty"],
          pre_cutoff: "from_legal_start",
          waiver_scope: "from_origin",
          mandate_clause_ref: "art. 4.9",
        },
      ],
    }) ?? "",
  ];
  // the page's own text (a card's title)
  const page = readFileSync(join(__dirname, "../../app/backoffice/dossiers/[id]/calc-cards.tsx"), "utf8");
  // Brief C item 3: each quote of these three lines is found whole (`saysWhole`) in one of the texts above, which the
  // card's functions print, or is a card's title (`title="…"` in calc-cards.tsx).
  it.each([
    ["docs/CALCULATION_RULES.md", "| CGV rate (`cgv_rate`) |"],
    ["docs/CALCULATION_RULES.md", "| Payment date (every pack) |"],
    ["docs/CALCULATION_RULES.md", "| Claimed days (every pack; review round 2) |"],
    ["docs/design/m3-calculation.md", "  - creditor terms (« Pénalités : taux des CGV"],
  ])("%s %s", (file, marker) => {
    const line = lineOf(file, marker);
    expect(quotes(line).length).toBeGreaterThan(0);
    for (const q of quotes(line)) expect(said.some((s) => saysWhole(s, q)) || page.includes(`title="${q}"`), q).toBe(true);
  });

  // Review round 8 (new:usd-note-quoted-as-dollar-sign): PROGRESS and a worker test quoted the USD file's note with
  // « $US », which the card never prints. Each quote holding « au lieu de » in these eight texts (an outer quote with
  // its inner quotes, as written; whitespace runs read as one space) is found whole (`saysWhole`) in one of the notes
  // below, which the card prints. In those quotes and in the plan's (whose « As built » keeps earlier rounds' wording
  // and mutants' outputs), round 8's currency check: the word after a figure's cents is « € » or three capitals other
  // than EUR (`centsInCurrency`).
  const flat = (s: string) => s.replace(/\s+/g, " ");
  const figures = (text: string) => quotes(flat(text)).filter((q) => q.includes("au lieu de"));
  // Round 8's currency check (round 9 refused EUR; round 11 dropped the parts of round 8's pattern that changed no word
  // it read): after a digit, a comma, two digits and a space, the word up to the next space, « ) » or « , ».
  const afterCents = (q: string) => [...q.matchAll(/\d,\d{2} ([^\s),]+)/g)].map((m) => m[1]);
  const centsInCurrency = (q: string) => afterCents(q).every((u) => u === "€" || (/^[A-Z]{3}$/.test(u) && u !== "EUR"));
  const guarded = [
    "docs/PROGRESS.md",
    "docs/CALCULATION_RULES.md",
    "docs/COMPLIANCE.md",
    "docs/design/m3-calculation.md",
    "docs/adr/0015-calculation-engine-and-accrual-posting.md",
    "worker/tests/test_engine_value_date.py",
    "worker/tests/test_engine_summary_integration.py",
    "apps/web/e2e/file-calculation.spec.ts",
  ];
  it("finds each quote with « au lieu de » of these texts whole in a note the card prints, and checks its currency (review round 8)", () => {
    const notes = [
      ...said,
      noteText({ code: "payment_booking_date", date: "2026-06-30", detail: "1:16151:5384:USD:1" }, new Map()),
      noteText({ code: "payment_booking_date", date: "2026-07-31", detail: "1:-1200:-1300:EUR:0" }, new Map()),
    ].map(flat);
    const found = guarded.flatMap((file) => figures(readFileSync(join(root, file), "utf8")).map((q) => [file, q] as const));
    expect(found.map(([file]) => file)).toEqual(expect.arrayContaining(["docs/PROGRESS.md", "worker/tests/test_engine_value_date.py"]));
    for (const [file, q] of found) expect(notes.some((s) => saysWhole(s, q)), `${file}: « ${q} »`).toBe(true);
    const plan = figures(readFileSync(join(root, "docs/design/m3b-1-followup-plan.md"), "utf8"));
    expect(plan.length).toBeGreaterThan(0);
    for (const q of [...plan, ...found.map(([, q]) => q)]) expect(centsInCurrency(q), `« ${q} »: ${afterCents(q).join(", ")}`).toBe(true);
  });

  it("finds a quote in a text only with its numbers whole (review round 9)", () => {
    const note = (detail: string) => flat(noteText({ code: "payment_booking_date", date: "2026-06-30", detail }, new Map()));
    const usd = note("1:16151:5384:USD:1");
    const credit = note("1:-1200:-1300:EUR:0");
    const big = note("1:5052824:5052625:EUR:0");
    for (const [s, q] of [
      [usd, "161,51 USD au lieu de 53,84 USD"],
      [usd, "(161,51 USD au lieu de 53,84 USD)"],
      [usd, "le montant réclamé au 30/06/2026 serait plus élevé"],
      [usd, "à vérifier (question ouverte OQ-62)"],
      [credit, "-12,00 € au lieu de -13,00 €"],
      [big, "50 528,24 € au lieu de 50 526,25 €"],
    ]) {
      expect(saysWhole(s, q), q).toBe(true);
    }
    for (const [s, q] of [
      [usd, "61,51 USD au lieu de 53,84 USD"], // a leading digit dropped (O19)
      [usd, "161,51 USD au lieu de 53,8"], // a trailing digit cut (O20)
      [usd, "1,51 USD au lieu de 53,84 USD"], // two leading digits dropped (O23)
      [usd, "51 USD au lieu de 53,84 USD"], // the units dropped
      [usd, "161,51 USD au lieu de 53"], // the cents dropped
      [usd, "161,5"],
      [usd, "06/2026 serait plus élevé"], // a date cut
      [usd, "question ouverte OQ-6"],
      [credit, "12,00 € au lieu de -13,00 €"], // the sign dropped
      [big, "528,24 € au lieu de 50 526,25 €"], // a group dropped
      [big, "50 528,24 € au lieu de 50"], // cut at a group space
    ]) {
      expect(saysWhole(s, q), q).toBe(false);
    }
  });

  // Review rounds 9 to 11: what an amount is, read in each quote of these texts and of the plan (whitespace runs read
  // as one space; the card's no-break spaces are spaces there).
  // - A figure: a sign (« - », « − », « + » or « ± ») or none, then a run of digits and the single spaces, commas,
  //   points and slashes between them, read leftmost and longest: « 1 61,51 € » is the figure « 1 61,51 ».
  // - Its currency: the word after the figure and one space or none (« $ US », or a run of letters and currency
  //   signs) if that word is a currency, else the word one space after that one if it is (« US dollars », « US $ »).
  //   No further word is read: « 161,51 en US $ » is not an amount here. A currency: a word holding a currency sign;
  //   a word ending in euro, euros, dollar or dollars, in any case; three ASCII letters in capitals, or forming an
  //   ISO 4217 code in any case (the runtime's list, Intl.supportedValuesOf). A figure with no currency
  //   (« 2,5 ans ») is not an amount.
  // - Printed: a figure with no sign, « - » or « − », one to three digits and groups of three after single spaces, a
  //   comma and two digits, then one space, then « € » or an ISO 4217 code in capitals other than EUR; or a figure of
  //   one to three digits and groups of three, no sign, then one space, then « euros » (D441-5's « 40 euros »). A
  //   two-word currency is never printed. (money() → formatMoneyFr prints no sign or « - »; « − » is taken too, as
  //   CALCULATION_RULES quotes the invoice line « 10 % sur −32,40 € ».)
  // - Before a figure, never: a word (« $ US » wherever it starts, or a run of letters and currency signs) that
  //   holds a currency sign, ends in euro(s) or dollar(s) in any case, or is an ISO 4217 code in any case, then one
  //   space or none, then a figure, or its start up to one of its separators, that no letter or digit follows:
  //   « TOP0123456789AB » is a reference, not an amount; « USD 161,51x » is refused (« USD 161 » before the comma).
  //   (Round 10 read « US $ » as one word, read no word after the first, and before a figure read a word only where
  //   no letter or currency sign stood right before it; round 11 reads « US $ » as two words and drops that
  //   condition, so « A$ US 161,51 » is refused too.)
  const iso = new Set(Intl.supportedValuesOf("currency"));
  const FIGURE = String.raw`[-−+±]?\d+(?:[ ,./]\d+)*`;
  const UNIT = String.raw`\$ US|[\p{L}\p{Sc}]+`;
  const isCurrency = (u: string, capitals: boolean) =>
    /\p{Sc}/u.test(u) ||
    /(?:euro|dollar)s?$/i.test(u) ||
    (/^[A-Za-z]{3}$/.test(u) && ((capitals && u === u.toUpperCase()) || iso.has(u.toUpperCase())));
  const amountAt = new RegExp(String.raw`(${FIGURE})( ?)(${UNIT})(?: (${UNIT}))?`, "gu");
  const unitFirst = new RegExp(String.raw`(${UNIT}) ?${FIGURE}(?![\p{L}\d])`, "gu");
  const amounts = (q: string) =>
    [...flat(q).matchAll(amountAt)].flatMap(([, figure, space, word, next = ""]) => {
      const unit = isCurrency(word, true) ? word : isCurrency(next, true) ? `${word} ${next}` : "";
      return unit ? [[figure, space, unit] as const] : [];
    });
  const printed = (figure: string, space: string, unit: string) =>
    space === " " &&
    ((/^[-−]?\d{1,3}(?: \d{3})*,\d{2}$/.test(figure) && (unit === "€" || (iso.has(unit) && unit !== "EUR"))) ||
      (/^\d{1,3}(?: \d{3})*$/.test(figure) && unit === "euros"));
  const asPrinted = (q: string) =>
    ![...flat(q).matchAll(unitFirst)].some((m) => isCurrency(m[1], false)) &&
    amounts(q).every(([figure, space, unit]) => printed(figure, space, unit));
  it("checks each amount it reads, in every quote of these texts, against the printed form above (review round 9)", () => {
    for (const q of [
      "161,51 USD au lieu de 53,84 USD",
      "(-12,00 € au lieu de -13,00 €)",
      "10 % sur −5 000,00 €",
      "… est fixé à 40 euros.",
    ]) {
      expect(asPrinted(q), q).toBe(true);
    }
    for (const q of [
      "161,51 $US",
      "161,51 US$",
      "161,51 $",
      "$161,51",
      "€ 161,51",
      "161,51 dollars",
      "161,51 EUR",
      "161,51 euros",
      "161,5 USD",
      "161 USD",
      "40 €",
      "1200,00 €",
    ]) {
      expect(asPrinted(q), q).toBe(false);
    }
    let read = 0;
    for (const file of [...guarded, "docs/design/m3b-1-followup-plan.md"]) {
      for (const q of quotes(flat(readFileSync(join(root, file), "utf8")))) {
        read += amounts(q).length;
        expect(asPrinted(q), `${file}: « ${q} »`).toBe(true);
      }
    }
    expect(read).toBeGreaterThan(0);
  });

  // Review round 10 (new:amount-guard-misses-currency-forms): round 9's guard did not read « 161,51 US $ », « 161,51
  // usd », « 161,51 Dollars », « 161,51 Euros », « 161,51 Eur » or « 161,51 USD$ », took « 161,51USD » and « 161,51€ »
  // (money() prints a space before the unit), read « 1 61,51 € » from « 61,51 », and no guard read a quote without
  // inner spaces.
  it("pins the currency forms of review round 10", () => {
    expect(quotes("«161,51 $US au lieu de 53,84 $US» et « 40 euros »")).toEqual(["161,51 $US au lieu de 53,84 $US", "40 euros"]);
    expect(["EUR", "USD", "CHF", "TOP"].every((c) => iso.has(c))).toBe(true);
    for (const q of [
      "161,51 USD au lieu de 53,84 USD",
      "161,51\u00a0USD", // the card's own no-break space
      "1\u202f234,56\u00a0€", // money()'s grouping
      "1 200,00 €",
      "est fixé à 40 euros",
      "2,5 ans", // words, not a currency
      "le 26 est",
      "2027 non",
      "M3b-1 au 31/12/2026",
      "/MOTIF TOP0123456789AB", // a reference (TOP is an ISO 4217 code)
      "TVA 20 %", // three capitals before a figure, not an ISO 4217 code
    ]) {
      expect(asPrinted(q), q).toBe(true);
    }
    for (const q of [
      "161,51 US $", // D1
      "161,51 $ US",
      "161,51 usd", // D2
      "161,51 Usd",
      "161,51 Dollars", // D3
      "161,51USD", // D4
      "161,51 dollar", // D5
      "161,51 Euros", // D6
      "161,51€", // D12
      "161,51 USD$", // D13
      "161,51 Eur", // D14
      "1 61,51 €", // D15
      "1 61,51 USD",
      "161,51 euro", // X7
      "40 euro",
      "40 Euros",
      "40euros",
      "161,51 £",
      "161,51 €$",
      "161,51 ABC", // three capitals, not an ISO 4217 code
      "USD 161,51",
      "eur 161,51",
      "£161,51",
      "USD161,51",
      "$ US 161,51",
      "161,51 USDollars",
    ]) {
      expect(asPrinted(q), q).toBe(false);
    }
  });

  // Review round 11 (new:quote-reader-stops-at-nested-close, new:amount-guard-plus-sign-us-dollars-unpinned): phrases
  // the block's readers take and phrases they refuse; a row's comment names what it pins. Review round 12
  // (new:us-dollar-alternative-not-equivalent, new:reader-tables-claim-more-than-pinned) added the rows its mutants
  // passed. The rows pin what they name, not every change one could make to a pattern or to the code around it (round
  // 13 below).
  it("reads a text's quotes, outer and inner, from balanced guillemets only (review rounds 11 and 12)", () => {
    expect(quotes("« a »")).toEqual(["a"]); // the spaces at either end dropped
    expect(quotes("«a»")).toEqual(["a"]); // none
    expect(quotes("«\n a »")).toEqual(["a"]); // a line break and a space (round 13: X17)
    expect(quotes('\u201ca\u201d \u2039b\u203a "c" « d »')).toEqual(["d"]); // no other quotation mark opens a quote
    expect(quotes("« a » et « b »")).toEqual(["a", "b"]);
    expect(quotes("« a « b » c »")).toEqual(["a « b » c", "b"]); // an outer quote whole, then its inner one (N1)
    expect(quotes("« « a » b « c » »")).toEqual(["« a » b « c »", "a", "c"]);
    expect(quotes("« a « b « c « d » » » »")).toEqual(["a « b « c « d » » »", "b « c « d » »", "c « d »", "d"]); // four deep
    expect(quotes("sans guillemets")).toEqual([]);
    for (const text of ["a »", "« a", "« a « b »", "« a » »"]) expect(() => quotes(text), text).toThrow();
    // N1, N1b (planted in PROGRESS by the round-10 verifier): the outer quote is read past its inner one
    expect(quotes("« le texte « 40 euros » puis 161,51 $US »").map(asPrinted)).toEqual([false, true]);
    expect(figures("« la note « retenu » : 161,51 $US au lieu de 53,84 $US »")).toEqual([
      "la note « retenu » : 161,51 $US au lieu de 53,84 $US",
    ]);
    // `figures`: whitespace runs read as one space; « au lieu de » whole, in lower case
    expect(figures("« 1,00 € au\n    lieu de 2,00 € » et « au lieu d'une date »")).toEqual(["1,00 € au lieu de 2,00 €"]);
    expect(figures("« Au lieu de 1,00 € »")).toEqual([]);
  });

  it("finds these quotes whole in a text, and not those that cut a number (review rounds 11 and 12)", () => {
    const usd = flat(noteText({ code: "payment_booking_date", date: "2026-06-30", detail: "1:16151:5384:USD:1" }, new Map()));
    for (const [s, q, whole] of [
      ["solde −12,00 € au 30/06/2026", "−12,00 € au 30/06/2026", true], // the sign « − »
      ["solde −12,00 € au 30/06/2026", "12,00 € au 30/06/2026", false], // that sign dropped
      ["1\u202f234,56\u00a0€", "1\u202f234,56\u00a0€", true], // a no-break space between digits
      ["1\u202f234,56\u00a0€", "234,56\u00a0€", false], // cut at that space
      ["1\u00a0234 €", "234 €", false], // cut at the other no-break space (X16)
      ["taux 8.25 %", "8.25 %", true], // a point between digits
      ["taux 8.25 %", "25 %", false], // cut at that point
      [usd, "2026 serait plus élevé", false], // a number's last part, after its second slash
      [usd, "26 serait plus élevé", false], // the last two digits of that part
      [usd, "6 serait plus élevé", false], // its last digit
      ["1 234 567,00 €", "00 €", false], // the cents, after a third separator
      ["5 000,005 €", "5 000,00", false], // a decimal cut after « ,00 »
      ["réf. 12345", "45", false], // a run of more than three digits
      ["01/06/2026, 15/06/2026", "15/06/2026", true], // two separators in a row end a number
      ["+161,51 USD", "161,51 USD", true], // « + » is no part of a number here
      ["--161,51 USD", "-161,51 USD", true], // one sign at most
      ["161,51 USD et 61,51 USD", "61,51 USD", true], // the quote whole at a later place
      ["61,51 USD et 161,51 USD", "61,51 USD", true], // the quote whole at the first place, cut at the last (X1)
      ["\u06631 €", "1 €", true], // a digit that is not ASCII is no part of a number
      ["161,51 USD", "", true], // an empty quote
      ["11 € 1 € 1", "1 € 1", true], // at a later place that overlaps the first
      ["161,51 USD", "53,84 USD", false], // not in the text
      ["au 30/06/2026, à vérifier", ", à vérifier", true], // a number ending where the quote starts
      [usd, "question ouverte OQ", true], // a number starting where the quote ends
      [usd, "le montant réclamé au 30/06/2026", true], // a number ending where the quote ends
      ["161,51 USD", "161,51", true], // a number starting where the quote starts
    ] as const) {
      expect(saysWhole(s, q), q).toBe(whole);
    }
    // no other character is a sign, or a separator between digits (« - » starts the next number)
    for (const c of ["x", ";", "'", ".", ","]) expect(saysWhole(`n${c}34 €`, "34 €"), `n${c}34`).toBe(true);
    for (const c of ["x", ";", "'"]) expect(saysWhole(`12${c}34 €`, "34 €"), `12${c}34`).toBe(true);
    expect(saysWhole("12-34 €", "-34 €")).toBe(true);
  });

  it("takes these phrases as printed and refuses those (review rounds 11 and 12)", () => {
    for (const [q, ok] of [
      ["161,51 USD", true], // an ISO 4217 code in capitals, after one space
      ["161,51 USD au lieu de 53,84 USD", true], // the first word a currency: the next one not read (« au »)
      ["161,51 € TTC", true], // the first word a currency, the next one three capitals
      ["2,5 ans puis", true], // neither word a currency: not an amount
      ["-12,00 €", true], // the sign « - »
      ["−5 000,00 €", true], // the sign « − » and a group
      ["100 euros", true], // whole euros, three digits
      ["1 200 euros", true], // whole euros and a group
      ["(161,51 USD)", true], // a parenthesis on either side
      ["1 234 567 890,00 €", true], // three groups
      ["1 000 000 000 euros", true], // whole euros, three groups
      ["1,00, 2,00 €", true], // two separators in a row end a figure
      ["--161,51 USD", true], // one sign at most
      ["161,51 en US $", true], // the third word not read (refused with « US $ » as one word: A11)
      ["161,51 ÉTÉ", true], // three capitals that are not ASCII letters
      ["les 2 eurodéputés", true], // « euro » inside a word, not at its end
      ["161,51 ABCD", true], // four capitals: not a currency
      ["161,51 Abc", true], // three letters, neither capitals nor an ISO 4217 code
      ["1,00 \u0131DR", true], // a letter that is not ASCII, whose capital would make an ISO 4217 code (IDR)
      ["+161,51 USD", false], // the sign « + » (N2)
      ["±161,51 USD", false], // the sign « ± »
      ["161,51 US dollars", false], // a currency in the next word (N4)
      ["161,51 en $", false], // a currency sign in the next word
      ["161,51 en €", false], // one that would be printed right after the figure
      ["40 en euros", false], // and whole euros
      ["161,51 ¥", false], // a currency sign other than « $ », « € » and « £ »
      ["161,51 EUR0x", false], // a digit ends the word
      ["161,51 en ABC", false], // three capitals in the next word
      ["161,51 US $", false], // « US », then « $ » in the next word (D1)
      ["1200 euros", false], // whole euros without their group space (M13)
      ["1 20 euros", false], // a group of two
      ["1 2000 euros", false], // a group of four
      ["1.000 euros", false], // a point before a group
      ["40,00 euros", false], // « euros » with cents
      ["−40 euros", false], // whole euros with a sign
      ["1 2000,00 €", false], // a group of four
      ["0161,51 €", false], // four digits before the comma
      ["1.000 000,00 €", false], // a point before a group, with a space before the next
      ["161.51 €", false], // a point before the cents
      ["1,00 €, 2,00 €, 3 €", false], // the last of three amounts read
      ["161,51 $US puis 53,84 USD", false], // the first of two amounts read (round 13: W25)
      ["1 €, 2,00 €, 3,00 €", false], // the first of three (W44)
      ["161,51 en usd", false], // an ISO 4217 code in lower case in the next word (X6)
      ["161,51 GBP", true], // another ISO 4217 code (X2)
      ["161,51 gbp", false], // the same in lower case
      ["5 000,00 USD", true], // a group before an ISO 4217 code (X13)
      ["-5 000,00 €", true], // a sign and a group (X11)
      ["\u0663 $", true], // a digit that is not ASCII is no figure
      ["1.61,51 €", false], // a point inside the figure
      ["1/61,51 €", false], // a slash inside the figure
      ["161,515 USD", false], // three decimals
      ["161,51\n  $US", false], // a line break and an indent read as one space
      ["161,51 ABC", false], // three capitals that are not an ISO 4217 code
    ] as const) {
      expect(asPrinted(q), q).toBe(ok);
    }
    for (const [q, ok] of [
      ["USD +161,51", false], // a currency, then a figure with « + » (N3)
      ["USD ±161,51", false], // with « ± »
      ["€ −161,51", false], // with « − » (M14)
      ["USD -161,51", false], // with « - »
      ["USD 5", false], // a figure of one digit, no sign
      ["US $ 161,51", false], // « US », then a currency sign
      ["A$ US 161,51", false], // « $ US » after a currency sign
      ["USD\n 161,51", false], // a line break and an indent read as one space
      ["USD 161,51x", false], // a letter after the figure, not after its « 161 »
      ["TOP 2026/12AB", false], // a letter after the figure, not after its « 2026 »
      ["OQ 62, USD 161,51", false], // a currency before the second figure, not before the first (round 13: W15)
      ["USD 161,51, OQ 62", false], // before the first, not before the last (W41)
      ["dollars 161,51", false], // « dollars » before a figure (X9)
      ["euros 40", false], // « euros »
      ["STOP 12", true], // a word holding an ISO code is not one
      ["éUSD 5", true], // nor one that starts with a letter that is not ASCII (X3)
      ["TOP 12é", true], // such a letter after the figure (X4)
      ["TOP 12\u0663", false], // a digit that is not ASCII there
      ["/MOTIF TOP0123456789AB", true], // a letter after the figure
      ["TVA 20 %", true], // three capitals that are not an ISO 4217 code
    ] as const) {
      expect(asPrinted(q), q).toBe(ok);
    }
    // no other character is a sign, a separator between digits, a part of a word or the space before the next word
    for (const c of ["x", ";", "'", ".", ","]) expect(asPrinted(`n${c}161,51 USD`), `n${c}161,51`).toBe(true);
    for (const c of ["x", ";", "'", "-"]) expect(asPrinted(`1${c}61,51 USD`), `1${c}61,51`).toBe(true);
    for (const c of ["-", ".", ",", ";", "'"]) expect(asPrinted(`161,51 en${c}$`), `en${c}$`).toBe(true);
    // what may follow a figure whose currency comes first: anything but a letter or a digit
    for (const c of [" ", ",", ".", ";", "'", "-", ")"]) expect(asPrinted(`USD 12${c} puis`), `USD 12${c}`).toBe(false);
    // « $ US » to the letter: with any of these the word right before the figure is no currency
    for (const u of ["$ S", "$ U", "$ AS", "$ UK", "$ UUS", "$ USS", "$ us", "$-US"]) expect(asPrinted(`${u} 12`), u).toBe(true);
    // « euro » and « dollar » to the letter, at the end of a word, with one « s » or none: a word with a letter dropped,
    // changed or (but for the first) doubled, or with « ss » or « x » at the end, is no currency
    for (const word of ["euro", "dollar"]) {
      for (const end of ["", "s"]) expect(asPrinted(`1,00 x${word}${end}`), `${word}${end}`).toBe(false);
      const near = [`${word}ss`, `${word}x`];
      for (let i = 0; i < word.length; i += 1)
        for (const c of ["", "x", ...(i > 0 ? [word[i].repeat(2)] : [])]) near.push(`${word.slice(0, i)}${c}${word.slice(i + 1)}s`);
      for (const other of near) expect(asPrinted(`1,00 x${other}`), other).toBe(true);
    }
  });

  it("checks the word after a figure's cents as round 8 does: these pass, those fail (review rounds 11 and 12)", () => {
    for (const [q, ok] of [
      ["161,51 USD au lieu de 53,84 USD", true], // three capitals
      ["1,00 € au lieu de 2,00 €", true], // the euro sign
      ["(1,00 €, au lieu de 2,00 €)", true], // a comma ends the word
      ["(1,00 €) au lieu de 2,00 €", true], // a parenthesis ends the word
      ["1,5 x au lieu de 1,00 €", true], // one decimal: not read
      ["1,00x au lieu de 1,00 €", true], // no space: not read
      ["1,00/an au lieu de 1,00 €", true], // another character for the space: not read
      ["1,000 x au lieu de 1,00 €", true], // three decimals: not read
      ["1,,00 x au lieu de 1,00 €", true], // two commas: not read
      ["1,0a x au lieu de 1,00 €", true], // a letter among the cents: not read
      ["1,00 ) au lieu de 1,00 €", true], // no word: nothing to check
      ["au lieu de ,50 x", true], // no digit before the comma: not read
      ["a,50 x au lieu de 1,00 €", true], // a letter before the comma: not read
      ["10,50 x au lieu de 1,00 €", false], // a zero before the comma
      ["1,00 EUR au lieu de 2,00 €", false], // EUR
      ["-1,00 EUR au lieu de 2,00 €", false], // after a figure with a sign (round 13: X15)
      ["1,00 € au lieu de 2,00 EUR", false], // each word read, not only the first
      ["1,00 usd au lieu de 2,00 €", false], // lower case
      ["1,00 USDX au lieu de 2,00 €", false], // four capitals
      ["1,00 XUSD au lieu de 2,00 €", false], // the same, a code at their end
      ["1,00 US au lieu de 2,00 €", false], // two capitals
      ["1,00 $US au lieu de 2,00 €", false], // a currency sign and two capitals
      ["1,00 au lieu de 2,00 €", false], // a word that is no currency
    ] as const) {
      expect(centsInCurrency(q), q).toBe(ok);
    }
    // only a space, « ) » or « , » ends the word: another character after « € », or for a third capital, is part of it
    for (const c of [".", ";", "'", "-", "x", "0"])
      for (const u of ["€", "US"]) expect(centsInCurrency(`1,00 ${u}${c} au lieu de 2,00 €`), `${u}${c}`).toBe(false);
  });

  // Review round 13 (new:guard-tables-logic-mutants-unpinned): round 12 changed one thing at a time in the patterns
  // only, so a change to the code around them passed the rows above: one match read out of several, a kind of figure or
  // of word left out. The four tests below take each figure with each word, each two words, each place of a list and
  // each part of a text; the verdict expected comes from the list a figure or a word stands in, or from numbers marked
  // by hand, not from the readers.
  const cents = ["1,00", "40,00", "161,51", "5 000,00", "1 234 567,00"].flatMap((f) => [f, `-${f}`, `−${f}`]);
  const whole = ["1", "40", "100", "1 200", "1 000 000"];
  const neither = ["+1,00", "±161,51", "+40", "-40", "−1 200", "1200", "1200,00", "1,5", "1,005", "8.25", "1/2", "1 20"];
  const printedWords = ["€", "USD", "CHF", "GBP", "TOP"]; // after cents; « euros » after a whole figure
  const refusedWords = [
    ...["EUR", "usd", "Eur", "gBp", "$", "£", "¥", "$US", "US$", "$ US", "€€", "mUS$", "US$TTC"],
    ...["euro", "Euros", "euroS", "éeuros", "dollar", "dOllar", "dollars", "DOLLARS"],
  ];
  const capitals = ["ABC", "TVA", "TTC", "HTT", "DPS"]; // three capitals, no ISO 4217 code: a currency after a figure only
  const currencies = [...printedWords, "euros", ...refusedWords, ...capitals];
  const plainWords = ["x", "é", "US", "ans", "été", "ÉTÉ", "Abc", "kWh", "ABCD", "USDX", "éUSD", "eurox", "USDUSD", "eurodéputés"];
  const isoCodes = Intl.supportedValuesOf("currency");
  const places = 6;
  const listed = (at: number, one: string, other: string) =>
    Array.from({ length: places }, (_, i) => (i === at ? one : other)).join(", ");
  it("gives each of these figures its verdict with each of these words (review round 13)", () => {
    for (const figure of [...cents, ...whole, ...neither])
      for (const word of [...currencies, ...plainWords, "%"]) {
        const read = currencies.includes(word);
        const ok = (cents.includes(figure) && printedWords.includes(word)) || (whole.includes(figure) && word === "euros");
        for (const space of [" ", "\u00a0", "\u202f", "\n  "])
          expect(asPrinted(`(${figure}${space}${word})`), `${figure} ${word}`).toBe(!read || ok);
        expect(asPrinted(`${figure}${word}`), `${figure}${word}`).toBe(!read);
        expect(asPrinted(`${figure} en ${word}`), `${figure} en ${word}`).toBe(!read);
        for (const space of ["", " ", "\u00a0"])
          expect(asPrinted(`${word}${space}${figure}.`), `${word} ${figure}`).toBe(!read || capitals.includes(word));
      }
    // two words after a figure: the first alone if it is a currency, else the second
    for (const first of [...currencies, ...plainWords])
      for (const second of [...currencies, ...plainWords]) {
        const ok = currencies.includes(first) ? printedWords.includes(first) : !currencies.includes(second);
        expect(asPrinted(`1,00 ${first} ${second}`), `1,00 ${first} ${second}`).toBe(ok);
      }
    // every ISO 4217 code of the runtime's list
    for (const code of isoCodes) {
      expect(asPrinted(`1,00 ${code}`), code).toBe(code !== "EUR");
      expect(asPrinted(`1,00 € ${code}`), `€ ${code}`).toBe(true);
      const lower = code.toLowerCase();
      for (const q of [`1 ${code}`, `1,00${code}`, `${code} 1`, `1,00 ${lower}`, `1,00 en ${lower}`, `${lower} 1`]) expect(asPrinted(q), q).toBe(false);
    }
  });

  it("refuses an amount at each place of a list, and checks each word after cents (review round 13)", () => {
    expect(asPrinted(listed(-1, "", "1,00 €"))).toBe(true);
    for (let at = 0; at < places; at += 1)
      for (const refused of ["1 €", "1,00 $US", "1,00 en usd", "USD 1,00", "dollars 1", "euros 40"])
        expect(asPrinted(listed(at, refused, "1,00 €")), listed(at, refused, "1,00 €")).toBe(false);
    // a currency before a figure is read at each place, whatever words stand before the other figures
    expect(asPrinted(listed(-1, "", "OQ 1"))).toBe(true);
    for (let at = 0; at < places; at += 1) expect(asPrinted(listed(at, "USD 1,00", "OQ 1")), `place ${at}`).toBe(false);
    // round 8's check: « € », or three capitals other than EUR, whatever the figure's sign and groups, at each place
    for (const word of [...currencies, ...plainWords, "%", ...isoCodes, ...isoCodes.map((c) => c.toLowerCase())]) {
      const ok = word === "€" || (word !== "EUR" && [...printedWords, ...capitals, ...isoCodes].includes(word));
      for (const figure of cents) expect(centsInCurrency(`(${figure} ${word})`), `${figure} ${word}`).toBe(ok);
      for (let at = 0; at < places; at += 1) expect(centsInCurrency(listed(at, `1,00 ${word}`, "1,00 €")), `${word}, place ${at}`).toBe(ok);
    }
  });

  it("finds a quote only where it starts and ends outside every number (review round 13)", () => {
    // A text's numbers stand here between « [ » and « ] », marked by hand. Each part of each text is a quote: a text says
    // it whole where it holds it and neither end of it lies inside a number.
    const texts = [
      "[3] soldes : [−12,00] € au [30/06/2026], [161,51] USD au lieu de [53,84] USD (OQ[-62])",
      "[1\u202f234,56]\u00a0€, [-5\u00a0000,00] $US ; [8.25] %, [1 200] dollars, [1/2] £ : [7]. [12][-34]",
      "n° [1\t2\n3], a[4]b[5] EUR CHF GBP JPY usd Eur uSD euros dollar [1,234 5], [1,00] --[-3]--",
    ].map((marked) => {
      const parts = marked.split(/[[\]]/);
      const inside = new Set<number>();
      let from = 0;
      parts.forEach((part, i) => {
        for (let k = 1; i % 2 === 1 && k < part.length; k += 1) inside.add(from + k);
        from += part.length;
      });
      const text = parts.join("");
      const all = new Set<string>();
      const whole = new Set<string>();
      for (let a = 0; a < text.length; a += 1)
        for (let b = a + 1; b <= text.length; b += 1) {
          all.add(text.slice(a, b));
          if (!inside.has(a) && !inside.has(b)) whole.add(text.slice(a, b));
        }
      return { text, all, whole };
    });
    const every = new Set(texts.flatMap(({ all }) => [...all]));
    for (const { text, whole } of texts) expect([...every].filter((q) => saysWhole(text, q) !== whole.has(q)), text).toEqual([]);
  });

  it("finds a quote whole at each place, and each quote of a text (review round 13)", () => {
    expect(saysWhole(listed(-1, "", "161,51 USD"), "61,51 USD")).toBe(false);
    for (let at = 0; at < places; at += 1)
      expect(saysWhole(listed(at, "61,51 USD", "161,51 USD"), "61,51 USD"), `place ${at}`).toBe(true);
    // each separator between digits; a quote cut at its first or its last number
    for (const c of [" ", "\t", "\n", "\u00a0", "\u202f", ",", ".", "/"]) {
      expect(saysWhole(`1${c}234 €`, "234 €"), `1${c}234`).toBe(false);
      expect(saysWhole(`1${c}234 €`, `1${c}234 €`), `1${c}234`).toBe(true);
    }
    // a list as the quote: whole, cut in its first number, cut in its last
    const all = listed(-1, "", "12 €");
    expect([all, all.slice(1), all.slice(0, -3)].map((q) => saysWhole(all, q))).toEqual([true, false, false]);
    // the errors name the guillemet, with the 60 characters before it or from it
    const digits = "0123456789".repeat(9);
    for (const [text, message] of [
      ["a »", "a » with no quote open: a »"],
      [`${digits}»${digits}`, `a » with no quote open: ${digits.slice(-60)}»`],
      [`${digits}«${digits}«`, `a « never closed: «${digits.slice(0, 60)}`],
    ])
      expect(() => quotes(text), text).toThrow(new Error(message));
    // each whitespace dropped at a quote's two ends; the quotes in order, and `figures` those with « au lieu de »
    for (const c of ["\n", "\t", "\u00a0", "\u202f", "\n    "]) expect(quotes(`«${c}a b${c}»`)).toEqual(["a b"]);
    const notes = cents.map((figure) => `${figure} € au lieu de ${figure} €`).map(flat);
    const others = [...cents, ...whole, "au lieu", "x"].map(flat);
    const text = [...others, ...notes, ...others, ...notes, ...others].map((q) => `« ${q} »`).join(" ");
    expect(quotes(text)).toEqual([...others, ...notes, ...others, ...notes, ...others]);
    expect(figures(text)).toEqual([...notes, ...notes]);
    expect(figures(notes.map((q) => `« ${q} »`).join(" "))).toEqual(notes);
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
    // never « non enregistrée » for what is recorded (B6); a term the contract terms lack is said so (`term_missing`)
    for (const r of rows.filter((x) => !x.notes.some((n) => n.code === "term_missing")))
      expect(JSON.stringify(rendered(r.case)), r.case).not.toMatch(/non enregistrée/);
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
    expect(page).toContain("cardLines(s, refs, cur)");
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

  // review round 6 (new:claim-policy-chain-scope-mutants-survive): the form's sentence for each case of
  // claim-policy-chain.fixture.json (« Conditions » above holds its chain and its counted days to the loader's): the rows
  // of every scope, as public.account_calc_card gives them, a waiver from origin whatever its day.
  type ChainCase = { case: string; servicing_start: string; receipt: string; rows: Partial<ClaimPolicyVersion>[] };
  const CHAIN_CASES = chainCases as unknown as ChainCase[];
  const chainPack = (c: ChainCase): FormPack => ({
    ...formPack(NOTICE_CASES[0]),
    servicing_start: c.servicing_start,
    claim_policy: c.rows.map(
      (r) => ({ pre_cutoff: "from_servicing_start", waiver_scope: null, mandate_clause_ref: "art. 4.2", ...r }) as ClaimPolicyVersion,
    ),
    seller_included: [],
  });

  it("words a consumer's notice from the versions the loader chooses, scope by scope (review round 6)", () => {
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
      // M3b-1 follow-up verification, second round: the portfolio's waiver, dated on or after the file's own first day,
      // still lowers the mandate's version before that day (ddbcbf5 dropped it: « à partir du lendemain de la réception »;
      // « comptés du 21/01/2026 au 31/05/2026 ; non réclamés selon le mandat à partir du 01/06/2026 »)
      "portfolio-waiver-after-the-file-s-first-day": `${head} non réclamés selon le mandat du 21/01/2026 au 28/02/2026 ; comptés à partir du 01/03/2026. Recalcul automatique.`,
      "portfolio-waiver-from-the-file-s-first-day": `${head} non comptés du 21/01/2026 au 28/02/2026, avant la date de reprise (le mandat ne les réclame pas avant elle) ; comptés du 01/03/2026 au 31/05/2026 ; non réclamés selon le mandat à partir du 01/06/2026. Recalcul automatique.`,
    };
    expect(CHAIN_CASES.map((c) => c.case).sort()).toEqual(Object.keys(words).sort());
    for (const c of CHAIN_CASES) expect(eventEffect("formal_notice", c.receipt, {}, chainPack(c)), c.case).toBe(words[c.case]);
  });

  // the form on a waiver from origin at each scope, dated before or after the file's own first version (2026-05-01; the
  // portfolio's from 2026-03-01, the mandate's from 2026-01-01, each claiming legal interest): it lowers its scope's
  // earlier versions and the broader ones, whatever its day, never a narrower scope's (design §5.2); and on a version
  // recorded after a scheduled one but dated before it: versions are read by their days, so it cancels nothing
  it("words a consumer's notice from a waiver from origin at each scope, whatever its day", () => {
    const head = "Intérêts au taux légal (C. civ. 1231-6), pour les factures échues avant la réception (question ouverte OQ-102) :";
    const fromNext = "Intérêts au taux légal (C. civ. 1231-6) : à partir du lendemain de la réception, pour les factures échues avant elle (question ouverte OQ-102). Recalcul automatique.";
    const none = "Intérêts au taux légal non réclamés selon le mandat : la mise en demeure est enregistrée, rien n'est calculé.";
    const v = (scope: string, version: number, effective_from: string, claims = true, waiver_scope: string | null = null): ClaimPolicyVersion => ({
      ...POLICY[0],
      scope,
      version,
      effective_from,
      claimed_components: claims ? ["legal_interest"] : [],
      waiver_scope,
    });
    const versions = [v("mandate", 1, "2026-01-01"), v("portfolio", 1, "2026-03-01"), v("account", 1, "2026-05-01")];
    const said = (rows: ClaimPolicyVersion[]) =>
      eventEffect("formal_notice", "2026-01-20", {}, { ...b2c, servicing_start: "2026-01-01", claim_policy: rows });
    const waived = (scope: string, day: string) => said([...versions, v(scope, 2, day, false, "from_origin")]);
    expect(said(versions)).toBe(fromNext);
    for (const day of ["2026-01-01", "2026-05-01", "2026-08-01"]) {
      expect(waived("mandate", day), day).toBe(`${head} non réclamés selon le mandat du 21/01/2026 au 28/02/2026 ; comptés à partir du 01/03/2026. Recalcul automatique.`);
      expect(waived("portfolio", day), day).toBe(`${head} non réclamés selon le mandat du 21/01/2026 au 30/04/2026 ; comptés à partir du 01/05/2026. Recalcul automatique.`);
      expect(waived("account", day), day).toBe(none);
    }
    // version 2 scheduled from 01/09, version 3 recorded after it from 01/07: 2 still takes over on its day
    expect(said([...versions, v("account", 2, "2026-09-01", false), v("account", 3, "2026-07-01")])).toBe(
      `${head} comptés du 21/01/2026 au 31/08/2026 ; non réclamés selon le mandat à partir du 01/09/2026. Recalcul automatique.`,
    );
    // the waiver recorded as version 2 lowers what was recorded before it, not version 3, though dated before version 3
    expect(said([...versions, v("account", 2, "2026-05-01", false, "from_origin"), v("account", 3, "2026-07-01")])).toBe(
      `${head} non réclamés selon le mandat du 21/01/2026 au 30/06/2026 ; comptés à partir du 01/07/2026. Recalcul automatique.`,
    );
  });

  // review round 10 (new:conditions-pre-start-words-not-from-the-version-at-start): « Avant la date de reprise » on the
  // card's « Conditions » (beforeStart, beforeStartWords) states the days before our start as the form counts them
  // (claimRuns, held to the engine by the notice and chain fixtures): a component is listed exactly when the form counts
  // it on the day before our start, a billed one only when the form says « déjà facturés par le cédant » — on every
  // notice case, every chain case and 800 seeded chains (scopes, waivers, the seller's billing, the pack's `pre_cutoff`).
  // Review round 12 (new:before-start-pack-computes-none-hides-the-waiver-that-decided): a component the pack computes,
  // counted before our start without the waivers from origin and not with them, is never left unsaid: the line names a
  // waiver, and, when the waivers removed that component itself, the component and only the clauses of waivers that no
  // longer claim one of those named.
  it("says the days before our start as the form counts them (review rounds 10 and 12)", () => {
    const comps = ["legal_interest", "late_penalty", "b2b_flat_indemnity"];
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
      const waivers = pack.claim_policy.filter((p) => p.waiver_scope === "from_origin");
      // what the days before our start would be without the waivers from origin, and with their components only
      const unwaived = { ...pack, claim_policy: pack.claim_policy.filter((p) => p.waiver_scope !== "from_origin") };
      const componentsOnly = {
        ...pack,
        claim_policy: pack.claim_policy.map((p) => (p.waiver_scope === "from_origin" ? { ...p, pre_cutoff: "from_legal_start" } : p)),
      };
      const removed: string[] = [];
      for (const c of comps) {
        const on = dayBefore.toISOString().slice(0, 10);
        const [run] = claimRuns(c, on, pack);
        const claimedOn = (p: FormPack) => claimRuns(c, on, { ...p, seller_included: [] })[0].why === "claimed";
        if (pack.components.includes(c) && claimedOn(unwaived) && !claimedOn(pack)) {
          expect(words.includes("renonciation"), `${label} ${c}`).toBe(true);
          if (!claimedOn(componentsOnly) && b?.version?.pre_cutoff === "from_legal_start") removed.push(c);
        }
        // review round 11 (new:before-start-line-states-components-the-pack-never-computes): only a component the file's
        // pack computes (56b3c4e listed every component the mandate claims, computed or not)
        const computed = pack.components.includes(c);
        expect(b?.claimed.includes(c), `${label} ${c}`).toBe(run.why === "claimed" && computed);
        if (b?.billed.includes(c)) expect([run.why, computed], `${label} ${c}`).toEqual(["seller_included", true]);
        if (!computed) expect(words.includes(named(c)), `${label} ${c}`).toBe(false);
      }
      expect(words.startsWith(`Avant la date de reprise (${pack.servicing_start.split("-").reverse().join("/")}) : `), label).toBe(true);
      expect(words.includes("depuis leur point de départ légal"), label).toBe((b?.claimed.length ?? 0) > 0);
      expect(b?.waived, label).toEqual((b?.version?.waived ?? []).filter((c) => removed.includes(c)));
      expect([...(b?.waived ?? [])].sort(), label).toEqual([...removed].sort());
      // each component once: counted, billed by the seller or removed by a waiver
      const once = [...(b?.claimed ?? []), ...(b?.billed ?? []), ...(b?.waived ?? [])];
      expect(new Set(once).size, label).toBe(once.length);
      const said = / ; non réclamés depuis l'origine \(renonciation, mandat, ([^)]*)\) : (.*)\.$/.exec(words);
      if (removed.length > 0 && (b?.version?.claimed_components.length ?? 0) > 0) {
        seen.waived += 1;
        expect(said?.[2], label).toBe((b?.waived ?? []).map(named).join(", "));
        // a waiver recorded after the version in its scope reaches it (claimPolicyApplied): cited when it removed one
        for (const w of waivers.filter((x) => x.scope === b?.version?.scope && x.version > b.version.version)) {
          if (removed.some((c) => !w.claimed_components.includes(c))) expect(said?.[1].split(", "), label).toContain(w.mandate_clause_ref);
        }
        for (const ref of said?.[1].split(", ") ?? []) {
          const cited = waivers.filter((w) => w.mandate_clause_ref === ref);
          expect(cited, `${label} ${ref}`).toHaveLength(1);
          expect(removed.some((c) => !cited[0].claimed_components.includes(c)), `${label} ${ref}`).toBe(true);
        }
      } else {
        expect(said, label).toBeNull();
      }
    };
    const seen = { claimed: 0, billed: 0, none: 0, waived: 0 };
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
    for (let n = 0; n < 800; n += 1) {
      // review round 12: every other draw claims more, mostly from the legal start, with more waivers from origin, so
      // that a waiver often removes one component of a version that keeps another
      const lowered = n % 2 === 1;
      const rows: ClaimPolicyVersion[] = [];
      for (const scope of ["mandate", "portfolio", "account"]) {
        const count = rand(4);
        for (let k = 1; k <= count; k += 1) {
          rows.push({
            version: k,
            effective_from: day(rand(200)),
            claimed_components: lowered ? comps.filter(() => rand(4) > 0) : pick(),
            pre_cutoff: lowered && rand(6) > 0 ? "from_legal_start" : pres[rand(2)],
            waiver_scope: rand(lowered && k > 1 ? 2 : 5) === 0 ? "from_origin" : rand(4) === 0 ? "from_date" : null,
            mandate_clause_ref: `art. ${scope} ${k}`,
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
    expect(Math.min(seen.claimed, seen.billed, seen.none, seen.waived)).toBeGreaterThan(10);
  });

  it("says that an invoice pack reads no money pending (LAW-8, founder question 21 b)", () => {
    const words = "Paiements rattachés au dossier mais non encore imputés : ce barème ne les lit pas, ils ne figurent dans aucun montant.";
    expect(unallocatedWords("b2b_invoice.commercial_b2b")).toBe(words);
    expect(unallocatedWords("b2c_invoice.consumer_b2c")).toBe(words);
    // a loan pack reads it, its notes count it (M3b-3)
    expect(unallocatedWords("professional_loan.professional_credit")).toBeNull();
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
  const PRO = "professional_loan.professional_credit";
  const pro: FormPack = {
    code: PRO,
    limitation: LINES[PRO],
    components: COMPONENTS[PRO],
    servicing_start: "2025-08-20",
    claim_policy: [],
    pre_cutoff: null, // this pack declares none (held by worker/tests/test_card_wiring.py)
    seller_included: [],
  };
  const held = `N° PRO-2022-7 : dont capital non échu ${money("1611487", "EUR")} : retenu jusqu'à la déchéance du terme, aucun paiement ne l'impute avant elle.`;

  it("states an acknowledgement's and a court claim's effect from the pack's five years (brief B8)", () => {
    expect(eventEffect("acknowledgement", "2025-11-02", {}, pro)).toContain(
      "Prescription de cinq ans (C. com. L110-4) : interrompue par la reconnaissance du 02/11/2025 si son délai court ce jour-là ; un nouveau délai de cinq ans court alors de cette date (C. civ. 2240, 2231).",
    );
    expect(eventEffect("court_claim_filed", "2025-11-02", {}, pro)).toContain(
      "Prescription de cinq ans (C. com. L110-4) : interrompue par la demande en justice du 02/11/2025 si son délai court ce jour-là, jusqu'à l'extinction de l'instance (C. civ. 2241, 2242).",
    );
  });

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
    // two bank dates, and what else is not known of it (M3b-3, stacked: its dates alone were said, whichever gave the same)
    const dates = "paiement comptabilisé le 20/09/2025, valeur le 21/09/2025";
    expect(rendered("pack-rest-refunded-two-dates").chip).toBe(undetermined(paid, `${dates}, repris par la banque ou remboursé en partie`));
    expect(readingToken("payment_date:2025-09-20:2025-09-21:part")).toBe(`${dates}, repris par la banque ou remboursé en partie`);
    expect(readingToken("payment_date:2025-09-20:2025-09-21:taken_back")).toBe(`${dates}, désimputé`);
    expect(readingToken("payment_date:2025-09-20:2025-09-21:pending")).toBe(`${dates}, en partie non imputé`);
    // on b753c14 « réglé au plus tard le 23/09/2025 »
    expect(rendered("pack-two-loans-valued-after-the-delay-and-returned").chip).toBe(
      undetermined(paid, `paiement comptabilisé le 16/09/2025, valeur le 24/09/2025 ; ${debts}`),
    );
    // on b753c14 « réglé » too; on 92b16be « aucune échéance n'était impayée […] » too, which no history gives: what had
    // come before the notice was short of what it claims
    const interest = rendered("pack-two-loans-interest-only-claim-late-interest-older");
    expect(interest.chip).toContain(`selon la lecture, ${paid} (`);
    expect(JSON.stringify(interest)).not.toContain("aucune échéance");
    expect(JSON.stringify(interest)).not.toContain("a été réglé au plus tard");
    // four payments pending, one moved four times: on b753c14 none was read past three
    expect(rendered("pack-four-pending-counted").chip).toBe("Calcul à jour");
    expect(rendered("pack-payment-moved-four-times").chip).toBe("Calcul à jour");
    expect(READING_TOKENS.filter((token) => token.includes("beyond"))).toEqual(["readings_beyond_budget"]);
  });

  it("says of a payment whose refund came back unpaid that it did, never that the bank took a part of it (on the stack)", () => {
    const undetermined = (on: string, outcome: string, by: string, oqs = "question ouverte OQ-108") =>
      `Bloqué : déchéance du terme du ${on} (N° PRO-2022-7) indéterminée : selon la lecture, ${outcome} (${by}) ; à trancher, rien n'est compté d'elle d'ici là (${oqs})`;
    const paid = "l'arriéré a été réglé ou non dans le délai de la mise en demeure";
    const back = ", dont une partie, remboursée, est revenue impayée";
    expect(rendered("pack-refund-come-back-in-the-delay").chip).toBe(undetermined("30/09/2025", paid, `paiement du 05/09/2025${back}`));
    expect(rendered("pack-refund-come-back-after-the-delay").chip).toBe(undetermined("30/09/2025", paid, `paiement du 20/09/2025${back}`));
    // on 92b16be « réglé au plus tard le 23/09/2025 », then « aucune échéance […] impayée »
    expect(rendered("pack-refund-away-on-the-last-day").chip).toBe(
      undetermined("30/09/2025", paid, "paiement non imputé du 16/09/2025 (rapproché, non imputé)"),
    );
    expect(rendered("pack-refund-come-back-before-our-start").chip).toBe(
      undetermined(
        "05/09/2025",
        "aucune échéance échue au plus tard à la réception de la mise en demeure, le 14/08/2025, n'était impayée à la reprise, le 20/08/2025, ou l'arriéré a été réglé ou non dans son délai",
        `paiement du 12/08/2025${back}`,
        "questions ouvertes OQ-106, OQ-108",
      ),
    );
    // of two bank dates too
    expect(readingToken("payment_date:2025-09-20:2025-09-21:sent_back")).toBe(
      `paiement comptabilisé le 20/09/2025, valeur le 21/09/2025${back}`,
    );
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

  it("says where a loan's figures stop at a rescheduling whose table is to be imported (on the stack)", () => {
    const rescheduled = {
      name: "réaménagement ou rééchelonnement du 20/10/2025",
      action: "(« Importer le tableau d'amortissement », dans « Conditions »)",
    };
    const reason = (code: string, item_id: string | null) =>
      reasonText({ state: "provisional", reason: code, item_id, since: "2025-10-20", detail: "rescheduling" }, new Map([["a", "PRO-A"]]));
    for (const [item, ref] of [[null, ""], ["a", " (PRO-A)"]] as const) {
      expect(reason("schedule_replaced", item)).toBe(
        `${rescheduled.name}${ref} : le tableau d'amortissement qu'il met en place (celui du dernier réaménagement, s'il y en a eu d'autres depuis et avant l'arrêt éventuel du calcul) est à importer ; rien n'est plus calculé du prêt à partir de cette date, sinon l'imputation des paiements sur ce qui était échu la veille : importez ce tableau, dont la première échéance est postérieure à cette date, même s'il l'a été avant l'enregistrement de ce fait ${rescheduled.action}`,
      );
      expect(reason("schedule_same_day_replacement", item)).toBe(
        `${rescheduled.name}${ref}, jour de la première échéance du tableau d'amortissement enregistré : nos données ne disent pas si ce tableau est celui qu'il met en place ou celui qu'il remplace ; rien n'est plus calculé du prêt à partir de cette date, sinon l'imputation des paiements sur ce qui était échu la veille, à vérifier : s'il est celui qu'il remplace, importez celui qu'il met en place ; s'il y a eu d'autres réaménagements depuis et avant l'arrêt éventuel du calcul, importez celui du dernier ${rescheduled.action}`,
      );
    }
    const held = (detail: string) =>
      cardLines(
        { ...summary({ status: "provisional" }), notes: [{ code: "not_yet_due_capital", item_id: "a", component: "principal", date: "2025-10-20", detail }] },
        new Map([["a", "PRO-A"]]),
      ).notes;
    const amount = money("1784369", "EUR");
    expect(held("1784369")).toEqual([`dont capital non échu ${amount} : retenu jusqu'à la déchéance du terme, aucun paiement ne l'impute avant elle.`].map((x) => `PRO-A : ${x}`));
    expect(held("1784369:rescheduling")).toEqual([
      `PRO-A : dont capital non échu la veille du ${rescheduled.name}, ${amount} : retenu, aucun paiement ne l'impute tant que le nouveau tableau d'amortissement est à importer.`,
    ]);
    expect(held("1784369:rescheduling:same_day")).toEqual([
      `PRO-A : dont capital non échu la veille du ${rescheduled.name}, ${amount} : retenu, aucun paiement ne l'impute tant que nos données ne disent pas si le tableau d'amortissement enregistré est celui qu'il met en place, à vérifier.`,
    ]);
    // the fact form asks for the table before the fact is saved; an invoice's file reads no table
    expect(eventEffect("rescheduling", "2025-10-20", {}, pro)).toBe(
      "Le tableau d'amortissement qu'il met en place remplace le précédent à partir de sa date : importez-le une fois ce fait enregistré, même s'il l'a été avant ; s'il y a eu d'autres réaménagements depuis et avant l'arrêt éventuel du calcul, importez le tableau du dernier seulement (« Importer le tableau d'amortissement », dans « Conditions ») ; d'ici là, rien n'est plus calculé du prêt à partir du 20/10/2025, sinon l'imputation des paiements sur ce qui était échu la veille (calcul provisoire), sauf si le tableau enregistré est celui d'un rééchelonnement postérieur. Un tableau importé dont la première échéance tombe le jour même du réaménagement peut être le sien comme celui qu'il remplace, nos données ne le disent pas : le calcul reste provisoire à partir de ce jour, à vérifier. Une fois ce tableau importé, une déchéance du terme antérieure à ce jour, ou reposant sur une mise en demeure reçue au plus tard ce jour-là, n'est pas comptée, à vérifier. Si le calcul du dossier s'arrête ce jour-là ou avant, à un jugement par exemple, n'importez pas ce tableau : le calcul perdrait ce que le tableau précédent y compte. Recalcul automatique.",
    );
    expect(eventEffect("rescheduling", "2025-10-20", {}, b2b)).toBe("Recalcul automatique.");
  });

  it("reads the table a rescheduling replaced from the file's facts, as the engine does (on the stack)", () => {
    // the rows of worker/tests/test_professional_loan_rescheduled.py: a table due first on 2026-02-20, put in place on
    // 2025-10-20 by a rescheduling recorded before it was imported
    const table = { recorded_at: "2026-01-20T12:00:00.5+00:00", lines: [{ due_date: "2026-02-20" }, { due_date: "2026-08-20" }] };
    const before = "2026-01-20T12:00:00+00:00";
    const after = "2026-01-20T12:00:00.500001+00:00";
    const fact = (event_date: string, recorded_at: string, over: Partial<FactEvent> = {}) => ({
      id: event_date,
      kind: "rescheduling",
      event_date,
      details: {},
      source: "ops",
      voided: null,
      recorded_at,
      ...over,
    });
    const put = fact("2025-10-20", before);
    const on = (events: (typeof put)[]) => tableReplacedOn(events, table)?.day ?? null;
    for (const [day, recorded, replaced] of [
      ["2025-09-01", after, null],
      ["2025-10-20", after, "2025-10-20"],
      ["2026-02-19", after, "2026-02-19"],
      ["2026-02-19", table.recorded_at, "2026-02-19"],
      ["2026-02-19", before, null],
      ["2026-02-20", after, "2026-02-20"],
      ["2026-02-20", before, null],
      ["2026-02-21", before, "2026-02-21"],
      ["2026-02-21", after, "2026-02-21"],
    ] as const) {
      for (const events of [[put, fact(day, recorded)], [fact(day, recorded), put]]) {
        expect(on(events), `${day} ${recorded}`).toBe(replaced);
      }
    }
    // whichever table it is, the next one replaced it (fix round 5: null on 8a3d0ae)
    expect(on([put, fact("2026-02-20", before), fact("2026-03-01", after)])).toBe("2026-03-01");
    expect(on([put, fact("2026-02-20", before), fact("2026-02-19", after)])).toBe("2026-02-19");
    expect(on([put, fact("2026-02-01", after), fact("2026-01-15", after)])).toBe("2026-01-15");
    expect(on([fact("2025-12-01", before), put, fact("2025-11-01", after)])).toBe(null);
    expect(on([fact("2026-01-15", after)])).toBe("2026-01-15");
    expect(on([])).toBe(null);
    for (const over of [{ source: "tape" }, { voided: { reason: "erreur" } }, { kind: "acknowledgement" }]) {
      expect(on([put, fact("2026-01-15", after, over)])).toBe(null);
    }
  });

  it("never says « rien n'était dû » nor « réglé » of a notice received before the recorded table (on the stack)", () => {
    const table =
      "au plus tard le jour du réaménagement ou rééchelonnement du 20/10/2025 : le tableau d'amortissement enregistré peut n'être en vigueur que depuis ce jour, et nos données ne disent pas quelles échéances étaient alors impayées";
    expect(accelerationCause("notice_before_table:2025-09-15:2025-10-20")).toBe(
      `la mise en demeure rattachée a été reçue le 15/09/2025, ${table} : déchéance non retenue, à vérifier (question ouverte OQ-108) ; pour en prononcer une sur ce tableau, notifiez d'abord une mise en demeure reçue après ce jour.`,
    );
    expect(
      cardLines(
        { ...summary({}), notes: [{ code: "acceleration_before_table", item_id: "a", component: null, date: "2025-09-30", detail: "2025-10-20" }] },
        new Map([["a", "PRO-A"]]),
      ).notes,
    ).toEqual([
      "PRO-A : déchéance du terme du 30/09/2025, antérieure au réaménagement ou rééchelonnement du 20/10/2025 : non comptée, elle portait sur le tableau d'amortissement en vigueur avant lui ; le tableau enregistré peut n'être en vigueur que depuis ce jour, et nos données ne disent pas quelles échéances étaient alors impayées ; à vérifier (question ouverte OQ-108).",
    ]);
    expect(readingToken("notice_before_table:2025-09-15:2025-10-20")).toBe(`mise en demeure reçue le 15/09/2025, ${table}`);
    const other = reasonText(
      {
        state: "blocked",
        reason: "acceleration_undetermined",
        item_id: "a",
        since: "2026-01-05",
        detail: "notice_before_table:2025-10-06:2025-10-20,other_notice:2025-10-06:2025-12-22",
      },
      new Map([["a", "PRO-A"]]),
    );
    expect(other).toBe(
      `déchéance du terme du 05/01/2026 (PRO-A) indéterminée : la mise en demeure sur laquelle elle repose est restée sans effet, mais une autre mise en demeure de ce prêt, reçue le 06/10/2025, laissait jusqu'au 22/12/2025 pour régulariser : si l'arriéré qu'elle réclamait a été réglé dans ce délai, la déchéance n'est pas retenue (choix par défaut, à vérifier : question ouverte OQ-106) ; cette autre mise en demeure a été reçue ${table} ; à trancher, rien n'est compté de la déchéance d'ici là`,
    );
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
  const PRE = "consumer_instalment_loan.consumer_credit_pre_ccd2";
  const consumer: FormPack = {
    code: PRE,
    limitation: LINES[PRE],
    components: COMPONENTS[PRE],
    servicing_start: "2025-08-20",
    claim_policy: [],
    pre_cutoff: null, // the two packs declare none (held by worker/tests/test_card_wiring.py)
    seller_included: [],
  };
  const NOT_ASSESSED =
    "N° L-2023-001 : déchéance du terme retenue après une mise en demeure laissant 15 jours pour régulariser : le calcul n'apprécie pas si ce délai est raisonnable (Cass. 1re civ. 29 mai 2024), à vérifier (question ouverte OQ-61).";
  /** A rescheduling's effect on a consumer loan (review rounds 1, 4, 5, 6 and 7). */
  const RESCHEDULING_EFFECT =
    "Seul le premier réaménagement ou rééchelonnement conclu entre les intéressés, avant toute déchéance du terme, reporte le point de départ de la forclusion (C. conso R312-35) au premier incident non régularisé qui le suit, si elle n'est pas déjà acquise (questions ouvertes OQ-112, OQ-113), lu sur le tableau d'amortissement qu'il met en place : importez ce tableau une fois ce fait enregistré, même s'il l'a été avant ; s'il y a eu d'autres réaménagements depuis et avant l'arrêt éventuel du calcul, importez le tableau du dernier seulement (« Importer le tableau d'amortissement », dans « Conditions »). D'ici là, rien n'est plus calculé du prêt à partir du 20/10/2025, sinon l'imputation des paiements sur ce qui était échu la veille (calcul provisoire), sauf si le tableau enregistré est celui d'un rééchelonnement postérieur, et la date indicative part du premier incident non régularisé que nos données datent avant lui s'il en est un, sinon aucune n'est calculée, à vérifier. Un tableau importé dont la première échéance tombe le jour même de l'avenant peut être le sien comme celui qu'il remplace, nos données ne le disent pas : le calcul reste provisoire à partir de ce jour et aucune date indicative n'est calculée, à vérifier. Quand nos données ne permettent pas d'écarter une forclusion acquise avant le réaménagement (daté au plus tard du jour de la reprise, ou le tableau d'avant n'étant plus lu une fois le sien importé), aucune date indicative n'est calculée, à vérifier. Une fois ce tableau importé, une déchéance du terme antérieure à ce jour, ou reposant sur une mise en demeure reçue au plus tard ce jour-là, n'est pas comptée, à vérifier. Si le calcul du dossier s'arrête ce jour-là ou avant, à un jugement par exemple, n'importez pas ce tableau : le calcul perdrait ce que le tableau précédent y compte. Joignez l'avenant signé. Recalcul automatique.";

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
      "N° L-2023-001 : clause d'indemnité légale enregistrée « non » dans les conditions du contrat : indemnité légale de défaillance (C. conso D312-16) non comptée.",
    ]);
    expect(rendered("pack-clause-absent").notes[1]).toBe(
      "N° L-2023-001 : clause d'indemnité légale non enregistrée dans les conditions du contrat : indemnité légale de défaillance (C. conso D312-16) non comptée.",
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
      "Bloqué : déchéance du terme du 10/12/2025 (N° L-2023-001) non retenue : aucune mise en demeure préalable n'y est rattachée ; corrigez la déchéance et rattachez la mise en demeure restée sans effet (Cass. 1re civ. 3 juin 2015).",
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
      "L-1 : réaménagement ou rééchelonnement du 20/10/2025 : le premier incident non régularisé qui le suit n'est pas daté (aucun tableau d'amortissement n'est lu comme celui qu'il met en place) ; la forclusion indicative (C. conso R312-35) garde le point de départ précédent, à vérifier.",
    );
    expect(say("forclusion_restart_unread", "2025-10-20", "rescheduling:not_recorded:none")).toBe(
      "L-1 : réaménagement ou rééchelonnement du 20/10/2025 : le premier incident non régularisé qui le suit n'est pas daté (aucun tableau d'amortissement n'est lu comme celui qu'il met en place) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    expect(say("forclusion_restart_unread", "2025-09-20", "surendettement_measures:hors_calcul:kept")).toBe(
      "L-1 : plan ou mesures de surendettement du 20/09/2025 : le premier incident non régularisé qui les suit n'est pas daté (le dossier est hors calcul) ; la forclusion indicative (C. conso R312-35) garde le point de départ précédent, à vérifier.",
    );
    expect(say("forclusion_restart_unread", "2025-09-20", "rescheduling:replaced:kept")).toContain(
      "(le tableau d'amortissement qu'il met en place a été remplacé depuis)",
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
    // on the stack (new:forclusion-reads-a-partly-returned-payment-as-never-paid): the bank took a part back, the note
    // is about that part, never the payment; or all of it, in several times
    expect(say("forclusion_returned_payment", "2025-09-05", "2025-09-20:2025-10-10::part")).toBe(
      "L-1 : échéance du 05/09/2025, sur laquelle s'imputait la part du paiement du 20/09/2025, repris en partie par la banque le 10/10/2025, qui n'est plus imputée sur ce prêt : lue comme jamais réglée par elle (C. conso R312-35 ; CA Paris 26 oct. 2023 ; question ouverte OQ-118), à vérifier.",
    );
    expect(say("forclusion_returned_payment", "2025-08-05", "2025-09-20:2025-10-10:2025-09-05:part")).toBe(
      "L-1 : échéances du 05/08/2025 au 05/09/2025, sur lesquelles s'imputait la part du paiement du 20/09/2025, repris en partie par la banque le 10/10/2025, qui n'est plus imputée sur ce prêt : lues comme jamais réglées par elle (C. conso R312-35 ; CA Paris 26 oct. 2023 ; question ouverte OQ-118), à vérifier.",
    );
    expect(say("forclusion_returned_payment", "2025-08-05", "2025-09-20:2025-10-10:2025-09-05:steps")).toBe(
      "L-1 : échéances du 05/08/2025 au 05/09/2025, sur lesquelles s'imputait le paiement du 20/09/2025, rejeté, repris ou remboursé en plusieurs fois à partir du 10/10/2025 : lues comme jamais réglées par lui (C. conso R312-35 ; CA Paris 26 oct. 2023 ; question ouverte OQ-118), à vérifier.",
    );
    // fix round 2 on the stack (new:part-left-on-a-file-hors-calcul-still-read-as-never-paid): allocated again once the
    // file is hors calcul, on its only debt the part is said as before; among several debts, never « n'est plus imputée
    // sur ce prêt », which the calculation does not know
    expect(say("forclusion_returned_payment", "2025-08-05", "2025-09-20:2025-10-10:2025-09-05:unread")).toBe(
      "L-1 : échéances du 05/08/2025 au 05/09/2025, sur lesquelles s'imputait le paiement du 20/09/2025, repris en partie par la banque le 10/10/2025 (dossier hors calcul : le calcul ne dit pas quelle dette règle ce qu'elle en a laissé) : lues comme jamais réglées par lui (C. conso R312-35 ; CA Paris 26 oct. 2023 ; question ouverte OQ-118), à vérifier.",
    );
    expect(rendered("pack-forclusion-part-left-hors-calcul").notes).toContain(
      "N° L-2023-001 : échéance du 05/09/2025, sur laquelle s'imputait la part du paiement du 20/09/2025, repris en partie par la banque le 10/10/2025, qui n'est plus imputée sur ce prêt : lue comme jamais réglée par elle (C. conso R312-35 ; CA Paris 26 oct. 2023 ; question ouverte OQ-118), à vérifier.",
    );
    // (new:slice-lacks-m3b-3-s-second-fix-round) an acceleration dated before the measures that put the recorded table in
    // place names them, never a rescheduling, nor « aucune échéance n'était impayée »
    const measured = rendered("pack-notice-before-measures-table").notes;
    expect(measured).toContain(
      "N° L-2023-001 : déchéance du terme du 03/10/2025, antérieure au plan ou mesures de surendettement du 20/10/2025 : non comptée, elle portait sur le tableau d'amortissement en vigueur avant eux ; le tableau enregistré peut n'être en vigueur que depuis ce jour, et nos données ne disent pas quelles échéances étaient alors impayées ; à vérifier (question ouverte OQ-108).",
    );
    expect(measured.join()).not.toMatch(/rééchelonnement|aucune échéance n'était impayée|réglé au plus tard/);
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
      `N° L-2023-001 : dont capital non échu la veille du réaménagement ou rééchelonnement du 10/12/2025, ${money("338576", "EUR")} : retenu, aucun paiement ne l'impute tant que le nouveau tableau d'amortissement est à importer.`,
    ]);
    const uncounted = rendered("pack-forclusion-restart-after-uncounted-acceleration");
    expect(uncounted.chip).toContain("déchéance du terme du 10/12/2025 (N° L-2023-001) non retenue");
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
      "N° L-2023-001 : réaménagement ou rééchelonnement du 20/10/2025 : le premier incident non régularisé qui le suit n'est pas daté (aucun tableau d'amortissement n'est lu comme celui qu'il met en place) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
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
      "N° L-2023-001 : réaménagement ou rééchelonnement du 20/09/2025 : le premier incident non régularisé qui le suit n'est pas daté (aucun tableau d'amortissement n'est lu comme celui qu'il met en place) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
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
    // one loan of a file (M3b-3 review round 1, LAW-5), its own contract's date: led by its reference
    const loan = { state: "hors_calcul", reason: "outside_coverage", item_id: "i-2", detail: "contract_date_before:2026-11-20:2026-12-01" };
    expect(reasonText(loan, new Map([["i-2", "N° L-2026-9"]]))).toBe(
      "contrat conclu le 01/12/2026 (N° L-2026-9), hors du champ de ce barème (contrats conclus avant le 20/11/2026) : vérifiez la date du contrat et le régime du dossier",
    );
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
    // loan's figures at a rescheduling whose table is to be imported
    const professional: FormPack = { ...consumer, code: "professional_loan.professional_credit", limitation: [] };
    expect(eventEffect("rescheduling", "2025-10-20", {}, professional)).toBe(
      "Le tableau d'amortissement qu'il met en place remplace le précédent à partir de sa date : importez-le une fois ce fait enregistré, même s'il l'a été avant ; s'il y a eu d'autres réaménagements depuis et avant l'arrêt éventuel du calcul, importez le tableau du dernier seulement (« Importer le tableau d'amortissement », dans « Conditions ») ; d'ici là, rien n'est plus calculé du prêt à partir du 20/10/2025, sinon l'imputation des paiements sur ce qui était échu la veille (calcul provisoire), sauf si le tableau enregistré est celui d'un rééchelonnement postérieur. Un tableau importé dont la première échéance tombe le jour même du réaménagement peut être le sien comme celui qu'il remplace, nos données ne le disent pas : le calcul reste provisoire à partir de ce jour, à vérifier. Une fois ce tableau importé, une déchéance du terme antérieure à ce jour, ou reposant sur une mise en demeure reçue au plus tard ce jour-là, n'est pas comptée, à vérifier. Si le calcul du dossier s'arrête ce jour-là ou avant, à un jugement par exemple, n'importez pas ce tableau : le calcul perdrait ce que le tableau précédent y compte. Recalcul automatique.",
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

  it("stops a loan's figures at a rescheduling whose table is to be imported, and says why no forclusion date is given (review round 5)", () => {
    // new:figures-read-a-replaced-table: provisional, the figures until the rescheduling only, what to import named
    const replaced = rendered("consumer_instalment_loan/pack-schedule-replaced");
    expect(replaced.chip).toBe(
      "Provisoire : réaménagement ou rééchelonnement du 20/10/2025 (N° L-2023-001) : le tableau d'amortissement qu'il met en place (celui du dernier réaménagement, s'il y en a eu d'autres depuis et avant l'arrêt éventuel du calcul) est à importer ; rien n'est plus calculé du prêt à partir de cette date, sinon l'imputation des paiements sur ce qui était échu la veille : importez ce tableau, dont la première échéance est postérieure à cette date, même s'il l'a été avant l'enregistrement de ce fait (« Importer le tableau d'amortissement », dans « Conditions »)",
    );
    expect(replaced.notes).toEqual([
      "N° L-2023-001 : réaménagement ou rééchelonnement du 20/10/2025 : le premier incident non régularisé qui le suit n'est pas daté (aucun tableau d'amortissement n'est lu comme celui qu'il met en place) ; la forclusion indicative (C. conso R312-35) garde le point de départ précédent, à vérifier.",
      `N° L-2023-001 : dont capital non échu la veille du réaménagement ou rééchelonnement du 20/10/2025, ${money("381836", "EUR")} : retenu, aucun paiement ne l'impute tant que le nouveau tableau d'amortissement est à importer.`,
    ]);
    const row = rows.find((x) => x.case === "consumer_instalment_loan/pack-schedule-replaced");
    expect([row?.status, row?.interest_minor, row?.total_minor]).toEqual(["provisional", 4140, 428806]);
    expect(
      reasonText({ state: "provisional", reason: "schedule_replaced", item_id: "L-1", since: "2026-01-15", detail: "surendettement_measures" }, new Map([["L-1", "L-1"]])),
    ).toBe(
      "plan ou mesures de surendettement du 15/01/2026 (L-1) : le tableau d'amortissement qu'ils mettent en place (celui du dernier réaménagement, s'il y en a eu d'autres depuis et avant l'arrêt éventuel du calcul) est à importer ; rien n'est plus calculé du prêt à partir de cette date, sinon l'imputation des paiements sur ce qui était échu la veille : importez ce tableau, dont la première échéance est postérieure à cette date, même s'il l'a été avant l'enregistrement de ce fait (« Importer le tableau d'amortissement », dans « Conditions »)",
    );
    // new:pre-start-restart-keeps-opening-estimate: before our start, the contract more than two years old: no date
    expect(rendered("pack-forclusion-restart-before-start-unread").notes).toEqual([
      "N° L-2023-001 : réaménagement ou rééchelonnement du 20/06/2025 : le premier incident non régularisé avant lui n'est pas daté (il date au plus tard du jour de la reprise, et la première échéance du tableau d'amortissement du contrat, le 05/04/2023, le précède de plus de deux ans : nos données ne disent pas si la forclusion était acquise avant lui) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
      `N° L-2023-001 : dont capital non échu la veille du réaménagement ou rééchelonnement du 20/06/2025, ${money("467071", "EUR")} : retenu, aucun paiement ne l'impute tant que le nouveau tableau d'amortissement est à importer.`,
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
      "Provisoire : réaménagement ou rééchelonnement du 20/09/2025 (N° L-2023-001) : le tableau d'amortissement qu'il met en place (celui du dernier réaménagement, s'il y en a eu d'autres depuis et avant l'arrêt éventuel du calcul) est à importer ; rien n'est plus calculé du prêt à partir de cette date, sinon l'imputation des paiements sur ce qui était échu la veille : importez ce tableau, dont la première échéance est postérieure à cette date, même s'il l'a été avant l'enregistrement de ce fait (« Importer le tableau d'amortissement », dans « Conditions »)",
    );
    expect(paid.notes).toEqual([
      "N° L-2023-001 : réaménagement ou rééchelonnement du 20/09/2025 : le premier incident non régularisé qui le suit n'est pas daté (aucun tableau d'amortissement n'est lu comme celui qu'il met en place) ; la forclusion indicative (C. conso R312-35) garde le point de départ précédent, à vérifier.",
      `N° L-2023-001 : dont capital non échu la veille du réaménagement ou rééchelonnement du 20/09/2025, ${money("403304", "EUR")} : retenu, aucun paiement ne l'impute tant que le nouveau tableau d'amortissement est à importer.`,
    ]);
    const row = rows.find((x) => x.case === "pack-schedule-replaced-payment");
    expect([row?.status, row?.interest_minor, row?.total_minor]).toEqual(["provisional", 0, 403304]);
    // the measures' kind in the held note; an old row's amount alone keeps the earlier words
    expect(
      noteText({ code: "not_yet_due_capital", item_id: null, component: "principal", date: "2026-01-15", detail: "120000:surendettement_measures" }, new Map()),
    ).toBe(
      `dont capital non échu la veille du plan ou mesures de surendettement du 15/01/2026, ${money("120000", "EUR")} : retenu, aucun paiement ne l'impute tant que le nouveau tableau d'amortissement est à importer.`,
    );
    expect(noteText({ code: "not_yet_due_capital", item_id: null, component: "principal", date: "2026-03-10", detail: "120000" }, new Map())).toBe(
      `dont capital non échu ${money("120000", "EUR")} : retenu jusqu'à la déchéance du terme, aucun paiement ne l'impute avant elle.`,
    );
    // review round 7: the table starting on its rescheduling's day is read both ways — provisional, the date conflict
    // named, never « est à importer »
    const sameDay = rendered("pack-forclusion-same-day-table");
    expect(sameDay.chip).toBe(
      "Provisoire : réaménagement ou rééchelonnement du 20/10/2025 (N° L-2024-001), jour de la première échéance du tableau d'amortissement enregistré : nos données ne disent pas si ce tableau est celui qu'il met en place ou celui qu'il remplace ; rien n'est plus calculé du prêt à partir de cette date, sinon l'imputation des paiements sur ce qui était échu la veille, à vérifier : s'il est celui qu'il remplace, importez celui qu'il met en place ; s'il y a eu d'autres réaménagements depuis et avant l'arrêt éventuel du calcul, importez celui du dernier (« Importer le tableau d'amortissement », dans « Conditions »)",
    );
    expect(JSON.stringify(sameDay)).not.toContain("est à importer");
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
      "Provisoire : réaménagement ou rééchelonnement du 05/04/2023 (N° L-2023-001) : le tableau d'amortissement qu'il met en place (celui du dernier réaménagement, s'il y en a eu d'autres depuis et avant l'arrêt éventuel du calcul) est à importer ; rien n'est plus calculé du prêt à partir de cette date, sinon l'imputation des paiements sur ce qui était échu la veille : importez ce tableau, dont la première échéance est postérieure à cette date, même s'il l'a été avant l'enregistrement de ce fait (« Importer le tableau d'amortissement », dans « Conditions »)",
    );
    expect(contract.notes).toEqual([
      "N° L-2023-001 : réaménagement ou rééchelonnement du 05/04/2023 : le premier incident non régularisé qui le suit n'est pas daté (aucun tableau d'amortissement n'est lu comme celui qu'il met en place) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
      `N° L-2023-001 : dont capital non échu la veille du réaménagement ou rééchelonnement du 05/04/2023, ${money("424666", "EUR")} : retenu, aucun paiement ne l'impute tant que le nouveau tableau d'amortissement est à importer.`,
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
      "plan ou mesures de surendettement du 15/01/2026 (L-1), jour de la première échéance du tableau d'amortissement enregistré : nos données ne disent pas si ce tableau est celui qu'ils mettent en place ou celui qu'ils remplacent ; rien n'est plus calculé du prêt à partir de cette date, sinon l'imputation des paiements sur ce qui était échu la veille, à vérifier : s'il est celui qu'ils remplacent, importez celui qu'ils mettent en place ; s'il y a eu d'autres réaménagements depuis et avant l'arrêt éventuel du calcul, importez celui du dernier (« Importer le tableau d'amortissement », dans « Conditions »)",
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
      `N° L-2023-001 : dont capital non échu la veille du réaménagement ou rééchelonnement du 20/06/2025, ${money("467071", "EUR")} : retenu, aucun paiement ne l'impute tant que le nouveau tableau d'amortissement est à importer.`,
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
      "N° L-2023-001 : réaménagement ou rééchelonnement du 20/09/2025 : le premier incident non régularisé n'est pas daté (aucun n'est lu avant lui, et aucun tableau d'amortissement n'est lu comme celui qu'il met en place) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    const say = (date: string, code: string, detail: string) => noteText({ code, item_id: null, date, detail }, new Map());
    expect(say("2025-09-20", "forclusion_incident_unread", "hors_calcul")).toBe(
      "dossier hors calcul depuis le 20/09/2025 : le premier incident non régularisé n'est pas daté (aucun n'est lu avant cette date, et rien n'est lu depuis) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    expect(say("2025-09-20", "forclusion_incident_unread", "servicing_end")).toBe(
      "gestion du dossier terminée le 20/09/2025 : le premier incident non régularisé n'est pas daté (aucun n'est lu avant cette date, et rien n'est lu depuis) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    // a loan whose own contract is outside the pack's span: never « dossier hors calcul »
    expect(say("2025-08-20", "forclusion_incident_unread", "outside_coverage")).toBe(
      "prêt hors du champ de ce barème, non calculé depuis le 20/08/2025 : le premier incident non régularisé n'est pas daté (aucun n'est lu avant cette date, et rien n'est lu depuis) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    expect(say("2025-09-20", "forclusion_start_unread", "rescheduling:outside_coverage")).toBe(
      "réaménagement ou rééchelonnement du 20/09/2025 : le premier incident non régularisé avant lui n'est pas daté (le prêt est hors du champ de ce barème) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    expect(say("2025-09-20", "forclusion_restart_unread", "rescheduling:outside_coverage:none")).toBe(
      "réaménagement ou rééchelonnement du 20/09/2025 : le premier incident non régularisé qui le suit n'est pas daté (le prêt est hors du champ de ce barème) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
    );
    expect(say("2025-09-20", "forclusion_incident_unread", "replaced:surendettement_measures")).toBe(
      "plan ou mesures de surendettement du 20/09/2025 : le premier incident non régularisé n'est pas daté (aucun n'est lu avant eux, et aucun tableau d'amortissement n'est lu comme celui qu'ils mettent en place) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.",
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

  it("says what else than its dates is not known of a payment, on a consumer loan too (on M3b-3's verified head)", () => {
    const undetermined = (by: string) =>
      `Bloqué : déchéance du terme du 03/10/2025 (N° L-2023-001) indéterminée : selon la lecture, l'arriéré a été réglé ou non dans le délai de la mise en demeure (${by}) ; à trancher, rien n'est compté d'elle d'ici là (question ouverte OQ-108)`;
    // both its dates inside the delay: the refunded part decides, not the dates
    const part = rendered("pack-payment-part-refunded-two-dates");
    expect(part.chip).toBe(undetermined("paiement comptabilisé le 20/09/2025, valeur le 21/09/2025, repris par la banque ou remboursé en partie"));
    // refunded in part, the refund come back unpaid: on b4cc8d2 the acceleration was « retenue », D312-16 counted; on
    // 3486aae the card said a part taken back or refunded, when the payment is there whole
    const back = rendered("pack-payment-refund-back-in-the-delay");
    expect(back.chip).toBe(undetermined("paiement du 01/09/2025, dont une partie, remboursée, est revenue impayée"));
    expect([...part.notes, ...back.notes].join()).not.toContain("retenue");
  });

  it("reads an imported table as replaced from the day the engine does (table-replaced.fixture.json; test_card_wiring)", () => {
    const table = { recorded_at: tableReplaced.imported_at, lines: [{ due_date: tableReplaced.first_due_date }] };
    // either kind of fact replaces a table alike: each case, then the same with the two kinds exchanged
    const other: Record<string, string> = { rescheduling: "surendettement_measures", surendettement_measures: "rescheduling" };
    for (const kind of [(k: string) => k, (k: string) => other[k] ?? k]) {
      for (const row of tableReplaced.rows) {
        const events = row.facts.map((x, n) => ({ ...x, kind: kind(x.kind), id: `e-${n}`, details: {}, voided: x.voided ? { reason: "erreur" } : null }));
        const read = (order: typeof events) => {
          const by = tableReplacedOn(order, table);
          return by && [kind(by.kind), by.day];
        };
        // the page lists the facts the last dated first
        expect([read(events), read([...events].reverse())], row.case).toEqual([row.replaced, row.replaced]);
      }
    }
  });

  it("the fact form names the date and the pièce by the kind and the file's pack (UI-9)", () => {
    const form = readFileSync(join(__dirname, "../../app/backoffice/dossiers/[id]/fact-form.tsx"), "utf-8");
    expect(form).toContain("{evidenceLabel(kind, pack)}");
    expect(form).toContain("eventDateLabel(kind, pack)");
    const cards = readFileSync(join(__dirname, "../../app/backoffice/dossiers/[id]/calc-cards.tsx"), "utf-8");
    // a fact row names its kind only: a tape's rescheduling is never « conclu entre les intéressés »
    expect(cards).not.toContain("conclu entre les intéressés");
  });

  it("quotes a text with its cuts written « […] », never a lone ellipsis, in every string of the card (UI-11, LAW-9)", () => {
    const source = readFileSync(join(__dirname, "card.ts"), "utf-8").replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "");
    const quotes = source.match(/«[^»]*»/g) ?? [];
    const cuts = quotes.filter((q) => /(?:\s|\u00ab)…(?=\s|\u00bb|$)/.test(q));
    expect(quotes).toContain("« […] si le contrat l'a prévu […] »");
    expect(cuts).toEqual([]);
    // a UI ellipsis follows a word: no cut
    expect(/(?:\s|\u00ab)…(?=\s|\u00bb|$)/.test("« Choisissez… »")).toBe(false);
  });
});
