/**
 * M3b-1 (design docs/design/m3-calculation.md §13; plan docs/design/m3b-1-plan.md §6): the file page's cards in French —
 * « Solde et calcul » (the engine's figures beside the ledger's), « Faits de calcul » (the facts recorded and the form
 * that adds one) and « Conditions ». Pure. Amounts are integer cents as text (public.account_calc_card), formatted from a
 * BigInt, never a JS number; rates are decimal strings or integer micro-percents as text.
 *
 * A figure of a pack TO VALIDATE is « Calcul indicatif », never « Solde dû »: only a validated version activated for the
 * servicer and a file « à jour » give a balance owed (design §7.7.5).
 */
import type { ErrorCode } from "@/lib/boarding/forms";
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
 * card says so (brief B3, founder question 21 b; review round 1, LAW-8); null for another pack or none: a loan pack's
 * notes count it (cardLines, M3b-3). */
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
      return NOT_ALLOWED_WORDS[detail] ?? `cas hors du champ du barème (${detail})`;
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
      // M3b-4 review round 1 (UI-8): `contract_date_from|contract_date_before:<limit>:<the contract's date>`, the
      // file's, or one loan's own (M3b-3 review round 1, LAW-5), led by its reference
      const [bound, limit, contract] = detail.split(":");
      if (!limit || !contract) return "période hors du champ du barème";
      const span = bound === "contract_date_before" ? `avant le ${frDate(limit)}` : `à partir du ${frDate(limit)}`;
      return `contrat conclu le ${frDate(contract)}${of(ref)}, hors du champ de ce barème (contrats conclus ${span}) : vérifiez la date du contrat et le régime du dossier`;
    }
    case "schedule_missing":
      // M3b-3 review round 1 (UI-6): why the loader rebuilt none, each worded as what ops should do
      return `tableau d'amortissement manquant${of(ref)} : ${SCHEDULE_MISSING[detail] ?? SCHEDULE_MISSING[""]}`;
    case "schedule_replaced": {
      // M3b-4 review round 5 (new:figures-read-a-replaced-table): the loan's recorded table replaced on `since` by a
      // rescheduling or measures (`detail`: its kind) whose own table is not recorded; the figures stop at that day.
      // Review round 6 (new:payment-after-replacement-imputes-capital-not-yet-due): but a payment still takes what was
      // due the day before, the capital not yet due then staying held (`not_yet_due_capital`). Fix round 3 on the stack:
      // « à importer », never « n'est pas importé » — one imported before the fact was recorded may be its own —, and the
      // last one's table only: an imported table is read as that of the last such fact recorded before it. Never one dated
      // from the day the file stops being computed on, surendettement measures' too: its table would take from the figures
      // what the one in force until then gives (fix round 7, new:last-table-asked-for-on-a-file-stopped-before-the-last-
      // rescheduling)
      const w = restartWords(detail);
      return `${w.name} du ${frDate(r.since ?? "")}${of(ref)} : le tableau d'amortissement ${w.puts} (celui du dernier réaménagement, s'il y en a eu d'autres depuis et avant l'arrêt éventuel du calcul) est à importer ; rien n'est plus calculé du prêt à partir de cette date, sinon l'imputation des paiements sur ce qui était échu la veille : importez ce tableau, dont la première échéance est postérieure à cette date, même s'il l'a été avant l'enregistrement de ce fait (« Importer le tableau d'amortissement », dans « Conditions »)`;
    }
    case "schedule_same_day_replacement": {
      // M3b-4 review round 7 (new:contract-table-replaced-on-its-first-due-date-read-as-put-in-place): the recorded
      // table's first instalment falls on the replacement's day, so it may be the table it put in place or the one it
      // replaced on its first day; the figures stop at that day as for a replaced table (claims less), never « n'est pas
      // importé ». A later replacement replaced whichever it is, and an imported table is read as the last one's: its own is
      // asked for, not this one's (M3b-3's fix round 6 on the stack, new:same-day-reason-asks-for-the-superseded-table),
      // unless the file stops before it, as above
      const w = restartWords(detail);
      return `${w.name} du ${frDate(r.since ?? "")}${of(ref)}, jour de la première échéance du tableau d'amortissement enregistré : nos données ne disent pas si ce tableau est celui ${w.puts} ou celui ${w.replaces} ; rien n'est plus calculé du prêt à partir de cette date, sinon l'imputation des paiements sur ce qui était échu la veille, à vérifier : s'il est celui ${w.replaces}, importez celui ${w.puts} ; s'il y a eu d'autres réaménagements depuis et avant l'arrêt éventuel du calcul, importez celui du dernier (« Importer le tableau d'amortissement », dans « Conditions »)`;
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
      // review round 1 (ENG-1): every notice recorded was received on or before the due date (rules.first_day)
      return `aucune mise en demeure reçue après le jour de l'échéance${of(ref)} (question ouverte OQ-102)`;
    case "acceleration_missing":
      return `déchéance du terme connue du seul fichier du cédant${of(ref)} : à enregistrer avec sa pièce`;
    case "acceleration_not_justified":
      // M3b-3 (brief B6): the rule's named cause, worded as what ops should do — the same words on every loan pack; the
      // acceleration named by its date (review round 1, ENG-8: a later one after a regularised one)
      return detail
        ? `déchéance du terme${on(r.since)}${of(ref)} non retenue : ${accelerationCause(detail)}`
        : `déchéance du terme enregistrée${of(ref)}, non retenue : ses conditions préalables ne sont pas toutes établies dans les faits de calcul`;
    case "acceleration_undetermined":
      return undeterminedText(detail, `${on(r.since)}${of(ref)}`, r.since ?? null);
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
      // the professional loan's hors calcul (M3b-3): a liquidation — the conservative default, not L641-3's rule, which
      // applies L622-28's first sentence with its loan exception (Cass. com. 9 sept. 2026; review round 1, LAW-1; OQ-58)
      return `liquidation judiciaire ouverte le ${frDate(r.since ?? "")} (C. com. L641-3) : les intérêts du prêt ne sont plus calculés : à vérifier (question ouverte OQ-58)`;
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

/** A recorded fact that replaces a loan's table, as the card names it (its short label in « Faits de calcul »:
 * « Rééchelonnement »). */
const RESCHEDULING = "réaménagement ou rééchelonnement";

/** What is not known of a notice received by the day the recorded table may have been put in place (on the stack,
 * new:notice-before-a-rescheduling-read-on-its-table-said-nothing-due; replay `_before_table`): never « aucune échéance
 * n'était impayée » nor « réglé », read on a table that was not in force. */
function beforeTable(since: string | undefined): string {
  return `au plus tard le jour du ${RESCHEDULING} du ${frDate(since ?? "")} : le tableau d'amortissement enregistré peut n'être en vigueur que depuis ce jour, et nos données ne disent pas quelles échéances étaient alors impayées`;
}

/** « (F-1) » after a reason about one item; nothing for the file's. */
function of(ref: string): string {
  return ref ? ` (${ref})` : "";
}

/** « du 30/09/2025 » after « déchéance du terme » when the reason dates it. */
function on(day: string | null | undefined): string {
  return day ? ` du ${frDate(day)}` : "";
}

/** A value outside what the pack allows, by the input (M3b-3 review round 1, MONEY-1: never a raw path). */
const NOT_ALLOWED_WORDS: Record<string, string> = {
  "contract_terms.contractual_indemnity.base":
    "assiette de la clause d'indemnité contractuelle hors de celle du barème (le principal et les intérêts du contrat échus) : indemnité non calculée, à vérifier",
};

/** Why no schedule was rebuilt (collectoo_worker.engine.schedule.MISSING_WHY; review round 1, UI-6). */
export const SCHEDULE_MISSING: Record<string, string> = {
  terms_incomplete:
    "importez celui du contrat, ou enregistrez dans ses conditions le capital emprunté, le taux, la durée et la première échéance (il est alors reconstitué)",
  not_monthly: "échéances non mensuelles, il n'est pas reconstitué : importez celui du contrat",
  deferral: "prêt avec différé d'amortissement, il n'est pas reconstitué : importez celui du contrat",
  several_loans: "plusieurs prêts au dossier, il n'est jamais reconstitué : importez celui de chaque prêt",
  "": "importez celui du contrat",
};

/** The tokens of an undetermined acceleration that are readings of the delay (« selon la lecture »); the others say
 * why no reading is made (review round 1, CARD-1, UI-5). */
const READ_TOKENS = ["payment_date", "payment_pending", "payment_taken_back", "before_servicing_start", "imputation", "several_debts_imputation"];

/** What the readings of a notice's delay find (`readings.combine`'s outcomes): « réglé ou non » when they find the arrears
 * paid in some and unpaid in others; review round 7 (new:undetermined-nothing-due-reading-worded-paid-or-not): a
 * reading finding no instalment unpaid at the receipt is said as such (`nothing_due:<receipt>:<read>:<the others>`;
 * received before our start, what the opening showed at our start, as `acceleration_nothing_due`), the others' outcomes
 * after it — never « réglé » for a reading where nothing was owed. `other`: another notice of the loan's, named before. */
const OTHERS: Record<string, string> = { paid: "a été réglé", unpaid: "n'a pas été réglé", paid_or_unpaid: "a été réglé ou non" };
function readingsWords(tokens: string[], other: boolean): string {
  const nothing = tokens.find((x) => x.split(":")[0] === "nothing_due");
  if (!nothing) return `l'arriéré a été réglé ou non dans ${other ? "ce délai" : "le délai de la mise en demeure"}`;
  const [, received, read, others] = nothing.split(":");
  const rest = OTHERS[others ?? ""] ?? "a été réglé ou non";
  if (other) {
    const none =
      received === read
        ? "aucune échéance n'était impayée à sa réception"
        : `aucune échéance échue au plus tard à sa réception n'était impayée à la reprise, le ${frDate(read ?? "")}`;
    return `${none}, ou l'arriéré qu'elle réclamait ${rest} dans ce délai`;
  }
  const none =
    received === read
      ? `aucune échéance n'était impayée à la réception de la mise en demeure, le ${frDate(received ?? "")}`
      : `aucune échéance échue au plus tard à la réception de la mise en demeure, le ${frDate(received ?? "")}, n'était impayée à la reprise, le ${frDate(read ?? "")}`;
  return `${none}, ou l'arriéré ${rest} dans son délai`;
}

/** `acceleration_undetermined` (M3b-3, brief B2, B3): the readings of the notice's delay differ, what decides named;
 * a bound or a missing schedule is no reading — its own sentence, never « réglé ou non » (review round 1, CARD-1).
 * Review round 5: the delay read may be another notice's, whose delay ran past the acceleration's notice's
 * (`other_notice:<received>:<last day>`): said first, with the conservative default it reads (OQ-106). `since`: the
 * acceleration's date. */
function undeterminedText(detail: string, which: string, since: string | null): string {
  const tokens = detail.split(",");
  const [kind, a, b] = tokens[0].split(":");
  const other = tokens.find((x) => x.split(":")[0] === "other_notice");
  const [, got, end] = (other ?? "").split(":");
  const lead = other
    ? `la mise en demeure sur laquelle elle repose est restée sans effet, mais une autre mise en demeure de ce prêt, reçue le ${frDate(got ?? "")}, laissait jusqu'au ${frDate(end ?? "")} pour régulariser : si l'arriéré qu'elle réclamait a été réglé dans ce délai, la déchéance n'est pas retenue (choix par défaut, à vérifier : question ouverte OQ-106) ; `
    : "";
  const delay = other ? "ce délai" : "le délai de la mise en demeure";
  switch (kind) {
    case "several_loans_pending":
      return `déchéance du terme${which} non comptée : ${lead}plusieurs prêts au dossier et un paiement non imputé daté dans ${delay} ; le prêt qu'il aurait payé n'est jamais deviné : imputez-le, la déchéance est alors relue (question fondateur 24)`;
    case "several_loans_taken_back":
      return `déchéance du terme${which} non comptée : ${lead}plusieurs prêts au dossier et un paiement désimputé dans ${delay} ; le prêt qu'il aurait payé n'est jamais deviné : imputez-le, la déchéance est alors relue (question fondateur 14)`;
    case "several_loans_undetermined":
      return `déchéance du terme${which} indéterminée : ${lead}la déchéance d'un autre prêt du dossier, antérieure, est elle-même indéterminée et peut changer ce que les paiements ont réglé ; tranchez-la d'abord`;
    case "readings_beyond_budget":
      // the budget is each acceleration's, never the file's (review round 2); its other notices' readings included
      // (review round 5)
      return `déchéance du terme${which} non comptée : ${lead}${a} lectures ${other ? "des délais de ces mises en demeure" : "du délai de la mise en demeure"} seraient nécessaires, au-delà des 9 qu'un calcul lit pour une déchéance du terme (question fondateur 29) ; à vérifier`;
    case "schedule_missing":
      return `déchéance du terme${which} indéterminée : tableau d'amortissement manquant, l'arriéré ne peut être lu ; importez-le`;
    case "notice_before_table":
      // another notice of the loan's, its delay past the acceleration's own notice's (OQ-106's default when complied with)
      return `déchéance du terme${which} indéterminée : ${lead}cette autre mise en demeure a été reçue ${beforeTable(b)} ; à trancher, rien n'est compté de la déchéance d'ici là`;
    case "other_notice_no_receipt": {
      // review round 6 (new:other-notice-without-receipt-ignored): read both ways — received, it may defeat the
      // acceleration; never received, it is no notice — no text read decides: the conservative default. Review round 7
      // (new:no-receipt-lead-false-for-notice-sent-after-acceleration): worded from the dates — sent on or before the
      // acceleration, its delay may have run on its date; sent after it, it was received after it at the earliest, a
      // later notice whose delay runs past it (OQ-106's later-notice default, as `later_notice`)
      const sent = a ?? "";
      const after = since !== null && sent > since.slice(0, 10);
      const why =
        since === null
          ? "reçue, elle peut empêcher de retenir la déchéance"
          : after
            ? "reçue, elle laisserait au débiteur un délai pour régulariser courant après la date de la déchéance, et celle-ci ne serait pas retenue"
            : "reçue, son délai a pu courir encore à la date de la déchéance";
      return `déchéance du terme${which} indéterminée : une autre mise en demeure de ce prêt, envoyée le ${frDate(sent)}${after ? ", après la déchéance," : ","} n'a pas de date de réception enregistrée : ${why} (choix par défaut, à vérifier : question ouverte OQ-106) ; enregistrez sa date de réception, la déchéance est alors relue`;
    }
    default: {
      // review round 7: a reading finding nothing due at the receipt is OQ-106's default too (founder question 34)
      const nothing = tokens.some((x) => x.split(":")[0] === "nothing_due");
      return `déchéance du terme${which} indéterminée : ${lead}selon la lecture, ${readingsWords(tokens, !!other)} (${tokens
        .filter((x) => READ_TOKENS.includes(x.split(":")[0]))
        .map(readingToken)
        .join(" ; ")}) ; à trancher, rien n'est compté d'elle d'ici là (${nothing ? "questions ouvertes OQ-106, OQ-108" : "question ouverte OQ-108"})`;
    }
  }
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
  "later_notice",
  "earlier_notice",
  "notice_before_table",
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
      // the notice's own delay (Cass. 1re civ. 3 juin 2015): a premature acceleration is not cured by a later date
      // (review round 1, CARD-2, UI-4)
      return `la mise en demeure reçue le ${frDate(received ?? "")} laissait jusqu'au ${frDate(last ?? "")} pour régulariser : une déchéance prononcée au plus tard ce jour-là n'est pas retenue (Cass. 1re civ. 3 juin 2015) ; si une nouvelle déchéance a été notifiée après ce jour, enregistrez-la avec sa pièce et sa date.`;
    case "later_notice":
      // a later notice whose delay had not expired (CA Angers 16 juin 2026): the conservative default, OQ-106; review
      // round 3: one received the same day as the acceleration's notice is read as later, so never « postérieure »
      return `une autre mise en demeure, reçue le ${frDate(received ?? "")}, au plus tôt le jour de celle sur laquelle repose la déchéance, laisse jusqu'au ${frDate(last ?? "")} pour régulariser : déchéance non retenue, à vérifier (question ouverte OQ-106) ; si une nouvelle déchéance a été notifiée après ce jour, enregistrez-la avec sa pièce et sa date, rattachée à cette mise en demeure.`;
    case "earlier_notice":
      // review round 5 (new:other-notice-delay-default-claims-more): one received before the acceleration's notice, its
      // longer delay still running on the acceleration's date — no text read decides: the conservative default, OQ-106
      return `une autre mise en demeure, reçue le ${frDate(received ?? "")}, avant celle sur laquelle repose la déchéance, laisse jusqu'au ${frDate(last ?? "")} pour régulariser : déchéance non retenue, à vérifier (question ouverte OQ-106) ; si une nouvelle déchéance a été notifiée après ce jour, enregistrez-la avec sa pièce et sa date.`;
    case "notice_before_table":
      return `la mise en demeure rattachée a été reçue le ${frDate(received ?? "")}, ${beforeTable(last)} : déchéance non retenue, à vérifier (question ouverte OQ-108) ; pour en prononcer une sur ce tableau, notifiez d'abord une mise en demeure reçue après ce jour.`;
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
  "several_loans_pending",
  "several_loans_taken_back",
  "several_loans_undetermined",
  "readings_beyond_budget",
  "schedule_missing",
  "notice_before_table",
  "other_notice",
  "other_notice_no_receipt",
  "nothing_due",
  "imputation",
  "several_debts_imputation",
] as const;

/** What else is not known of a payment (`payment_date:<booking>:<value>:<it>`): said after its dates. */
const AMOUNT_WORDS: Record<string, string> = {
  part: ", repris par la banque ou remboursé en partie",
  // nothing left it for good: the days a refund was away before it came back are what is not known
  sent_back: ", dont une partie, remboursée, est revenue impayée",
  taken_back: ", désimputé",
  pending: ", en partie non imputé",
};

export function readingToken(token: string): string {
  const [kind, a, b, c] = token.split(":");
  switch (kind) {
    case "payment_date":
      // one bank date (review round 12): what the file held of it is what is not known — part of it returned or refunded,
      // or away from our account until its refund came back unpaid
      if (a === b) return `paiement du ${frDate(a ?? "")}${AMOUNT_WORDS[c ?? "part"] ?? ""}`;
      return `paiement comptabilisé le ${frDate(a ?? "")}, valeur le ${frDate(b ?? "")}${AMOUNT_WORDS[c ?? ""] ?? ""}`;
    case "payment_pending":
      return `paiement non imputé du ${frDate(a ?? "")} (${PENDING_STATE[b ?? ""] ?? b})`;
    case "payment_taken_back":
      return `paiement du ${frDate(a ?? "")} désimputé`;
    case "before_servicing_start":
      // the seller's figures: its undated payments, the instalments its interest is of — the interest échu it declares
      // (EU 3.10) too since review round 9
      return `paiements reçus et intérêts échus déclarés par le cédant avant la reprise, délai jusqu'au ${frDate(a ?? "")}`;
    case "several_loans_pending":
      return "plusieurs prêts au dossier et un paiement non imputé daté dans le délai";
    case "several_loans_taken_back":
      return "plusieurs prêts au dossier et un paiement désimputé dans le délai";
    case "several_loans_undetermined":
      return "la déchéance d'un autre prêt du dossier, antérieure, indéterminée";
    case "readings_beyond_budget":
      return `${a} lectures du délai nécessaires, au-delà des 9 qu'un calcul lit pour une déchéance du terme`;
    case "schedule_missing":
      return "tableau d'amortissement manquant";
    case "notice_before_table":
      return `mise en demeure reçue le ${frDate(a ?? "")}, ${beforeTable(b)}`;
    case "other_notice":
      // review round 5: the readings of another notice of the loan whose delay ran past the acceleration's notice's
      return `délai d'une autre mise en demeure de ce prêt, reçue le ${frDate(a ?? "")}, jusqu'au ${frDate(b ?? "")}`;
    case "other_notice_no_receipt":
      // review round 6: another notice of the loan whose receipt is not recorded
      return `autre mise en demeure de ce prêt envoyée le ${frDate(a ?? "")}, réception non enregistrée`;
    case "nothing_due":
      // review round 7: a reading finding no instalment unpaid at the receipt (received before our start: at our start)
      return a === b
        ? `aucune échéance impayée à la réception du ${frDate(a ?? "")}`
        : `aucune échéance échue au plus tard à la réception du ${frDate(a ?? "")} impayée à la reprise du ${frDate(b ?? "")}`;
    case "imputation":
      // review round 8 (new:after-instalments-interest-taken-off-beyond-interest-unpaid): the interest of every
      // instalment due first, as the pack books them (C. civ. 1343-1), or the oldest instalments first (C. civ. 1342-10)
      // — no text read says which decides a notice's delay, nor whether a credit on the interest paid the capital (OQ-108,
      // founder question 35). Review round 9: the pack pays the legal and late interest, and the indemnities and costs in
      // their rank, before the capital too
      return `paiements et crédits jusqu'au ${frDate(a ?? "")} imputés d'abord sur tous les intérêts échus et les autres sommes payées avant le capital, ou d'abord sur les échéances les plus anciennes`;
    case "several_debts_imputation":
      // review round 9 (new:several-loans-imputation-read-one-way): the debt a payment pays when the debtor did not say
      // (C. civ. 1342-10 « […] les dettes que le débiteur avait le plus d'intérêt d'acquitter […] »; OQ-21, OQ-108).
      // Review round 10 (new:third-debt-order-never-read): what a payment leaves of the debt it names too, and which of
      // the other debts comes first. Review round 11 (new:pro-rata-order-between-the-ends-said-paid): or shared among them
      // (« […] toutes choses égales, elle se fait proportionnellement. »)
      return `paiements jusqu'au ${frDate(a ?? "")}, ou leur reste, sans indication de la dette payée ou de sa part, imputés d'abord sur ce prêt, ou d'abord sur les autres créances du dossier, dans un ordre ou un autre, ou partagés entre ces dettes`;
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
  "acceleration_regularised",
  "payment_pending",
  "payment_moved",
  "not_yet_due_capital",
  "term_false",
  "late_clause_absent",
  "notice_delay_extended",
  "margin_not_counted",
  "tape_acceleration_superseded",
  "other_notice_regularised",
  "acceleration_nothing_due",
  "other_notice_nothing_due",
  "acceleration_before_table",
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
      // brief B6: absent — a term recorded « non » is `term_false`
      return `${termLabel(detail)} non enregistrée dans les conditions du contrat : ${termConsequence(detail)}`;
    case "term_false":
      return `${termLabel(detail)} enregistrée « non » dans les conditions du contrat : ${termConsequence(detail)}`;
    case "tape_acceleration_superseded":
      // review round 3: a seller's acceleration known from the tape only, superseded by one of ours decided on its own
      // notice; whether ours undoes it is the waiver question the engine never judges (OQ-106, founder question 30)
      return `déchéance du terme du ${frDate(n.date ?? "")} connue du seul fichier du cédant, non lue : celle du ${frDate(detail)}, décidée sur sa propre mise en demeure, lui succède ; à vérifier (question ouverte OQ-106) : si le cédant l'a prononcée, enregistrez-la avec sa pièce et sa date, elle est alors lue.`;
    case "acceleration_before_table": {
      // on the stack (new:notice-before-a-rescheduling-read-on-its-table-said-nothing-due): whichever way it goes, it ended
      // the table the rescheduling of `detail` replaced (CA Versailles, 16 oct. 1998; founder question 40); `<date>:<kind>`
      // for a consumer loan's surendettement plan or measures (M3b-4)
      const [since, kind] = detail.split(":");
      const r = restartWords(kind ?? "");
      return `déchéance du terme du ${frDate(n.date ?? "")}, antérieure au ${r.name} du ${frDate(since ?? "")} : non comptée, elle portait sur le tableau d'amortissement en vigueur avant ${r.them} ; le tableau enregistré peut n'être en vigueur que depuis ce jour, et nos données ne disent pas quelles échéances étaient alors impayées ; à vérifier (question ouverte OQ-108).`;
    }
    case "acceleration_regularised":
      // M3b-3 (brief B2): every reading pays the arrears within the notice's delay
      return `déchéance du terme non retenue : l'arriéré réclamé par la mise en demeure reçue le ${frDate(detail)} a été réglé au plus tard le ${frDate(n.date ?? "")}, dernier jour de son délai ; le prêt continue selon son tableau. À vérifier (question ouverte OQ-108).`;
    case "other_notice_regularised": {
      // review round 5 (new:other-notice-delay-default-claims-more): the acceleration's notice left without effect, but
      // another notice of the loan, whose delay ran past it and ended before the acceleration, complied with — no text
      // read decides whether it undoes the acceleration: the conservative default, OQ-106 (founder question 32)
      const [other, own] = detail.split(":");
      return `déchéance du terme non retenue : la mise en demeure sur laquelle elle repose, reçue le ${frDate(own ?? "")}, est restée sans effet, mais l'arriéré réclamé par une autre mise en demeure de ce prêt, reçue le ${frDate(other ?? "")}, a été réglé au plus tard le ${frDate(n.date ?? "")}, dernier jour de son délai ; le prêt continue selon son tableau. Choix par défaut, à vérifier (question ouverte OQ-106).`;
    }
    case "acceleration_nothing_due": {
      // review round 6 (new:nothing-due-notice-said-paid): no instalment unpaid at the notice's receipt — never « réglé »
      // (nothing may have been paid); received before our start, what the opening showed then (OQ-106, founder
      // question 34)
      const [received, read] = detail.split(":");
      return received === read
        ? `déchéance du terme non retenue : selon le tableau d'amortissement et les paiements du dossier, aucune échéance n'était impayée à la réception, le ${frDate(received ?? "")}, de la mise en demeure sur laquelle elle repose ; le prêt continue selon son tableau. Choix par défaut, à vérifier (question ouverte OQ-106).`
        : `déchéance du terme non retenue : selon le tableau d'amortissement, la reprise du dossier et ses paiements antérieurs à la réception, aucune échéance échue au plus tard à la réception, le ${frDate(received ?? "")}, de la mise en demeure sur laquelle elle repose n'était impayée à la reprise, le ${frDate(read ?? "")} ; le prêt continue selon son tableau. Choix par défaut, à vérifier (question ouverte OQ-106).`;
    }
    case "other_notice_nothing_due": {
      // review round 6: another notice of the loan read for the acceleration (round 5), no instalment unpaid at its
      // receipt — the conservative default, never « réglé » (OQ-106, founder question 34)
      const [other, own, read] = detail.split(":");
      const found =
        other === read
          ? "selon le tableau d'amortissement et les paiements du dossier, aucune échéance n'était impayée à sa réception"
          : `selon le tableau d'amortissement, la reprise du dossier et ses paiements antérieurs à la réception, aucune échéance échue au plus tard à sa réception n'était impayée à la reprise, le ${frDate(read ?? "")}`;
      return `déchéance du terme non retenue : la mise en demeure sur laquelle elle repose, reçue le ${frDate(own ?? "")}, est restée sans effet, mais une autre mise en demeure de ce prêt, reçue le ${frDate(other ?? "")}, laissait jusqu'au ${frDate(n.date ?? "")} pour régulariser, et ${found} ; le prêt continue selon son tableau. Choix par défaut, à vérifier (question ouverte OQ-106).`;
    }
    case "payment_pending":
      // one sentence for every pending payment (cardLines), refused direct payments included (brief B6); the detail
      // is « state:money id » (review round 1, ENG-7)
      return `paiement non imputé du ${frDate(n.date ?? "")} (${pendingState(detail)}) : n'entre dans aucun montant ci-dessus.`;
    case "payment_moved":
      // the days it was taken back (« désimputé »); the day it was allocated again is not read (review round 1, UI-8)
      return `paiement du ${frDate(n.date ?? "")} désimputé le ${detail
        .split(",")
        .filter((d) => d)
        .map(frDate)
        .join(", le ")} puis imputé de nouveau : lu tel qu'il est imputé aujourd'hui.`;
    case "late_clause_absent":
      // M3b-3 review round 1 (LAW-3): the pack's fallback, never a missing input
      return "pas de clause de retard au contrat : à la place, intérêts au taux légal à compter de la réception de la mise en demeure (C. civ. 1231-6).";
    case "notice_delay_extended": {
      // review round 1 (LAW-4): C. proc. civ. 642 by analogy, the conservative default (OQ-109)
      const [received, nominal] = detail.split(":");
      return `délai de la mise en demeure reçue le ${frDate(received ?? "")} expirant le ${dayName(nominal ?? "")} ${frDate(nominal ?? "")}, prorogé au ${dayName(n.date ?? "")} ${frDate(n.date ?? "")}, premier jour ouvrable (C. proc. civ. 642 par analogie) : à vérifier (question ouverte OQ-109).`;
    }
    case "margin_not_counted":
      // review round 1 (LAW-2): the conservative default, never L622-28's rule (Cass. com. 16 juin 2021; OQ-58)
      return `majoration de retard non comptée après l'ouverture de la procédure collective le ${frDate(n.date ?? "")} : seul le taux du contrat court sur le capital ; à vérifier (question ouverte OQ-58).`;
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
            : "le nouveau tableau d'amortissement est à importer";
        return `dont capital non échu la veille du ${r.name} du ${frDate(n.date ?? "")}, ${money(amount ?? "", currency)} : retenu, aucun paiement ne l'impute tant que ${until}.`;
      }
      return `dont capital non échu ${money(detail, currency)} : retenu jusqu'à la déchéance du terme, aucun paiement ne l'impute avant elle.`;
    }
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
        // on the stack, fix round 3: never « n'est pas enregistré » — one imported before the fact was may be its own
        not_recorded: `aucun tableau d'amortissement n'est lu comme celui ${r.puts}`,
        replaced: `le tableau d'amortissement ${r.puts} a été remplacé depuis`,
        // review round 9: the file may be hors calcul, or our servicing ended, before the restart, on its day or after it
        hors_calcul: "le dossier est hors calcul",
        servicing_end: "la gestion du dossier a pris fin",
        outside_coverage: "le prêt est hors du champ de ce barème",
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
        outside_coverage: "le prêt est hors du champ de ce barème",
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
      // first unregularised incident stops on `date` without one — `replaced:<kind>` (the table replaced, its own to
      // import), `hors_calcul`, `servicing_end`, `outside_coverage` (the loan's own contract) — and an instalment may fall unpaid after it before the acceleration:
      // no date, never the acceleration's
      const [cause, kind] = detail.split(":");
      const day = frDate(n.date ?? "");
      if (cause === "replaced") {
        const r = restartWords(kind ?? "");
        return `${r.name} du ${day} : le premier incident non régularisé n'est pas daté (aucun n'est lu avant ${r.them}, et aucun tableau d'amortissement n'est lu comme celui ${r.puts}) ; aucune date de forclusion indicative n'est calculée (C. conso R312-35), à vérifier.`;
      }
      const from =
        cause === "servicing_end"
          ? `gestion du dossier terminée le ${day}`
          : cause === "outside_coverage"
            ? `prêt hors du champ de ce barème, non calculé depuis le ${day}`
            : `dossier hors calcul depuis le ${day}`;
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
      // instalment the payment was imputed on (oldest first), the last one in the detail when it reached several; on the
      // stack, how the bank took it back: whole that day, in part (`part`: the note is about what the loan no longer has
      // of it; `unread`: the file is hors calcul, and which of its debts what the bank left pays is not read), or in
      // several times (`steps`)
      const [paid, returned, last, how] = detail.split(":");
      const why = "(C. conso R312-35 ; CA Paris 26 oct. 2023 ; question ouverte OQ-118), à vérifier.";
      const [made, back] = [frDate(paid ?? ""), frDate(returned ?? "")];
      const [payment, by] =
        how === "part"
          ? [`la part du paiement du ${made}, repris en partie par la banque le ${back}, qui n'est plus imputée sur ce prêt`, "elle"]
          : how === "unread"
            ? [`le paiement du ${made}, repris en partie par la banque le ${back} (dossier hors calcul : le calcul ne dit pas quelle dette règle ce qu'elle en a laissé)`, "lui"]
            : how === "steps"
              ? [`le paiement du ${made}, rejeté, repris ou remboursé en plusieurs fois à partir du ${back}`, "lui"]
              : [`le paiement du ${made} rejeté ou repris le ${back}`, "lui"];
      return last
        ? `échéances du ${frDate(n.date ?? "")} au ${frDate(last)}, sur lesquelles s'imputait ${payment} : lues comme jamais réglées par ${by} ${why}`
        : `échéance du ${frDate(n.date ?? "")}, sur laquelle s'imputait ${payment} : lue comme jamais réglée par ${by} ${why}`;
    }
    case "indemnity_rounds_to_nil":
      // review round 1 (ENG-6): never a line of 0,00
      return `${n.component === "statutory_indemnity" ? D312_16_WORDS : "indemnité"} non comptée : son pourcentage de ${money(detail, currency)} arrondi au centime donne 0,00 €.`;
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

const DAY_NAMES = ["dimanche", "lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi"];

/** « 2025-09-20 » → « samedi ». */
export function dayName(iso: string): string {
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  return DAY_NAMES[new Date(Date.UTC(y, m - 1, d)).getUTCDay()] ?? "";
}

/** A pending money's state from its note's detail, « state:money id » (review round 1, ENG-7), in words. */
function pendingState(detail: string): string {
  const state = detail.split(":")[0];
  return PENDING_STATE[state] ?? state;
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
        name: RESCHEDULING,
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
/** In lower case after the item's « : », as every other note (review round 1, UI-12). */
const termLabel = (path: string) => TERM_NAME[path] ?? `condition ${path.replace("contract_terms.", "")}`;
const termConsequence = (path: string) =>
  path === "contract_terms.capitalisation_clause"
    ? "pas de capitalisation des intérêts (C. civ. 1343-2 : « […] si le contrat l'a prévu […] »)."
    : path === "contract_terms.statutory_indemnity_clause"
      ? `${D312_16_WORDS} non comptée.`
      : "accessoire non compté.";

export type CardLines = { reasons: string[]; notes: string[] };

/** Every payment not yet allocated in one sentence (brief B3, B6): one note per money, its detail « state:money id »
 * (review round 1, ENG-7: two of the same day and state are two), counted by money; « peut changer la déchéance du
 * terme » only for the money the engine read as deciding a loan's undetermined acceleration (the note led by that
 * loan, UI-7), « n'entre dans aucun montant » for all. */
export function pendingSentence(notes: Note[], refs: Map<string, string>): string | null {
  const money = new Map<string, { date: string; state: string; loans: string[] }>();
  for (const n of notes) {
    if (n.code !== "payment_pending") continue;
    const detail = n.detail ?? "";
    const id = detail.includes(":") ? detail.slice(detail.indexOf(":") + 1) : `${n.date}:${detail}:${money.size}`;
    const entry = money.get(id) ?? { date: n.date ?? "", state: pendingState(detail), loans: [] };
    if (n.item_id) entry.loans.push(itemRef(n.item_id, refs));
    money.set(id, entry);
  }
  if (money.size === 0) return null;
  const several = money.size > 1;
  const each = [...money.values()].map(
    (m) => `du ${frDate(m.date)} (${m.state})${m.loans.length > 0 ? `, qui peut changer la déchéance du terme (${m.loans.join(", ")})` : ""}`,
  );
  return `${money.size} paiement${several ? "s" : ""} non imputé${several ? "s" : ""} au dossier : ${each.join(" ; ")}. ${several ? "Aucun n'entre dans un montant" : "Il n'entre dans aucun montant"} ci-dessus.`;
}

/** What « Solde et calcul » lists under its chip (M3b-2, B6): the reasons after the chip's own, then the notes, each
 * sentence once whatever the number of components it concerns, the items it concerns named together before it
 * (« F-1, F-2 : accessoire non réclamé selon le mandat. »); the payments not yet allocated in one sentence that counts
 * them all, refused direct payments included (M3b-3, brief B6). */
export function cardLines(s: Summary, refs: Map<string, string>, currency = "EUR"): CardLines {
  const chip = s.reasons[0] ? reasonText(s.reasons[0], refs) : null;
  const reasons = [...new Set(s.reasons.slice(1).map((r) => reasonText(r, refs)))].filter((t) => t !== chip);
  const items = new Map<string, string[]>();
  const pending = pendingSentence(s.notes, refs);
  if (pending) items.set(pending, [""]);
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

/** A refusal of the event commands, by its message (public.record_account_event, public.void_account_event): the page's
 * words for it (a pure function, so a test pins each mapping; review round 1, UI-13). */
export function factErrorCode(message: string): ErrorCode {
  if (message.includes("stale page") || message.includes("lock timeout")) return "fact_stale";
  // public.account_event_guard (M3b-3, brief B2): its own French message
  if (message.includes("postérieure à la déchéance")) return "fact_notice_after_acceleration";
  if (message.includes("never dated in the future")) return "fact_future";
  if (message.includes("is a document of the file") || message.includes("evidence is required")) return "fact_evidence";
  if (message.includes("the details do not fit")) return "fact_details";
  if (message.includes("a void needs a reason")) return "fact_void_reason";
  if (message.includes("not allowed")) return "unknown";
  return "fact_refused";
}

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

/** The select's option, short and its date first so the year stays visible on a phone (review round 1, UI-3; the field
 * is labelled « Mise en demeure préalable »): « 15/09/2025 — reçue, délai 8 j », « 12/09/2025 — envoyée, réception non
 * enregistrée, sans délai ». */
export function noticeLabel(n: NoticeChoice): string {
  const when = n.received_on ? `${frDate(n.received_on)} — reçue` : `${frDate(n.sent_on ?? n.event_date)} — envoyée, réception non enregistrée`;
  const delay = n.regularisation_days === null ? "sans délai" : `délai ${n.regularisation_days} j`;
  return `${when}, ${delay}`;
}

/** A notice in words for the fact rows: « la mise en demeure reçue le 15/09/2025 (délai de 8 jours) ». */
export function noticeWords(n: NoticeChoice): string {
  const when = n.received_on
    ? `reçue le ${frDate(n.received_on)}`
    : `envoyée le ${frDate(n.sent_on ?? n.event_date)} (réception non enregistrée)`;
  const delay =
    n.regularisation_days === null ? "sans délai" : `délai de ${n.regularisation_days} jour${n.regularisation_days > 1 ? "s" : ""}`;
  return `la mise en demeure ${when} (${delay})`;
}

/** A fact of the file as « Faits de calcul » lists it (public.account_calc_card `events`). */
export type FactEvent = {
  id: string;
  kind: string;
  event_date: string;
  details: Record<string, unknown>;
  source: string;
  voided: unknown;
};

/** The facts that replace a loan's table (the engine's `replay.REPLACEMENTS`): a rescheduling and, M3b-4, a consumer loan's
 * surendettement plan or measures. */
const REPLACEMENTS = ["rescheduling", "surendettement_measures"];

/** The day a loan's imported table stopped being in force, and the fact that replaced it, by the file's facts — the engine's
 * window (replay `_window`), whatever else stopped the figures by then, which the reasons alone say (fix round 3,
 * new:replaced-table-still-announced-when-the-file-was-hors-calcul-before): a live one (REPLACEMENTS), never the tape's,
 * dated after the table's first due date, or recorded since it was imported, unless older than the one that put it in place.
 * One of the first due date itself recorded before the import may be its own: read past, the next one replaces the table
 * either way (fix round 5; table-replaced.fixture.json holds this rule and the engine's to each other). Null: none. A
 * recorded one is the file's: it concerns each of its loans. Both times come from one answer of the database, in one form:
 * compared as text. */
export function tableReplacedOn(
  events: (FactEvent & { recorded_at: string })[],
  table: { recorded_at: string; lines: { due_date: string }[] },
): { day: string; kind: string } | null {
  const first = table.lines[0]?.due_date ?? "";
  const facts = events
    .filter((e) => REPLACEMENTS.includes(e.kind) && e.source !== "tape" && !e.voided)
    .map((e) => ({ day: e.event_date, kind: e.kind, since: e.recorded_at >= table.recorded_at }));
  const put = facts.filter((e) => e.day < first && !e.since).reduce((last, e) => (e.day > last ? e.day : last), "");
  const by = facts
    .filter((e) => (e.day > first || e.since) && e.day >= put)
    .reduce<(typeof facts)[number] | null>((least, e) => (least === null || e.day < least.day ? e : least), null);
  return by && { day: by.day, kind: by.kind };
}

const asChoice = (e: FactEvent): NoticeChoice => ({
  id: e.id,
  event_date: e.event_date,
  received_on: typeof e.details?.received_on === "string" ? e.details.received_on : null,
  sent_on: typeof e.details?.sent_on === "string" ? e.details.sent_on : null,
  regularisation_days: typeof e.details?.regularisation_days === "number" ? e.details.regularisation_days : null,
});

/** The notices an acceleration may rest on (B7): the file's live notices recorded with their document — never one
 * voided, never the seller's tape's. */
export function noticesOf(events: FactEvent[]): NoticeChoice[] {
  return events.filter((e) => e.kind === "formal_notice" && !e.voided && e.source !== "tape").map(asChoice);
}

/** What a fact row adds on a loan pack (B7): a notice's delay; the notice an acceleration rests on, looked up among
 * every notice of the file (review round 1, UI-2): voided, the seller's tape's (boarded with its acceleration), or
 * recorded with its document. */
export function factDetail(e: FactEvent, events: FactEvent[], loan: boolean): string | null {
  if (!loan) return null;
  if (e.kind === "formal_notice") {
    const days = e.details?.regularisation_days;
    return typeof days === "number" ? `délai de ${days} jour${days > 1 ? "s" : ""}` : "sans délai de régularisation";
  }
  if (e.kind === "acceleration") {
    const id = e.details?.notice_event_id;
    if (!id) return "sans mise en demeure rattachée";
    const named = events.find((x) => x.id === id && x.kind === "formal_notice");
    if (!named || named.voided) return "sur une mise en demeure annulée";
    if (named.source === "tape") return `sur la mise en demeure du fichier du cédant du ${frDate(named.event_date)}`;
    return `sur ${noticeWords(asChoice(named))}`;
  }
  return null;
}

/** The notices an acceleration dated `day` may rest on (B7): dated on or before it (public.account_event_guard refuses
 * a later one), the latest first, those of one day in the order of the file's facts; every notice while no date is
 * chosen is never offered — the list starts empty. */
export function noticeChoices(notices: NoticeChoice[], day: string): NoticeChoice[] {
  if (!DATE.test(day)) return [];
  return notices.filter((n) => n.event_date <= day).sort((a, b) => Number(a.event_date < b.event_date) - Number(a.event_date > b.event_date));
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
export function eventEffect(
  kind: string,
  day: string,
  details: Record<string, unknown>,
  pack: FormPack | null,
  notice: NoticeChoice | null = null,
): string {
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
      // round 8: an imported one only — the table rebuilt from the contract's terms is the contract's, replaced. On the
      // stack, fix round 3: the figures stop at it until its table is imported after the fact is recorded; of
      // several, the last one's dated before the file stops being computed (fix round 7), never one of that day itself
      // (fix round 8)
      if (consumer)
        return `Seul le premier réaménagement ou rééchelonnement conclu entre les intéressés, avant toute déchéance du terme, reporte le point de départ de la forclusion (C. conso R312-35) au premier incident non régularisé qui le suit, si elle n'est pas déjà acquise (questions ouvertes OQ-112, OQ-113), lu sur le tableau d'amortissement qu'il met en place : importez ce tableau une fois ce fait enregistré, même s'il l'a été avant ; s'il y a eu d'autres réaménagements depuis et avant l'arrêt éventuel du calcul, importez le tableau du dernier seulement (« Importer le tableau d'amortissement », dans « Conditions »). D'ici là, rien n'est plus calculé du prêt à partir du ${frDate(day)}, sinon l'imputation des paiements sur ce qui était échu la veille (calcul provisoire), sauf si le tableau enregistré est celui d'un rééchelonnement postérieur, et la date indicative part du premier incident non régularisé que nos données datent avant lui s'il en est un, sinon aucune n'est calculée, à vérifier. Un tableau importé dont la première échéance tombe le jour même de l'avenant peut être le sien comme celui qu'il remplace, nos données ne le disent pas : le calcul reste provisoire à partir de ce jour et aucune date indicative n'est calculée, à vérifier. Quand nos données ne permettent pas d'écarter une forclusion acquise avant le réaménagement (daté au plus tard du jour de la reprise, ou le tableau d'avant n'étant plus lu une fois le sien importé), aucune date indicative n'est calculée, à vérifier. Une fois ce tableau importé, une déchéance du terme antérieure à ce jour, ou reposant sur une mise en demeure reçue au plus tard ce jour-là, n'est pas comptée, à vérifier. Si le calcul du dossier s'arrête ce jour-là ou avant, à un jugement par exemple, n'importez pas ce tableau : le calcul perdrait ce que le tableau précédent y compte. Joignez l'avenant signé. ${again}`;
      return loan
        ? `Le tableau d'amortissement qu'il met en place remplace le précédent à partir de sa date : importez-le une fois ce fait enregistré, même s'il l'a été avant ; s'il y a eu d'autres réaménagements depuis et avant l'arrêt éventuel du calcul, importez le tableau du dernier seulement (« Importer le tableau d'amortissement », dans « Conditions ») ; d'ici là, rien n'est plus calculé du prêt à partir du ${frDate(day)}, sinon l'imputation des paiements sur ce qui était échu la veille (calcul provisoire), sauf si le tableau enregistré est celui d'un rééchelonnement postérieur. Un tableau importé dont la première échéance tombe le jour même du réaménagement peut être le sien comme celui qu'il remplace, nos données ne le disent pas : le calcul reste provisoire à partir de ce jour, à vérifier. Une fois ce tableau importé, une déchéance du terme antérieure à ce jour, ou reposant sur une mise en demeure reçue au plus tard ce jour-là, n'est pas comptée, à vérifier. Si le calcul du dossier s'arrête ce jour-là ou avant, à un jugement par exemple, n'importez pas ce tableau : le calcul perdrait ce que le tableau précédent y compte. ${again}`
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
      if (loan) {
        // M3b-3 (B7): the delay is what a déchéance du terme needs (Cass. 1re civ. 3 juin 2015)
        const days = details.regularisation_days;
        return typeof days === "number" && days > 0
          ? `Délai de régularisation de ${days} jour${days > 1 ? "s" : ""} à partir de la réception : une déchéance du terme n'est retenue qu'après son dernier jour, si l'arriéré n'a pas été réglé dans ce délai. ${again}`
          : `Sans délai de régularisation, aucune déchéance du terme ne pourra être retenue sur cette mise en demeure (Cass. 1re civ. 3 juin 2015). ${again}`;
      }
      return b2c
        ? consumerNoticeEffect(day, pack, again)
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
      if (loan && notice) {
        // review round 1 (UI-9): the chosen notice's own checks (collectoo_worker.engine.rules.acceleration_cause)
        const not = noticeBlocks(notice, day);
        if (not) return `La déchéance du terme ne sera pas comptée : ${not} ${again}`;
      }
      // review round 7 (new:acceleration-effect-text-ignores-other-notices): a necessary condition only — the engine also
      // reads the loan's other notices (one without a recorded receipt, one whose delay runs on the date, one complied
      // with) and the file's payments (money pending, nothing due at the receipt): it says counted, not or undetermined
      return loan
        ? `Le capital restant ne devient exigible au ${frDate(day)} que si une échéance était impayée à la réception de la mise en demeure choisie et que son délai a expiré avant cette date sans que l'arriéré soit réglé ; le calcul lit aussi les autres mises en demeure du prêt et les paiements du dossier, et dit si la déchéance est comptée, non comptée ou indéterminée. ${again}`
        : `Le capital restant devient exigible au ${frDate(day)}. ${again}`;
    default:
      return again;
  }
}

/** Why an acceleration dated `day` resting on `notice` will not be counted, before ops save it (review round 1, UI-9),
 * as the engine reads the notice: no receipt, no delay, a delay of 0, or a delay whose last day is not before the date
 * (its last day moved to the next working day when it is a Saturday, a Sunday or a public holiday, C. proc. civ. 642 by
 * analogy: on a weekday the form knows it is not over; a public holiday only the engine reads). */
export function noticeBlocks(notice: NoticeChoice, day: string): string | null {
  if (!notice.received_on) return "la mise en demeure choisie n'a pas de date de réception, sans laquelle aucun délai ne court.";
  if (notice.regularisation_days === null) return "la mise en demeure choisie n'indique pas de délai de régularisation.";
  if (notice.regularisation_days === 0) return "la mise en demeure choisie laisse un délai de 0 jour.";
  const [y, m, d] = notice.received_on.split("-").map(Number);
  const last = new Date(Date.UTC(y, m - 1, d + notice.regularisation_days));
  while (last.getUTCDay() === 0 || last.getUTCDay() === 6) last.setUTCDate(last.getUTCDate() + 1);
  const iso = last.toISOString().slice(0, 10);
  if (DATE.test(day) && iso >= day) {
    return `le délai de la mise en demeure choisie court jusqu'au ${frDate(iso)} au moins (prorogé au premier jour ouvrable s'il tombe un samedi, un dimanche ou un jour férié) ; une déchéance n'est retenue qu'après ce jour.`;
  }
  return null;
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
