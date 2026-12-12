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
      return `mise en demeure reçue au plus tard le jour de l'échéance${of(ref)} (question ouverte OQ-102)`;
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
    case "allocation_outside_engine":
      return `paiement du ${frDate(n.date ?? "")} postérieur à la date hors calcul : non imputé par le calcul.`;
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
      return `condition du contrat absente ou non remplie (${detail}) : accessoire non compté.`;
    case "acceleration_before_servicing_start":
      return "déchéance du terme antérieure à la reprise : accessoire non compté.";
    case "payment_value_date":
      // M3b-1 follow-up (brief B4; founder question 25; OQ-62): a bank payment read at the earlier of its booking and
      // value dates (never before our start); the date is the day the calculation counts it from, the detail its booking
      return `paiement comptabilisé le ${frDate(detail)}, retenu au ${frDate(n.date ?? "")}, sa date de valeur étant antérieure : à vérifier (question ouverte OQ-62).`;
    default:
      return `${n.code}${detail ? ` (${detail})` : ""}`;
  }
}

export type CardLines = { reasons: string[]; notes: string[] };

/** What « Solde et calcul » lists under its chip (M3b-2, B6): the reasons after the chip's own, then the notes, each
 * sentence once whatever the number of components it concerns, the items it concerns named together
 * (« F-1, F-2 : … »). */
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
      const to = frDate(String(details.to ?? ""));
      // the engine suspends every stream but legal interest at the base rate (OQ-59): the B2C pack has only that one
      return b2c
        ? `Intérêts au taux légal : comptés pendant le délai du ${from} au ${to}, qui ne suspend que les majorations d'intérêts et les pénalités (C. civ. 1343-5 al. 4 ; question ouverte OQ-59). ${again}`
        : `Les pénalités et majorations ne courent pas du ${from} au ${to} (C. civ. 1343-5 al. 4). ${again}`;
    }
    case "formal_notice":
      if (b2b) return `Pénalités B2B : sans effet, elles sont dues sans rappel (C. com. L441-10 II). ${again}`;
      return b2c
        ? `Intérêts au taux légal (C. civ. 1231-6) : à partir du lendemain de la réception, pour les factures échues avant elle (question ouverte OQ-102). ${again}`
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
