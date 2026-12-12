import { randomUUID } from "node:crypto";
import { AutoRefresh } from "@/components/auto-refresh";
import { Badge, Section } from "@/components/ui";
import { type CreditorTerms, creditorTermsInWords } from "@/lib/calc/accessories";
import {
  type AppliedClaimPolicy,
  type ClaimPolicyVersion,
  type FormPack,
  type LimitationLine,
  type PreCutoff,
  type Summary,
  beforeStartWords,
  cardLines,
  cgvWithoutEffect,
  claimPolicyInForce,
  contractTermsWords,
  eventKindLabel,
  floorWords,
  frDate,
  headline,
  multipleFloorWords,
  packLabel,
  packNotice,
  sellerIncluded,
  statusChip,
  summaryRows,
  unallocatedWords,
  waivedWords,
} from "@/lib/calc/card";
import { chipWhileRecalculating, whileRecalculating } from "@/lib/calc/recalculating";
import { componentLabel } from "@/lib/payments/allocation";
import { money } from "@/lib/payments/statements";
import { FactForm, VoidFact } from "./fact-form";

/** public.account_calc_card (amounts, rates and multiples as text). */
export type CalcCard = {
  account: { id: string; currency: string; rule_pack_code: string | null; servicing_start: string | null };
  today: string;
  can_act: boolean;
  dirty: boolean;
  pack: {
    code: string;
    effective_from: string;
    revision: number;
    state: string;
    limitation: LimitationLine[];
    pre_cutoff: PreCutoff | null;
    /** the components the version computes (review round 11; private.rule_pack_components) */
    components: string[];
  } | null;
  summary: Summary | null;
  items: { id: string; ref: string; kind: string; issue_date: string | null; due_date: string | null }[];
  events: {
    id: string;
    kind: string;
    event_date: string;
    source: string;
    reason: string | null;
    account_hold_id: string | null;
    evidence: { id: string; file_name: string } | null;
    voided: { reason: string; recorded_at: string } | null;
  }[];
  last_event_id: string | null;
  documents: { id: string; kind: string; file_name: string }[];
  contract_terms: { id: string; claim_item_id: string | null; terms: Record<string, unknown>; source: string }[];
  creditor_terms: CreditorTerms[];
  floor_micro: string | null;
  claim_policy: ClaimPolicyVersion[];
};

const labels = (components: string[]) => components.map((c) => componentLabel(c).toLowerCase()).join(", ");

/** The words after « Accessoires réclamés » for one claim-policy version, as it applies (claimPolicyInForce): what it
 * claims once the waivers from origin are applied, and what they removed from it (review round 7), with the clauses of
 * the waivers that removed a component (review round 9). A waiver from origin is no version of its own, so it is never
 * the one shown (review round 8). Never the days before our start: only the version in force AT the file's servicing
 * start decides them, said once on their own line (beforeStartWords; review round 10,
 * new:conditions-pre-start-words-not-from-the-version-at-start: each listed version said its own). */
function policyWords(p: AppliedClaimPolicy): string {
  const claimed = labels(p.claimed_components) || "aucun";
  const clause = p.mandate_clause_ref ? ` (mandat, ${p.mandate_clause_ref})` : "";
  return `${claimed}${clause}${waivedWords(p.waived, p.waiver_clause_refs)}`;
}

const STATE_LABEL: Record<string, string> = { to_validate: "à valider", validated: "validé, non activé", active: "activé" };
const KEYS = ["principal", "interest", "indemnity", "other", "total"] as const;
const CHIP_TONE = { ok: "ok", warn: "action", error: "error", neutral: "neutral" } as const;

/**
 * M3b-1 (design §13; plan docs/design/m3b-1-plan.md §6): « Solde et calcul », « Faits de calcul » and « Conditions » of a
 * file. The engine's figures come from public.account_engine_summary (the worker's `engine` queue): while the file is
 * marked to compute again the page reloads itself every two seconds, so a fact recorded here shows within seconds.
 */
export function CalcCards({ card, pending = false }: { card: CalcCard; pending?: boolean }) {
  // M3b-1 follow-up: marked, or a step that changes the figures still to run (`pending`: the page reloads itself for it)
  const recalculating = card.dirty || pending;
  const cur = card.account.currency;
  const refs = new Map(card.items.map((i) => [i.id, i.ref]));
  const s = card.summary;
  const lines = s ? cardLines(s, refs) : { reasons: [], notes: [] };
  const chip = s ? statusChip(s, refs) : null;
  const notice = s ? packNotice(whileRecalculating(s, recalculating)) : null;
  const rows = s ? summaryRows(s, cur) : [];
  const status = chip ? chipWhileRecalculating(chip, recalculating) : null;
  const docs = card.documents.map((d) => ({ id: d.id, file_name: d.file_name }));
  const policy = claimPolicyInForce(card.claim_policy, card.today);
  // what the file's claims depend on, for the fact form and the days before our start (review round 10)
  const formPack: FormPack | null = card.pack
    ? {
        code: card.pack.code,
        limitation: card.pack.limitation,
        servicing_start: card.account.servicing_start,
        claim_policy: card.claim_policy,
        pre_cutoff: card.pack.pre_cutoff,
        seller_included: sellerIncluded(card.contract_terms),
        components: card.pack.components,
      }
    : null;
  const beforeStart = formPack ? beforeStartWords(formPack) : null;
  const packCode = card.pack?.code ?? null;
  const unallocated = unallocatedWords(s?.pack?.code ?? packCode);
  const cgvNoEffect = cgvWithoutEffect(packCode);
  return (
    <>
      <AutoRefresh active={card.dirty} abandonable={false} everyMs={2000} maxMs={120_000} />
      <Section title="Solde et calcul" testId="calc-card">
        {!s ? (
          <p className="text-sm text-zinc-600 dark:text-zinc-400" data-testid="calc-status">
            {recalculating ? "Calcul en cours…" : "Pas encore calculé."}
          </p>
        ) : (
          <div className="flex flex-col gap-2 text-sm">
            <div className="flex flex-wrap items-center gap-2" role="status" aria-live="polite">
              <span className="font-medium" data-testid="calc-headline">
                {headline(whileRecalculating(s, recalculating))}
              </span>
              <Badge tone={status ? CHIP_TONE[status.chip.tone] : "neutral"} testId="calc-status">
                {status?.chip.label}
              </Badge>
              {status?.beside ? <span className="text-xs text-zinc-600 dark:text-zinc-400">Recalcul en cours…</span> : null}
            </div>
            {notice ? (
              <p className="rounded-md bg-amber-50 p-2 text-amber-900 dark:bg-amber-950 dark:text-amber-200" data-testid="calc-pack">
                {notice}
              </p>
            ) : null}
            <div className="overflow-x-auto">
              <table className="w-full">
                <thead className="text-left text-xs text-zinc-600 dark:text-zinc-400">
                  <tr>
                    <th scope="col" className="py-1 pr-3 font-normal">
                      Poste
                    </th>
                    <th scope="col" className="py-1 pr-3 text-right font-normal">
                      Calculé au {frDate(s.as_of)}
                    </th>
                    <th scope="col" className="py-1 text-right font-normal">
                      Dont comptabilisé
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r, i) => (
                    <tr key={r.label} className="border-t border-zinc-100 dark:border-zinc-800" data-testid={`calc-row-${KEYS[i]}`}>
                      <th scope="row" className={`py-1.5 pr-3 text-left ${KEYS[i] === "total" ? "font-medium" : "font-normal"}`}>
                        {r.label}
                      </th>
                      <td className="py-1.5 pr-3 text-right tabular-nums">{r.computed}</td>
                      <td className="py-1.5 text-right tabular-nums">{r.ledger}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {s.pending_minor !== null ? (
              <p className="text-xs text-zinc-600 dark:text-zinc-400" data-testid="calc-pending">
                Couru, non comptabilisé : {money(s.pending_minor, cur)}. Les jours avant le {frDate(s.as_of)} sont comptés.
              </p>
            ) : null}
            {unallocated ? (
              <p className="text-xs text-zinc-600 dark:text-zinc-400" data-testid="calc-unallocated">
                {unallocated}
              </p>
            ) : null}
            {lines.reasons.length > 0 ? (
              <ul className="list-disc pl-5 text-xs" data-testid="calc-reasons">
                {lines.reasons.map((text) => (
                  <li key={text}>{text}</li>
                ))}
              </ul>
            ) : null}
            {lines.notes.length > 0 ? (
              <ul className="list-disc pl-5 text-xs text-zinc-700 dark:text-zinc-300" data-testid="calc-notes">
                {lines.notes.map((text) => (
                  <li key={text}>{text}</li>
                ))}
              </ul>
            ) : null}
          </div>
        )}
      </Section>

      <Section title="Faits de calcul" testId="calc-facts">
        {card.events.length === 0 ? (
          <p className="text-sm text-zinc-600 dark:text-zinc-400">Aucun fait enregistré.</p>
        ) : (
          <ul className="flex flex-col gap-2 text-sm">
            {card.events.map((e) => (
              <li key={e.id} className="border-t border-zinc-100 pt-2 first:border-0 first:pt-0 dark:border-zinc-800" data-testid="fact-row">
                <span className={`flex flex-wrap items-center gap-2 ${e.voided ? "line-through opacity-70" : ""}`}>
                  <span className="font-medium">{eventKindLabel(e.kind)}</span>
                  <span>{frDate(e.event_date)}</span>
                  {e.evidence ? <span className="text-xs text-zinc-600 dark:text-zinc-400">{e.evidence.file_name}</span> : null}
                  {e.source === "tape" ? <Badge tone="neutral">fichier du cédant</Badge> : null}
                </span>
                {e.voided ? (
                  <span className="block text-xs text-zinc-700 dark:text-zinc-300">Annulé : {e.voided.reason}</span>
                ) : card.can_act && !e.account_hold_id ? (
                  <VoidFact
                    accountId={card.account.id}
                    eventId={e.id}
                    idempotencyKey={randomUUID()}
                    label={`${eventKindLabel(e.kind)} du ${frDate(e.event_date)}`}
                  />
                ) : null}
              </li>
            ))}
          </ul>
        )}
        {card.can_act ? (
          <details className="mt-3 rounded-md border border-zinc-200 p-3 dark:border-zinc-800">
            <summary className="cursor-pointer text-sm font-medium">Ajouter un fait</summary>
            <FactForm
              accountId={card.account.id}
              lastEventId={card.last_event_id}
              documents={docs}
              today={card.today}
              idempotencyKey={randomUUID()}
              pack={formPack}
            />
          </details>
        ) : null}
      </Section>

      <Section title="Conditions" testId="calc-terms">
        <ul className="flex flex-col gap-1 text-sm">
          <li>
            Barème :{" "}
            {card.pack ? `${packLabel(card.pack)}, ${STATE_LABEL[card.pack.state] ?? card.pack.state}` : "aucun pour ce type de créance"}
          </li>
          {cgvNoEffect ? (
            <li data-testid="calc-cgv">{cgvNoEffect}</li>
          ) : card.creditor_terms.length === 0 ? (
            <li>CGV du client : aucune clause enregistrée.</li>
          ) : (
            card.creditor_terms.map((t) => (
              <li key={t.id}>
                {creditorTermsInWords(t)}{" "}
                <span className="text-xs text-zinc-600 dark:text-zinc-400">
                  {t.penalty_clause === "cgv_rate" && t.cgv_rate_percent
                    ? floorWords(t.cgv_rate_percent, card.floor_micro)
                    : t.penalty_clause === "legal_rate_multiple" && t.cgv_legal_multiple
                      ? multipleFloorWords(t.cgv_legal_multiple)
                      : null}
                </span>
              </li>
            ))
          )}
          {policy.current === null ? (
            <li data-testid="calc-policy">
              Accessoires réclamés : aucun mandat ne les liste aujourd&apos;hui (principal et montants du cédant seulement).
            </li>
          ) : (
            <li data-testid="calc-policy">
              Accessoires réclamés depuis le {frDate(policy.current.effective_from)} : {policyWords(policy.current)}.
            </li>
          )}
          {policy.upcoming.map((next) => (
            <li data-testid="calc-policy-next" key={`${next.scope}-${next.version}`}>
              À partir du {frDate(next.effective_from)} : {policyWords(next)}.
            </li>
          ))}
          {beforeStart ? <li data-testid="calc-policy-before">{beforeStart}</li> : null}
          {card.contract_terms.length === 0 ? (
            <li>Conditions du contrat : aucune enregistrée.</li>
          ) : (
            card.contract_terms.map((t) => (
              <li key={t.id} data-testid="calc-contract-terms">
                Conditions du contrat : {contractTermsWords(t, cur)}.
              </li>
            ))
          )}
        </ul>
      </Section>
    </>
  );
}
