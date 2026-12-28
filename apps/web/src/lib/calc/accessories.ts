/**
 * M3a-3 (design docs/design/m3-calculation.md §5.2, §13; D3, D4): a mandate's « Accessoires réclamés » and the client's
 * late-payment clause (its CGV), in French words, and their forms read back. Pure: the commands
 * (public.set_claim_policy, public.record_creditor_terms) check everything again.
 *
 * R124-3 1° asks the mandate to state « Le fondement et le montant des sommes dues, avec l'indication distincte des
 * différents éléments […] » : accessories are claimed only when the mandate lists them, each by an explicit choice — the
 * form pre-selects nothing. Rates are text as written (« 10,5 » -> "10.5"), never a JS number.
 */

import { type Applied, claimPolicyInForce } from "./claim-policy";

/** The engine's components (public.ledger_component, design §5.3), in the order of the décompte. */
export const ENGINE_COMPONENTS = [
  "contractual_interest",
  "late_interest",
  "legal_interest",
  "late_penalty",
  "capitalised_interest",
  "statutory_indemnity",
  "b2b_flat_indemnity",
  "contractual_indemnity",
  "procedure_cost",
  "enforcement_cost",
] as const;
export type EngineComponent = (typeof ENGINE_COMPONENTS)[number];

export type ClaimPolicy = {
  id: string;
  mandate_id: string;
  portfolio_id: string | null;
  account_id: string | null;
  claim_item_id: string | null;
  version: number;
  effective_from: string;
  claimed_components: string[];
  pre_cutoff: string;
  waiver_scope: string | null;
  mandate_clause_ref: string;
  recorded_at: string;
};

export type CreditorTerms = {
  id: string;
  portfolio_id: string | null;
  applies_to_invoices_issued_from: string;
  penalty_clause: string;
  cgv_rate_percent: string | null;
  /** M3b-1: a clause « N × le taux d'intérêt légal », N as written (text). */
  cgv_legal_multiple?: string | null;
  supersedes_id: string | null;
  recorded_at: string;
};

const frDate = (iso: string) => iso.slice(0, 10).split("-").reverse().join("/");

/** « 10.000000 » -> « 10,00 % » (two decimals at least, the written ones kept). */
export function percentFr(rate: string): string {
  const [int, dec = ""] = rate.split(".");
  const kept = dec.replace(/0+$/, "");
  return `${int},${kept.length >= 2 ? kept : kept.padEnd(2, "0")} %`;
}

/** The mandate-wide versions of a mandate (no portfolio, file or item), the latest first. */
export function mandateVersions(rows: ClaimPolicy[], mandateId: string): ClaimPolicy[] {
  return rows
    .filter((r) => r.mandate_id === mandateId && !r.portfolio_id && !r.account_id && !r.claim_item_id)
    .sort((a, b) => b.version - a.version);
}

/** A mandate's version as it applies (claim-policy.ts `Applied`): what it claims once the waivers from origin that reach
 * it are applied, and what they removed. */
export type AppliedPolicy = Applied<ClaimPolicy & { scope: string }>;

/**
 * The version in force on `today` and every one to come, as the dossier's card and the engine read them (M3b-2 review
 * round 8, new:claim-policy-out-of-order-versions-client-page-vs-engine; claim-policy.ts `claimPolicyInForce`):
 * versions are read by their days — in force is the version from the latest day on or before today, of two from one day
 * the higher number, so a version recorded after a scheduled one but dated before it does not cancel it — and a waiver
 * from origin is no version of its own: it lowers the versions it reaches. Until round 8 this page took the latest
 * recorded version whose start had come, and only the highest-numbered one to come.
 */
export function policyState(versions: ClaimPolicy[], today: string): { current: AppliedPolicy | null; upcoming: AppliedPolicy[] } {
  return claimPolicyInForce(
    versions.map((v) => ({ ...v, scope: "mandate" })),
    today,
  );
}

/** What the waivers from origin removed (review round 8), when the version comes from policyState: each removal with
 * the clauses of the waivers that made it (review round 9). */
type Removed = { waived?: string[]; waiver_clause_refs?: string[]; waived_before_start?: boolean; before_start_clause_refs?: string[] };

/** What the engine counts before a file's servicing start of the components claimed there from their legal start (design
 * §8.5, D6), by kind of invoice: the claimed ones among those its pack computes (`components`, the committed packs':
 * accessories.test.ts holds the words to pack-components.fixture.json), nothing for any other claim (consumers' invoices:
 * no pack yet; loans: from our start only, review round 1, LAW-7). null when no pack computes any of them (found in
 * M3b-2's review round 13, new:client-page-before-start-says-computed-where-the-pack-computes-none-of-the-claimed: every
 * kind was said whatever was claimed). */
const INVOICE_KINDS = [
  {
    pack: "b2b_invoice.commercial_b2b",
    name: "les factures professionnelles",
    components: ["late_penalty", "b2b_flat_indemnity"],
    from: "depuis leur point de départ légal",
  },
];
/** The components a file's pack counts before its servicing start when they are claimed there (card.ts beforeStartWords);
 * null for a pack that counts none, or without a pack. */
export function beforeStartComponents(packCode: string | null): string[] | null {
  return INVOICE_KINDS.find((k) => k.pack === packCode)?.components ?? null;
}

const SELLER_ONLY = "seuls les montants déclarés par le cédant";
export function beforeStartByKind(claimed: readonly string[], labels: Map<string, string>): string | null {
  const counted = INVOICE_KINDS.map((k) => ({ ...k, components: k.components.filter((c) => claimed.includes(c)) }))
    .filter((k) => k.components.length > 0)
    .map((k) => `pour ${k.name}, ${k.components.map((c) => (labels.get(c) ?? c).toLowerCase()).join(", ")}, ${k.from}`);
  if (counted.length === 0) return null;
  return `${counted.join(" ; ")} ; pour toute autre créance, dont les prêts, ${SELLER_ONLY}. Intérêts et pénalités portent sur le principal à la date de reprise ; un accessoire déjà facturé par le cédant n'est pas recalculé.`;
}

/** One policy version in words (labels: component -> French label), as it applies (policyState). */
export function policyInWords(p: ClaimPolicy & Removed, labels: Map<string, string>): string[] {
  const words = (components: string[]) => ENGINE_COMPONENTS.filter((c) => components.includes(c)).map((c) => labels.get(c) ?? c);
  const claimed = words(p.claimed_components);
  const not = ENGINE_COMPONENTS.filter((c) => !p.claimed_components.includes(c)).map((c) => labels.get(c) ?? c);
  const waiver = (clauses: string[] | undefined) => `renonciation${clauses?.length ? `, ${clauses.join(", ")}` : ""}`;
  const lines = [
    claimed.length
      ? `Accessoires réclamés selon le mandat, ${p.mandate_clause_ref} : ${claimed.join(", ")}.`
      : `Aucun accessoire réclamé selon le mandat, ${p.mandate_clause_ref} : principal et montants déclarés par le cédant seulement.`,
  ];
  if (claimed.length && not.length) lines.push(`Non réclamés : ${not.join(", ")}.`);
  const waived = words(p.waived ?? []);
  if (waived.length) lines.push(`Non réclamés depuis l'origine (${waiver(p.waiver_clause_refs)}) : ${waived.join(", ")}.`);
  // nothing claimed that a pack computes: nothing is counted before the cut-off, whatever the version says of it (review
  // rounds 12 and 13)
  const counted = p.pre_cutoff === "from_legal_start" ? beforeStartByKind(p.claimed_components, labels) : null;
  const days =
    p.waived_before_start && claimed.length ? ` (${waiver(p.before_start_clause_refs).replace("renonciation", "renonciation depuis l'origine")})` : "";
  lines.push(`${BEFORE_START} ${counted ?? `${SELLER_ONLY}${days}.`}`);
  return lines;
}

/** The days before a file's servicing start are read from the version in force AT that start (rules.claims; the file's
 * « Avant la date de reprise », card.ts beforeStartWords), so a mandate's version's choice concerns the files taken over
 * while it is in force, never the others: the page says so on each version's line and in the form (found in M3b-2's
 * review round 10, new:conditions-pre-start-words-not-from-the-version-at-start). */
const BEFORE_START = "Avant la date de reprise (dossiers repris pendant que ce choix est en vigueur) :";
export const BEFORE_START_LABEL = "Calcul avant la date de reprise des dossiers repris pendant que ce choix est en vigueur";

/** « 3.000000 » -> « 3 », « 2.500000 » -> « 2,5 » (the written decimals kept). */
export function multipleFr(multiple: string): string {
  const [int, dec = ""] = multiple.split(".");
  const kept = dec.replace(/0+$/, "");
  return kept ? `${int},${kept}` : int;
}

/** The client's late-payment clause in words. */
export function creditorTermsInWords(t: CreditorTerms): string {
  const from = `factures émises à partir du ${frDate(t.applies_to_invoices_issued_from)}`;
  switch (t.penalty_clause) {
    case "cgv_rate":
      return `Pénalités : taux des CGV ${percentFr(t.cgv_rate_percent ?? "0")} (${from}).`;
    case "legal_rate_multiple":
      // M3b-1: the legal rate of the creditor's category, per semester (OQ-54 default), times the CGV's multiple
      return `Pénalités : ${multipleFr(t.cgv_legal_multiple ?? "0")} fois le taux d'intérêt légal selon les CGV, celui de chaque semestre (${from}).`;
    case "no_clause":
      // « taux légal » would name the taux de l'intérêt légal (CMF L313-2), another rate (review round 1, LAW-7)
      return `Pas de clause de pénalités dans les CGV : taux prévu par la loi à défaut de clause (C. com. L441-10 II), taux BCE majoré de 10 points (${from}).`;
    default:
      return `Clause des CGV inconnue : le plus bas de trois fois le taux d'intérêt légal et du taux BCE majoré de 10 points (${from}).`;
  }
}

/** The current versions of the client's clause, one per date (the head of each chain), the latest date first. */
export function currentCreditorTerms(rows: CreditorTerms[]): CreditorTerms[] {
  const superseded = new Set(rows.map((r) => r.supersedes_id).filter((x): x is string => !!x));
  return rows
    .filter((r) => !superseded.has(r.id) && !r.portfolio_id)
    .sort((a, b) => b.applies_to_invoices_issued_from.localeCompare(a.applies_to_invoices_issued_from));
}

/** The components the form claims; null when one has no explicit choice (nothing is pre-selected). */
export function claimedFromForm(formData: FormData): string[] | null {
  const claimed: string[] = [];
  for (const c of ENGINE_COMPONENTS) {
    const v = String(formData.get(`component_${c}`) ?? "");
    if (v === "claimed") claimed.push(c);
    else if (v !== "not_claimed") return null;
  }
  return claimed;
}

/** « 10,5 % » / « 10.50 » -> "10.5" / "10.50"; null unless 0 < r ≤ 100 with six decimals at most. */
export function rateFromText(text: string): string | null {
  const s = text.replace(/\s+/g, "").replace(/%$/, "").replace(",", ".");
  if (!/^(0|[1-9]\d{0,2})(\.\d{1,6})?$/.test(s)) return null;
  const [int, dec = ""] = s.split(".");
  const n = Number(int);
  if (n > 100 || (n === 100 && /[1-9]/.test(dec)) || (n === 0 && !/[1-9]/.test(dec))) return null;
  return s;
}
