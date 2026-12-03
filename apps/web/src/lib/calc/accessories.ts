/**
 * M3a-3 (design docs/design/m3-calculation.md §5.2, §13; D3, D4): a mandate's « Accessoires réclamés » and the client's
 * late-payment clause (its CGV), in French words, and their forms read back. Pure: the commands
 * (public.set_claim_policy, public.record_creditor_terms) check everything again.
 *
 * R124-3 1° asks the mandate to state « le fondement et le montant des sommes dues, avec l'indication distincte des
 * différents éléments » : accessories are claimed only when the mandate lists them, each by an explicit choice — the form
 * pre-selects nothing. Rates are text as written (« 10,5 » -> "10.5"), never a JS number.
 */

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

/**
 * The version in force on `today` and the one to come: the latest recorded version whose start has come is in force
 * (a waiver from origin starts with the first version); a later-dated one is to come.
 */
export function policyState(versions: ClaimPolicy[], today: string): { current: ClaimPolicy | null; next: ClaimPolicy | null } {
  const current = versions.find((v) => v.effective_from <= today) ?? null;
  const next = versions.find((v) => v.effective_from > today && (!current || v.version > current.version)) ?? null;
  return { current, next };
}

/** One policy version in words (labels: component -> French label). */
export function policyInWords(p: ClaimPolicy, labels: Map<string, string>): string[] {
  const claimed = ENGINE_COMPONENTS.filter((c) => p.claimed_components.includes(c)).map((c) => labels.get(c) ?? c);
  const not = ENGINE_COMPONENTS.filter((c) => !p.claimed_components.includes(c)).map((c) => labels.get(c) ?? c);
  const lines = [
    claimed.length
      ? `Accessoires réclamés selon le mandat, ${p.mandate_clause_ref} : ${claimed.join(", ")}.`
      : `Aucun accessoire réclamé selon le mandat, ${p.mandate_clause_ref} : principal et montants déclarés par le cédant seulement.`,
  ];
  if (claimed.length && not.length) lines.push(`Non réclamés : ${not.join(", ")}.`);
  lines.push(
    p.pre_cutoff === "from_legal_start"
      ? // design §8.5 (D6): the legal start for business invoices only; consumers' invoices from a proven notice; loans
        // from our cut-off (review round 1, LAW-7)
        "Avant la date de reprise : factures professionnelles, calculés depuis leur point de départ légal, sur le principal à la date de reprise, s'ils ne sont pas déjà dans les montants du cédant ; factures de particuliers, seulement depuis une mise en demeure prouvée ; prêts, seuls les montants déclarés par le cédant."
      : "Avant la date de reprise : seuls les montants déclarés par le cédant.",
  );
  if (p.waiver_scope === "from_origin") lines.push("Renonciation depuis l'origine.");
  return lines;
}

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
