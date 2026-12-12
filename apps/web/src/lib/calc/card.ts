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
import { type AppliedClaimPolicy, type ClaimPolicyVersion, claimPolicyApplied, inForceOn } from "./claim-policy";

// the claim policy as it applies lives in claim-policy.ts, shared with the client's page (M3b-2 review round 8)
export {
  type Applied,
  type AppliedClaimPolicy,
  type ClaimPolicyVersion,
  claimPolicyApplied,
  claimPolicyChain,
  claimPolicyInForce,
  inForceOn,
} from "./claim-policy";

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

/** The invoice packs (`b2b_invoice.*`, `b2c_invoice.*`) read no money linked to the file but not yet allocated: their
 * card says so (brief B3, founder question 21 b; review round 1, LAW-8); null for another pack or none. */
export function unallocatedWords(packCode: string | null): string | null {
  if (packCode === null || !/^b2[bc]_invoice\./.test(packCode)) return null;
  return "Paiements rattachés au dossier mais non encore imputés : ce barème ne les lit pas, ils ne figurent dans aucun montant.";
}

/** The client's CGV are read only by the B2B invoice pack (C. com. L441-10 II's penalties and their floor): on another
 * pack « Conditions » says they have no effect instead of listing them (review round 1, UI-1); null where they are
 * listed (that pack, or no pack). */
export function cgvWithoutEffect(packCode: string | null): string | null {
  if (packCode === null || packCode.startsWith("b2b_invoice.")) return null;
  return packCode.startsWith("b2c_invoice.")
    ? "CGV du client : sans effet sur ce barème (intérêts au taux légal à partir du lendemain de la réception de la mise en demeure, C. civ. 1231-6)."
    : "CGV du client : sans effet sur ce barème.";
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
    case "outside_coverage":
      return "période hors du champ du barème";
    case "schedule_missing":
      return "tableau d'amortissement manquant";
    case "not_computable":
      return "calcul impossible";
    case "facts_refused":
      return "faits du dossier incohérents (à corriger)";
    case "notice_missing":
      return `aucune mise en demeure saisie avec sa pièce${of(ref)}`;
    case "notice_without_receipt":
      return `mise en demeure enregistrée sans date de réception${of(ref)}`;
    case "notice_before_due_date":
      // review round 1 (ENG-1): every notice recorded was received on or before the due date (rules.first_day)
      return `aucune mise en demeure reçue après le jour de l'échéance${of(ref)} (question ouverte OQ-102)`;
    case "acceleration_missing":
      return `déchéance du terme connue du seul fichier du cédant${of(ref)} : à enregistrer avec sa pièce`;
    case "acceleration_not_justified":
      return `déchéance du terme enregistrée${of(ref)}, non retenue : ses conditions préalables ne sont pas toutes établies dans les faits de calcul`;
    case "contract_date_missing":
      return "date du contrat inconnue (le barème s'applique selon cette date)";
    case "pack_versions_differ":
      return "deux versions différentes du barème s'appliquent au dossier : non pris en charge";
    case "currency":
      return `devise du dossier différente de celle du montant fixé par le barème${of(ref)}`;
    case "surendettement_measures":
      return `mesures de surendettement du ${frDate(r.since ?? "")}`;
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

export type Chip = { label: string; tone: "ok" | "warn" | "error" | "neutral" };

/** What ops record to unblock a file (an action, worded as one), by the input the pack requires. */
const INPUT_ACTION: Record<string, string> = {
  "creditor_terms.penalty_clause": "enregistrer la clause de pénalités des CGV du client",
  "creditor_terms.cgv_rate_percent": "enregistrer le taux des CGV du client",
  "creditor_terms.cgv_legal_multiple": "enregistrer le multiple du taux légal des CGV du client",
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

/** The note codes the replay writes (collectoo_worker.engine.replay `_note`) and the value-date reading's
 * (collectoo_worker.engine.value_dates `choose`: `payment_value_date`, `payment_booking_date`), each worded below. */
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
  "payment_booking_date",
] as const;

/** A note the page shows without blocking, led by its item's reference. */
export function noteText(n: Note, refs: Map<string, string>): string {
  const ref = itemRef(n.item_id, refs);
  return `${ref ? `${ref} : ` : ""}${noteSentence(n)}`;
}

/** The note's sentence, without its item (cardLines names the items a sentence concerns together). */
function noteSentence(n: Note): string {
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
      return "indemnité forfaitaire déjà facturée par le cédant : non réclamée une seconde fois.";
    case "charge_held":
      return "indemnité forfaitaire suspendue tant que la facture est contestée.";
    case "not_claimed":
      return "accessoire non réclamé selon le mandat.";
    case "before_cutoff":
      return "avant la date de reprise : montants du cédant seulement.";
    case "barred":
      return "indemnité forfaitaire non due : procédure collective ouverte au plus tard à l'échéance (C. com. L441-10 II).";
    case "charge_in_stop":
      return "indemnité non comptée : procédure collective, surendettement ou délai de grâce en cours à sa date.";
    case "allocation_outside_engine": {
      // M3b-4 review round 10 (new:hors-calcul-day-payment-called-posterieur): `<the day the file is hors calcul
      // from>:<the day the calculation counts it from>:<its kind>:<its id>`, dated on its own date, which may be that day
      // or before it (before our servicing start, or allocated again on a bank return's day). A detail without days (a
      // row written before): the note's date is the day the calculation counts it from.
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
        ? `${notCounted(n.component)} : aucune mise en demeure saisie avec sa pièce${civ1231_6(n.component)}.`
        : `accessoire non compté : aucune mise en demeure saisie avec sa pièce au ${frDate(n.date ?? "")}.`;
    case "notice_without_receipt":
      // review round 1 (ENG-1): no notice received after the due date, and one recorded without its receipt date (whose
      // receipt, once recorded, may start the interest) — one notice or several
      return `${notCounted(n.component)} : une mise en demeure enregistrée n'a pas de date de réception${civ1231_6(n.component)}.`;
    case "notice_before_due_date":
      // every notice recorded was received on or before the item's due date (rules.first_day; OQ-102)
      return `${notCounted(n.component)} : aucune mise en demeure enregistrée n'a été reçue après le jour de son échéance (question ouverte OQ-102).`;
    case "term_missing":
      return `condition du contrat absente ou non remplie (${detail}) : accessoire non compté.`;
    case "acceleration_before_servicing_start":
      return "déchéance du terme antérieure à la reprise : accessoire non compté.";
    case "payment_value_date": {
      // M3b-1 follow-up (brief B4; founder question 25; OQ-62): a bank payment counted from the earlier of its booking
      // and value dates — the earlier-date reading, used because it claims no more than the booking dates on the
      // calculation date (collectoo_worker.engine.value_dates `choose`, review rounds 5 and 6). The date is the day the
      // calculation counts it
      // from; the detail « booking:value:cause » says why that day (review round 2, new:card-note-retained-reason):
      // `value` its value date; `start` our servicing start, later than the value date (the replay counts no cash
      // before it). The value date is always shown, never taken for the day read.
      const [booked, valued, cause] = detail.split(":");
      const day = frDate(n.date ?? "");
      const read =
        cause === "value"
          ? "retenu à sa date de valeur"
          : cause === "start"
            ? `retenu au ${day}, date de reprise du dossier`
            : `retenu au ${day}`; // a cause this page does not know: the day read, never called the value date
      return `paiement comptabilisé le ${frDate(booked ?? "")}, de date de valeur antérieure (${frDate(valued ?? "")}) : ${read}, à vérifier (question ouverte OQ-62).`;
    }
    case "payment_booking_date": {
      // M3b-1 follow-up review rounds 5 and 6 (value_dates `choose`): the file's payments are counted at their booking
      // dates, because counted at their earlier value dates the claim would be higher on the calculation date — the
      // note's date. The detail « count:earlier:booked:currency:starts » gives how many payments have an earlier value
      // date, both claims that day (minor units, in the file's currency) and how many of those payments the earlier
      // reading counts from our servicing start, later than their value date (review round 6,
      // new:fallback-note-says-value-date-when-start-was-read). A count it cannot read (round 5's rows had none): both
      // days named, never the value date alone.
      const [count, earlier, booked, currency, starts] = detail.split(":");
      const many = Number(count) > 1;
      const own = many ? "leur" : "sa";
      const amount = /^-?\d+$/;
      const figures =
        amount.test(earlier ?? "") && amount.test(booked ?? "") && /^[A-Z]{3}$/.test(currency ?? "")
          ? ` (${money(earlier, currency ?? "")} au lieu de ${money(booked, currency ?? "")})`
          : "";
      const counted = many
        ? `${count} paiements comptés à leur date de comptabilisation, pas à leur date de valeur antérieure`
        : "paiement compté à sa date de comptabilisation, pas à sa date de valeur antérieure";
      const from =
        starts === "0"
          ? `à ${own} date de valeur`
          : starts === count
            ? `à la date de reprise du dossier, postérieure à ${own} date de valeur`
            : `à ${own} date de valeur ou, si elle est postérieure, à la date de reprise du dossier`;
      return `${counted} : ${from}, le montant réclamé au ${frDate(n.date ?? "")} serait plus élevé${figures}, à vérifier (question ouverte OQ-62).`;
    }
    default:
      return `${n.code}${detail ? ` (${detail})` : ""}`;
  }
}

/** « intérêts de retard non comptés », « pénalités de retard non comptées »: an interest component not counted, named
 * by its own label (review round 1, UI-7: never legal interest's words on another component). */
function notCounted(component: string | null | undefined): string {
  const label = componentLabel(component ?? "");
  const words = label.charAt(0).toLowerCase() + label.slice(1);
  return `${words} ${/^pénalités\b/.test(words) ? "non comptées" : "non comptés"}`;
}

/** C. civ. 1231-6 is legal interest's text: cited on that component only. */
const civ1231_6 = (component: string | null | undefined) => (component === "legal_interest" ? " (C. civ. 1231-6)" : "");

export type CardLines = { reasons: string[]; notes: string[] };

/** What « Solde et calcul » lists under its chip (M3b-2, B6): the reasons after the chip's own, then the notes, each
 * sentence once whatever the number of components it concerns, the items it concerns named together before it
 * (« F-1, F-2 : accessoire non réclamé selon le mandat. »). */
export function cardLines(s: Summary, refs: Map<string, string>): CardLines {
  const chip = s.reasons[0] ? reasonText(s.reasons[0], refs) : null;
  const reasons = [...new Set(s.reasons.slice(1).map((r) => reasonText(r, refs)))].filter((t) => t !== chip);
  const items = new Map<string, string[]>();
  for (const n of s.notes) {
    const sentence = noteSentence(n);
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
};

export const eventDateLabel = (kind: string) => DATE_LABEL[kind] ?? "Date du fait";

const text = (fd: FormData, name: string) => String(fd.get(name) ?? "").trim();
const DATE = /^\d{4}-\d{2}-\d{2}$/;

/** The details public.record_account_event checks for each kind, from the form; null when one is missing or wrong. */
export function eventDetailsFromForm(kind: string, fd: FormData): Record<string, unknown> | null {
  const day = text(fd, "event_date");
  switch (kind) {
    case "formal_notice": {
      const sent = text(fd, "sent_on");
      const method = text(fd, "method");
      if (!method || !DATE.test(day) || (sent && (!DATE.test(sent) || sent > day))) return null;
      return { ...(sent ? { sent_on: sent } : {}), received_on: day, method };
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

/** The pack's `pre_cutoff` (design §8.5), as public.account_calc_card gives it: claims before our servicing start only
 * through the claim policy, a component the seller already billed skipped (`skip_if_seller_included`). The schema
 * allows `by_claim_policy: true` only (review round 4: no reader gives `false` a meaning), so a pack's `pre_cutoff`
 * alone decides whether days before our start can count (claimRuns). */
export type PreCutoff = { by_claim_policy?: true; base?: string; skip_if_seller_included?: boolean };

/** The file's pack as the fact form reads it (null without one), with what the file's claims depend on (review round 1,
 * LAW-4; review round 2): its servicing start, every claim-policy version (scheduled ones too), the pack's `pre_cutoff`
 * and the components the seller already billed (the file's contract terms, `seller_included`); review round 11, the
 * components the pack computes (public.account_calc_card `pack.components`: each stream's and charge's component, and
 * capitalised interest when it capitalises). */
export type FormPack = {
  code: string;
  limitation: LimitationLine[];
  servicing_start: string | null;
  claim_policy: ClaimPolicyVersion[];
  pre_cutoff: PreCutoff | null;
  seller_included: string[];
  components: string[];
};

/** The day after an ISO date (UTC arithmetic on a calendar day, no time zone). */
function nextDay(iso: string): string {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + 1);
  return d.toISOString().slice(0, 10);
}

/** The day before an ISO date. */
function previousDay(iso: string): string {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() - 1);
  return d.toISOString().slice(0, 10);
}

/** Days `[from, to)` (`to` null: from `from` on) on which a component is counted (`claimed`) or not, and why: the claim
 * policy in force that day does not claim it (`mandate`); before our servicing start, the pack has no `pre_cutoff` and
 * so counts nothing before it, whatever the mandate (`pack_start`; review round 3), the version in force at that start
 * does not claim it from its legal start (`before_start`) or the seller already billed it (`seller_included`). */
export type ClaimRun = {
  from: string;
  to: string | null;
  why: "claimed" | "mandate" | "pack_start" | "before_start" | "seller_included";
};

/** A component's days from `first` on, as the engine claims them (review round 2, new:notice-effect-claim-policy-versions;
 * collectoo_worker.engine.rules.claims, read by the replay day by day): the versions the loader chooses
 * (`claimPolicyChain`), in (effective_from, version) order, each lowered by the waivers from origin that reach it, which
 * are no versions of their own (`claimPolicyApplied`, review rounds 7 and 8); a day before our servicing start reads the
 * version in force AT that start, claimed only with its `from_legal_start` as applied (a waiver's
 * `from_servicing_start` lowers it, its `from_legal_start` never raises it: review round 8), the pack's `pre_cutoff`
 * (without it, no day before that start: the pack's reason, review round 3) and, with `skip_if_seller_included`, not
 * for a component the seller billed; a later day reads the version in force that day. No servicing start known: every
 * day reads its own version. */
export function claimRuns(component: string, first: string, pack: FormPack): ClaimRun[] {
  const versions = claimPolicyApplied(pack.claim_policy);
  const start = pack.servicing_start;
  // the version in force at our start (inForceOn), whose components and `pre_cutoff` decide every day before it — never
  // a later version's (review round 10, mutant O21: the latest version's components)
  const atStart = start === null ? null : inForceOn(versions, start);
  const why = (day: string): ClaimRun["why"] => {
    if (start !== null && day < start) {
      // without the pack's `pre_cutoff` the engine counts nothing before our start, whatever the mandate (replay
      // `_stream` moves the stream's first day to our start; rules.claims refuses the day): the pack is the reason
      if (pack.pre_cutoff === null) return "pack_start";
      if (atStart === null || atStart.pre_cutoff !== "from_legal_start") return "before_start";
      if (pack.pre_cutoff.skip_if_seller_included && pack.seller_included.includes(component)) return "seller_included";
      return atStart.claimed_components.includes(component) ? "claimed" : "before_start";
    }
    return inForceOn(versions, day)?.claimed_components.includes(component) ? "claimed" : "mandate";
  };
  // the answer changes only at our start and at a version's first day
  const breaks = [...new Set([first, ...(start !== null ? [start] : []), ...versions.map((v) => v.effective_from)])]
    .filter((d) => d >= first)
    .sort();
  const runs: ClaimRun[] = [];
  breaks.forEach((day, k) => {
    const w = why(day);
    const last = runs.at(-1);
    if (last !== undefined && last.why === w) last.to = breaks[k + 1] ?? null;
    else runs.push({ from: day, to: breaks[k + 1] ?? null, why: w });
  });
  return runs;
}

/** The days before our servicing start as the engine claims them (rules.claims; claimRuns reads the same rule): only
 * the version in force AT that start decides them, as applied (claimPolicyApplied: the waivers from origin that reach
 * it), with the pack's `pre_cutoff` (without it, nothing: `version` null) and, with its `skip_if_seller_included`, the
 * components the seller already billed (`billed`, those the version claims from their legal start). `claimed` is what is
 * counted before our start. A later version never changes them (review round 10,
 * new:conditions-pre-start-words-not-from-the-version-at-start). `waived` is what the waivers from origin removed from
 * the components that version claims from its legal start, `waived_clause_refs` the clauses of the waivers that removed
 * one of those (review round 12, new:before-start-pack-computes-none-hides-the-waiver-that-decided); a waiver that
 * removed the days before our start leaves both empty: it decides them alone (`version.waived_before_start`). All four
 * name only the components the pack computes (`pack.components`; review round 11,
 * new:before-start-line-states-components-the-pack-never-computes: the engine posts no other, whatever the mandate
 * claims). null without a servicing start. */
export type BeforeStart = {
  start: string;
  version: AppliedClaimPolicy | null;
  claimed: string[];
  billed: string[];
  waived: string[];
  waived_clause_refs: string[];
};

export function beforeStart(pack: FormPack): BeforeStart | null {
  const start = pack.servicing_start;
  if (start === null) return null;
  const atStart = (rows: ClaimPolicyVersion[]) => (pack.pre_cutoff === null ? null : inForceOn(claimPolicyApplied(rows), start));
  // the same version read on the components the pack computes: what it keeps, what the waivers removed, with their clauses
  const computed = atStart(
    pack.claim_policy.map((p) => ({ ...p, claimed_components: p.claimed_components.filter((c) => pack.components.includes(c)) })),
  );
  const legal = computed?.pre_cutoff === "from_legal_start" ? computed : null;
  const kept = legal?.claimed_components ?? [];
  const billed = pack.pre_cutoff?.skip_if_seller_included ? kept.filter((c) => pack.seller_included.includes(c)) : [];
  return {
    start,
    version: atStart(pack.claim_policy),
    claimed: kept.filter((c) => !billed.includes(c)),
    billed,
    waived: legal?.waived ?? [],
    waived_clause_refs: legal?.waiver_clause_refs ?? [],
  };
}

/** « du 21/03/2026 au 31/05/2026 », « le 28/02/2026 », « à partir du 01/06/2026 » (`to` exclusive). */
function runDays(r: ClaimRun): string {
  if (r.to === null) return `à partir du ${frDate(r.from)}`;
  const end = previousDay(r.to);
  return end === r.from ? `le ${frDate(r.from)}` : `du ${frDate(r.from)} au ${frDate(end)}`;
}

const RUN_WORDS: Record<ClaimRun["why"], (r: ClaimRun) => string> = {
  claimed: (r) => `comptés ${runDays(r)}`,
  mandate: (r) => `non réclamés selon le mandat ${runDays(r)}`,
  pack_start: (r) => `non comptés ${runDays(r)}, avant la date de reprise (ce barème ne les compte pas avant elle)`,
  before_start: (r) => `non comptés ${runDays(r)}, avant la date de reprise (le mandat ne les réclame pas avant elle)`,
  seller_included: (r) => `non comptés ${runDays(r)}, avant la date de reprise (déjà facturés par le cédant)`,
};

/** A consumer's notice, as the engine counts its legal interest from the day after its receipt (claimRuns): counted on no
 * day → nothing is computed; counted from that day on → « à partir du lendemain de la réception »; else each run of
 * days, counted or not and why (review round 2: every claim-policy version, scheduled ones too, the version at our start
 * before it, a waiver from origin, the seller's billing — never the policy in force today alone). */
function consumerNoticeEffect(day: string, pack: FormPack, again: string): string {
  const fromNext = `Intérêts au taux légal (C. civ. 1231-6) : à partir du lendemain de la réception, pour les factures échues avant elle (question ouverte OQ-102). ${again}`;
  if (!DATE.test(day)) return fromNext;
  const runs = claimRuns("legal_interest", nextDay(day), pack);
  if (!runs.some((r) => r.why === "claimed")) {
    return "Intérêts au taux légal non réclamés selon le mandat : la mise en demeure est enregistrée, rien n'est calculé.";
  }
  if (runs.length === 1) return fromNext;
  return `Intérêts au taux légal (C. civ. 1231-6), pour les factures échues avant la réception (question ouverte OQ-102) : ${runs.map((r) => RUN_WORDS[r.why](r)).join(" ; ")}. ${again}`;
}

const NUMBER_WORDS: Record<number, string> = { 1: "un", 2: "deux", 3: "trois", 4: "quatre", 5: "cinq", 10: "dix", 30: "trente" };

/** « P5Y » → « de cinq ans »; « P1Y » → « d'un an ». */
function periodWords(period: string): string {
  const n = Number(/^P(\d+)Y$/.exec(period)?.[1] ?? Number.NaN);
  const words = NUMBER_WORDS[n] ?? String(n);
  return n === 1 ? "d'un an" : `de ${words} ans`;
}

/** « C. com. art. L110-4 I » → « C. com. L110-4 »: a title without « art. » and its paragraph. */
const shortTitle = (title: string) => title.replace(" art. ", " ").replace(/ (?:al\. \d+|[IVX]+)$/, "");

/** « de cinq ans (C. com. L110-4 ou C. civ. 2224) », « d'un an des prestations de communications électroniques d'un
 * opérateur (C. postes et comm. électr. L34-2) ». */
const lineTail = (l: LimitationLine) =>
  `${periodWords(l.period)}${l.scope_fr ? ` ${l.scope_fr}` : ""} (${l.basis.map(shortTitle).join(" ou ")})`;

const KIND_WORD: Record<string, string> = { prescription: "Prescription", forclusion: "Forclusion" };
const kindWord = (kind: string) => KIND_WORD[kind] ?? kind;

/** Several lines named together: « Prescriptions de deux ans (C. conso L218-2) et d'un an des prestations de
 * communications électroniques d'un opérateur (C. postes et comm. électr. L34-2) ». */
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
  const frozen = (why: string) => `Le dossier passe hors calcul à partir du ${frDate(day)} (${why}) : plus rien n'est calculé après cette date. ${again}`;
  switch (kind) {
    case "judgment":
      return `Le dossier passe hors calcul à partir du ${frDate(day)} : plus rien n'est calculé après cette date. ${again}`;
    case "surendettement_measures":
      return frozen("mesures de surendettement : non calculées");
    case "interest_forfeiture":
      return frozen("déchéance du droit aux intérêts : non calculée");
    case "judicial_delay": {
      const orders = [
        details.reduced_rate === true ? "taux réduit par le juge" : null,
        details.capital_first === true ? "paiements imputés d'abord sur le capital" : null,
      ].filter((o): o is string => o !== null);
      if (orders.length > 0) return frozen(`délai de grâce avec ${orders.join(" et ")} : non calculé`);
      const from = frDate(String(details.from ?? day));
      const to = String(details.to ?? "");
      // review round 1 (UI-4): an end not yet entered is said to be entered, never « au , »
      const end = DATE.test(to) ? `au ${frDate(to)}` : null;
      // the engine suspends every stream but legal interest at the base rate (OQ-59's default): the B2C pack has only
      // that one. Review round 1 (LAW-3): the text quoted, never paraphrased; whether legal interest is one of its
      // « majorations d'intérêts ou […] pénalités » is OQ-59, à vérifier
      return b2c
        ? `Intérêts au taux légal : comptés pendant le délai du ${from} ${end ?? "à sa fin (à saisir)"} ; C. civ. 1343-5 al. 4 : « Les majorations d'intérêts ou les pénalités prévues en cas de retard ne sont pas encourues pendant le délai fixé par le juge. » — l'intérêt au taux légal n'est pas traité comme tel, à vérifier (question ouverte OQ-59). ${again}`
        : `Les pénalités et majorations ne courent pas du ${from} ${end ?? "à la fin du délai (à saisir)"} (C. civ. 1343-5 al. 4). ${again}`;
    }
    case "formal_notice":
      if (b2b) return `Pénalités B2B : sans effet, elles sont dues sans rappel (C. com. L441-10 II). ${again}`;
      return b2c
        ? consumerNoticeEffect(day, pack, again)
        : `Intérêts au taux légal : à partir du lendemain de la réception, pour les sommes déjà échues. ${again}`;
    case "acknowledgement":
    case "court_claim_filed":
      return `${limitationEffect(kind, day, pack.limitation)} ${again}`;
    case "acceleration":
      if (b2b) return `Sans effet sur les pénalités d'une facture (la déchéance du terme vise un prêt). ${again}`;
      return b2c
        ? `Sans effet sur les intérêts d'une facture (la déchéance du terme vise un prêt). ${again}`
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

/** The components the seller already billed, as the engine reads them (`contract_terms.seller_included` of the file's own
 * terms: public.account_calc_card lists only the heads; item-level terms block the file). */
export function sellerIncluded(terms: { claim_item_id: string | null; terms: Record<string, unknown> }[]): string[] {
  const value = terms.find((t) => t.claim_item_id === null)?.terms.seller_included;
  return Array.isArray(value) ? value.map(String) : [];
}

const lowerLabels = (components: string[]) => components.map((c) => componentLabel(c).toLowerCase()).join(", ");

/** « ; non réclamés depuis l'origine (renonciation, mandat, art. 8) : intérêts au taux légal », the components waivers
 * from origin removed, with those waivers' clauses; nothing when they removed none. Said on a version's line
 * (calc-cards.tsx `policyWords`) and on the days before our start (beforeStartWords; review round 12). */
export function waivedWords(components: string[], clauses: string[]): string {
  if (components.length === 0) return "";
  const refs = clauses.length > 0 ? `, mandat, ${clauses.join(", ")}` : "";
  return ` ; non réclamés depuis l'origine (renonciation${refs}) : ${lowerLabels(components)}`;
}

/** The card's « Conditions » line on the days before our start (review round 10), « Avant la date de reprise
 * (01/03/2026) : » then, said once from beforeStart, what is counted (« depuis leur point de départ légal », the
 * version's clause, and what the seller already billed), or « seuls les montants déclarés par le cédant » with what
 * decides it: the pack (no `pre_cutoff`), no version in force at that start, a version claiming nothing (its clause, or
 * the clauses of the waivers from origin that removed every component), its days before our start not claimed (its
 * clause, or the clauses of the waivers that removed them), a pack computing none of the components it claims there (its
 * clause; review round 11), or the seller's billing. When the version claims from its legal start, the line ends with
 * the components waivers from origin removed from it, with those waivers' clauses, whatever it says of the others
 * (waivedWords; review round 12: with a later version in force they stood nowhere on the card). Only the components the
 * pack computes are named (beforeStart). null without a servicing start. */
export function beforeStartWords(pack: FormPack): string | null {
  const b = beforeStart(pack);
  if (b === null) return null;
  const head = `Avant la date de reprise (${frDate(b.start)}) : `;
  const waived = waivedWords(b.waived, b.waived_clause_refs);
  const only = (why: string, source: string | null, also = "") =>
    `${head}seuls les montants déclarés par le cédant (${why}${source ? ` : ${source}` : ""})${also}.`;
  if (pack.pre_cutoff === null) return only("ce barème ne compte aucun accessoire avant elle", null);
  const v = b.version;
  if (v === null) return only("aucun mandat ne liste d'accessoires à cette date", null);
  const clause = v.mandate_clause_ref ? `mandat, ${v.mandate_clause_ref}` : null;
  const waivers = (refs: string[]) => `renonciation depuis l'origine${refs.length > 0 ? `, mandat, ${refs.join(", ")}` : ""}`;
  if (v.claimed_components.length === 0) {
    return only("aucun accessoire réclamé à cette date", v.waived.length > 0 ? waivers(v.waiver_clause_refs) : clause);
  }
  if (v.pre_cutoff !== "from_legal_start") {
    return only("non réclamés avant elle", v.waived_before_start ? waivers(v.before_start_clause_refs) : clause);
  }
  // review round 11: the version claims components from their legal start, none of which the pack computes; review round
  // 12: once the waivers from origin removed those it does compute (`waived`)
  if (b.claimed.length === 0 && b.billed.length === 0) {
    return only(`ce barème ne calcule aucun des accessoires ${waived ? "restant " : ""}réclamés avant elle`, clause, waived);
  }
  if (b.claimed.length === 0) return only("déjà facturés par le cédant", lowerLabels(b.billed), waived);
  const billed = b.billed.length > 0 ? ` ; déjà facturés par le cédant : ${lowerLabels(b.billed)}` : "";
  return `${head}${lowerLabels(b.claimed)}, depuis leur point de départ légal${clause ? ` (${clause})` : ""}${billed}${waived}.`;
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
  late_rate_percent: "taux de retard",
  late_margin_pp: "majoration de retard (points)",
  contractual_indemnity: "indemnité contractuelle",
  capitalisation_clause: "clause de capitalisation",
  exigibility_is_notice: "exigibilité valant mise en demeure",
  statutory_indemnity_clause: "clause d'indemnité légale",
  seller_included: "déjà facturé par le cédant",
};

/** Contract terms in words, each with its source (public.account_calc_card gives numbers as text). */
export function contractTermsWords(t: { terms: Record<string, unknown>; source: string }, currency: string): string {
  const value = (k: string, v: unknown): string => {
    if (typeof v === "boolean") return v ? "oui" : "non";
    if (Array.isArray(v)) return v.map((c) => componentLabel(String(c)).toLowerCase()).join(", ");
    const text = String(v);
    if (k.endsWith("_minor") && /^-?\d+$/.test(text)) return money(text, currency);
    if (DATE.test(text)) return frDate(text);
    if (k.endsWith("_percent")) return `${percentWords(text)} %`;
    return percentWords(text);
  };
  const parts = Object.entries(t.terms).map(([k, v]) => `${TERM_LABEL[k] ?? k} : ${value(k, v)}`);
  return `${parts.join(" ; ") || "aucune clause"} (source : ${TERMS_SOURCE[t.source] ?? t.source})`;
}
