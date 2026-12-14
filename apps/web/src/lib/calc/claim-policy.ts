/**
 * The claim policy as it applies (design docs/design/m3-calculation.md §5.2, §8.5; collectoo_worker.engine.rules
 * `claims`): the versions the loader chooses among a file's own, its portfolio's and its mandate's, each lowered by the
 * waivers from origin that reach it, read by their days. Shared by the dossier's card and fact form (card.ts) and the
 * client's « Accessoires réclamés » (accessories.ts), so the two pages state one policy (M3b-2 review round 8,
 * new:claim-policy-out-of-order-versions-client-page-vs-engine). Pure.
 */

/** A claim-policy version as public.account_calc_card gives it. */
export type ClaimPolicyVersion = {
  version: number;
  effective_from: string;
  claimed_components: string[];
  pre_cutoff: string;
  /** null | from_date | from_origin (a waiver from origin is no version of its own: it lowers the versions it reaches,
   * design §5.2; a waiver from a date is a prospective version like any other) */
  waiver_scope: string | null;
  mandate_clause_ref: string | null;
  scope: string;
};

const SCOPE_LEVEL: Record<string, number> = { account: 2, portfolio: 1, mandate: 0 };

/** (effective_from, version) order: the engine's (rules.claims). */
const byDay = (a: ClaimPolicyVersion, b: ClaimPolicyVersion) =>
  a.effective_from === b.effective_from ? a.version - b.version : a.effective_from < b.effective_from ? -1 : 1;

/** The versions the loader chooses (collectoo_worker.engine_db `_policies`): the most specific scope from its first
 * version, then each broader scope's versions strictly before the first day kept so far (the mandate's before the
 * portfolio's first day when that is earlier: review round 6, claim-policy-chain.fixture.json); in (effective_from,
 * version) order (the engine's). */
export function claimPolicyChain<T extends ClaimPolicyVersion>(policies: T[]): T[] {
  const chosen: T[] = [];
  let cutoff = null as string | null;
  for (const level of [2, 1, 0]) {
    const before = cutoff;
    const take = policies.filter((p) => SCOPE_LEVEL[p.scope] === level && (before === null || p.effective_from < before));
    if (take.length === 0) continue;
    chosen.push(...take);
    const first = take.map((p) => p.effective_from).sort()[0];
    cutoff = before === null || first < before ? first : before;
  }
  return [...chosen].sort(byDay);
}

/** Whether `waiver`, a waiver from origin, lowers `version` (collectoo_worker.engine.rules `waived_by`, review rounds 7
 * and 8): every version recorded before it in its scope (a lower version number, whatever its day:
 * public.set_claim_policy dates a waiver from its scope's first version, so a version dated after the first sorts after
 * it) and every version of a broader scope the chain keeps, whatever its number and whenever it was recorded (nothing
 * here knows when a broader scope's version was recorded: it is lowered, which claims less); never one of its own scope
 * recorded after it, nor a narrower scope's (the most specific scope wins). */
function waivedBy(version: ClaimPolicyVersion, waiver: ClaimPolicyVersion): boolean {
  if (waiver.waiver_scope !== "from_origin") return false;
  if (version.scope === waiver.scope) return version.version < waiver.version;
  return SCOPE_LEVEL[version.scope] < SCOPE_LEVEL[waiver.scope];
}

/** A claim-policy version as it applies (claimPolicyApplied): `claimed_components` and `pre_cutoff` once the waivers
 * from origin that reach it are applied; `waived` what they removed from what it lists, `waived_before_start` whether
 * they removed its days before our start (its own `from_legal_start`), `waiver_clause_refs` the clauses of the waivers
 * that removed something. */
export type Applied<T extends ClaimPolicyVersion = ClaimPolicyVersion> = T & {
  waived: string[];
  waived_before_start: boolean;
  waiver_clause_refs: string[];
};
export type AppliedClaimPolicy = Applied<ClaimPolicyVersion>;

const LEGAL_START = "from_legal_start";

/** The chain (claimPolicyChain) as the engine applies it (rules.claims; review round 8): a waiver from origin is no
 * version of its own — it is never in force, so it never raises a day — and lowers every version it reaches
 * (`waivedBy`): a component stays only when every such waiver still claims it, and the days before our start stay
 * (`from_legal_start`) only when every such waiver says so too. What the engine claims on a day is what the version in
 * force that day claims here. */
export function claimPolicyApplied<T extends ClaimPolicyVersion>(policies: T[]): Applied<T>[] {
  const chain = claimPolicyChain(policies);
  const waivers = chain.filter((w) => w.waiver_scope === "from_origin");
  return chain
    .filter((p) => p.waiver_scope !== "from_origin")
    .map((p) => {
      const reaching = waivers.filter((w) => waivedBy(p, w));
      const kept = p.claimed_components.filter((c) => reaching.every((w) => w.claimed_components.includes(c)));
      const own = p.pre_cutoff === LEGAL_START;
      const before = own && reaching.every((w) => w.pre_cutoff === LEGAL_START);
      const refs = reaching
        .filter((w) => p.claimed_components.some((c) => !w.claimed_components.includes(c)) || (own && w.pre_cutoff !== LEGAL_START))
        .map((w) => w.mandate_clause_ref ?? "");
      return {
        ...p,
        claimed_components: kept,
        pre_cutoff: before ? LEGAL_START : "from_servicing_start",
        waived: p.claimed_components.filter((c) => !kept.includes(c)),
        waived_before_start: own && !before,
        waiver_clause_refs: [...new Set(refs)].filter((r) => r !== ""),
      };
    });
}

/** The claim policy in force on `today` and every version scheduled after it, in the order they take over
 * (claimPolicyApplied: what each claims once the waivers from origin are applied, review rounds 7 and 8). Versions are
 * read by their days, on every page as in the engine: in force on a day is the version from the latest day on or before
 * it, of two from one day the higher number (review round 8: a version recorded after a scheduled one but dated before
 * it does not cancel it; it is in force until the scheduled one's day). A policy is prospective (from tomorrow at the
 * earliest), so the newest version is often not yet the one the figures use. */
export function claimPolicyInForce<T extends ClaimPolicyVersion>(
  policies: T[],
  today: string,
): { current: Applied<T> | null; upcoming: Applied<T>[] } {
  const applied = claimPolicyApplied(policies);
  return {
    current: applied.filter((p) => p.effective_from <= today).at(-1) ?? null,
    upcoming: applied.filter((p) => p.effective_from > today),
  };
}
