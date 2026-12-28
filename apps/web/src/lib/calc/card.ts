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
import { beforeStartComponents, rateFromText } from "./accessories";
import { type ClaimPolicyVersion, claimPolicyApplied, inForceOn } from "./claim-policy";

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
    default:
      return r.reason;
  }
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
  "term_missing",
  "acceleration_before_servicing_start",
  "payment_value_date",
  "payment_booking_date",
] as const;

/** A note the page shows without blocking. */
export function noteText(n: Note, refs: Map<string, string>): string {
  const ref = itemRef(n.item_id, refs);
  const lead = ref ? `${ref} : ` : "";
  const detail = n.detail ?? "";
  switch (n.code) {
    case "below_floor": {
      const [rate, floor] = detail.split("<");
      return `${lead}taux des CGV ${percentWords(rate ?? "")} inférieur au plancher légal du ${semesterWords(n.date ?? "")} (${percentWords(floor ?? "")}) : appliqué tel quel, à vérifier.`;
    }
    case "stopped": {
      const causes = detail.split(",").map((c) => STOP_CAUSE[c] ?? c);
      return `${lead}intérêts arrêtés le ${frDate(n.date ?? "")} (${causes.join(", ")}).`;
    }
    case "seller_included":
      return `${lead}indemnité forfaitaire déjà facturée par le cédant : non réclamée une seconde fois.`;
    case "charge_held":
      return `${lead}indemnité forfaitaire suspendue tant que la facture est contestée.`;
    case "not_claimed":
      return `${lead}accessoire non réclamé selon le mandat.`;
    case "before_cutoff":
      return `${lead}avant la date de reprise : montants du cédant seulement.`;
    case "barred":
      return `${lead}indemnité forfaitaire non due : procédure collective ouverte au plus tard à l'échéance (C. com. L441-10 II).`;
    case "charge_in_stop":
      return `${lead}indemnité non comptée : procédure collective, surendettement ou délai de grâce en cours à sa date.`;
    case "allocation_outside_engine": {
      // M3b-4 review round 10 (new:hors-calcul-day-payment-called-posterieur): `<the day the file is hors calcul
      // from>:<the day the calculation counts it from>:<its kind>:<its id>`, dated on its own date, which may be that day
      // or before it (before our servicing start, or allocated again on a bank return's day). A detail without days (a
      // row written before): the note's date is the day the calculation counts it from.
      const [frozen, counted, kind] = detail.split(":");
      if (!counted) return `${lead}paiement que le calcul date du ${frDate(n.date ?? "")} : non imputé par le calcul (dossier hors calcul).`;
      const name = kind === "netting" ? "avoir appliqué le" : "paiement du";
      const dated = counted === n.date ? "" : `, que le calcul date du ${frDate(counted)}`;
      return `${lead}${name} ${frDate(n.date ?? "")}${dated} : non imputé par le calcul (dossier hors calcul depuis le ${frDate(frozen)}).`;
    }
    case "tape_event_ignored":
      return `${lead}fait du fichier du cédant non retenu comme point de départ : enregistrez-le avec sa pièce.`;
    case "notice_missing":
      return `${lead}mise en demeure requise non enregistrée : accessoire non compté.`;
    case "term_missing":
      return `${lead}condition du contrat non enregistrée (${detail}) : accessoire non compté.`;
    case "acceleration_before_servicing_start":
      return `${lead}déchéance du terme antérieure à la reprise : accessoire non compté.`;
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
      return `${lead}paiement comptabilisé le ${frDate(booked ?? "")}, de date de valeur antérieure (${frDate(valued ?? "")}) : ${read}, à vérifier (question ouverte OQ-62).`;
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
      return `${lead}${counted} : ${from}, le montant réclamé au ${frDate(n.date ?? "")} serait plus élevé${figures}, à vérifier (question ouverte OQ-62).`;
    }
    default:
      return `${lead}${n.code}${detail ? ` (${detail})` : ""}`;
  }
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

const LIMITATION_RECOMPUTED = "Dates indicatives de prescription et de forclusion : recalculées selon le barème du dossier.";

/** What the fact does to the calculation of the file's pack (`pack`: the file's rule-pack code, null without one), said
 * before it is sent, as the engine computes it: a judgment, surendettement measures, an interest forfeiture and a
 * judge's delay with a reduced rate or payments on capital first make every file hors calcul from their date
 * (collectoo_worker.engine.rules.UNIVERSAL_HORS_CALCUL). An acknowledgement and a court claim name the B2B pack's two
 * prescriptions (M3b-1 review round 2): the acknowledgement interrupts C. com. L110-4's five years only, if they run
 * that day (C. civ. 2240, 2231), never C. postes et comm. électr. L34-2's year (OQ-105); a court claim interrupts both
 * until the proceedings end (C. civ. 2241, 2242), so no new period is said to run from its date (the engine's
 * indicative date, the claim's date plus the period, is a lower bound of the law's unless C. civ. 2243 voids the
 * interruption: COMPLIANCE INT-14). */
export function eventEffect(kind: string, day: string, details: Record<string, unknown>, pack: string | null): string {
  const again = "Recalcul automatique.";
  if (!pack) return "Aucun barème pour ce type de créance : le fait est enregistré, rien n'est calculé.";
  const b2b = pack.startsWith("b2b_invoice.");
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
      return `Les pénalités et majorations ne courent pas du ${frDate(String(details.from ?? day))} au ${frDate(String(details.to ?? ""))} (C. civ. 1343-5 al. 4). ${again}`;
    }
    case "formal_notice":
      return b2b
        ? `Pénalités B2B : sans effet, elles sont dues sans rappel (C. com. L441-10 II). ${again}`
        : `Intérêts au taux légal : à partir du lendemain de la réception, pour les sommes déjà échues. ${again}`;
    case "acknowledgement":
      return b2b
        ? `Prescription de cinq ans (C. com. L110-4 ou C. civ. 2224) : interrompue par la reconnaissance du ${frDate(day)} si son délai court ce jour-là ; un nouveau délai de cinq ans court alors de cette date (C. civ. 2240, 2231). Prescription d'un an des prestations de communications électroniques d'un opérateur (C. postes et comm. électr. L34-2) : date indicative inchangée, la reconnaissance n'est pas retenue pour ce délai (question ouverte OQ-105). ${again}`
        : `${LIMITATION_RECOMPUTED} ${again}`;
    case "court_claim_filed":
      return b2b
        ? `Prescriptions de cinq ans (C. com. L110-4 ou C. civ. 2224) et d'un an des prestations de communications électroniques d'un opérateur (C. postes et comm. électr. L34-2) : interrompues par la demande en justice du ${frDate(day)} si leur délai court ce jour-là, jusqu'à l'extinction de l'instance (C. civ. 2241, 2242). ${again}`
        : `${LIMITATION_RECOMPUTED} ${again}`;
    case "acceleration":
      return b2b
        ? `Sans effet sur les pénalités d'une facture (la déchéance du terme vise un prêt). ${again}`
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

/** « Conditions »: the days before our servicing start, said once, as the engine claims them (rules.claims; design §8.5):
 * the version in force AT that start decides them, never a later one, as it applies (claimPolicyApplied: the waivers from
 * origin that reach it, whatever their day, lower its components and its `from_legal_start`); then the components the
 * file's pack computes, less those the seller already billed; else « seuls les montants déclarés par le cédant » with
 * what decides it: the version's clause, or the clauses of the waivers that removed every component it claims, or its days
 * before our start. When the version claims from its legal start, the line ends with the components the pack computes
 * that waivers from origin removed from it, with those waivers' clauses (waivedWords). null without that start, or for a
 * pack that counts nothing before it. Found in M3b-2's review rounds 10 to 12
 * (new:conditions-pre-start-words-not-from-the-version-at-start,
 * new:before-start-line-states-components-the-pack-never-computes): each version's line said it of itself. */
export function beforeStartWords(file: {
  pack_code: string | null;
  servicing_start: string | null;
  claim_policy: ClaimPolicyVersion[];
  seller_included: string[];
}): string | null {
  const start = file.servicing_start;
  const computes = beforeStartComponents(file.pack_code);
  if (start === null || computes === null) return null;
  const version = inForceOn(claimPolicyApplied(file.claim_policy), start);
  // the same version read on the components the pack computes: what it keeps, what the waivers removed, with their clauses
  const computed = inForceOn(
    claimPolicyApplied(file.claim_policy.map((p) => ({ ...p, claimed_components: p.claimed_components.filter((c) => computes.includes(c)) }))),
    start,
  );
  const head = `Avant la date de reprise (${frDate(start)}) : `;
  const only = (why: string, source: string | null, also = "") =>
    `${head}seuls les montants déclarés par le cédant (${why}${source ? ` : ${source}` : ""})${also}.`;
  if (version === null || computed === null) return only("aucun mandat ne liste d'accessoires à cette date", null);
  const clause = version.mandate_clause_ref ? `mandat, ${version.mandate_clause_ref}` : null;
  const waivers = (refs: string[]) => `renonciation depuis l'origine${refs.length > 0 ? `, mandat, ${refs.join(", ")}` : ""}`;
  if (version.claimed_components.length === 0) {
    return only("aucun accessoire réclamé à cette date", version.waived.length > 0 ? waivers(version.waiver_clause_refs) : clause);
  }
  if (version.pre_cutoff !== "from_legal_start") {
    return only("non réclamés avant elle", version.waived_before_start ? waivers(version.before_start_clause_refs) : clause);
  }
  const waived = waivedWords(computed.waived, computed.waiver_clause_refs);
  const counted = computed.claimed_components;
  if (counted.length === 0) {
    return only(`ce barème ne calcule aucun des accessoires ${waived ? "restant " : ""}réclamés avant elle`, clause, waived);
  }
  const billed = counted.filter((c) => file.seller_included.includes(c));
  const left = counted.filter((c) => !billed.includes(c));
  if (left.length === 0) return only("déjà facturés par le cédant", lowerLabels(billed), waived);
  const also = billed.length > 0 ? ` ; déjà facturés par le cédant : ${lowerLabels(billed)}` : "";
  return `${head}${lowerLabels(left)}, depuis leur point de départ légal${clause ? ` (${clause})` : ""}${also}${waived}.`;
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
