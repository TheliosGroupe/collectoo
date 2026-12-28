import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { money } from "@/lib/payments/statements";
import { creditorTermsInWords, type CreditorTerms } from "./accessories";
import {
  EVENT_KINDS,
  NOTE_CODES,
  type ClaimPolicyVersion,
  type Summary,
  claimPolicyApplied,
  claimPolicyChain,
  claimPolicyInForce,
  contractTermsWords,
  eventDateLabel,
  eventDetailsFromForm,
  eventEffect,
  eventKindLabel,
  floorWords,
  headline,
  inForceOn,
  multipleFloorWords,
  noteText,
  packNotice,
  reasonText,
  sellerIncluded,
  statusChip,
  summaryRows,
} from "./card";
import chainCases from "./claim-policy-chain.fixture.json";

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
    const b2b = "b2b_invoice.commercial_b2b";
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
    expect(eventEffect("formal_notice", "2026-03-20", {}, "b2c_invoice.consumer_b2c")).toBe(
      "Intérêts au taux légal : à partir du lendemain de la réception, pour les sommes déjà échues. Recalcul automatique.",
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
      // another pack names no B2B text: its own lines decide (M3b-2 words the effect from them)
      expect(eventEffect(kind, "2026-11-02", {}, "b2c_invoice.consumer_b2c")).toBe(
        "Dates indicatives de prescription et de forclusion : recalculées selon le barème du dossier. Recalcul automatique.",
      );
    }
    expect(eventEffect("acceleration", "2026-11-02", {}, b2b)).toBe(
      "Sans effet sur les pénalités d'une facture (la déchéance du terme vise un prêt). Recalcul automatique.",
    );
    expect(eventEffect("judgment", "2026-03-12", {}, null)).toBe(
      "Aucun barème pour ce type de créance : le fait est enregistré, rien n'est calculé.",
    );
  });

  it("says a judge's delay with a reduced rate or payments on capital first makes the file hors calcul (LM-1)", () => {
    const b2b = "b2b_invoice.commercial_b2b";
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
  // what the card's policy claims on a day of a file taken over on `start` (rules.claims, the seller's billing apart):
  // the version in force that day as it applies; before our start, the one in force at it, when from its legal start
  const claimedDays = (rows: ClaimPolicyVersion[], start: string, component: string) => {
    const versions = claimPolicyApplied(rows);
    return (day: string) => {
      const v = inForceOn(versions, day < start ? start : day);
      return v !== null && v.claimed_components.includes(component) && (day >= start || v.pre_cutoff === "from_legal_start");
    };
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
  ];
  // the page's own text (a card's title)
  const page = readFileSync(join(__dirname, "../../app/backoffice/dossiers/[id]/calc-cards.tsx"), "utf8");
  // Brief C item 3: each quote of these three lines is found whole (`saysWhole`) in one of the texts above, which the
  // card's functions print, or is a card's title (`title="…"` in calc-cards.tsx).
  it.each([
    ["docs/CALCULATION_RULES.md", "| CGV rate (`cgv_rate`) |"],
    ["docs/CALCULATION_RULES.md", "| Payment date (every pack) |"],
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
});
