/**
 * M3b-1 (design docs/design/m3-calculation.md §13; plan docs/design/m3b-1-plan.md §6): the file page's cards in French —
 * « Solde et calcul » (the engine's figures beside the ledger's), « Faits de calcul » (the facts recorded and the form
 * that adds one) and « Conditions ». Pure. Amounts are integer cents as text (public.account_calc_card), formatted from a
 * BigInt, never a JS number; rates are decimal strings or integer micro-percents as text.
 *
 * A figure of a pack TO VALIDATE is « Calcul indicatif », never « Solde dû »: only a validated version activated for the
 * servicer and a file « à jour » give a balance owed (design §7.7.5).
 */
import { componentLabel } from "@/lib/payments/allocation";
import { money } from "@/lib/payments/statements";
import { formatRateMicro } from "@/lib/rates";
import { rateFromText } from "./accessories";

export type Reason = {
  state: string;
  reason: string;
  item_id?: string | null;
  component?: string | null;
  since?: string | null;
  detail?: string | null;
};

export type Note = { code: string; item_id?: string | null; component?: string | null; date?: string | null; detail?: string | null };

/** public.account_engine_summary as public.account_calc_card gives it (amounts as text). */
export type Summary = {
  as_of: string;
  status: string;
  computable: boolean;
  final: boolean;
  pack_state: string | null;
  /** the version used: its code, first day (ISO) and revision (public.account_calc_card) */
  pack: { code: string; effective_from: string; revision: number } | null;
  principal_minor: string | null;
  interest_minor: string | null;
  indemnity_minor: string | null;
  other_minor: string | null;
  total_minor: string | null;
  ledger_principal_minor: string;
  ledger_interest_minor: string;
  ledger_indemnity_minor: string;
  ledger_other_minor: string;
  ledger_total_minor: string;
  pending_minor: string | null;
  frozen_from: string | null;
  reasons: Reason[];
  notes: Note[];
  computed_at: string;
};

export const frDate = (iso: string) => iso.slice(0, 10).split("-").reverse().join("/");

/** « 2027-H1 » → « 1ᵉʳ semestre 2027 »; a day → its semester. */
export function semesterWords(value: string): string {
  const m = /^(\d{4})-H([12])$/.exec(value);
  const [year, half] = m ? [m[1], m[2]] : [value.slice(0, 4), Number(value.slice(5, 7)) <= 6 ? "1" : "2"];
  return `${half === "1" ? "1ᵉʳ" : "2ᵈ"} semestre ${year}`;
}

/** « 5.00 % » → « 5,00 % ». */
const percentWords = (text: string) => text.trim().replace(".", ",");

const itemRef = (id: string | null | undefined, refs: Map<string, string>) => (id ? (refs.get(id) ?? id) : "");

/** The interest-family components (collectoo_worker.engine.packs.COMPONENTS, family « interest »; the worker's
 * test_card_wiring compares both lists). */
export const INTEREST_COMPONENTS = [
  "accrued_interest",
  "capitalised_interest",
  "contractual_interest",
  "late_interest",
  "late_penalty",
  "legal_interest",
] as const;
const isInterest = (component: string | null | undefined) =>
  (INTEREST_COMPONENTS as readonly string[]).includes(component ?? "");

// -- « Solde et calcul » -----------------------------------------------------------------------------------------------

export function headline(s: Summary): string {
  return `${s.final ? "Solde dû" : "Calcul indicatif"} au ${frDate(s.as_of)}`;
}

/** « b2b_invoice.commercial_b2b du 26/04/2019 (r1) »: a version named with its first day in French. */
export function packLabel(p: { code: string; effective_from: string; revision: number }): string {
  return `${p.code} du ${frDate(p.effective_from)} (r${p.revision})`;
}

/** Why the figures are not a balance owed; null when they are. */
export function packNotice(s: Summary): string | null {
  if (s.final) return null;
  const tail = "ces montants sont indicatifs et ne sont pas un solde dû.";
  const label = s.pack ? packLabel(s.pack) : "";
  switch (s.pack_state) {
    case "to_validate":
      return `Barème ${label} à valider : ${tail}`;
    case "validated":
      return `Barème ${label} validé, pas encore activé pour le cabinet : ${tail}`;
    case "active":
      return `Barème ${label} activé, calcul non à jour : ${tail}`;
    default:
      return "Aucun barème pour ce type de créance : rien n'est calculé.";
  }
}

export type SummaryRow = { label: string; computed: string; ledger: string };

/** The engine's figure beside the ledger's (« dont comptabilisé »); « – » where nothing is computed. */
export function summaryRows(s: Summary, currency: string): SummaryRow[] {
  const computed = s.computable && s.total_minor !== null;
  const row = (label: string, engine: string | null, ledger: string): SummaryRow => ({
    label,
    computed: computed ? money(engine, currency) : "–",
    ledger: money(ledger, currency),
  });
  return [
    row("Principal", s.principal_minor, s.ledger_principal_minor),
    row("Intérêts et pénalités", s.interest_minor, s.ledger_interest_minor),
    row("Indemnités", s.indemnity_minor, s.ledger_indemnity_minor),
    row("Frais et autres", s.other_minor, s.ledger_other_minor),
    row("Total", s.total_minor, s.ledger_total_minor),
  ];
}

const STOP_CAUSE: Record<string, string> = {
  collective_proceeding_opened: "procédure collective",
  surendettement_admissible: "surendettement",
  judgment: "jugement",
};

const INPUT_WORDS: Record<string, string> = {
  "creditor_terms.penalty_clause": "clause de pénalités des CGV non enregistrée",
  "creditor_terms.cgv_rate_percent": "taux des CGV non enregistré",
  "creditor_terms.cgv_legal_multiple": "multiple du taux légal des CGV non enregistré",
  // M3b-4 review round 1 (UI-7): the loan packs' required terms
  "contract_terms.contract_rate_percent": "taux du contrat non enregistré",
  "contract_terms.rate_type": "nature du taux du contrat (fixe ou variable) non enregistrée",
};

/** One reason in words, an item named by its reference. */
export function reasonText(r: Reason, refs: Map<string, string>): string {
  const ref = itemRef(r.item_id, refs);
  const detail = r.detail ?? "";
  switch (r.reason) {
    case "input_missing":
      if (detail === "item.due_date") return `échéance de la facture ${ref} inconnue`;
      return INPUT_WORDS[detail] ?? `donnée requise manquante (${detail})`;
    case "due_date_missing":
      return `échéance de la facture ${ref} inconnue`;
    case "input_invalid":
      return `donnée invalide (${detail})`;
    case "input_not_allowed":
      return `cas hors du champ du barème (${detail})`;
    case "legal_date_missing":
      return "date légale à saisir (procédure collective ou surendettement)";
    case "rate_missing": {
      const [index, semester] = detail.split(" ");
      const name = index === "ecb_mro" ? "taux BCE" : "taux d'intérêt légal";
      return `${name} du ${semesterWords(semester ?? "")} non chargé`;
    }
    case "owner_category_missing":
      return "catégorie du créancier inconnue (taux d'intérêt légal)";
    case "rate_precision":
      return "taux non exprimable au millionième de point";
    case "judgment":
      return `jugement du ${frDate(r.since ?? "")}`;
    case "public_body":
      return "débiteur personne publique (intérêts moratoires de la commande publique)";
    case "creditor_terms_differ":
      return "factures du dossier sous deux versions différentes des CGV";
    case "invoice_issue_date_missing":
      return `date d'émission de la facture ${ref} inconnue`;
    case "claim_policy_item_scope":
      return "accessoires réclamés fixés pour une seule facture : non pris en charge";
    case "contract_terms_item_scope":
      return "conditions du contrat fixées pour une seule facture : non prises en charge";
    case "pack_version_missing":
      return "aucun barème pour ce type de créance";
    case "pack_content_mismatch":
      return "barème enregistré illisible";
    case "ledger_unsupported":
      return "écriture comptable non prise en charge par le calcul";
    case "servicing_start_missing":
      return "date de reprise inconnue";
    case "outside_coverage": {
      // M3b-4 review round 1 (UI-8): `contract_date_from|contract_date_before:<limit>:<the contract's date>`
      const [bound, limit, contract] = detail.split(":");
      if (!limit || !contract) return "période hors du champ du barème";
      const span = bound === "contract_date_before" ? `avant le ${frDate(limit)}` : `à partir du ${frDate(limit)}`;
      return `contrat conclu le ${frDate(contract)}, hors du champ de ce barème (contrats conclus ${span}) : vérifiez la date du contrat et le régime du dossier`;
    }
    case "schedule_missing":
      return `tableau d'amortissement manquant${of(ref)} : importez celui du contrat ou enregistrez le capital emprunté dans ses conditions`;
    case "schedule_replaced": {
      // M3b-4 review round 5 (new:figures-read-a-replaced-table): the loan's recorded table replaced on `since` by a
      // rescheduling or measures (`detail`: its kind) whose own table is not recorded; the figures stop at that day.
      // Review round 6 (new:payment-after-replacement-imputes-capital-not-yet-due): but a payment still takes what was
      // due the day before, the capital not yet due then staying held (`not_yet_due_capital`)
      const w = restartWords(detail);
      return `${w.name} du ${frDate(r.since ?? "")}${of(ref)} : le tableau d'amortissement ${w.puts} n'est pas importé ; rien n'est plus calculé du prêt à partir de cette date, sinon l'imputation des paiements sur ce qui était échu la veille : importez ce tableau (« Importer le tableau d'amortissement », dans « Conditions »)`;
    }
    case "schedule_same_day_replacement": {
      // M3b-4 review round 7 (new:contract-table-replaced-on-its-first-due-date-read-as-put-in-place): the recorded
      // table's first instalment falls on the replacement's day, so it may be the table it put in place or the one it
      // replaced on its first day; the figures stop at that day as for a replaced table (claims less), never « n'est pas
      // importé »
      const w = restartWords(detail);
      return `${w.name} du ${frDate(r.since ?? "")}${of(ref)}, jour de la première échéance du tableau d'amortissement enregistré : nos données ne disent pas si ce tableau est celui ${w.puts} ou celui ${w.replaces} ; rien n'est plus calculé du prêt à partir de cette date, sinon l'imputation des paiements sur ce qui était échu la veille, à vérifier : s'il est celui ${w.replaces}, importez celui ${w.puts} (« Importer le tableau d'amortissement », dans « Conditions »)`;
    }
    case "not_computable":
      return "calcul impossible";
    case "facts_refused":
      return "faits du dossier incohérents (à corriger)";
    case "notice_missing":
      return `aucune mise en demeure saisie avec sa pièce${of(ref)}`;
    case "notice_without_receipt":
      return `mise en demeure enregistrée sans date de réception${of(ref)}`;
    case "notice_before_due_date":
      return `mise en demeure reçue au plus tard le jour de l'échéance${of(ref)} (question ouverte OQ-102)`;
    case "acceleration_missing":
      return `déchéance du terme connue du seul fichier du cédant${of(ref)} : à enregistrer avec sa pièce`;
    case "acceleration_not_justified":
      // M3b-3 (brief B6): the rule's named cause, worded as what ops should do — the same words on every loan pack
      return detail
        ? `déchéance du terme${of(ref)} non retenue : ${accelerationCause(detail)}`
        : `déchéance du terme enregistrée${of(ref)}, non retenue : ses conditions préalables ne sont pas toutes établies dans les faits de calcul`;
    case "acceleration_undetermined":
      // M3b-3 (brief B2, B3): the readings of the notice's delay differ; what decides is named
      return `déchéance du terme${of(ref)} indéterminée : selon la lecture, l'arriéré a été réglé ou non dans le délai de la mise en demeure (${detail
        .split(",")
        .map(readingToken)
        .join(" ; ")}) ; à trancher, rien n'est compté d'elle d'ici là (question ouverte OQ-108)`;
    case "schedule_mismatch":
      return `échéance enregistrée dans les conditions du contrat différente de celle du tableau reconstitué${of(ref)} : importez le tableau d'amortissement du contrat`;
    case "contract_date_missing":
      return "date du contrat inconnue (le barème s'applique selon cette date)";
    case "pack_versions_differ":
      return "deux versions différentes du barème s'appliquent au dossier : non pris en charge";
    case "currency":
      return `devise du dossier différente de celle du montant fixé par le barème${of(ref)}`;
    case "surendettement_measures":
      return `mesures de surendettement du ${frDate(r.since ?? "")}`;
    case "collective_proceeding_opened":
      // the professional loan's hors calcul (M3b-3): a liquidation (C. com. L641-3, the first sentence of L622-28 only)
      return `liquidation judiciaire ouverte le ${frDate(r.since ?? "")} (C. com. L641-3) : les intérêts du prêt ne sont plus calculés`;
    case "interest_forfeiture":
      return `déchéance du droit aux intérêts du ${frDate(r.since ?? "")}`;
    case "judicial_delay":
      return `délai de grâce du ${frDate(r.since ?? "")} avec taux réduit par le juge ou paiements imputés d'abord sur le capital`;
    case "rate_type":
      return `taux du contrat variable ou actuariel (non calculé) depuis le ${frDate(r.since ?? "")}`;
    default:
      return r.reason;
  }
}

/** « (F-1) » after a reason about one item; nothing for the file's. */
function of(ref: string): string {
  return ref ? ` (${ref})` : "";
}

/** Why the notice an acceleration rests on does not justify it (collectoo_worker.engine.rules.acceleration_cause),
 * worded as what ops should do (brief B6). */
export const ACCELERATION_CAUSES = [
  "no_notice",
  "notice_not_found",
  "notice_from_tape",
  "other_loan",
  "no_receipt",
  "notice_without_delay",
  "notice_delay_zero",
  "delay_not_expired",
] as const;

export function accelerationCause(detail: string): string {
  const [cause, received, last] = detail.split(":");
  switch (cause) {
    case "no_notice":
      return "aucune mise en demeure préalable n'y est rattachée ; corrigez la déchéance et rattachez la mise en demeure restée sans effet (Cass. 1re civ. 3 juin 2015).";
    case "notice_not_found":
      return "la mise en demeure rattachée a été annulée ; corrigez la déchéance et rattachez une mise en demeure en vigueur.";
    case "notice_from_tape":
      return "la mise en demeure rattachée n'est connue que du fichier du cédant ; enregistrez-la avec sa pièce, puis la déchéance qui la cite.";
    case "other_loan":
      return "la mise en demeure rattachée vise un autre prêt ; rattachez celle de ce prêt.";
    case "no_receipt":
      return "la mise en demeure rattachée n'a pas de date de réception, sans laquelle aucun délai ne court ; corrigez-la avec sa date de réception.";
    case "notice_without_delay":
      return "la mise en demeure rattachée n'indique pas de délai de régularisation ; corrigez-la avec le délai qu'elle laissait.";
    case "notice_delay_zero":
      return "la mise en demeure rattachée laisse un délai de 0 jour ; une déchéance n'est retenue qu'après un délai de régularisation resté sans effet.";
    case "delay_not_expired":
      return `la mise en demeure reçue le ${frDate(received ?? "")} laissait jusqu'au ${frDate(last ?? "")} pour régulariser ; une déchéance n'est retenue qu'après ce jour : enregistrez-la à une date postérieure (question ouverte OQ-106).`;
    default:
      return `${cause}.`;
  }
}

const PENDING_STATE: Record<string, string> = {
  matched: "rapproché, non imputé",
  partially_allocated: "partiellement imputé",
  unmatched_candidate: "non rapproché, ce dossier parmi ses candidats",
  held_other_file: "reste d'un paiement retenu sur un autre dossier du débiteur",
  direct_requested: "paiement direct en cours de comptabilisation",
  direct_refused: "paiement direct refusé à la comptabilisation, à classer",
};

/** What decides an undetermined acceleration (collectoo_worker.engine.readings tokens), one by one. */
export const READING_TOKENS = [
  "payment_date",
  "payment_pending",
  "payment_taken_back",
  "before_servicing_start",
  "payments_beyond_three",
  "payment_moves_beyond_three",
  "several_loans_pending",
  "several_loans_taken_back",
  "schedule_missing",
] as const;

export function readingToken(token: string): string {
  const [kind, a, b] = token.split(":");
  switch (kind) {
    case "payment_date":
      return `paiement comptabilisé le ${frDate(a ?? "")}, valeur le ${frDate(b ?? "")}`;
    case "payment_pending":
      return `paiement non imputé du ${frDate(a ?? "")} (${PENDING_STATE[b ?? ""] ?? b})`;
    case "payment_taken_back":
      return `paiement du ${frDate(a ?? "")} désimputé`;
    case "before_servicing_start":
      return `paiements reçus par le cédant avant la reprise, délai jusqu'au ${frDate(a ?? "")}`;
    case "payments_beyond_three":
      return `${a} paiements incertains dans le délai : au-delà de trois, la déchéance n'est pas comptée`;
    case "payment_moves_beyond_three":
      return `paiement du ${frDate(a ?? "")} réimputé plus de trois fois : la déchéance n'est pas comptée`;
    case "several_loans_pending":
      return "plusieurs prêts au dossier et un paiement non imputé daté dans le délai";
    case "several_loans_taken_back":
      return "plusieurs prêts au dossier et un paiement désimputé dans le délai";
    case "schedule_missing":
      return "tableau d'amortissement manquant";
    default:
      return token;
  }
}

export type Chip = { label: string; tone: "ok" | "warn" | "error" | "neutral" };

/** What ops record to unblock a file (an action, worded as one), by the input the pack requires. */
const INPUT_ACTION: Record<string, string> = {
  "creditor_terms.penalty_clause": "enregistrer la clause de pénalités des CGV du client",
  "creditor_terms.cgv_rate_percent": "enregistrer le taux des CGV du client",
  "creditor_terms.cgv_legal_multiple": "enregistrer le multiple du taux légal des CGV du client",
  "contract_terms.contract_rate_percent": "enregistrer le taux du contrat dans ses conditions",
  "contract_terms.rate_type": "enregistrer la nature du taux (fixe ou variable) dans les conditions du contrat",
};

/** The card's status, worded from its first reason (the worst state first). An expected state (no pack yet for the
 * claim type) is neutral, never an error; a missing CGV clause says what to record. */
export function statusChip(s: Summary, refs: Map<string, string> = new Map()): Chip {
  const first = (state: string) => s.reasons.find((r) => r.state === state);
  if (s.status === "blocked") {
    const r = first("blocked");
    if (r?.reason === "pack_version_missing") {
      return { label: "Non calculé : pas encore de barème pour ce type de créance", tone: "neutral" };
    }
    if (r?.reason === "input_missing" && r.detail && INPUT_ACTION[r.detail]) {
      return { label: `À compléter : ${INPUT_ACTION[r.detail]}`, tone: "warn" };
    }
    return { label: r ? `Bloqué : ${reasonText(r, refs)}` : "Bloqué", tone: "error" };
  }
  if (s.status === "hors_calcul") {
    const r = first("hors_calcul");
    return { label: r ? `Hors calcul : ${reasonText(r, refs)}` : "Hors calcul", tone: "neutral" };
  }
  if (s.status === "provisional") {
    const r = first("provisional");
    return { label: r ? `Provisoire : ${reasonText(r, refs)}` : "Provisoire", tone: "warn" };
  }
  return { label: "Calcul à jour", tone: "ok" };
}

/** The note codes the replay writes (collectoo_worker.engine.replay `_note`) and the loader's (collectoo_worker.engine_db
 * `_dated`: `payment_value_date`), each worded below. */
export const NOTE_CODES = [
  "below_floor",
  "stopped",
  "seller_included",
  "charge_held",
  "not_claimed",
  "before_cutoff",
  "barred",
  "charge_in_stop",
  "allocation_outside_engine",
  "tape_event_ignored",
  "notice_missing",
  "notice_without_receipt",
  "notice_before_due_date",
  "term_missing",
  "acceleration_before_servicing_start",
  "payment_value_date",
  "acceleration_regularised",
  "payment_pending",
  "payment_moved",
  "not_yet_due_capital",
  "term_false",
  // M3b-4: the consumer instalment loan
  "notice_delay_not_assessed",
  "indemnity_base_nil",
  "forclusion_restart_unread",
  "forclusion_restart_after_acquired",
  "forclusion_restart_after_acceleration",
  "forclusion_second_rescheduling",
  "forclusion_restart_before_start",
  // M3b-4 review round 1
  "forclusion_start_unread",
  "forclusion_tape_fact",
  "forclusion_returned_payment",
  "indemnity_rounds_to_nil",
  // M3b-4 review round 2
  "forclusion_restart_during_instance",
  // M3b-4 review round 8
  "forclusion_incident_unread",
] as const;

/** A note the page shows without blocking, led by its item's reference. */
export function noteText(n: Note, refs: Map<string, string>, currency = "EUR"): string {
  const ref = itemRef(n.item_id, refs);
  return `${ref ? `${ref} : ` : ""}${noteSentence(n, currency)}`;
}

/** The note's sentence, without its item (cardLines names the items a sentence concerns together). */
function noteSentence(n: Note, currency = "EUR"): string {
  const detail = n.detail ?? "";
  switch (n.code) {
    case "below_floor": {
      const [rate, floor] = detail.split("<");
      return `taux des CGV ${percentWords(rate ?? "")} inférieur au plancher légal du ${semesterWords(n.date ?? "")} (${percentWords(floor ?? "")}) : appliqué tel quel, à vérifier.`;
    }
    case "stopped": {
      const causes = detail.split(",").map((c) => STOP_CAUSE[c] ?? c);
      return `intérêts arrêtés le ${frDate(n.date ?? "")} (${causes.join(", ")}).`;
    }
    case "seller_included":
      // M3b-4 (B6): the indemnity the note is about, never the B2B €40 for the consumer's D312-16
      return n.component === "statutory_indemnity"
        ? `${D312_16_WORDS} déjà comprise dans les montants du cédant : non réclamée une seconde fois.`
        : "indemnité forfaitaire déjà facturée par le cédant : non réclamée une seconde fois.";
    case "charge_held":
      return "indemnité forfaitaire suspendue tant que la facture est contestée.";
    case "not_claimed":
      return "accessoire non réclamé selon le mandat.";
    case "before_cutoff":
      return "avant la date de reprise : montants du cédant seulement.";
    case "barred":
      return detail === "surendettement_admissible"
        ? `${D312_16_WORDS} non due : recevabilité en surendettement au plus tard à la déchéance du terme (C. conso L722-14).`
        : "indemnité forfaitaire non due : procédure collective ouverte au plus tard à l'échéance (C. com. L441-10 II).";
    case "charge_in_stop":
      return "indemnité non comptée : procédure collective, surendettement ou délai de grâce en cours à sa date.";
    case "allocation_outside_engine": {
      // M3b-4 review round 10 (new:hors-calcul-day-payment-called-posterieur): `<the day the file is hors calcul
      // from>:<the day the calculation counts it from>:<its kind>:<its id>`, dated on its own date, which may be that day
      // or before it (made before our start, or allocated again on a bank return's day): never « postérieur ». A row
      // written before it has its id alone and the day the calculation counts it from
      const [frozen, counted, kind] = detail.split(":");
      if (!counted) return `paiement que le calcul date du ${frDate(n.date ?? "")} : non imputé par le calcul (dossier hors calcul).`;
      const name = kind === "netting" ? "avoir appliqué le" : "paiement du";
      const dated = counted === n.date ? "" : `, que le calcul date du ${frDate(counted)}`;
      return `${name} ${frDate(n.date ?? "")}${dated} : non imputé par le calcul (dossier hors calcul depuis le ${frDate(frozen)}).`;
    }
    case "tape_event_ignored":
      return "fait du fichier du cédant non retenu comme point de départ : enregistrez-le avec sa pièce.";
    case "notice_missing":
      // M3b-2 (B6): what the facts are — no notice recorded with its document (a tape's is listed, not retained)
      return isInterest(n.component)
        ? "intérêts au taux légal non comptés : aucune mise en demeure saisie avec sa pièce (C. civ. 1231-6)."
        : `accessoire non compté : aucune mise en demeure saisie avec sa pièce au ${frDate(n.date ?? "")}.`;
    case "notice_without_receipt":
      return "intérêts au taux légal non comptés : la mise en demeure enregistrée n'a pas de date de réception (C. civ. 1231-6).";
    case "notice_before_due_date":
      return "intérêts au taux légal non comptés : la mise en demeure enregistrée a été reçue au plus tard le jour de l'échéance de la facture (question ouverte OQ-102).";
    case "term_missing":
      // brief B6: absent — a term recorded « non » is `term_false`
      return `${termLabel(detail)} non enregistrée dans les conditions du contrat : ${termConsequence(detail)}`;
    case "term_false":
      return `${termLabel(detail)} enregistrée « non » dans les conditions du contrat : ${termConsequence(detail)}`;
    case "acceleration_regularised":
      // M3b-3 (brief B2): every reading pays the arrears within the notice's delay
      return `déchéance du terme non retenue : l'arriéré réclamé par la mise en demeure reçue le ${frDate(detail)} a été réglé au plus tard le ${frDate(n.date ?? "")}, dernier jour de son délai ; le prêt continue selon son tableau. À vérifier (question ouverte OQ-108).`;
    case "payment_pending":
      // one sentence for every pending payment (cardLines), refused direct payments included (brief B6)
      return `paiement non imputé du ${frDate(n.date ?? "")} (${PENDING_STATE[detail] ?? detail}) : n'entre dans aucun montant ci-dessus.`;
    case "payment_moved":
      return `paiement du ${frDate(n.date ?? "")} réimputé le ${detail
        .split(",")
        .filter((d) => d)
        .map(frDate)
        .join(", le ")} : lu tel qu'il est imputé aujourd'hui.`;
    case "not_yet_due_capital": {
      // review round 6: `<amount>:<kind>` dated on a replacement whose table is not imported — the capital not yet due
      // on its eve, held until that table is imported (replay `_held_notes`); review round 7: `<amount>:<kind>:same_day`
      // on a replacement of the recorded table's first due date, held while our data cannot say which table it is
      const [amount, kind, same] = detail.split(":");
      if (kind) {
        const r = restartWords(kind);
        const until =
          same === "same_day"
            ? `nos données ne disent pas si le tableau d'amortissement enregistré est celui ${r.puts}, à vérifier`
            : `le tableau d'amortissement ${r.puts} n'est pas importé`;
        return `dont capital non échu la veille du ${r.name} du ${frDate(n.date ?? "")}, ${money(amount ?? "", currency)} : retenu, aucun paiement ne l'impute tant que ${until}.`;
      }
      return `dont capital non échu ${money(detail, currency)} : retenu jusqu'à la déchéance du terme, aucun paiement ne l'impute avant elle.`;
    }
    case "acceleration_before_servicing_start":
      return "déchéance du terme antérieure à la reprise : accessoire non compté.";
    case "notice_delay_not_assessed": {
      // M3b-4 (Cass. 1re civ. 29 mai 2024; OQ-61): written only where the run counts the acceleration
      const days = Number(detail);
      return `déchéance du terme retenue après une mise en demeure laissant ${detail} jour${days > 1 ? "s" : ""} pour régulariser : le calcul n'apprécie pas si ce délai est raisonnable (Cass. 1re civ. 29 mai 2024), à vérifier (question ouverte OQ-61).`;
    }
    case "indemnity_base_nil":
      return `${D312_16_WORDS} non comptée : aucun capital ne restait dû après la dernière échéance échue à la déchéance du terme.`;
    case "forclusion_second_rescheduling":
      // review round 1 (ENG-4): a first one known from the seller's file makes a recorded one the second
      return detail.endsWith(":tape")
        ? `réaménagement ou rééchelonnement du ${frDate(n.date ?? "")} : un réaménagement antérieur est connu du fichier du cédant et seul le premier reporte le point de départ de la forclusion (C. conso R312-35 ; CA Paris 1er déc. 2022) : tenu sans effet par défaut, à vérifier (question ouverte OQ-120).`
        : `réaménagement ou rééchelonnement du ${frDate(n.date ?? "")} : seul le premier reporte le point de départ de la forclusion (C. conso R312-35 ; CA Paris 1er déc. 2022).`;
    case "forclusion_restart_after_acceleration": {
      // review round 1 (LAW-4, UI-2): `<kind>:<the first acceleration's date>:<counted|not_counted|tape>`; on its day
      // the restart is never « postérieur », and after one the run does not count, the default is « à vérifier »
      const [kind, acc, state] = detail.split(":");
      const r = restartWords(kind ?? "");
      const day = n.date ?? "";
      const when = acc && acc !== day ? `postérieur${r.plural} à la déchéance du terme du ${frDate(acc)}` : "du même jour que la déchéance du terme";
      if (state === "counted" && acc && acc !== day) {
        return `${r.name} du ${frDate(day)}, ${when} : sans effet sur la forclusion (Cass. 1re civ. 1er oct. 2014 ; question ouverte OQ-112).`;
      }
      const which =
        state === "tape" ? ", connue du seul fichier du cédant" : state === "not_counted" ? ", que le calcul ne retient pas" : "";
      return `${r.name} du ${frDate(day)}, ${when}${which} : tenu${r.plural} sans effet sur la forclusion par défaut, à vérifier (question ouverte OQ-112).`;
    }
    case "forclusion_restart_after_acquired": {
      const [kind, expired] = detail.split(":");
      // review round 1 (LAW-6): a last day on a Saturday, a Sunday or a holiday is never prorogued (CPC 642 al. 2 set
      // aside): OQ-119 named too (review round 2: holidays as well)
      const r = restartWords(kind ?? "");
      return `${r.name} du ${frDate(n.date ?? "")}, le délai de forclusion indicatif ayant expiré le ${frDate(expired ?? "")} : tenu${r.plural} sans effet sur la forclusion par défaut, à vérifier (${lastDayQuestions(expired ?? "")}).`;
    }
    case "forclusion_restart_during_instance": {
      // review round 2 (LAW-2): `<kind>:<the uninterrupted last day>:<the court claim>`; whether the forclusion was
      // acquired depends on the instance's end and outcome (C. civ. 2242, 2243), which no event records: never
      // « expirait », the earlier start kept (founder question 17 a)
      const [kind, expired, claim] = detail.split(":");
      const r = restartWords(kind ?? "");
      return `${r.name} du ${frDate(n.date ?? "")} : le délai de forclusion indicatif, qui expirait le ${frDate(expired ?? "")} sans interruption, a été interrompu par la demande en justice du ${frDate(claim ?? "")} jusqu'à l'extinction de l'instance (C. civ. 2241, 2242), et cette interruption est non avenue en cas de désistement, de péremption ou de rejet définitif (C. civ. 2243) : la fin de l'instance n'étant pas enregistrée, nos données ne disent pas si la forclusion était acquise avant ${r.them} ; la forclusion indicative garde le point de départ précédent, à vérifier (${lastDayQuestions(expired ?? "")}).`;
    }
    case "forclusion_restart_unread": {
      // review round 1 (UI-4, UI-5): `<kind>:<cause>:<kept|none>`, the cause named, the date kept or none given; review
      // round 8: `<kind>:tape:<kept|none>:<the tape's fact's date>:<its kind>` — a replacement the seller's tape alone
      // reports, after the restart and by the recorded table's first due date
      const [kind, cause, kept, tapeDate, tapeKind] = detail.split(":");
      const r = restartWords(kind ?? "");
      const t = restartWords(tapeKind ?? "");
      const why = {
        not_recorded: `le tableau d'amortissement ${r.puts} n'est pas enregistré`,
        replaced: `le tableau d'amortissement ${r.puts} a été remplacé depuis par un tableau non enregistré`,
        // review round 9: the file may be hors calcul, or our servicing ended, before the restart, on its day or after it
        hors_calcul: "le dossier est hors calcul",
        servicing_end: "la gestion du dossier a pris fin",
        tape: `${t.the} du ${frDate(tapeDate ?? "")}, connu${t.plural} du seul fichier du cédant, ${t.dates} au plus tard du jour de la première échéance du tableau d'amortissement enregistré : nos données ne disent pas si ce tableau est celui ${r.puts}`,
      }[cause ?? ""];
      const then =
        kept === "kept"
          ? "la forclusion indicative (C. conso R312-35) garde le point de départ précédent, à vérifier."
          : "aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.";
      return `${r.name} du ${frDate(n.date ?? "")} : le premier incident non régularisé qui ${r.follows} n'est pas daté${why ? ` (${why})` : ""} ; ${then}`;
    }
    case "forclusion_start_unread": {
      // review round 1 (LAW-3): the start before a restart cannot be read on the table recorded: no date, never a later;
      // review round 3: `schedule_missing` alone, no restart named — without a schedule no incident is read at all;
      // review round 4: the table in force, and what the contract's rebuild needs (engine/schedule.py `from_terms`, a
      // file's only loan: engine_db `_schedules`)
      if (detail === "schedule_missing")
        return "premier incident non régularisé non daté : le tableau d'amortissement du prêt manque (importez le tableau en vigueur ; à défaut, celui du contrat n'est reconstitué de ses conditions que pour un prêt seul au dossier, à échéances mensuelles sans différé, avec le capital emprunté, le taux du contrat, la durée et la première échéance) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.";
      // review round 5 (new:forclusion-note-on-non-loan-items): a line that is not a loan has no table to import
      if (detail === "not_a_loan")
        return "premier incident non régularisé non daté : cette ligne n'est pas un prêt, et seul le tableau d'amortissement d'un prêt le date ; aucune date de forclusion indicative n'est calculée pour elle (C. conso R312-35), à vérifier.";
      const [kind, cause, first, since, sinceKind] = detail.split(":");
      const r = restartWords(kind ?? "");
      // review round 9 (new:card-says-a-restart-on-our-start-s-day-precedes-the-reprise): the engine's pre-start causes
      // hold on our start's own day too, as the tape's fact on the first due date's: never « précède »
      const byStart = `${r.plural ? "ils" : "il"} ${r.dates} au plus tard du jour de la reprise`;
      // review round 5 (new:pre-start-restart-keeps-opening-estimate), round 6 (new:second-pre-start-restart-reason-
      // wrong) and round 7 (new:pre-start-bound-counts-from-the-restart-not-its-first-instalment):
      // `<kind>:<cause>:<the first due date of the table in force before it>[:<an earlier restart>:<its kind>]` — the
      // two years run from that table's first instalment, the earliest incident the walk dates, never from the contract
      // nor from the earlier restart's own day
      // Review round 8 (new:first-instalment-bound-trusts-a-table-after-a-tape-rescheduling): before any restart that
      // first instalment is the contract's own table's (rebuilt from its terms); an imported table may be another
      // agreement's: `contract_before_start` and the contract's date. `tape` (`<kind>:tape:<the tape's fact's
      // date>:<its kind>`): a replacement the seller's tape alone reports, by the recorded table's first due date
      const earlier = sinceKind ? restartWords(sinceKind) : null;
      const t = restartWords(since ?? "");
      const contractAge = first
        ? `le contrat du ${frDate(first)} ${r.pronoun} précède de plus de deux ans`
        : "la date du contrat n'est pas enregistrée";
      const firstDue = earlier
        ? `la première échéance du tableau d'amortissement ${earlier.putsBy} ${earlier.the} du ${frDate(since ?? "")}, le ${frDate(first ?? "")}`
        : `la première échéance du tableau d'amortissement du contrat, le ${frDate(first ?? "")}`;
      const why = {
        not_recorded: `le tableau d'amortissement en vigueur avant ${r.them} n'est pas celui enregistré`,
        // review round 9: the table read may be the contract's, rebuilt from its terms (none recorded)
        replaced: `le tableau d'amortissement lu par le calcul a été remplacé avant ${r.them}`,
        hors_calcul: `le dossier est hors calcul avant ${r.them}`,
        servicing_end: `la gestion du dossier a pris fin avant ${r.them}`,
        before_start: `${byStart}, et ${firstDue}, ${r.pronoun} précède de plus de deux ans : nos données ne disent pas si la forclusion était acquise avant ${r.them}`,
        incident_before_start: `${byStart}${earlier ? `, comme ${earlier.the} du ${frDate(since ?? "")}, et la première échéance du tableau d'amortissement ${earlier.puts}, le ${frDate(first ?? "")},` : `, et ${firstDue},`} ${r.pronoun} précède d'au plus deux ans : la forclusion ne pouvait être acquise avant ${r.them}, mais nos données ne lisent aucun jour avant la reprise`,
        // review round 7 (new:contract-table-replaced-on-its-first-due-date-read-as-put-in-place): read both ways
        same_day: `le tableau d'amortissement enregistré a sa première échéance ce jour-là, et nos données ne disent pas s'il est celui ${r.puts} ou celui ${r.replaces}`,
        contract_before_start: `${byStart}, et ${contractAge} : le tableau d'amortissement importé peut être celui d'un autre accord que le contrat, et nos données ne disent pas si la forclusion était acquise avant ${r.them}`,
        tape: `${t.the} du ${frDate(first ?? "")}, connu${t.plural} du seul fichier du cédant, ${t.dates} au plus tard du jour de la première échéance du tableau d'amortissement lu par le calcul : nos données ne disent pas quel tableau était alors en vigueur`,
      }[cause ?? ""];
      const incident = cause === "same_day" ? "le premier incident non régularisé" : `le premier incident non régularisé avant ${r.them}`;
      return `${r.name} du ${frDate(n.date ?? "")} : ${incident} n'est pas daté${why ? ` (${why})` : ""} ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.`;
    }
    case "forclusion_restart_before_start": {
      // review round 1 (ENG-1): read on the table it put in place, before our start too, never before it; review round
      // 2: `<kind>:<the contract's date>`, written only when the contract is at most two years old at the restart (else
      // no date: `forclusion_start_unread`); a row written before it, without the date, says it is not known. Review round
      // 9: how the incident after it is read, never where the forclusion starts (an acceleration may come before any
      // incident, a later restart may move it: its own note)
      const [kind, contract] = detail.split(":");
      const r = restartWords(kind ?? "");
      return contract
        ? `${r.name} du ${frDate(n.date ?? "")}, antérieur${r.plural} à la reprise et au plus deux ans après le contrat du ${frDate(contract)} : la forclusion ne pouvait être acquise avant ${r.them} ; le premier incident non régularisé qui ${r.follows} est lu sur le tableau d'amortissement ${r.puts}, à vérifier.`
        : `${r.name} du ${frDate(n.date ?? "")}, antérieur${r.plural} à la reprise : le premier incident non régularisé qui ${r.follows} est lu sur le tableau d'amortissement ${r.puts} ; nos données ne disent pas si la forclusion était acquise avant ${r.them}, à vérifier (question ouverte OQ-112).`;
    }
    case "forclusion_incident_unread": {
      // review round 8 (new:professional-prescription-start-from-a-cut-reading): before any restart, the reading of the
      // first unregularised incident stops on `date` without one — `replaced:<kind>` (the table replaced by one not
      // imported), `hors_calcul`, `servicing_end` — and an instalment may fall unpaid after it before the acceleration:
      // no date, never the acceleration's
      const [cause, kind] = detail.split(":");
      const day = frDate(n.date ?? "");
      if (cause === "replaced") {
        const r = restartWords(kind ?? "");
        return `${r.name} du ${day} : le premier incident non régularisé n'est pas daté (aucun n'est lu avant ${r.them}, et le tableau d'amortissement ${r.puts} n'est pas importé) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.`;
      }
      const from = cause === "servicing_end" ? `gestion du dossier terminée le ${day}` : `dossier hors calcul depuis le ${day}`;
      return `${from} : le premier incident non régularisé n'est pas daté (aucun n'est lu avant cette date, et rien n'est lu depuis) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.`;
    }
    case "forclusion_tape_fact": {
      // review round 1 (UI-6; OQ-113): the seller's file says it happened, it proves nothing: never read
      const r = restartWords(detail);
      return detail === "surendettement_measures"
        ? `${r.name} du ${frDate(n.date ?? "")} connus du seul fichier du cédant : ils ne reportent pas le point de départ de la forclusion indicative tant qu'ils ne sont pas enregistrés avec leur pièce (question ouverte OQ-113), à vérifier.`
        : `${r.name} du ${frDate(n.date ?? "")} connu du seul fichier du cédant : il ne reporte pas le point de départ de la forclusion indicative tant qu'il n'est pas enregistré avec l'avenant signé (question ouverte OQ-113), à vérifier.`;
    }
    case "forclusion_returned_payment": {
      // review round 1 (UI-6; OQ-118): the payment's date and its return's; review round 2: dated at the first
      // instalment the payment was imputed on (oldest first), the last one in the detail when it reached several
      const [paid, returned, last] = detail.split(":");
      const why = "(C. conso R312-35 ; CA Paris 26 oct. 2023 ; question ouverte OQ-118), à vérifier.";
      const payment = `le paiement du ${frDate(paid ?? "")} rejeté ou repris le ${frDate(returned ?? "")}`;
      return last
        ? `échéances du ${frDate(n.date ?? "")} au ${frDate(last)}, sur lesquelles s'imputait ${payment} : lues comme jamais réglées par lui ${why}`
        : `échéance du ${frDate(n.date ?? "")}, sur laquelle s'imputait ${payment} : lue comme jamais réglée par lui ${why}`;
    }
    case "indemnity_rounds_to_nil":
      // review round 1 (ENG-6): never a line of 0,00
      return `${n.component === "statutory_indemnity" ? D312_16_WORDS : "indemnité"} non comptée : son pourcentage de ${money(detail, currency)} arrondi au centime donne 0,00 €.`;
    case "payment_value_date":
      // M3b-1 follow-up (brief B4; founder question 25; OQ-62): a bank payment read at the earlier of its booking and
      // value dates (never before our start); the date is the day the calculation counts it from, the detail its booking
      return `paiement comptabilisé le ${frDate(detail)}, retenu au ${frDate(n.date ?? "")}, sa date de valeur étant antérieure : à vérifier (question ouverte OQ-62).`;
    default:
      return `${n.code}${detail ? ` (${detail})` : ""}`;
  }
}

/** The open questions a forclusion's last day raises (review round 2): OQ-112 always; OQ-119 too when CPC 642 al. 2
 * (« Le délai qui expirerait normalement un samedi, un dimanche ou un jour férié ou chômé est prorogé jusqu'au premier
 * jour ouvrable suivant. »), set aside for the forclusion, would have moved it. */
function lastDayQuestions(day: string): string {
  return notWorkingDay(day) ? "questions ouvertes OQ-112, OQ-119" : "question ouverte OQ-112";
}

/** A Saturday, a Sunday or a holiday (review round 2): the « fêtes légales » of C. trav. L3133-1 (version from 2016-08-10,
 * read 2026-12-13: « 1° Le 1er janvier ; 2° Le lundi de Pâques ; 3° Le 1er mai ; 4° Le 8 mai ; 5° L'Ascension ; 6° Le
 * lundi de Pentecôte ; 7° Le 14 juillet ; 8° L'Assomption ; 9° La Toussaint ; 10° Le 11 novembre ; 11° Le jour de
 * Noël. ») and the two more of C. trav. L3134-13 in Moselle, Bas-Rhin and Haut-Rhin (« 2° Le Vendredi Saint dans les
 * communes ayant un temple protestant ou une église mixte ; » · « 12° Le premier et le second jour de Noël. »), named
 * everywhere: the court a file goes to is not known. A day only « chômé » locally is not known either. */
function notWorkingDay(iso: string): boolean {
  const day = new Date(`${iso}T00:00:00Z`);
  if (Number.isNaN(day.getTime())) return false;
  if ([0, 6].includes(day.getUTCDay())) return true;
  const year = day.getUTCFullYear();
  const fixed = ["01-01", "05-01", "05-08", "07-14", "08-15", "11-01", "11-11", "12-25", "12-26"];
  if (fixed.includes(iso.slice(5, 10))) return true;
  const easter = easterSunday(year).getTime();
  const DAY = 86_400_000;
  // Good Friday (L3134-13), Easter Monday, Ascension, Whit Monday
  return [-2, 1, 39, 50].some((offset) => easter + offset * DAY === day.getTime());
}

/** Gregorian Easter Sunday (the anonymous algorithm, as `remittance/calendar.py` `easter_sunday`), at 00:00 UTC. */
function easterSunday(year: number): Date {
  const a = year % 19;
  const b = Math.floor(year / 100);
  const c = year % 100;
  const d = Math.floor(b / 4);
  const e = b % 4;
  const f = Math.floor((b + 8) / 25);
  const g = Math.floor((b - f + 1) / 3);
  const h = (19 * a + b - d - g + 15) % 30;
  const i = Math.floor(c / 4);
  const k = c % 4;
  const l = (32 + 2 * e + 2 * i - h - k) % 7;
  const m = Math.floor((a + 11 * h + 22 * l) / 451);
  const month = Math.floor((h + l - 7 * m + 114) / 31);
  const dayOfMonth = ((h + l - 7 * m + 114) % 31) + 1;
  return new Date(Date.UTC(year, month - 1, dayOfMonth));
}

/** The consumer's D312-16 indemnity, named as the card names it (M3b-4). */
const D312_16_WORDS = "indemnité légale de défaillance (C. conso D312-16)";

/** A forclusion's restart (C. conso R312-35) named for the card, with its agreement. */
function restartWords(kind: string): {
  name: string;
  the: string;
  plural: string;
  follows: string;
  puts: string;
  putsBy: string;
  replaces: string;
  them: string;
  pronoun: string;
  dates: string;
} {
  return kind === "surendettement_measures"
    ? {
        name: "plan ou mesures de surendettement",
        the: "le plan ou les mesures de surendettement",
        plural: "s",
        follows: "les suit",
        puts: "qu'ils mettent en place",
        putsBy: "que mettent en place",
        replaces: "qu'ils remplacent",
        them: "eux",
        pronoun: "les",
        dates: "datent",
      }
    : {
        name: "réaménagement ou rééchelonnement",
        the: "le réaménagement ou rééchelonnement",
        plural: "",
        follows: "le suit",
        puts: "qu'il met en place",
        putsBy: "que met en place",
        replaces: "qu'il remplace",
        them: "lui",
        pronoun: "le",
        dates: "date",
      };
}

/** A term of the contract named for the card (the `requires_term` paths the packs read). */
const TERM_NAME: Record<string, string> = {
  "contract_terms.capitalisation_clause": "clause de capitalisation des intérêts",
  "contract_terms.contractual_indemnity": "clause d'indemnité contractuelle",
  "contract_terms.statutory_indemnity_clause": "clause d'indemnité légale",
};
const termLabel = (path: string) => {
  const name = TERM_NAME[path] ?? `condition ${path.replace("contract_terms.", "")}`;
  return name.charAt(0).toUpperCase() + name.slice(1);
};
const termConsequence = (path: string) =>
  path === "contract_terms.capitalisation_clause"
    ? "pas de capitalisation des intérêts (C. civ. 1343-2 : « […] si le contrat l'a prévu […] »)."
    : path === "contract_terms.statutory_indemnity_clause"
      ? `${D312_16_WORDS} non comptée.`
      : "accessoire non compté.";

export type CardLines = { reasons: string[]; notes: string[] };

/** What « Solde et calcul » lists under its chip (M3b-2, B6): the reasons after the chip's own, then the notes, each
 * sentence once whatever the number of components it concerns, the items it concerns named together
 * (« F-1, F-2 : … »); the payments not yet allocated in one sentence that counts them all, refused direct payments
 * included (M3b-3, brief B6). */
export function cardLines(s: Summary, refs: Map<string, string>, currency = "EUR"): CardLines {
  const chip = s.reasons[0] ? reasonText(s.reasons[0], refs) : null;
  const reasons = [...new Set(s.reasons.slice(1).map((r) => reasonText(r, refs)))].filter((t) => t !== chip);
  const items = new Map<string, string[]>();
  const pending = s.notes.filter((n) => n.code === "payment_pending");
  if (pending.length > 0) {
    const each = pending.map((n) => `du ${frDate(n.date ?? "")} (${PENDING_STATE[n.detail ?? ""] ?? n.detail})`);
    items.set(
      `${pending.length} paiement${pending.length > 1 ? "s" : ""} non imputé${pending.length > 1 ? "s" : ""} au dossier, ${each.join(", ")} : chacun des paiements non imputés peut changer la déchéance du terme et n'entre dans aucun montant ci-dessus.`,
      [""],
    );
  }
  for (const n of s.notes) {
    if (n.code === "payment_pending") continue;
    if (n.code === "notice_delay_not_assessed" && staleDelayNote(s, n)) continue;
    const sentence = noteSentence(n, currency);
    const ref = itemRef(n.item_id, refs);
    const list = items.get(sentence) ?? [];
    if (!list.includes(ref)) list.push(ref);
    items.set(sentence, list);
  }
  const notes = [...items].map(([sentence, list]) => {
    const named = list.filter((r) => r !== "");
    return named.length > 0 ? `${named.join(", ")} : ${sentence}` : sentence;
  });
  return { reasons, notes };
}

/** M3b-4: the note on a counted acceleration's notice delay is shown only while the same summary counts it: no
 * `acceleration_*` reason for its loan, the file not hors calcul, the note dated on or before the summary's day. */
function staleDelayNote(s: Summary, n: Note): boolean {
  if (s.status === "hors_calcul") return true;
  if ((n.date ?? "") > s.as_of) return true;
  return s.reasons.some((r) => r.reason.startsWith("acceleration_") && (r.item_id ?? null) === (n.item_id ?? null));
}

/** The packs whose acceleration reads a notice, so money not yet allocated (collectoo_worker.engine_db.pending_reading,
 * = private.pack_reads_pending): the loan packs. */
export const isLoanPack = (code: string | null | undefined) =>
  !!code && (code.startsWith("professional_loan.") || code.startsWith("consumer_instalment_loan."));

/** What the card says of the payments not yet allocated (brief B3; founder question 21 b): an invoice pack reads none;
 * a loan pack's notes count them (cardLines). */
export function pendingWords(code: string | null | undefined): string | null {
  if (!code || isLoanPack(code)) return null;
  return "Les paiements reçus mais pas encore imputés ne sont pas lus par ce barème : ils comptent une fois imputés.";
}

// -- « Faits de calcul » -----------------------------------------------------------------------------------------------

/** The facts the form records (a collective proceeding's opening and a surendettement's admissibility come with their
 * hold, public.place_account_hold). */
export const EVENT_KINDS = [
  "formal_notice",
  "acceleration",
  "judicial_delay",
  "judgment",
  "judgment_enforceable",
  "jex_decision",
  "acknowledgement",
  "court_claim_filed",
  "interest_forfeiture",
  "rescheduling",
  "surendettement_measures",
  "collective_proceeding_closed",
] as const;

const KIND_LABEL: Record<string, string> = {
  formal_notice: "Mise en demeure",
  acceleration: "Déchéance du terme",
  judicial_delay: "Délai de grâce accordé par le juge",
  judgment: "Jugement",
  judgment_enforceable: "Jugement exécutoire",
  jex_decision: "Décision du juge de l'exécution",
  acknowledgement: "Reconnaissance de dette",
  court_claim_filed: "Demande en justice",
  interest_forfeiture: "Déchéance du droit aux intérêts",
  // review round 1 (UI-9): a short label the select shows whole; R312-35's words on a consumer loan's date, pièce and effect
  rescheduling: "Rééchelonnement",
  surendettement_measures: "Mesures de surendettement",
  surendettement_admissible: "Recevabilité en surendettement",
  collective_proceeding_opened: "Ouverture d'une procédure collective",
  collective_proceeding_closed: "Clôture de la procédure collective",
};

export const eventKindLabel = (kind: string) => KIND_LABEL[kind] ?? kind;

const DATE_LABEL: Record<string, string> = {
  formal_notice: "Date de réception de la mise en demeure",
  acceleration: "Date de la déchéance du terme",
  judicial_delay: "Début du délai accordé par le juge",
  judgment: "Date du jugement",
  judgment_enforceable: "Date à laquelle le jugement est exécutoire",
  jex_decision: "Date de la décision",
  acknowledgement: "Date de la reconnaissance",
  court_claim_filed: "Date de la demande en justice",
  rescheduling: "Date du réaménagement ou rééchelonnement",
  surendettement_measures: "Date des mesures de surendettement",
};

/** M3b-4 (C. conso R312-35; OQ-113, OQ-115): on a consumer instalment loan, the date that moves the forclusion. */
const CONSUMER_DATE_LABEL: Record<string, string> = {
  rescheduling: "Date de conclusion de l'avenant entre les intéressés",
  surendettement_measures:
    "Date à laquelle les mesures s'imposent (adoption du plan, mesures imposées ou décision du juge leur conférant force exécutoire)",
};

const isConsumerLoan = (pack: FormPack | null | undefined) => (pack?.code ?? "").startsWith("consumer_instalment_loan.");

/** A fact's date, as the file's pack reads it (review round 1, UI-9: R312-35's words on a consumer loan only). */
export const eventDateLabel = (kind: string, pack: FormPack | null = null) =>
  (isConsumerLoan(pack) ? CONSUMER_DATE_LABEL[kind] : undefined) ?? DATE_LABEL[kind] ?? "Date du fait";

/** The pièce a fact needs (every fact ops record needs one, public.account_event_evidence): on a consumer instalment
 * loan, a rescheduling's is the signed agreement (« conclu entre les intéressés », C. conso R312-35; OQ-113). */
export const evidenceLabel = (kind: string, pack: FormPack | null = null) =>
  kind === "rescheduling" && isConsumerLoan(pack) ? "Avenant signé entre les intéressés (pièce du dossier)" : "Pièce du dossier";

const text = (fd: FormData, name: string) => String(fd.get(name) ?? "").trim();
const DATE = /^\d{4}-\d{2}-\d{2}$/;

/** The details public.record_account_event checks for each kind, from the form; null when one is missing or wrong. */
export function eventDetailsFromForm(kind: string, fd: FormData): Record<string, unknown> | null {
  const day = text(fd, "event_date");
  switch (kind) {
    case "formal_notice": {
      const sent = text(fd, "sent_on");
      const method = text(fd, "method");
      const delay = text(fd, "regularisation_days");
      if (!method || !DATE.test(day) || (sent && (!DATE.test(sent) || sent > day))) return null;
      // the delay it gave the debtor (M3b-3, B7): a whole number of days, 0 to 365 (public.account_event_details_ok)
      if (delay && (!/^\d{1,3}$/.test(delay) || Number(delay) > 365)) return null;
      return { ...(sent ? { sent_on: sent } : {}), received_on: day, method, ...(delay ? { regularisation_days: Number(delay) } : {}) };
    }
    case "acceleration": {
      // B7: on a loan pack, the notice it rests on, chosen (required); « Aucune » records none (the déchéance will
      // not be counted); an invoice pack's form asks for none
      if (!fd.has("notice_event_id")) return {};
      const notice = text(fd, "notice_event_id");
      if (notice === "none") return {};
      return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(notice) ? { notice_event_id: notice } : null;
    }
    case "judgment": {
      const court = text(fd, "court");
      const caseRef = text(fd, "case_ref");
      return court && caseRef ? { court, case_ref: caseRef } : null;
    }
    case "judicial_delay": {
      const to = text(fd, "delay_to");
      if (!DATE.test(day) || !DATE.test(to) || to < day) return null;
      return { from: day, to, reduced_rate: fd.get("reduced_rate") === "on", capital_first: fd.get("capital_first") === "on" };
    }
    case "judgment_enforceable": {
      const basis = text(fd, "basis");
      return basis ? { basis } : null;
    }
    case "jex_decision": {
      const pp = rateFromText(text(fd, "majoration_pp"));
      return pp ? { majoration_pp: pp } : null;
    }
    case "surendettement_measures": {
      const measures = text(fd, "measures_kind");
      return measures ? { kind: measures } : null;
    }
    default:
      return {};
  }
}

/** A notice of the file as the fact form offers it (B7): live, recorded with its document. */
export type NoticeChoice = {
  id: string;
  event_date: string;
  received_on: string | null;
  sent_on: string | null;
  regularisation_days: number | null;
};

/** « reçue le 15/09/2025, délai de 8 jours », « envoyée le 12/09/2025 (réception non enregistrée), sans délai ». */
export function noticeLabel(n: NoticeChoice): string {
  const when = n.received_on
    ? `reçue le ${frDate(n.received_on)}`
    : `envoyée le ${frDate(n.sent_on ?? n.event_date)} (réception non enregistrée)`;
  const delay =
    n.regularisation_days === null ? "sans délai" : `délai de ${n.regularisation_days} jour${n.regularisation_days > 1 ? "s" : ""}`;
  return `Mise en demeure ${when}, ${delay}`;
}

/** The notices an acceleration dated `day` may rest on (B7): dated on or before it (public.account_event_guard refuses
 * a later one); every notice while no date is chosen is never offered — the list starts empty. */
export function noticeChoices(notices: NoticeChoice[], day: string): NoticeChoice[] {
  if (!DATE.test(day)) return [];
  return notices.filter((n) => n.event_date <= day).sort((a, b) => (a.event_date < b.event_date ? 1 : -1));
}

/** A prescription or forclusion of the file's pack (public.account_calc_card `pack.limitation`): its kind, period
 * (« P2Y »), the facts that interrupt it, the claims it covers when not all (`scope_fr`, quoted from its text), the
 * titles of the texts that state it (its `basis`, else its first reference) and the open questions its references'
 * notes name. */
export type LimitationLine = {
  kind: string;
  period: string;
  interrupted_by: string[];
  scope_fr: string | null;
  basis: string[];
  open_questions: string[];
};

/** The file's pack as the fact form reads it (null without one). */
export type FormPack = { code: string; limitation: LimitationLine[] };

const NUMBER_WORDS: Record<number, string> = { 1: "un", 2: "deux", 3: "trois", 4: "quatre", 5: "cinq", 10: "dix", 30: "trente" };

/** « P5Y » → « de cinq ans »; « P1Y » → « d'un an ». */
function periodWords(period: string): string {
  const n = Number(/^P(\d+)Y$/.exec(period)?.[1] ?? Number.NaN);
  const words = NUMBER_WORDS[n] ?? String(n);
  return n === 1 ? "d'un an" : `de ${words} ans`;
}

/** « C. com. art. L110-4 I » → « C. com. L110-4 »: a title without « art. » and its paragraph. */
const shortTitle = (title: string) => title.replace(" art. ", " ").replace(/ (?:al\. \d+|[IVX]+)$/, "");

/** « de cinq ans (C. com. L110-4 ou C. civ. 2224) », « d'un an des prestations … (C. postes et comm. électr. L34-2) ». */
const lineTail = (l: LimitationLine) =>
  `${periodWords(l.period)}${l.scope_fr ? ` ${l.scope_fr}` : ""} (${l.basis.map(shortTitle).join(" ou ")})`;

const KIND_WORD: Record<string, string> = { prescription: "Prescription", forclusion: "Forclusion" };
const kindWord = (kind: string) => KIND_WORD[kind] ?? kind;

/** Several lines named together: « Prescriptions de cinq ans (…) et d'un an … (…) ». */
function linesName(lines: LimitationLine[]): string {
  const join = (parts: string[]) => (parts.length > 1 ? `${parts.slice(0, -1).join(", ")} et ${parts[parts.length - 1]}` : parts[0]);
  if (lines.every((l) => l.kind === lines[0].kind)) {
    return `${kindWord(lines[0].kind)}${lines.length > 1 ? "s" : ""} ${join(lines.map(lineTail))}`;
  }
  return join(lines.map((l, i) => `${i === 0 ? kindWord(l.kind) : kindWord(l.kind).toLowerCase()} ${lineTail(l)}`));
}

const questions = (l: LimitationLine) =>
  l.open_questions.length === 0
    ? ""
    : ` (${l.open_questions.length > 1 ? "questions ouvertes" : "question ouverte"} ${l.open_questions.join(", ")})`;

/** What an acknowledgement or a court claim does to the indicative dates, from the pack's own lines (M3b-2, brief B8):
 * an acknowledgement interrupts a line it is listed for, if the line's period runs that day, and a new period of the
 * same length runs from it (C. civ. 2240, 2231); a court claim interrupts its lines until the proceedings end (C. civ.
 * 2241, 2242), so no new period is said to run from its date (the engine's indicative date, the claim's date plus the
 * period, is a lower bound of the law's unless C. civ. 2243 voids the interruption: COMPLIANCE INT-14); a line that
 * does not count the fact keeps its date, with the open questions its references name. */
export function limitationEffect(kind: "acknowledgement" | "court_claim_filed", day: string, lines: LimitationLine[]): string {
  if (lines.length === 0) return "Le barème du dossier ne calcule aucune date de prescription ou de forclusion.";
  const counted = lines.filter((l) => l.interrupted_by.includes(kind));
  const fact = kind === "acknowledgement" ? "la reconnaissance" : "la demande en justice";
  const kept = (l: LimitationLine) =>
    `${linesName([l])} : date indicative inchangée, ${fact} n'est pas retenue pour ce délai${questions(l)}.`;
  if (kind === "acknowledgement") {
    return lines
      .map((l) =>
        counted.includes(l)
          ? `${linesName([l])} : interrompue par la reconnaissance du ${frDate(day)} si son délai court ce jour-là ; un nouveau délai ${periodWords(l.period)} court alors de cette date (C. civ. 2240, 2231).`
          : kept(l),
      )
      .join(" ");
  }
  const several = counted.length > 1;
  return [
    ...(counted.length > 0
      ? [
          `${linesName(counted)} : ${several ? "interrompues" : "interrompue"} par la demande en justice du ${frDate(day)} si ${several ? "leur" : "son"} délai court ce jour-là, jusqu'à l'extinction de l'instance (C. civ. 2241, 2242).`,
        ]
      : []),
    ...lines.filter((l) => !counted.includes(l)).map(kept),
  ].join(" ");
}

/** What the fact does to the calculation of the file's pack (`pack`: its code and limitation lines, null without
 * one), said before it is sent, as the engine computes it: a judgment, surendettement measures, an interest forfeiture
 * and a judge's delay with a reduced rate or payments on capital first make every file hors calcul from their date
 * (collectoo_worker.engine.rules.UNIVERSAL_HORS_CALCUL); an acknowledgement and a court claim are worded from the
 * pack's prescriptions (limitationEffect). */
export function eventEffect(kind: string, day: string, details: Record<string, unknown>, pack: FormPack | null): string {
  const again = "Recalcul automatique.";
  if (!pack) return "Aucun barème pour ce type de créance : le fait est enregistré, rien n'est calculé.";
  const b2b = pack.code.startsWith("b2b_invoice.");
  const b2c = pack.code.startsWith("b2c_invoice.");
  const loan = isLoanPack(pack.code);
  const consumer = pack.code.startsWith("consumer_instalment_loan.");
  const frozen = (why: string) => `Le dossier passe hors calcul à partir du ${frDate(day)} (${why}) : plus rien n'est calculé après cette date. ${again}`;
  switch (kind) {
    case "judgment":
      return `Le dossier passe hors calcul à partir du ${frDate(day)} : plus rien n'est calculé après cette date. ${again}`;
    case "surendettement_measures":
      return consumer
        ? `Le dossier passe hors calcul à partir du ${frDate(day)} (mesures de surendettement : non calculées) : plus rien n'est calculé après cette date. La date est celle de l'adoption du plan, des mesures imposées ou de la décision du juge leur conférant force exécutoire, jamais la recommandation de la commission (Cass. 2e civ. 8 juin 2023 ; question ouverte OQ-115). ${again}`
        : frozen("mesures de surendettement : non calculées");
    case "rescheduling":
      // M3b-4: R312-35 moves a consumer loan's forclusion. Review round 4: its table not imported, the date keeps only an
      // incident read before it, never the acceleration after it. Review round 5: every loan pack stops the loan's
      // figures at a rescheduling whose table is not imported (provisional, `schedule_replaced`); the incident kept is
      // one our data date before it (new:rescheduling-effect-incident-unread); before our start, the contract more than
      // two years old at it, no date (new:pre-start-restart-keeps-opening-estimate)
      // Review round 6: payments still take what was due the day before the rescheduling (new:payment-after-
      // replacement-imputes-capital-not-yet-due). Review round 7 (new:contract-table-replaced-on-its-first-due-date-read-
      // as-put-in-place; round 6 read such a table as the one it put in place): a recorded table whose first instalment
      // falls on the agreement's day may be its own or the one it replaced: provisional from that day, no date. Review
      // round 8: an imported one only — the table rebuilt from the contract's terms is the contract's, replaced
      if (consumer)
        return `Seul le premier réaménagement ou rééchelonnement conclu entre les intéressés, avant toute déchéance du terme, reporte le point de départ de la forclusion (C. conso R312-35) au premier incident non régularisé qui le suit, si elle n'est pas déjà acquise (questions ouvertes OQ-112, OQ-113), lu sur le tableau d'amortissement qu'il met en place : importez ce tableau (« Importer le tableau d'amortissement », dans « Conditions »). Tant qu'il ne l'est pas, rien n'est plus calculé du prêt à partir du ${frDate(day)}, sinon l'imputation des paiements sur ce qui était échu la veille (calcul provisoire), et la date indicative part du premier incident non régularisé que nos données datent avant lui s'il en est un, sinon aucune n'est calculée, à vérifier. Un tableau importé dont la première échéance tombe le jour même de l'avenant peut être le sien comme celui qu'il remplace, nos données ne le disent pas : le calcul reste provisoire à partir de ce jour et aucune date indicative n'est calculée, à vérifier. Quand nos données ne permettent pas d'écarter une forclusion acquise avant le réaménagement (daté au plus tard du jour de la reprise, ou le tableau d'avant n'étant plus lu une fois le sien importé), aucune date indicative n'est calculée, à vérifier. Joignez l'avenant signé. ${again}`;
      return loan
        ? `Le tableau d'amortissement qu'il met en place remplace le précédent à partir de sa date : importez-le (« Importer le tableau d'amortissement », dans « Conditions ») ; tant qu'il ne l'est pas, rien n'est plus calculé du prêt à partir du ${frDate(day)}, sinon l'imputation des paiements sur ce qui était échu la veille (calcul provisoire). Un tableau importé dont la première échéance tombe le jour même du réaménagement peut être le sien comme celui qu'il remplace, nos données ne le disent pas : le calcul reste provisoire à partir de ce jour, à vérifier. ${again}`
        : again;
    case "interest_forfeiture":
      return frozen("déchéance du droit aux intérêts : non calculée");
    case "judicial_delay": {
      const orders = [
        details.reduced_rate === true ? "taux réduit par le juge" : null,
        details.capital_first === true ? "paiements imputés d'abord sur le capital" : null,
      ].filter((o): o is string => o !== null);
      if (orders.length > 0) return frozen(`délai de grâce avec ${orders.join(" et ")} : non calculé`);
      const from = frDate(String(details.from ?? day));
      const to = frDate(String(details.to ?? ""));
      // the engine suspends every stream but legal interest at the base rate (OQ-59): the B2C pack has only that one
      return b2c
        ? `Intérêts au taux légal : comptés pendant le délai du ${from} au ${to}, qui ne suspend que les majorations d'intérêts et les pénalités (C. civ. 1343-5 al. 4 ; question ouverte OQ-59). ${again}`
        : `Les pénalités et majorations ne courent pas du ${from} au ${to} (C. civ. 1343-5 al. 4). ${again}`;
    }
    case "formal_notice":
      if (b2b) return `Pénalités B2B : sans effet, elles sont dues sans rappel (C. com. L441-10 II). ${again}`;
      if (loan) {
        // M3b-3 (B7): the delay is what a déchéance du terme needs (Cass. 1re civ. 3 juin 2015)
        const days = details.regularisation_days;
        return typeof days === "number" && days > 0
          ? `Délai de régularisation de ${days} jour${days > 1 ? "s" : ""} à partir de la réception : une déchéance du terme n'est retenue qu'après son dernier jour, si l'arriéré n'a pas été réglé dans ce délai. ${again}`
          : `Sans délai de régularisation, aucune déchéance du terme ne pourra être retenue sur cette mise en demeure (Cass. 1re civ. 3 juin 2015). ${again}`;
      }
      return b2c
        ? `Intérêts au taux légal (C. civ. 1231-6) : à partir du lendemain de la réception, pour les factures échues avant elle (question ouverte OQ-102). ${again}`
        : `Intérêts au taux légal : à partir du lendemain de la réception, pour les sommes déjà échues. ${again}`;
    case "acknowledgement":
    case "court_claim_filed":
      return `${limitationEffect(kind, day, pack.limitation)} ${again}`;
    case "acceleration":
      if (b2b) return `Sans effet sur les pénalités d'une facture (la déchéance du terme vise un prêt). ${again}`;
      if (b2c) return `Sans effet sur les intérêts d'une facture (la déchéance du terme vise un prêt). ${again}`;
      if (loan && !details.notice_event_id) {
        return `Sans mise en demeure préalable, la déchéance du terme ne sera pas comptée (Cass. 1re civ. 3 juin 2015). ${again}`;
      }
      return loan
        ? `Le capital restant devient exigible au ${frDate(day)} si le délai de la mise en demeure choisie a expiré avant cette date sans que l'arriéré soit réglé ; sinon la déchéance n'est pas comptée. ${again}`
        : `Le capital restant devient exigible au ${frDate(day)}. ${again}`;
    default:
      return again;
  }
}

// -- « Conditions » ----------------------------------------------------------------------------------------------------

/** A decimal string as micro-percents (exact, BigInt): « 8.25 » → 8250000n. */
function micro(rate: string): bigint | null {
  const m = /^(\d+)(?:\.(\d{1,6}))?$/.exec(rate.trim());
  if (!m) return null;
  return BigInt(m[1]) * BigInt(1_000_000) + BigInt((m[2] ?? "").padEnd(6, "0"));
}

/** A CGV rate against this semester's floor (3 × the legal rate, C. com. L441-10 II): below it, applied as written and
 * flagged (M3b-1 founder question 2). */
export function floorWords(rate: string, floorMicro: string | null): string {
  if (floorMicro === null || !/^\d+$/.test(floorMicro)) return "plancher légal de ce semestre non chargé";
  const r = micro(rate);
  const head = `plancher légal ce semestre ${formatRateMicro(floorMicro)}`;
  if (r === null) return head;
  return r >= BigInt(floorMicro) ? `${head} : conforme` : `${head} : inférieur au plancher, appliqué tel quel, à vérifier`;
}

/** A clause « N × le taux légal » against the floor (3 × the legal rate): N ≥ 3 complies. */
export function multipleFloorWords(multiple: string): string {
  const m = micro(multiple);
  const head = "plancher légal : 3 fois le taux d'intérêt légal";
  if (m === null) return head;
  return m >= BigInt(3_000_000) ? `${head} : conforme` : `${head} : inférieur au plancher, appliqué tel quel, à vérifier`;
}

/** A claim-policy version as public.account_calc_card gives it. */
export type ClaimPolicyVersion = {
  version: number;
  effective_from: string;
  claimed_components: string[];
  pre_cutoff: string;
  mandate_clause_ref: string | null;
  scope: string;
};

const SCOPE_LEVEL: Record<string, number> = { account: 2, portfolio: 1, mandate: 0 };

/** The claim policy in force on `today` and the next one scheduled, chosen as the loader chooses them
 * (collectoo_worker.engine_db `_policies`): the most specific scope from its first version, a broader scope's versions
 * before it; in force = the latest version from on or before today. A policy is prospective (from tomorrow at the
 * earliest), so the newest version is often not yet the one the figures use. */
export function claimPolicyInForce(
  policies: ClaimPolicyVersion[],
  today: string,
): { current: ClaimPolicyVersion | null; next: ClaimPolicyVersion | null } {
  const chosen: ClaimPolicyVersion[] = [];
  let cutoff = null as string | null;
  for (const level of [2, 1, 0]) {
    const before = cutoff;
    const take = policies.filter((p) => SCOPE_LEVEL[p.scope] === level && (before === null || p.effective_from < before));
    if (take.length === 0) continue;
    chosen.push(...take);
    const first = take.map((p) => p.effective_from).sort()[0];
    cutoff = before === null || first < before ? first : before;
  }
  const order = (a: ClaimPolicyVersion, b: ClaimPolicyVersion) =>
    a.effective_from === b.effective_from ? a.version - b.version : a.effective_from < b.effective_from ? -1 : 1;
  const sorted = [...chosen].sort(order);
  const past = sorted.filter((p) => p.effective_from <= today);
  return { current: past.at(-1) ?? null, next: sorted.find((p) => p.effective_from > today) ?? null };
}

const TERMS_SOURCE: Record<string, string> = { tape: "fichier du cédant", ops: "saisie", client: "client" };
const TERM_LABEL: Record<string, string> = {
  contract_rate_percent: "taux du contrat",
  rate_type: "type de taux",
  day_count: "base de calcul",
  payment_frequency: "périodicité",
  term_months: "durée (mois)",
  deferred_payment_months: "différé (mois)",
  first_due_date: "première échéance",
  instalment_minor: "échéance",
  principal_minor: "capital emprunté",
  late_rate_percent: "taux de retard",
  late_margin_pp: "majoration de retard (points)",
  contractual_indemnity: "indemnité contractuelle",
  capitalisation_clause: "clause de capitalisation",
  exigibility_is_notice: "exigibilité valant mise en demeure",
  statutory_indemnity_clause: "clause d'indemnité légale",
  seller_included: "déjà facturé par le cédant",
};

/** The terms' coded values in words (terms-1's enumerations; M3b-3 shows a loan's). */
const TERM_VALUE: Record<string, Record<string, string>> = {
  rate_type: { fixed: "fixe", variable: "variable", actuarial: "actuariel" },
  payment_frequency: { monthly: "mensuelle", quarterly: "trimestrielle", semiannual: "semestrielle", annual: "annuelle" },
};

/** Contract terms in words, each with its source (public.account_calc_card gives numbers as text). */
export function contractTermsWords(t: { terms: Record<string, unknown>; source: string }, currency: string): string {
  const value = (k: string, v: unknown): string => {
    if (typeof v === "boolean") return v ? "oui" : "non";
    if (Array.isArray(v)) return v.map((c) => componentLabel(String(c)).toLowerCase()).join(", ");
    if (k === "contractual_indemnity" && v !== null && typeof v === "object") {
      // terms-1: {percent, base}, the clause's rate and the components it bears on
      const clause = v as { percent?: unknown; base?: unknown };
      return `${percentWords(String(clause.percent))} % (assiette : ${value("base", clause.base ?? [])})`;
    }
    if (TERM_VALUE[k]?.[String(v)]) return TERM_VALUE[k][String(v)];
    const text = String(v);
    if (k.endsWith("_minor") && /^-?\d+$/.test(text)) return money(text, currency);
    if (DATE.test(text)) return frDate(text);
    if (k.endsWith("_percent")) return `${percentWords(text)} %`;
    return percentWords(text);
  };
  const parts = Object.entries(t.terms).map(([k, v]) => `${TERM_LABEL[k] ?? k} : ${value(k, v)}`);
  return `${parts.join(" ; ") || "aucune clause"} (source : ${TERMS_SOURCE[t.source] ?? t.source})`;
}
