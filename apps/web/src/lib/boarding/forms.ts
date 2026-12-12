/**
 * Pure helpers for the boarding review forms (unit-tested, no floats for money).
 */

const MAX_BIGINT = BigInt("9223372036854775807"); // Postgres bigint

/**
 * Parses an amount typed in euros ("12 345,67", "12345.6", "1 000") into integer minor units.
 * Returns null when the text is not an amount or does not fit a bigint. Never goes through a float.
 */
export function parseEurosToMinor(text: string): bigint | null {
  const compact = text.replace(/[\s  €]/g, "");
  const match = /^(-?)(\d+)(?:[.,](\d{1,2}))?$/.exec(compact);
  if (!match) return null;
  const [, sign, units, decimals = ""] = match;
  const minor =
    BigInt(units) * BigInt(100) + BigInt(decimals.padEnd(2, "0") || "0");
  if (minor > MAX_BIGINT) return null;
  return sign === "-" ? -minor : minor;
}

export type Proposal = {
  file_id: string;
  source_column: string;
  target: string | null;
};

/** Field name of the select for one proposal in the mapping form. */
export function mappingField(fileId: string, column: string): string {
  return `map:${fileId}:${encodeURIComponent(column)}`;
}

/**
 * Overrides for `approve_mapping`: {file_id: {source_column: target | ""}} for every select whose
 * value differs from the proposal ("" = not mapped).
 */
export function mappingOverrides(
  proposals: Proposal[],
  values: (field: string) => string | null,
): Record<string, Record<string, string>> {
  const out: Record<string, Record<string, string>> = {};
  for (const p of proposals) {
    const chosen = values(mappingField(p.file_id, p.source_column));
    if (chosen === null) continue;
    if (chosen === (p.target ?? "")) continue;
    (out[p.file_id] ??= {})[p.source_column] = chosen;
  }
  return out;
}

/**
 * Errors of the back-office commands (boarding, bank accounts), as codes: raw database text never
 * reaches the page.
 */
export type ErrorCode =
  | "payout_candidate"
  | "payout_candidate_not_bookable"
  | "client_payout_line"
  | "own_transfer_out_line"
  | "label_reference_line"
  | "label_reference_top_up_line"
  | "top_up_credit_not_cited"
  | "not_allowed"
  | "totals_mismatch"
  | "reason_required"
  | "mandate_missing"
  | "duplicate_target"
  | "name_taken"
  | "already_submitted"
  | "unsupported_type"
  | "missing_upload"
  | "state_changed"
  | "cut_off_required"
  | "cut_off_future"
  | "opening_mismatch"
  | "opening_plan_missing"
  | "ledger_rejected"
  | "iban_invalid"
  | "close_confirmation"
  | "bic_invalid"
  | "iban_taken"
  | "label_required"
  | "opened_future"
  | "account_holds_money"
  | "already_closed"
  | "already_matched"
  | "file_not_confirmed"
  | "split_not_available"
  | "unknown_file"
  | "not_matched"
  | "payment_allocated"
  | "busy"
  | "designation_invalid"
  | "none_selected"
  | "allocation_changed"
  | "payment_changed"
  | "amount_changed"
  | "proposal_changed"
  | "authorisation_required"
  | "request_required"
  | "not_same_debtor"
  | "not_forwardable"
  | "allocation_busy"
  // M2c-7a (plan §3.7)
  | "remitted_cover_failed"
  | "transfers_busy"
  | "cover_nothing_to_cover"
  | "cover_gap_changed"
  | "cover_over_covered"
  | "full_check_already_requested"
  | "full_check_busy"
  | "already_reversed"
  | "file_held"
  | "refund_reason_mismatch"
  | "refund_too_much"
  | "refund_iban_required"
  | "refund_name_required"
  | "refund_not_possible"
  | "refund_not_pending"
  | "refund_pending"
  | "already_linked"
  | "link_amount"
  | "link_refused"
  | "not_explainable"
  | "link_before_return"
  | "link_payment_returned"
  | "link_posting_failed"
  | "already_decided"
  | "direct_evidence"
  | "direct_date"
  | "direct_items"
  | "file_not_open"
  | "amount_invalid"
  | "client_funds_exists"
  | "transfers_in_flight"
  | "top_up_accounts"
  | "top_up_not_pending"
  | "funds_busy"
  // M2c-7e-1 (plan §7.2, §7.4): the own account's top-up file, « Rattacher à TOP… »
  | "top_up_file_not_own"
  | "top_up_file_not_eur"
  | "top_up_nothing_to_file"
  | "top_up_nothing_to_cancel"
  | "top_up_not_a_top_up_file"
  | "top_up_credit_not_own"
  | "top_up_credit_booked"
  | "top_up_credit_carries_id"
  | "top_up_not_open"
  | "top_up_credit_amount"
  | "top_up_credit_other_account"
  | "transfer_not_a_payout_file"
  | "date_past"
  | "already_booked"
  | "not_a_fee"
  | "not_an_own_credit"
  | "not_own_credit"
  | "own_account_unknown"
  | "top_up_differs"
  | "not_a_loss"
  | "booking_refused"
  // M2c-2: identities, payout accounts, client documents and events, money terms, the confirmation gate
  | "changed_since_read"
  | "accessories_choice_missing"
  | "accessories_stale"
  | "accessories_prospective"
  | "accessories_lower_only"
  | "accessories_invalid"
  | "creditor_terms_invalid"
  | "creditor_terms_stale"
  | "creditor_terms_evidence"
  // M3b-1: « Faits de calcul » (public.record_account_event, public.void_account_event)
  | "fact_details"
  | "fact_evidence"
  | "fact_stale"
  | "fact_future"
  | "fact_void_reason"
  | "fact_refused"
  | "fact_notice_after_acceleration"
  | "schedule_lines"
  | "schedule_refused"
  | "schedule_stale"
  | "settlement_refused"
  | "settlement_reason"
  | "legal_name_required"
  | "siren_invalid"
  | "address_invalid"
  | "capital_invalid"
  | "vat_mismatch"
  | "servicer_identity_incomplete"
  | "text_too_long"
  | "settings_own_account"
  | "cutoff_invalid"
  | "prefix_invalid"
  | "own_account_in_settings"
  | "document_invalid"
  | "document_not_uploaded"
  | "rib_required"
  | "holder_required"
  | "payout_pending"
  | "payout_own_iban"
  | "payout_other_client"
  | "payout_not_pending"
  | "payout_same_person"
  | "payout_iban_mismatch"
  | "payout_not_current"
  | "event_future"
  | "evidence_required"
  | "court_account_only"
  | "payout_court_appointed"
  // M2c-7d-1 (plan §6.4): the client's events, who acts for it, the payee after each event
  | "event_claims_without_proceeding"
  | "event_bad_publication_date"
  | "event_release_without_seizure"
  | "event_refers_not_allowed"
  | "event_not_declarable"
  | "representative_not_allowed"
  | "representative_bad"
  | "representative_role_mismatch"
  | "representative_evidence_required"
  | "qualification_not_old"
  | "qualification_already"
  | "qualification_evidence_required"
  | "qualification_bad_kind"
  | "payout_estate_without_death"
  | "payout_protected_without_measure"
  | "payout_holder_not_client"
  | "payout_authority_required"
  | "payout_bad_attestation"
  // M2c-7d-3 (plan §6.3, §6.4): « Enregistrer la suite » of a payout after a liquidation, « Compensation maintenue »
  | "admin_only"
  | "disposition_already"
  | "disposition_not_after"
  | "disposition_bad_kind"
  | "disposition_evidence_required"
  | "disposition_bad_note"
  | "outcome_bad_kind"
  | "outcome_not_alerted"
  | "outcome_already"
  | "outcome_evidence_required"
  | "outcome_bad_note"
  | "payout_accounts_busy"
  | "terms_past"
  | "terms_too_early"
  | "terms_start_taken"
  | "schedule_json"
  | "schedule_invalid"
  | "terms_invalid"
  | "clauses_required"
  | "terms_document_required"
  | "claim_type_unknown"
  | "portfolio_other_mandate"
  | "max_days_invalid"
  | "clause_required"
  | "not_ready"
  | "run_pending"
  | "nothing_pending"
  | "run_version_changed"
  | "run_not_draft"
  | "run_approval_in_progress"
  | "run_not_cancellable"
  | "run_already_sent"
  | "run_none_selected"
  | "run_busy"
  | "run_retry"
  | "execution_date_invalid"
  | "credit_note_on_credit_note"
  | "credit_note_nothing_left"
  | "credit_note_in_flight"
  | "credit_note_run_in_flight"
  | "credit_note_file"
  | "credit_note_amount"
  | "credit_note_too_much"
  | "credit_note_changed"
  | "credit_note_category"
  | "transfer_nothing_to_file"
  | "transfer_cash_not_covered"
  | "transfer_no_closing_balance"
  | "transfer_not_paying_account"
  | "transfer_already_downloaded"
  | "transfer_hash_mismatch"
  | "transfer_not_ready"
  | "transfer_not_downloaded"
  | "transfer_attestation_required"
  | "transfer_debit_seen"
  // M2c-6b-3a (N): a debit carrying none of our references may be the file's (or the transfer's) execution
  | "transfer_unreferenced_debit_open"
  | "transfer_statement_not_imported"
  | "transfer_version_changed"
  | "transfer_already_sent"
  | "transfer_pain_version"
  | "payee_check_four_eyes"
  | "payee_check_cleared"
  | "transfer_no_statement_evidence"
  | "transfer_same_person"
  | "transfer_cancel_already_requested"
  | "transfer_cancel_not_requested"
  | "transfer_file_stale"
  | "transfer_file_blocked"
  | "transfer_file_holds_cancelled"
  | "run_payout_in_downloaded_file"
  | "refund_payee_name_not_epc"
  | "refund_iban_not_sepa"
  | "refund_in_downloaded_file"
  | "transfer_cancellation_request_required"
  | "transfer_not_in_downloaded_file"
  | "transfer_not_live"
  | "transfer_late_reason_too_long"
  | "payee_check_not_a_payout"
  | "transfer_file_not_executed"
  | "transfer_batch_ambiguous"
  | "run_transfer_already_debited"
  | "refund_already_debited"
  | "refund_reissue_in_downloaded_file"
  // M2c-6b-3a review round 1 (DP-1, DP-2): a debit without our references that a transfer cancelled after download may be
  | "refund_cancelled_transfer_matches"
  | "transfer_file_holds_debited"
  | "transfer_bank_booking_required"
  | "transfer_file_executed"
  // M2c-6b-1 review (money-1, K1): our payouts' and sweeps' lines are booked from the statement, never linked
  | "own_transfer_line"
  // review round 3 (M1, M2): a credit carrying our RMT/SWP id is never a debtor's payment nor a top-up
  | "own_credit_own_transfer_line"
  // review round 4 (N2): a credit carrying our TOP id is our top-up, never a debtor's payment
  | "own_credit_top_up_line"
  // review round 4 (N1): a payment whose bank line carries one of our transfers' ids is never assigned to a file
  | "payment_own_transfer_line"
  // review round 5 (Q4): « Libérer » refuses a held line carrying one of our transfers' ids (public.resolve_duplicate)
  | "duplicate_own_transfer_line"
  | "unknown";

/**
 * M2c-6b-1 review (legal-texts#3, with its verifier's qualification): what the statement books by itself. A payout's
 * debit (and the return of one the payee's bank sends back after it) only when the line carries its RMT reference or
 * its lot's PmtInfId; a line without them (a CSV export without the « référence de bout en bout » column) waits for
 * ops, whose booking is M2c-6b-2's. A transfer the bank does not execute (refused, not authorised after « Nom non
 * concordant », a file never deposited) leaves no line at all: nothing takes it out of « en cours » until the
 * cancellation after download is available (M2c-6b-3, OQ-81).
 */
export const PAYOUT_BOOKED_WHEN =
  "automatiquement à l'import quand la ligne porte sa référence RMT ou celle de son lot ; sinon l'équipe la comptabilise dans « Débits et retours » (« Débit d'un reversement »)";
/** The same for a file's transfers: payouts and the sweep from the statement, a refund once its line is linked. */
export const FILE_BOOKED_WHEN =
  "à l'import du relevé : automatiquement pour un reversement ou la quote-part du cabinet dont la ligne porte la référence RMT ou SWP, ou celle de son lot, sinon l'équipe la comptabilise dans « Débits et retours » (« Débit d'un reversement », « Débit de la quote-part du cabinet ») ; dès son rattachement pour un remboursement";
/** A payout the bank does not execute: no line on any statement. */
export const PAYOUT_NOT_EXECUTED =
  "Un virement que la banque n'exécute pas (refusé, ou non autorisé après un nom non concordant) n'apparaît sur aucun relevé : il reste en cours jusqu'à ce que l'annulation après téléchargement soit disponible.";
/** A file's transfer the bank does not execute (the file not deposited, a transfer refused): no line either. */
export const FILE_TRANSFER_NOT_EXECUTED =
  "Un virement que la banque n'exécute pas (fichier non déposé, virement refusé) n'apparaît sur aucun relevé : il reste en cours jusqu'à ce que l'annulation après téléchargement soit disponible.";

/**
 * M2c-6b-3a (plan §4, T1–T2): the same sentences once cancellation after download is on (6b-3b's switch) — the
 * statements of its execution day and the next business day imported, with no debit of it, its cancellation (or its
 * file's) may be asked, on that evidence, and confirmed by a second person; « may »: the database may still refuse it
 * (a batch line that could hold it, a debit without our references at its amount, a file the bank executed nothing of).
 */
export const PAYOUT_NOT_EXECUTED_ON =
  "Un virement que la banque n'exécute pas (refusé, ou non autorisé après un nom non concordant) n'apparaît sur aucun relevé : une fois importés les relevés de son jour d'exécution et du jour ouvré suivant, sans son débit, son annulation, ou celle de son fichier, peut être demandée, relevés à l'appui, puis confirmée par une autre personne.";
export const FILE_TRANSFER_NOT_EXECUTED_ON =
  "Un virement que la banque n'exécute pas (fichier non déposé, virement refusé) n'apparaît sur aucun relevé : une fois importés les relevés de son jour d'exécution et du jour ouvré suivant, sans son débit, l'annulation du fichier, ou de ce virement, peut être demandée, relevés à l'appui, puis confirmée par une autre personne.";
/**
 * M2c-6b-3a (N): the cancellation evidence refuses while a debit carrying none of our references (a CSV export without
 * the reference column, a camt.053 entry without references) at a transfer's amount, from its execution date, is not
 * booked nor classified: it may be that transfer's execution.
 */
export const UNREFERENCED_DEBIT_OPEN =
  "Le relevé montre un débit sans nos références du montant d'un virement de ce fichier, pas encore comptabilisé : il peut en être l'exécution. Comptabilisez-le ou classez-le d'abord dans « Débits et retours » ; si cette page ne permet pas de le comptabiliser (plusieurs virements possibles), demandez à la banque le détail de ce débit et prévenez le support. Rien n'est annulé d'ici là.";
/**
 * M2c-6b-3a review round 1 (LD-3, pages-texts-3, tests-6): « debited before » once cancellation after download is on —
 * a debit carrying none of our references at the amount of the transfer a payout or refund replaces, not booked nor
 * classified, only may be its late execution; its exit is that debit's classification or booking, else the bank's detail.
 */
export const UNREFERENCED_PREDECESSOR =
  "ou un débit sans nos références de son montant, pas encore comptabilisé ni classé, peut être l'exécution tardive du virement qu'il remplace";
export const UNREFERENCED_EXIT =
  "Voyez ce débit dans « Débits et retours » : classez-le ou comptabilisez-le si la page le propose ; sinon demandez à la banque le détail de ce débit et prévenez le support.";

/**
 * Review round 2 (L6; legal-texts#3's qualification, for the refunds of M2c-6a): a refund in a downloaded file leaves
 * « en cours » when its debit is booked from the statement — by the debit job when the line carries its RFD reference,
 * or its lot's PmtInfId when it is that lot's only transfer (private.pmt_inf_single_refund), else when ops link the line
 * in « Débits et retours » — then the payee's bank's return, if one comes, is booked the same way. A refund the bank does
 * not execute leaves no line at all: nothing reads its « rejection »; it stays « en cours » until the cancellation after
 * download is available (M2c-6b-3, OQ-81).
 */
export const REFUND_BOOKED_WHEN =
  "automatiquement à l'import quand la ligne porte sa référence RFD, ou celle de son lot quand il en est le seul virement ; sinon une fois la ligne rattachée au remboursement dans « Débits et retours »";
/** A refund the payee's bank sends back after its debit: its return credit undoes it (the payment's amount free again). */
export const REFUND_RETURNED =
  "Si la banque du bénéficiaire le renvoie, son retour est comptabilisé de même et le montant redevient disponible sur le paiement.";
/** A refund the bank does not execute: no line on any statement. */
export const REFUND_NOT_EXECUTED =
  "Un remboursement que la banque n'exécute pas (refusé avant son exécution, ou fichier jamais déposé) n'apparaît sur aucun relevé : il reste en cours jusqu'à ce que l'annulation après téléchargement soit disponible.";
/** M2c-6b-3a (T3): the same once cancellation after download is on. */
export const REFUND_NOT_EXECUTED_ON =
  "Un remboursement que la banque n'exécute pas (refusé avant son exécution, ou fichier jamais déposé) n'apparaît sur aucun relevé : une fois importés les relevés de son jour d'exécution et du jour ouvré suivant, sans son débit, l'annulation de son virement, ou de son fichier, peut être demandée, relevés à l'appui, puis confirmée par une autre personne ; le remboursement est ensuite annulé ou réémis.";

const ERROR_TEXT: Record<ErrorCode, string> = {
  not_allowed: "Action non autorisée pour votre rôle.",
  totals_mismatch:
    "Les totaux ne concordent pas avec ceux du cédant : indiquez un motif pour intégrer quand même.",
  reason_required: "Indiquez un motif.",
  mandate_missing:
    "Aucun mandat actif ne couvre ce portefeuille (art. R124-3 CPCE) : la confirmation est impossible.",
  duplicate_target: "Deux colonnes d'un même fichier ont la même cible.",
  name_taken: "Un autre fichier porte déjà ce nom dans ce lot : renommez-le.",
  already_submitted:
    "Ce lot a déjà été déposé. Ouvrez-le depuis la liste des reprises.",
  unsupported_type:
    "Type de fichier non pris en charge (CSV, Excel, largeur fixe ou zip).",
  missing_upload: "Un fichier n'a pas été envoyé. Réessayez.",
  state_changed: "Le lot a changé d'état entre-temps. Rechargez la page.",
  cut_off_required:
    "La date d'arrêté du portefeuille est obligatoire et ne peut pas être dans le futur : abandonnez ce lot et créez-en un avec une date d'arrêté passée.",
  cut_off_future:
    "La date d'arrêté ne peut pas être dans le futur : le fichier décrit le portefeuille à une date passée.",
  opening_mismatch:
    "Les soldes d'ouverture ne correspondent pas au rapport qualité : abandonnez ce lot et déposez à nouveau le fichier.",
  opening_plan_missing:
    "Ce lot a été intégré avant la comptabilisation des soldes d'ouverture : annulez l'intégration, puis déposez à nouveau le fichier.",
  ledger_rejected:
    "La comptabilité a refusé l'opération. Contactez le support.",
  iban_invalid:
    "IBAN invalide : vérifiez la saisie (27 caractères pour un compte en France).",
  close_confirmation:
    "Pour confirmer la clôture, saisissez les 4 derniers caractères de l'IBAN de ce compte.",
  bic_invalid: "BIC invalide : 8 ou 11 caractères (lettres et chiffres).",
  iban_taken:
    "Cet IBAN est déjà enregistré : dans cette devise, ou pour un autre usage (un IBAN est soit un compte de fonds de tiers, soit le compte propre du cabinet).",
  label_required: "Indiquez un libellé (100 caractères au plus).",
  opened_future: "La date d'ouverture ne peut pas être dans le futur.",
  account_holds_money:
    "Ce compte détient encore des fonds de tiers : il ne peut pas être clôturé tant que son solde n'est pas nul.",
  already_closed: "Ce compte est déjà clôturé. Rechargez la page.",
  already_matched:
    "Ce paiement est déjà affecté à un dossier : désaffectez-le d'abord. Rechargez la page.",
  file_not_confirmed:
    "Ce dossier n'est pas encore confirmé : le paiement lui sera rapproché automatiquement à la confirmation du lot.",
  split_not_available:
    "Un paiement est affecté à un seul dossier pour l'instant : la répartition sur plusieurs dossiers viendra avec l'imputation.",
  unknown_file: "Dossier introuvable pour ce servicer.",
  not_matched: "Ce paiement n'est affecté à aucun dossier. Rechargez la page.",
  payment_allocated:
    "Une partie de ce paiement est déjà imputée : annulez d'abord l'imputation.",
  busy: "Ce paiement est en cours de rapprochement automatique : réessayez dans un instant.",
  designation_invalid:
    "Les factures désignées doivent appartenir à ce dossier.",
  none_selected: "Cochez au moins un paiement.",
  allocation_changed:
    "L'imputation de ce paiement a changé entre-temps : rechargez la page.",
  payment_changed: "Ce paiement a changé entre-temps : rechargez la page.",
  amount_changed:
    "Le montant restant de ce paiement a changé entre-temps : rechargez la page.",
  proposal_changed:
    "La proposition d'avoir a changé entre-temps : rechargez la page.",
  authorisation_required:
    "Choisissez l'autorisation du juge, classée dans ce dossier.",
  request_required:
    "Choisissez la demande écrite du débiteur, classée dans l'un des deux dossiers.",
  not_same_debtor:
    "L'autre dossier doit être un dossier ouvert du même débiteur, chez le même client.",
  not_forwardable:
    "Ce paiement ne peut pas être reversé au client : seul un paiement sans imputation, sur un dossier rappelé ou antérieur à l'arrêté, peut l'être.",
  allocation_busy:
    "Une imputation est en cours pour ce servicer : réessayez dans un instant.",
  // M2c-7a (plan §3.7): a reversal of a collection already remitted, its cover; « Couvrir » and the full check
  remitted_cover_failed:
    "L'encaissement avait déjà été reversé au client : l'avance du cabinet n'a pas pu être enregistrée. Réessayez ; si cela continue, prévenez le support.",
  transfers_busy: "Opération en cours sur les virements : réessayez dans un instant.",
  cover_nothing_to_cover: "Rien à couvrir : l'avance existe déjà.",
  cover_gap_changed: "Le montant a changé : rechargez la page.",
  cover_over_covered: "L'avance dépasse l'encaissement annulé : prévenez le support.",
  full_check_already_requested:
    "Une vérification complète est déjà demandée : elle passe avec les prochains contrôles.",
  // review round 1 (CC-3): another request of the servicer being recorded at that instant
  full_check_busy: "Contrôles en cours : réessayez dans un instant.",
  already_reversed:
    "Cette imputation a déjà été annulée entre-temps : rechargez la page.",
  file_held:
    "Le dossier est bloqué (surendettement ou procédure collective) : ni reversement au client ni compensation tant que le blocage est en place. Rechargez la page.",
  refund_reason_mismatch:
    "Ce motif de remboursement ne correspond pas à la situation du paiement : rechargez la page.",
  refund_too_much: "Le montant dépasse ce qui reste du paiement.",
  refund_iban_required:
    "La banque n'a pas transmis l'IBAN du payeur : saisissez l'IBAN du bénéficiaire.",
  refund_name_required:
    "La banque n'a pas transmis le nom du payeur : saisissez le nom du bénéficiaire (140 caractères au plus).",
  refund_not_possible:
    "Ce paiement ne peut pas être remboursé depuis ici (il attend son imputation, ou un remboursement est déjà demandé). Rechargez la page.",
  refund_not_pending:
    "Ce remboursement n'est plus en attente : rechargez la page.",
  // review round 6: a refund whose transfer is in a downloaded file can no longer be cancelled; M2c-6b-1 review round 2
  // (L6): it leaves « en cours » when its debit is booked from the statement, never by a « rejection » no line shows
  refund_pending: `Un remboursement est demandé pour ce paiement : il doit d'abord être annulé (« Annuler » sur sa ligne). Si son virement est dans un fichier déjà téléchargé, il ne peut plus l'être : il reste en cours jusqu'à ce que son débit soit comptabilisé depuis le relevé bancaire (${REFUND_BOOKED_WHEN}). ${REFUND_NOT_EXECUTED} Voyez avec la banque et prévenez le support.`,
  already_linked: "Cette ligne a déjà été traitée : rechargez la page.",
  link_amount:
    "Le montant ne convient pas : il dépasse ce qui reste du paiement, ou n'est pas celui du remboursement demandé.",
  link_refused:
    "Ce rapprochement n'est pas possible pour cette ligne (sens, compte bancaire, date ou état) : vérifiez la ligne et rechargez la page.",
  not_explainable:
    "Ce retour nomme l'un de nos paiements (ou c'est notre remboursement) : il ne se classe pas sans comptabiliser, liez-le au paiement concerné.",
  link_before_return:
    "Cette ligne est antérieure à un retour déjà comptabilisé sur ce paiement : elle ne peut pas être liée à sa date.",
  link_payment_returned:
    "Le paiement de ce remboursement a été retourné par la banque : ce montant revenu ne peut pas encore être comptabilisé.",
  link_posting_failed:
    "La comptabilisation a été refusée pour cette ligne : vérifiez-la ou signalez-la au support.",
  already_decided: "Cette ligne a déjà été traitée : rechargez la page.",
  direct_evidence: "Choisissez le relevé du client, classé dans ce dossier.",
  direct_date:
    "La date doit être passée, et postérieure à la reprise du dossier.",
  direct_items: "Les factures désignées doivent appartenir à ce dossier.",
  file_not_open: "Le dossier n'est pas ouvert.",
  amount_invalid:
    "Montant invalide : saisissez un montant positif en euros (ex. 120,50).",
  client_funds_exists:
    "Un compte de fonds de tiers est déjà actif dans cette devise : le cabinet a choisi un seul compte dédié par devise pour recevoir et reverser les fonds des clients.",
  transfers_in_flight:
    "Un virement depuis ou vers ce compte est en cours (approvisionnement non encore crédité) : annulez-le ou attendez son crédit.",
  top_up_accounts:
    "L'approvisionnement part d'un compte propre actif vers le compte de fonds de tiers actif de la même devise.",
  // M2c-7e-1 (plan §7.2): an order, or a top-up in a file of the own account, can be cancelled; nothing else
  top_up_not_pending: "Cet approvisionnement n'est plus en attente (comptabilisé ou annulé).",
  funds_busy: "Une opération est en cours sur les fonds du cabinet : réessayez dans quelques secondes.",
  top_up_file_not_own: "Ce compte n'est pas un compte propre actif du cabinet.",
  top_up_file_not_eur: "Seuls les virements en euros sont pris en charge.",
  top_up_nothing_to_file: "Aucun approvisionnement à mettre dans un fichier.",
  top_up_nothing_to_cancel: "Ce fichier n'a plus d'approvisionnement à annuler.",
  top_up_not_a_top_up_file:
    "Ce fichier n'est pas un fichier d'approvisionnement : utilisez l'annulation des reversements.",
  top_up_credit_not_own: "Ce crédit n'est pas un virement reçu du compte propre.",
  top_up_credit_booked: "Cette ligne est déjà comptabilisée.",
  top_up_credit_carries_id:
    "Ce crédit porte déjà sa référence TOP… : il est comptabilisé automatiquement.",
  top_up_not_open: "Cet approvisionnement est déjà comptabilisé ou annulé.",
  top_up_credit_amount: "Le montant ou le compte ne correspond pas à cet approvisionnement.",
  // M2c-7e-1 review round 1 (MONEY-BANK-1, CC-2)
  top_up_credit_other_account: "Ce crédit ne vient pas du compte propre dont part cet approvisionnement.",
  transfer_not_a_payout_file:
    "Ce fichier est un fichier d'approvisionnement du compte propre : annulez-le par « Annuler le fichier » (« Virements », Approvisionnements du compte dédié).",
  date_past: "La date d'exécution demandée ne peut pas être passée.",
  already_booked: "Cette ligne est déjà comptabilisée : rechargez la page.",
  not_a_fee:
    "Seul un débit classé « Frais ou autre débit » se comptabilise en frais bancaires : un virement émis par le cabinet n'en est pas un.",
  not_an_own_credit:
    "Seul un crédit reçu du compte propre du cabinet se comptabilise en approvisionnement.",
  not_own_credit:
    "Seul un crédit reçu du compte propre du cabinet ou d'un compte de reversement d'un client, ni comptabilisé ni classé, peut devenir le paiement d'un débiteur : rechargez la page.",
  own_account_unknown:
    "Ce crédit ne vient d'aucun compte propre enregistré : enregistrez le compte propre, ou classez la ligne avec une explication.",
  top_up_differs:
    "Ce crédit porte la référence d'un approvisionnement d'un autre montant ou d'un autre compte : annulez l'approvisionnement demandé, puis comptabilisez le crédit.",
  not_a_loss:
    "Ce retour ne dépasse pas ce qui reste du paiement : liez-le au paiement (retour total ou partiel).",
  booking_refused:
    "Cette comptabilisation n'est pas possible pour cette ligne : vérifiez-la et rechargez la page.",
  accessories_choice_missing: "Choisissez, pour chaque accessoire, « Réclamé » ou « Non réclamé » : aucun n'est coché d'avance.",
  accessories_stale: "Les accessoires du mandat ont changé depuis l'ouverture de la page : rechargez-la.",
  accessories_prospective:
    "Un choix d'accessoires s'applique à partir de demain au plus tôt : il ne recalcule jamais les encaissements passés.",
  accessories_lower_only: "Une renonciation depuis l'origine ne peut que retirer des accessoires réclamés.",
  accessories_invalid: "La clause du mandat, le document et le choix avant la date de reprise sont requis.",
  creditor_terms_invalid:
    "Indiquez un taux de CGV ou un multiple du taux légal (6 décimales au plus), « pas de clause » ou « clause inconnue » : le taux n'accompagne que le taux des CGV, le multiple que le multiple du taux légal.",
  creditor_terms_stale: "Les conditions de ce client ont changé depuis l'ouverture de la page : rechargez-la.",
  creditor_terms_evidence: "Joignez les CGV (mandat ou avenant) : la pièce est requise, sauf si la clause est inconnue.",
  fact_details: "Complétez le fait : sa date et les informations demandées pour ce type de fait.",
  fact_evidence:
    "Choisissez une pièce de ce dossier (la mise en demeure, le jugement…) : une pièce du client ne prouve pas un fait du dossier.",
  fact_stale: "Les faits de ce dossier ont changé depuis l'ouverture de la page : rechargez-la et recommencez.",
  fact_future: "Un fait n'est jamais daté dans le futur.",
  fact_void_reason: "Indiquez le motif de la correction.",
  fact_refused: "Ce fait ne peut pas être enregistré ou corrigé ainsi : rechargez la page.",
  fact_notice_after_acceleration:
    "La mise en demeure choisie est postérieure à la déchéance du terme : une mise en demeure postérieure ne la justifie jamais. Choisissez une mise en demeure reçue avant, ou « Aucune ».",
  schedule_lines:
    "Le tableau n'est pas lisible : une ligne par échéance, « n ; date ; capital ; intérêts ; assurance ; capital restant dû », de la première à la dernière (capital restant dû 0).",
  schedule_refused:
    "Le tableau n'a pas été importé : il doit être complet (capital restant dû décroissant jusqu'à 0) et la pièce doit être un document du dossier. Rechargez la page si un autre tableau a été importé entre-temps.",
  schedule_stale: "Un autre tableau a été importé pour ce dossier depuis l'ouverture de la page : rechargez-la et recommencez.",
  settlement_refused: "Ce paiement direct ne peut pas être classé : rechargez la page (il l'a peut-être déjà été).",
  settlement_reason: "Indiquez pourquoi ce paiement direct est classé : non reçu par le client, ou enregistré de nouveau.",
  changed_since_read:
    "Les données ont changé depuis leur affichage : rechargez la page et recommencez.",
  legal_name_required:
    "La raison sociale est obligatoire (200 caractères au plus).",
  siren_invalid: "SIREN invalide : 9 chiffres.",
  address_invalid:
    "Adresse invalide : ligne d'adresse, code postal (5 chiffres en France), ville et pays.",
  capital_invalid: "Capital social invalide : un montant positif en euros.",
  vat_mismatch:
    "Le numéro de TVA intracommunautaire ne correspond pas au SIREN.",
  servicer_identity_incomplete:
    "L'identité du cabinet s'enregistre complète : SIREN, forme juridique, capital (SARL, SA, SAS…), ville du RCS, numéro de TVA, professionnel.",
  text_too_long: "Un texte est trop long.",
  settings_own_account:
    "Les factures se règlent sur un compte propre actif du cabinet, jamais sur le compte dédié.",
  cutoff_invalid:
    "Heure limite invalide : HH:MM, pour un compte de fonds de tiers.",
  prefix_invalid: "Le préfixe des factures compte 2 à 6 lettres majuscules.",
  own_account_in_settings:
    "Ce compte propre reçoit le paiement des factures (paramètres de facturation) : choisissez-en un autre d'abord.",
  document_invalid:
    "Fichier refusé : PDF, PNG ou JPEG, avec un nom de fichier simple.",
  document_not_uploaded: "Le fichier n'a pas été envoyé. Réessayez.",
  rib_required:
    "Le RIB du client (document « RIB » de ce client) est obligatoire.",
  holder_required:
    "Le titulaire, tel qu'il figure sur le RIB, est obligatoire (70 caractères au plus).",
  payout_pending:
    "Un IBAN attend déjà sa confirmation pour ce client et cette devise : confirmez-le ou refusez-le d'abord.",
  payout_own_iban: "Cet IBAN est l'un des comptes bancaires du cabinet.",
  payout_other_client:
    "Cet IBAN est déjà le compte de reversement d'un autre client.",
  payout_not_pending:
    "Cet IBAN n'attend plus de confirmation. Rechargez la page.",
  payout_same_person:
    "Vous avez proposé cet IBAN : une autre personne doit le confirmer.",
  payout_iban_mismatch:
    "L'IBAN saisi n'est pas celui proposé : vérifiez le RIB et refusez la proposition si elle est fausse.",
  payout_not_current:
    "Ce compte n'est plus le compte de reversement en cours. Rechargez la page.",
  event_future: "La date de l'événement ne peut pas être dans le futur.",
  evidence_required:
    "Le justificatif (document « Justificatif » de ce client) est obligatoire.",
  court_account_only:
    "Seul le compte d'un mandataire de justice (liquidateur) peut être indiqué ici.",
  // M2c-7d-1 (plan §6.2.7): every event that takes the client's users off its accounts, our rule and the law apart
  payout_court_appointed:
    "Un événement est enregistré pour ce client (liquidation judiciaire, décès, tutelle ou curatelle, fin du mandat, saisie entre les mains du cabinet en cours), ou ce compte est celui d'une succession, d'un majeur protégé ou d'un mandataire de justice : ses comptes de reversement sont confirmés, refusés ou retirés par un second administrateur du cabinet, et non depuis l'espace du client (règle du cabinet ; en liquidation, les droits du client sont exercés par le liquidateur, art. L641-9 C. com.).",
  event_claims_without_proceeding: "Aucune procédure collective n'est enregistrée pour ce client.",
  event_bad_publication_date: "La date de publication ne peut précéder le jugement ni être dans le futur.",
  event_release_without_seizure:
    "Désignez la saisie levée : une saisie de ce client encore en cours, antérieure à la mainlevée.",
  event_refers_not_allowed: "Seule une mainlevée désigne un autre événement : la saisie qu'elle lève.",
  event_not_declarable:
    "Déclarez seulement des factures ou des avances de ce client, chacune pour un montant positif, avec une déclaration de créances.",
  representative_not_allowed: "Cet événement ne désigne personne qui agisse pour le client.",
  representative_bad: "Indiquez le rôle, le nom et l'adresse (quatre lignes au plus).",
  representative_role_mismatch:
    "Ce rôle ne correspond pas à l'événement (tuteur pour une tutelle, curateur pour une curatelle, notaire ou héritiers pour un décès, liquidateur pour une liquidation, administrateur pour une procédure).",
  representative_evidence_required: "Joignez la pièce justificative.",
  qualification_not_old: "Seuls les événements « Tutelle ou curatelle » enregistrés avant cette version sont à préciser.",
  qualification_already: "Cet événement est déjà précisé.",
  qualification_evidence_required: "Joignez le jugement.",
  qualification_bad_kind: "Choisissez : tutelle, ou curatelle.",
  payout_estate_without_death: "Un compte de succession suppose un décès enregistré.",
  payout_protected_without_measure: "Un compte de majeur protégé suppose une tutelle ou une curatelle enregistrée.",
  payout_holder_not_client:
    "Le titulaire du RIB n'a pas le nom du client. Le compte doit être au nom du client (art. 427 C. civ.) ; si le RIB l'écrit autrement, expliquez pourquoi : un second administrateur vérifiera.",
  payout_authority_required:
    "Joignez la pièce qui désigne qui peut recevoir (attestation du notaire ou désignation par tous les héritiers, jugement nommant le tuteur, le curateur ou le liquidateur).",
  payout_bad_attestation: "L'explication tient en 500 caractères au plus.",
  // M2c-7d-3 (plan §6.4's refusals table)
  admin_only: "Réservé aux administrateurs du cabinet (double authentification).",
  disposition_already: "Une suite est déjà enregistrée pour ce reversement.",
  disposition_not_after:
    "Ce virement n'est pas un reversement fait au client après sa liquidation : rien à enregistrer.",
  disposition_bad_kind: "Choisissez : ratifié par le liquidateur, ou somme reversée au liquidateur.",
  disposition_evidence_required: "Joignez la pièce justificative.",
  disposition_bad_note: "La note dépasse 2 000 caractères.",
  outcome_bad_kind:
    "Seule « compensation maintenue » peut être enregistrée : rendre la somme au client ne se fait pas encore dans Collectoo (prévenez le support).",
  outcome_not_alerted:
    "Cette écriture n'est pas une compensation signalée après une procédure, une fin de mandat ou une saisie.",
  outcome_already: "L'issue de cette compensation est déjà enregistrée.",
  outcome_evidence_required: "Joignez la pièce justificative.",
  outcome_bad_note: "La note dépasse 2 000 caractères.",
  // M2c-7d-1 review round 1 (CC-3): the event and payout-account commands wait 2 s at most for the servicer's lock
  payout_accounts_busy:
    "Une décision sur les comptes de reversement ou les événements des clients du cabinet est en cours : réessayez dans un instant.",
  terms_past:
    "Une nouvelle version commence au plus tôt demain : les conditions ne sont jamais rétroactives.",
  terms_too_early:
    "Une nouvelle version commence au plus tôt demain (heure de Paris) : les encaissements d'aujourd'hui restent aux conditions en vigueur.",
  terms_start_taken:
    "Une version en vigueur commence déjà ce jour-là : choisissez une date à venir.",
  schedule_json:
    "Le barème n'est pas un JSON lisible : vérifiez les guillemets, virgules et accolades.",
  schedule_invalid:
    "Barème invalide (commission-1) : taux en texte (« 0.15 », 4 décimales au plus, entre 0 et 1), paliers croissants dont seul le dernier est ouvert, identifiants distincts, la dernière règle s'applique à tout.",
  terms_invalid:
    "Conditions de reversement invalides (remittance-1) : fréquence bimensuelle ou hebdomadaire (jour 1 à 5), clauses de compensation et de reprise (ou aucune), délai de paiement des factures de 0 à 45 jours.",
  clauses_required:
    "Les références des clauses de rémunération et de reversement sont obligatoires (art. R124-3 3° et 4° CPCE).",
  terms_document_required:
    "Le mandat signé (document « Mandat » de ce client) est obligatoire.",
  claim_type_unknown: "Le barème nomme un type de créance inconnu.",
  portfolio_other_mandate: "Le barème nomme un portefeuille d'un autre mandat.",
  max_days_invalid:
    "Le délai de reversement est de 1 à 30 jours : jamais plus d'un mois, engagement du cabinet (l'art. R124-6 CPCE prévoit un mois, sauf convention contraire).",
  clause_required:
    "La référence de la clause est obligatoire (200 caractères au plus).",
  not_ready:
    "Le portefeuille n'est pas prêt pour la confirmation : complétez d'abord les éléments listés (identités, conditions du mandat).",
  run_pending:
    "Un reversement de ce client est déjà en cours (brouillon, validé ou transmis) : un seul à la fois par client et par devise.",
  nothing_pending:
    "Rien à reverser pour ce client : aucun encaissement n'attend.",
  run_version_changed:
    "Le reversement a changé depuis l'affichage de la page : rechargez-la puis recommencez.",
  run_not_draft: "Ce reversement n'est plus un brouillon.",
  run_approval_in_progress:
    "La validation de ce reversement est en cours : attendez son résultat.",
  // review round 6: nor once its transfer is in a downloaded file (it then waits for its debit, read from the statement)
  run_not_cancellable:
    "Seul un reversement validé, dont le virement n'est ni débité ni dans un fichier déjà téléchargé, peut être annulé.",
  // M2c-6a review, round 5 (fail-closed): nothing of a downloaded file is cancelled until M2c-6b books its debits from
  // the statement; round 7 (round 6's verifier, N3): a payout's debit read changes nothing yet — it must be booked
  // M2c-6b-1 review (legal-texts#3): automatically only for a line carrying its RMT reference or its lot's
  run_already_sent: `Le virement de ce reversement est dans un fichier déjà téléchargé : il reste en cours jusqu'à ce que son débit soit comptabilisé depuis le relevé bancaire (${PAYOUT_BOOKED_WHEN}), et le reversement ne peut pas être annulé d'ici là (l'annulation après téléchargement n'est pas encore disponible). Gardez le fichier tel quel, vérifiez le relevé et voyez avec la banque.`,
  run_none_selected: "Cochez au moins un reversement à valider.",
  run_busy:
    "Un traitement est en cours sur ce reversement ou pour ce cabinet (préparation, validation, imputation ou établissement du relevé) : réessayez dans un instant.",
  run_retry:
    "La date a changé (minuit) pendant l'opération : rien n'a été enregistré. Réessayez.",
  execution_date_invalid:
    "La date d'exécution demandée doit être un jour ouvré, à partir d'aujourd'hui.",
  credit_note_on_credit_note: "Un avoir ne se rectifie pas par un autre avoir.",
  credit_note_nothing_left:
    "Cette facture est déjà entièrement rectifiée : il ne reste rien à créditer.",
  // review round 6: true with cancellation after download off — once its transfer is in a downloaded file, a run can no
  // longer be cancelled; round 7 (N3): it waits for its debit to be booked from the statement, not available yet
  credit_note_in_flight: `Un reversement validé compense cette facture sur son virement, dont le débit n'est pas encore comptabilisé : pas d'avoir d'ici là. Tant que ce virement n'est dans aucun fichier téléchargé, le reversement peut aussi être annulé ; ensuite il ne peut plus l'être et attend que son débit soit comptabilisé depuis le relevé (${PAYOUT_BOOKED_WHEN}).`,
  credit_note_run_in_flight: `Le reversement qui a émis cette facture est validé, mais le débit de son virement n'est pas encore comptabilisé : pas d'avoir d'ici là. Tant que son virement n'est dans aucun fichier téléchargé, il peut aussi être annulé (ce qui rectifierait toute la facture) ; ensuite il ne peut plus l'être et attend que son débit soit comptabilisé depuis le relevé (${PAYOUT_BOOKED_WHEN}).`,
  credit_note_file: "Ce dossier n'a plus rien de facturé sur cette facture.",
  credit_note_amount:
    "Indiquez un montant HT positif, au centime près (par exemple 30,00).",
  credit_note_too_much:
    "Le montant dépasse ce qui reste facturé (sur la facture, ou sur le dossier choisi).",
  credit_note_changed:
    "La facture a changé depuis l'affichage de la page (un autre avoir ?) : rechargez-la puis recommencez.",
  credit_note_category: "Choisissez le motif de l'avoir dans la liste.",
  transfer_nothing_to_file:
    "Aucun virement à mettre dans un fichier : ceux qui attendent sont retenus (motif affiché).",
  transfer_cash_not_covered:
    "Le solde du compte dédié ne couvre pas ce fichier (solde du dernier relevé, moins ce qui est déjà en route) : importez le dernier relevé, puis recommencez.",
  transfer_no_closing_balance:
    "Aucun relevé avec solde de clôture n'est importé pour ce compte : importez-en un d'abord.",
  transfer_not_paying_account:
    "Ce compte ne paie pas de fichier de virements (seul le compte dédié actif en euros).",
  transfer_already_downloaded:
    "Ce fichier a déjà été téléchargé : confirmez l'avertissement pour le télécharger de nouveau, et ne le déposez pas deux fois.",
  transfer_hash_mismatch:
    "Le fichier stocké ne correspond pas à celui qui a été généré : il n'est pas servi. Prévenez le support.",
  transfer_not_ready:
    "Le fichier est en cours d'écriture : réessayez dans quelques secondes.",
  transfer_not_downloaded:
    "Ce fichier n'a pas été téléchargé : il est simplement remplacé, sans attestation.",
  transfer_attestation_required:
    "Le fichier a été téléchargé : son annulation demande l'attestation qu'il n'a pas été déposé, ou que la banque l'a rejeté en entier.",
  transfer_debit_seen:
    "Un relevé montre déjà le débit d'un virement de ce fichier (la banque l'a exécuté) : rien n'est annulé (risque de double paiement).",
  // M2c-6b-3a (N): raised only with cancellation after download on (the commands refuse bank_booking_required before)
  transfer_unreferenced_debit_open: UNREFERENCED_DEBIT_OPEN,
  transfer_statement_not_imported:
    "Importez d'abord le relevé du jour d'exécution demandé : il doit montrer que la banque n'a pas débité ce virement.",
  transfer_version_changed:
    "Le fichier a changé depuis l'affichage de la page : rechargez-la.",
  transfer_already_sent: "Ce fichier est déjà marqué comme transmis.",
  transfer_pain_version: "Choisissez pain.001.001.09 ou pain.001.001.03.",
  payee_check_four_eyes:
    "Le signalement doit être levé par une autre personne : ni celle qui l'a enregistré, ni celles qui ont proposé ou confirmé cet IBAN.",
  payee_check_cleared: "Ce signalement est déjà levé.",
  // M2c-6a review (T1): a downloaded file, or one of its transfers, is cancelled with the statement's evidence and four eyes
  // review round 2 (D1): those days must be over — the statement imported after them (a CSV proves nothing of its last day)
  transfer_no_statement_evidence:
    "Importez d'abord le relevé du compte couvrant le jour d'exécution demandé et le jour ouvré suivant, une fois ces journées terminées (un relevé importé le jour même ne prouve rien pour ce jour, un CSV rien pour son dernier jour) : il doit montrer que la banque n'a rien débité (ou qu'elle a rejeté le virement).",
  transfer_same_person:
    "L'annulation doit être confirmée par une autre personne que celle qui l'a demandée (deux personnes, chacune avec sa double authentification).",
  transfer_cancel_already_requested:
    "Une demande d'annulation est déjà en cours : une autre personne doit la confirmer. Rechargez la page.",
  transfer_cancel_not_requested:
    "Aucune demande d'annulation n'est en cours (déjà confirmée ou retirée) : rechargez la page.",
  transfer_cancellation_request_required: `Ce fichier a été téléchargé : il ne se remplace plus d'un clic. Gardez-le tel quel ; ses virements restent en cours jusqu'à ce que leurs débits soient comptabilisés depuis le relevé bancaire (${FILE_BOOKED_WHEN}). Vérifiez le relevé et voyez avec la banque.`,
  transfer_not_in_downloaded_file:
    "Ce virement n'est plus dans un fichier téléchargé (déjà annulé, débité, ou son fichier remplacé) : rechargez la page.",
  transfer_not_live:
    "Ce fichier n'est plus en cours (remplacé, rejeté ou en échec) : rechargez la page.",
  transfer_late_reason_too_long:
    "Le motif du retard est trop long (2 000 caractères au plus).",
  payee_check_not_a_payout:
    "Un nom non concordant se signale sur un reversement (le titulaire de son compte de reversement).",
  // M2c-6a review (T2): the download re-ran the generation's checks and replaced the file
  transfer_file_stale:
    "Date d'exécution dépassée : le fichier n'a pas été servi et il est remplacé. Régénérez-le (nouveau numéro, nouvelle date).",
  transfer_file_blocked:
    "Des virements de ce fichier ne passent plus les contrôles depuis sa génération (IBAN changé, nom non concordant, montant plus couvert…) : le fichier n'a pas été servi et il est remplacé. Régénérez-le.",
  transfer_file_holds_cancelled:
    "Un virement de ce fichier a été annulé depuis son téléchargement : le fichier n'est plus servi et ne doit pas être déposé (ni marqué comme transmis). Gardez-le tel quel, vérifiez le relevé et voyez avec la banque.",
  // M2c-6a review, round 2 (D2, D3): one transfer is cancelled only from an executed file, on a batch debit only when it
  // singles it out
  transfer_file_not_executed:
    "Les relevés ne montrent aucun débit ni retour de ce fichier : la banque n'en a rien exécuté. N'annulez pas un virement seul (le fichier, toujours valable, le paierait encore) : gardez le fichier tel quel et voyez avec la banque.",
  transfer_batch_ambiguous:
    "La banque a débité ce lot en une seule ligne, sans le détail des virements, et d'autres virements du lot (un seul ou plusieurs ensemble) font le même montant que celui-ci : rien ne prouve lequel n'a pas été payé. Demandez à la banque le détail du lot avant d'annuler quoi que ce soit.",
  // M2c-6a review, round 3 (E2): what left the account already is never cancelled (it would be paid again)
  run_transfer_already_debited:
    "Un relevé montre déjà le débit du virement de ce reversement (sous sa référence, celle du virement qu'il remplace, ou dans une ligne groupée de son lot : la banque l'a exécuté plus tard malgré tout) : ne l'annulez pas, ses encaissements seraient reversés une seconde fois. Prévenez le support pour rattacher ce débit.",
  refund_already_debited:
    "Un relevé montre déjà le débit de ce remboursement (sous sa référence, celle du virement qu'il remplace, ou dans une ligne groupée de son lot : la banque l'a exécuté plus tard malgré tout) : ne l'annulez pas, il serait remboursé une seconde fois. Prévenez le support pour rattacher ce débit.",
  // M2c-6a review, round 4 (G2): the debit of a re-issued refund's old reference, while the re-issue is in a downloaded
  // file — that file would refund it again; (G4) a downloaded file holding a transfer that left the account already
  // review round 6 (G2's rule, now): only its transfer's own reference, or a batch line of its own lot in that file;
  // round 7 (the founder's decision on N1 (b)): or a line with no reference at all, unless the refund was re-issued —
  // what the line carries, never « refunded a second time » (not so while nothing is re-issued)
  refund_reissue_in_downloaded_file:
    "Ce débit porte la référence d'un autre virement ou d'un autre lot (ou, pour un remboursement réémis, ne porte aucune référence) : il ne peut pas exécuter ce remboursement, dont le virement est dans un fichier déjà téléchargé. Ne le rattachez pas à ce remboursement ; gardez le fichier tel quel, vérifiez le relevé et voyez avec la banque (prévenez le support).",
  // M2c-6b-3a review round 1 (DP-1, DP-2): raised only once cancellation after download is on
  refund_cancelled_transfer_matches:
    "Ce débit ne porte aucune de nos références, et un virement de ce montant annulé après téléchargement (le remboursement d'un autre paiement, un reversement ou une quote-part du cabinet) peut en être l'exécution tardive : il ne peut pas être rattaché à ce remboursement. Demandez à la banque le détail de ce débit et prévenez le support ; le remboursement reste en attente d'ici là.",
  transfer_file_holds_debited:
    "Un virement de ce fichier a déjà quitté le compte (débité sous la référence du virement qu'il remplace, ou dans une ligne groupée de son lot) : le fichier n'est plus servi — déposé, il le paierait une seconde fois. Ne le déposez pas ; demandez à la banque de ne pas exécuter ce fichier s'il a été déposé, et prévenez le support.",
  // M2c-6b-1 review (legal-texts#3): a payout's debit is booked from the statement, never a « rejection » no line shows
  run_payout_in_downloaded_file: `Le virement de ce reversement est dans un fichier déjà téléchargé : il reste en cours jusqu'à ce que son débit soit comptabilisé depuis le relevé bancaire (${PAYOUT_BOOKED_WHEN}), et le reversement ne peut pas être annulé d'ici là (l'annulation après téléchargement n'est pas encore disponible). ${PAYOUT_NOT_EXECUTED} Gardez le fichier tel quel, vérifiez le relevé, voyez avec la banque et prévenez le support.`,
  // M2c-6a review (T3): a refund the transfer file cannot carry
  refund_payee_name_not_epc:
    "Le nom du bénéficiaire doit contenir au moins une lettre latine ou un chiffre (le format SEPA n'accepte que l'alphabet latin de base).",
  refund_iban_not_sepa:
    "Cet IBAN est hors de la zone SEPA : le remboursement ne peut pas partir dans un fichier de virements. Choisissez « Je l'exécute moi-même ».",
  // M2c-6b-1 review round 2 (L6): booked from the statement (its debit, then its return), never a « rejection » read
  refund_in_downloaded_file: `Le virement de ce remboursement est dans un fichier déjà téléchargé : il reste en cours jusqu'à ce que son débit soit comptabilisé depuis le relevé bancaire (${REFUND_BOOKED_WHEN}), et le remboursement ne peut pas être annulé d'ici là (l'annulation après téléchargement n'est pas encore disponible). ${REFUND_RETURNED} ${REFUND_NOT_EXECUTED} Gardez le fichier tel quel, vérifiez le relevé, voyez avec la banque et prévenez le support.`,
  // M2c-6a review, round 5 (fail-closed): the cancellation of a downloaded file, or of one of its transfers, is off
  transfer_bank_booking_required: `Un fichier téléchargé ne peut pas encore être annulé dans Collectoo, ni un de ses virements : ils restent en cours jusqu'à ce que leurs débits soient comptabilisés depuis le relevé bancaire (${FILE_BOOKED_WHEN}). ${FILE_TRANSFER_NOT_EXECUTED} Gardez le fichier tel quel ; si la banque n'a pas exécuté un virement, vérifiez le relevé et voyez avec la banque.`,
  // review round 6: a file the bank executed, in full or in part, is not served again (whatever the switch)
  transfer_file_executed:
    "La banque a déjà exécuté ce fichier, en tout ou partie (un relevé montre le débit de l'un de ses virements ou de son lot) : il n'est plus servi. Ne le déposez plus : déposé de nouveau, il paierait une seconde fois.",
  // M2c-6b-1 review (money-1, K1): the database's hint, in the page's words (and the one link a batch line takes)
  own_transfer_line:
    "Cette ligne est un débit ou un retour de nos propres virements (reversement, quote-part du cabinet, ligne groupée d'un lot de nos fichiers) : elle se comptabilise depuis le relevé, automatiquement à l'import ou par l'équipe dans « Débits et retours » (débit d'un reversement, virement hors reversement, virement au compte propre, virement revenu), sinon elle attend le détail de la banque. Elle ne se rattache pas à un paiement, ni à un remboursement (sauf la ligne groupée d'un lot de remboursements, à un remboursement de ce lot dont le fichier est déjà téléchargé), et ne se classe pas sans comptabiliser.",
  // review round 3 (M1, M2): public.release_own_credit's and the top-up's refusal of a credit carrying our RMT/SWP id
  own_credit_own_transfer_line:
    "Ce crédit porte la référence de l'un de nos propres virements (reversement ou quote-part du cabinet) qui revient, ou celle de l'un des lots de nos fichiers. Il se comptabilise depuis le relevé, automatiquement à l'import quand la banque le signale comme un retour, sinon par l'équipe dans « Débits et retours » (« Virement revenu »), sinon il attend le détail de la banque. Il ne devient ni le paiement d'un débiteur ni un approvisionnement. Vérifiez dans la banque ; la ligne reste dans « À classer » d'ici là.",
  // review round 4 (N2): public.release_own_credit's refusal of a credit carrying our TOP id
  own_credit_top_up_line:
    "Ce crédit porte la référence de l'un de nos approvisionnements (TOP…) : c'est l'argent du cabinet, jamais le paiement d'un débiteur. Il se comptabilise comme « Approvisionnement par le compte propre » : automatiquement quand il correspond à l'approvisionnement demandé, sinon par l'équipe.",
  // review round 4 (N1): public.assign_payment's refusal of a payment whose bank line carries one of our transfers' ids
  // M2c-6b-2a (critic L10, founder Q13's default); M2c-7e-1 (plan §7.3, D10): no undo path — Collectoo does not book it
  // as that return (a recorded payment is not undone; the P0 alert own_transfer_payment is the tripwire)
  payment_own_transfer_line:
    "Ce paiement vient d'une ligne qui porte la référence de l'un de nos propres virements (reversement, quote-part du cabinet, lot de nos fichiers) : c'est ce virement qui revient, pas le paiement d'un débiteur. Il ne s'affecte à aucun dossier, et Collectoo ne le comptabilise pas comme le retour de ce virement (un paiement enregistré ne se défait pas) : prévenez le support.",
  // review round 5 (Q4): public.resolve_duplicate's refusal (its hint, in the page's words): the line stays held
  duplicate_own_transfer_line:
    "Cette ligne porte la référence de l'un de nos propres virements (reversement, quote-part du cabinet, lot de nos fichiers) : c'est ce virement qui revient, jamais le paiement d'un débiteur. Lue ainsi avant la correction de l'import, elle ne peut être ni libérée comme un paiement ni comptabilisée comme ce retour : elle reste dans « Doublons possibles ». Prévenez le support.",
  // M2c-6b-2c (plan §4.1; critic L8): public.link_debit's guards — the line is booked with « Comptabiliser… »
  // (review 6b-2c round 3: also a payout returned or cancelled the bank may have executed, never « en cours » alone)
  payout_candidate:
    "Cette ligne a le montant d'un virement du cabinet (reversement, quote-part ou remboursement en cours, ou reversement annulé ou revenu que la banque a pu exécuter) et ne porte pas sa référence : elle ne se classe pas sans comptabiliser. Si c'est ce virement, comptabilisez-la avec « Comptabiliser… » ; sinon, demandez le détail à la banque.",
  // review 6b-2c round 3 (fix2-notdone:fee-explanation-text): the same refusal on a line « Comptabiliser… » does not
  // offer (a debit the bank flags as a return: guardRefusalCode)
  payout_candidate_not_bookable:
    "Cette ligne a le montant d'un virement du cabinet (en cours, ou annulé ou revenu que la banque a pu exécuter) et ne porte pas sa référence : elle ne se classe pas sans comptabiliser. Si c'est le paiement d'un débiteur que sa banque reprend, liez-la à ce paiement avec « Retour du paiement … » ; sinon, demandez le détail à la banque et prévenez le support.",
  client_payout_line:
    "Ce débit va vers un compte de reversement d'un client : il se comptabilise comme « Virement hors reversement » (ou comme le débit de son reversement en cours).",
  own_transfer_out_line:
    "Un virement vers notre compte propre se comptabilise (« Virement au compte propre »), il ne se classe pas sans comptabiliser.",
  // M2c-7e-2 (plan §7.3 [check 3]): link_debit on a credit held because its CSV label cites one of our transfers;
  // M2c-7e-3: its exits, the actions « À classer » offers on it
  label_reference_line:
    "Le libellé cite l'un de nos virements : cette ligne ne se lie à aucun paiement et ne se classe pas sans comptabiliser. Classez-la avec « Oui, c'est son retour », « Règlement du client » ou « Paiement d'un débiteur ».",
  // review round 3 (top-cited-line-lists-a-return-exit): the same refusal when the transfer cited is our top-up
  // (label_reference_top_up_line) — a top-up has no return exit (plan §7.3); M2c-7e-3 (founder Q15's added question,
  // default a): that top-up itself, with no sending account and at its amount
  label_reference_top_up_line:
    "Le libellé cite l'un de nos approvisionnements : cette ligne ne se lie à aucun paiement et ne se classe pas sans comptabiliser. Classez-la avec « Règlement du client » ou « Paiement d'un débiteur » (ou, sans compte émetteur et du même montant, « C'est cet approvisionnement »).",
  // M2c-7e-3 (the fourth exit): book_top_up_credit naming another TOP than the one the line's label cites
  top_up_credit_not_cited: "Seul l'approvisionnement cité dans le libellé peut être rattaché à cette ligne.",
  unknown:
    "L'action a échoué. Réessayez ; si le problème persiste, contactez le support.",
};

/** Code for an error raised by a boarding command (order matters: most specific first). */
export function commandErrorCode(message: string): ErrorCode {
  if (message.includes("not allowed")) return "not_allowed";
  if (message.includes("cut-off date is required")) return "cut_off_required";
  if (message.includes("cut-off date cannot be in the future"))
    return "cut_off_future";
  if (message.includes("roll it back and board the file again"))
    return "opening_plan_missing";
  if (
    message.includes("opening balances do not reconcile") ||
    message.includes("without an opening plan")
  )
    return "opening_mismatch";
  if (message.includes("do not reconcile")) return "totals_mismatch";
  if (message.includes("reason is required")) return "reason_required";
  if (message.includes("CPCE R124-3")) return "mandate_missing";
  if (message.includes("not ready for confirmation")) return "not_ready";
  if (message.includes("same target")) return "duplicate_target";
  if (message.includes("another file with this name")) return "name_taken";
  if (
    message.includes("only be added to a draft batch") ||
    message.includes("control totals can only change")
  )
    return "already_submitted";
  if (message.includes("unsupported file type")) return "unsupported_type";
  if (message.includes("not uploaded yet")) return "missing_upload";
  if (
    message.includes("expected") ||
    message.includes("cannot be abandoned") ||
    message.includes("only a committed")
  )
    return "state_changed";
  if (message.startsWith("ledger:")) return "ledger_rejected";
  return "unknown";
}

/**
 * M2c-6b-3a (plan §4, T6), review round 1 (LD-4, pages-texts-8): a run whose payout is in a downloaded file is cancelled
 * only once that transfer is cancelled on evidence; once its debit is booked the run is « Comptabilisé » (no longer
 * cancellable) and the credit note becomes possible.
 */
export const CREDIT_NOTE_IN_FLIGHT_ON = `Un reversement validé compense cette facture sur son virement, dont le débit n'est pas encore comptabilisé : pas d'avoir d'ici là. Tant que ce virement n'est dans aucun fichier téléchargé, le reversement peut aussi être annulé ; ensuite il ne peut l'être qu'une fois son virement annulé, relevés à l'appui (deux personnes). Sinon l'avoir est possible dès que son débit est comptabilisé depuis le relevé (${PAYOUT_BOOKED_WHEN}).`;
export const CREDIT_NOTE_RUN_IN_FLIGHT_ON = `Le reversement qui a émis cette facture est validé, mais le débit de son virement n'est pas encore comptabilisé : pas d'avoir d'ici là. Tant que son virement n'est dans aucun fichier téléchargé, il peut aussi être annulé (ce qui rectifierait toute la facture) ; ensuite il ne peut l'être qu'une fois son virement annulé, relevés à l'appui (deux personnes). Sinon l'avoir est possible dès que son débit est comptabilisé depuis le relevé (${PAYOUT_BOOKED_WHEN}).`;

/**
 * M2c-6b-3a (plan §4, T4–T7, T19): the refusals whose words depend on cancellation after download — true once 6b-3b
 * switches it on (the pages read the flag: public.cancellation_after_download). The texts above stay those of the
 * switch off, unchanged.
 */
const ERROR_TEXT_ON: Partial<Record<ErrorCode, string>> = {
  run_already_sent: `Le virement de ce reversement est dans un fichier déjà téléchargé : pour annuler le reversement, faites d'abord annuler ce virement depuis la page du fichier (« Virement refusé par la banque » ou l'annulation du fichier, relevés à l'appui, confirmée par une autre personne) ; sinon il reste en cours jusqu'à ce que son débit soit comptabilisé depuis le relevé bancaire (${PAYOUT_BOOKED_WHEN}).`,
  run_payout_in_downloaded_file: `Le virement de ce reversement est dans un fichier déjà téléchargé : pour annuler le reversement, faites d'abord annuler ce virement depuis la page du fichier (« Virement refusé par la banque » ou l'annulation du fichier, relevés à l'appui, confirmée par une autre personne) ; sinon il reste en cours jusqu'à ce que son débit soit comptabilisé depuis le relevé bancaire (${PAYOUT_BOOKED_WHEN}). ${PAYOUT_NOT_EXECUTED_ON}`,
  refund_in_downloaded_file: `Le virement de ce remboursement est dans un fichier déjà téléchargé : pour annuler le remboursement, faites d'abord annuler ce virement depuis la page du fichier (« Virement refusé par la banque » ou l'annulation du fichier, relevés à l'appui, confirmée par une autre personne) ; sinon il reste en cours jusqu'à ce que son débit soit comptabilisé depuis le relevé bancaire (${REFUND_BOOKED_WHEN}). ${REFUND_RETURNED} ${REFUND_NOT_EXECUTED_ON}`,
  // review round 1 (LD-4, pages-texts-8): once the payout's debit is booked the run is « Comptabilisé » and can no longer
  // be cancelled — only the credit note becomes possible then
  credit_note_in_flight: CREDIT_NOTE_IN_FLIGHT_ON,
  credit_note_run_in_flight: CREDIT_NOTE_RUN_IN_FLIGHT_ON,
  // review round 1 (LD-3, pages-texts-3): a debit without our references only may be the earlier transfer's execution
  run_transfer_already_debited: `Un relevé montre déjà le débit du virement de ce reversement (sous sa référence, celle du virement qu'il remplace, ou dans une ligne groupée de son lot : la banque l'a exécuté plus tard malgré tout), ${UNREFERENCED_PREDECESSOR} : ne l'annulez pas, ses encaissements seraient reversés une seconde fois. ${UNREFERENCED_EXIT}`,
  refund_already_debited: `Un relevé montre déjà le débit de ce remboursement (sous sa référence, celle du virement qu'il remplace, ou dans une ligne groupée de son lot : la banque l'a exécuté plus tard malgré tout), ${UNREFERENCED_PREDECESSOR} : ne l'annulez pas, il serait remboursé une seconde fois. ${UNREFERENCED_EXIT}`,
  // review round 1 (pages-texts-4): D's reason too (a transfer of that amount cancelled after download may be the line)
  refund_reissue_in_downloaded_file:
    "Ce débit porte la référence d'un autre virement ou d'un autre lot, ou ne porte aucune de nos références alors que ce remboursement en remplace un autre ou qu'un virement de ce montant annulé après téléchargement (remboursement, reversement ou quote-part du cabinet) peut en être l'exécution tardive : il ne peut pas exécuter ce remboursement, dont le virement est dans un fichier déjà téléchargé. Ne le rattachez pas à ce remboursement : attendez la ligne qui porte sa référence RFD ou celle de son lot (relevé camt.053) ; sinon demandez à la banque le détail de ce débit et prévenez le support.",
  transfer_cancellation_request_required:
    "Ce fichier a été téléchargé : il ne se remplace plus d'un clic. Demandez son annulation, relevés à l'appui ; une autre personne la confirme.",
  transfer_file_holds_debited:
    "Un virement de ce fichier a peut-être déjà quitté le compte (débité sous la référence du virement qu'il remplace, dans une ligne groupée de son lot ou sans référence), ou un virement annulé du même client ou du même paiement a été débité en retard, ou la quote-part du cabinet de ce fichier a déjà été virée par une quote-part annulée exécutée en retard : le fichier n'est plus servi — déposé, il paierait une seconde fois. Ne le déposez pas ; demandez à la banque de ne pas exécuter ce fichier s'il a été déposé, et comptabilisez le débit en cause dans « Débits et retours ».",
};

/** The page's words for a refusal; `cancellationAfterDownload` (the flag the page read) picks the « on » variant. */
export function errorText(code: ErrorCode, opts?: { cancellationAfterDownload?: boolean }): string {
  if (opts?.cancellationAfterDownload) {
    const on = ERROR_TEXT_ON[code];
    if (on) return on;
  }
  return ERROR_TEXT[code] ?? ERROR_TEXT.unknown;
}

/** Result of a server action called from an ActionForm; `detail`, the app's own French words shown after the error's
 * (M3b-3 review round 1, UI-11: the schedule line it cannot read), never a raw message. */
export type ActionResult = { ok: true } | { error: ErrorCode; detail?: string };

/** Percentages in French notation: 0.925 -> "92,5 %". */
export function formatPct(ratio: number): string {
  return new Intl.NumberFormat("fr-FR", {
    style: "percent",
    maximumFractionDigits: 1,
  }).format(ratio);
}
