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
  claimPolicyInForce,
  contractTermsWords,
  eventDateLabel,
  eventDetailsFromForm,
  eventEffect,
  eventKindLabel,
  floorWords,
  headline,
  multipleFloorWords,
  noteText,
  packNotice,
  reasonText,
  statusChip,
  summaryRows,
} from "./card";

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
  // - Its currency, after the figure and one space or none: a word (« $ US », or a run of letters and currency
  //   signs) that is a currency, else the word after it, one space on, if that one is (« US dollars », « US $ »). A
  //   currency: a word holding a currency sign; a word ending in euro, euros, dollar or dollars, in any case; three
  //   ASCII letters in capitals, or forming an ISO 4217 code in any case (the runtime's list,
  //   Intl.supportedValuesOf). A figure with no currency (« 2,5 ans ») is not an amount.
  // - Printed: one space, then a figure with no sign, « - » or « − », one to three digits and groups of three after
  //   single spaces, a comma and two digits, then « € » or an ISO 4217 code in capitals other than EUR; or one to
  //   three digits and groups of three, no sign, then « euros » (D441-5's « 40 euros »). A two-word currency is never
  //   printed. (money() → formatMoneyFr prints no sign or « - »; « − » is taken too, as CALCULATION_RULES quotes the
  //   invoice line « 10 % sur −32,40 € ».)
  // - Before a figure, never: a word (« $ US » wherever it starts, or a run of letters and currency signs) that
  //   holds a currency sign, ends in euro(s) or dollar(s) in any case, or is an ISO 4217 code in any case, then one
  //   space or none, then a figure that no letter or digit follows (« TOP0123456789AB » is a reference, not an
  //   amount). (Round 10 read « US $ » as one word and needed no letter or currency sign before the word; round 11
  //   reads « US $ » as two words, which refuses the same quotes, and drops that condition, so « A$ US 161,51 » is
  //   refused too.)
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

  // Review round 11 (new:quote-reader-stops-at-nested-close, new:amount-guard-plus-sign-us-dollars-unpinned): every
  // branch of the block's readers is pinned by a phrase read one way and a phrase read the other (each row names its
  // branch), so a change to a pattern that changes what it reads fails here.
  it("reads a text's quotes, outer and inner, from balanced guillemets only (review round 11)", () => {
    expect(quotes("« a »")).toEqual(["a"]); // the spaces at either end dropped
    expect(quotes("«a»")).toEqual(["a"]); // none
    expect(quotes("« a » et « b »")).toEqual(["a", "b"]);
    expect(quotes("« a « b » c »")).toEqual(["a « b » c", "b"]); // an outer quote whole, then its inner one (N1)
    expect(quotes("« « a » b « c » »")).toEqual(["« a » b « c »", "a", "c"]);
    expect(quotes("sans guillemets")).toEqual([]);
    for (const text of ["a »", "« a", "« a « b »", "« a » »"]) expect(() => quotes(text), text).toThrow();
    // N1, N1b (planted in PROGRESS by the round-10 verifier): the outer quote is read past its inner one
    expect(quotes("« le texte « 40 euros » puis 161,51 $US »").map(asPrinted)).toEqual([false, true]);
    expect(figures("« la note « retenu » : 161,51 $US au lieu de 53,84 $US »")).toEqual([
      "la note « retenu » : 161,51 $US au lieu de 53,84 $US",
    ]);
    // `figures`: whitespace runs read as one space; « au lieu de » whole
    expect(figures("« 1,00 € au\n  lieu de 2,00 € » et « au lieu d'une date »")).toEqual(["1,00 € au lieu de 2,00 €"]);
  });

  it("finds a quote in a text only where it cuts no number, each branch (review round 11)", () => {
    const usd = flat(noteText({ code: "payment_booking_date", date: "2026-06-30", detail: "1:16151:5384:USD:1" }, new Map()));
    for (const [s, q, whole] of [
      ["solde −12,00 € au 30/06/2026", "−12,00 € au 30/06/2026", true], // the sign « − »
      ["solde −12,00 € au 30/06/2026", "12,00 € au 30/06/2026", false],
      ["1\u202f234,56\u00a0€", "1\u202f234,56\u00a0€", true], // a no-break space between digits
      ["1\u202f234,56\u00a0€", "234,56\u00a0€", false],
      ["taux 8.25 %", "8.25 %", true], // a point between digits
      ["taux 8.25 %", "25 %", false],
      [usd, "2026 serait plus élevé", false], // a number's last part, after its second slash
      ["161,51 USD et 61,51 USD", "61,51 USD", true], // the quote whole at a later place
      ["11 € 1 € 1", "1 € 1", true], // at a later place that overlaps the first
      ["161,51 USD", "53,84 USD", false], // not in the text
      ["au 30/06/2026, à vérifier", ", à vérifier", true], // a number ending where the quote starts
      [usd, "question ouverte OQ", true], // a number starting where the quote ends
      [usd, "le montant réclamé au 30/06/2026", true], // a number ending where the quote ends
      ["161,51 USD", "161,51", true], // a number starting where the quote starts
    ] as const) {
      expect(saysWhole(s, q), q).toBe(whole);
    }
  });

  it("reads an amount, its currency and the printed form, each branch (review round 11)", () => {
    for (const [q, ok] of [
      ["161,51 USD", true], // an ISO 4217 code in capitals, after one space
      ["161,51 USD au lieu de 53,84 USD", true], // the first word a currency: the next one not read
      ["161,51 € TTC", true], // the first word a currency, the next one three capitals
      ["2,5 ans puis", true], // neither word a currency: not an amount
      ["-12,00 €", true], // the sign « - »
      ["−5 000,00 €", true], // the sign « − » and a group
      ["100 euros", true], // whole euros, three digits
      ["1 200 euros", true], // whole euros and a group
      ["(161,51 USD)", true],
      ["les 2 eurodéputés", true], // « euro » inside a word, not at its end
      ["161,51 ABCD", true], // four capitals: not a currency
      ["161,51 Abc", true], // three letters, neither capitals nor an ISO 4217 code
      ["+161,51 USD", false], // the sign « + » (N2)
      ["±161,51 USD", false], // the sign « ± »
      ["161,51 US dollars", false], // a currency in the next word (N4)
      ["161,51 en $", false],
      ["161,51 en ABC", false], // three capitals in the next word
      ["161,51 US $", false], // « US », then « $ » in the next word (D1)
      ["1200 euros", false], // whole euros without their group space (M13)
      ["1 20 euros", false], // a group of two
      ["−40 euros", false], // whole euros with a sign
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
      ["USD ±161,51", false],
      ["€ −161,51", false], // with « − » (M14)
      ["USD -161,51", false], // with « - »
      ["US $ 161,51", false],
      ["A$ US 161,51", false], // « $ US » after a currency sign
      ["USD\n 161,51", false], // a line break and an indent read as one space
      ["STOP 12", true], // a word holding an ISO code is not one
      ["/MOTIF TOP0123456789AB", true], // a letter after the figure
      ["TVA 20 %", true], // three capitals that are not an ISO 4217 code
    ] as const) {
      expect(asPrinted(q), q).toBe(ok);
    }
  });

  it("checks the word after a figure's cents in round 8's quotes, each branch (review round 11)", () => {
    for (const [q, ok] of [
      ["161,51 USD au lieu de 53,84 USD", true], // three capitals
      ["1,00 € au lieu de 2,00 €", true], // the euro sign
      ["(1,00 €, au lieu de 2,00 €)", true], // a comma ends the word
      ["(1,00 €) au lieu de 2,00 €", true], // a parenthesis ends the word
      ["1,5 x au lieu de 1,00 €", true], // one decimal: not read
      ["1,00x au lieu de 1,00 €", true], // no space: not read
      ["au lieu de ,50 x", true], // no digit before the comma: not read
      ["1,00 EUR au lieu de 2,00 €", false], // EUR
      ["1,00 € au lieu de 2,00 EUR", false], // each word read, not only the first
      ["1,00 usd au lieu de 2,00 €", false], // lower case
      ["1,00 USDX au lieu de 2,00 €", false], // four capitals
      ["1,00 XUSD au lieu de 2,00 €", false],
      ["1,00 US au lieu de 2,00 €", false], // two capitals
      ["1,00 $US au lieu de 2,00 €", false],
      ["1,00 au lieu de 2,00 €", false], // a word that is no currency
    ] as const) {
      expect(centsInCurrency(q), q).toBe(ok);
    }
  });
});
