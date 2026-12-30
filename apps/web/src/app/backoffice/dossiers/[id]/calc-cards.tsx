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
  factDetail,
  floorWords,
  frDate,
  headline,
  isLoanPack,
  multipleFloorWords,
  noticesOf,
  packLabel,
  packNotice,
  sellerIncluded,
  statusChip,
  summaryRows,
  tableReplacedOn,
  unallocatedWords,
  waivedWords,
} from "@/lib/calc/card";
import { chipWhileRecalculating, whileRecalculating } from "@/lib/calc/recalculating";
import { componentLabel } from "@/lib/payments/allocation";
import { money } from "@/lib/payments/statements";
import { FactForm, VoidFact } from "./fact-form";
import { ScheduleImport, SettleDirectPayment } from "./schedule-form";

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
    details: Record<string, unknown>;
    source: string;
    reason: string | null;
    recorded_at: string;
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
  /** M3b-3: each loan's latest schedule (amounts as text) and the refused direct payments ops may classify. */
  schedule: {
    item_id: string;
    version: number;
    source: string;
    recorded_at: string;
    lines: {
      seq: number;
      due_date: string;
      capital_minor: string;
      interest_minor: string;
      insurance_minor: string;
      crd_after_minor: string;
    }[];
  }[];
  refused_direct_payments: { id: string; paid_on: string; amount_minor: string; refusal_code: string }[];
};

// an imported table is the contract's or a recorded rescheduling's: no row says which
const SCHEDULE_SOURCE: Record<string, string> = { imported: "importé", rebuilt: "reconstitué" };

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
  const lines = s ? cardLines(s, refs, cur) : { reasons: [], notes: [] };
  const loan = isLoanPack(card.account.rule_pack_code);
  const choices = noticesOf(card.events);
  const loans = card.items.filter((i) => i.kind === "loan_principal");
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
              <p className="rounded-md bg-amber-50 p-2 break-words text-amber-900 dark:bg-amber-950 dark:text-amber-200" data-testid="calc-pack">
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
                {/* a reason stops some figures, or all, before that day (M3b-3, fix round 3): each says from when */}
                Couru, non comptabilisé : {money(s.pending_minor, cur)}.
                {s.reasons.length === 0 ? ` Les jours avant le ${frDate(s.as_of)} sont comptés.` : null}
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
                  {factDetail(e, card.events, loan) ? (
                    <span className="text-xs text-zinc-700 dark:text-zinc-300" data-testid="fact-detail">
                      {factDetail(e, card.events, loan)}
                    </span>
                  ) : null}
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
              notices={choices}
            />
          </details>
        ) : null}
      </Section>

      <Section title="Conditions" testId="calc-terms">
        <ul className="flex flex-col gap-1 text-sm">
          {/* M3b-4: a pack's code is one long word (consumer_instalment_loan.consumer_credit_pre_ccd2): broken at the
              card's edge on a phone */}
          <li className="break-words">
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
        {loan
          ? loans.map((item) => {
              const sched = card.schedule.find((x) => x.item_id === item.id);
              const latest = card.schedule.reduce<number | null>((m, x) => (m === null || x.version > m ? x.version : m), null);
              // on the stack: a table replaced by a rescheduling whose own is to be imported announces no instalment (M3b-4: nor
              // one that surendettement measures replaced). Imported on a file whose figures stopped by the rescheduling's day,
              // that table would take from them what the one it replaced gives: asked for only when the reasons do (fix round 5),
              // be it for an earlier rescheduling of the table's first due date, `replaced` then being the later one's day (fix
              // round 6). On a file whose figures stop on `stop`, the day of surendettement measures too, only a rescheduling
              // dated before it puts a table to import in place (fix round 7)
              const replaced = sched ? tableReplacedOn(card.events, sched) : null;
              const stop = s?.frozen_from;
              const codes = ["schedule_replaced", "schedule_same_day_replacement"];
              const asked = !(stop && replaced && replaced.day >= stop) && s?.reasons.some((r) => codes.includes(r.reason) && r.item_id === item.id);
              const last = stop ? `daté avant le ${frDate(stop)}, jour où le calcul s'arrête,` : "enregistré";
              const next = replaced ? [] : (sched?.lines.filter((l) => l.due_date >= card.today).slice(0, 3) ?? []);
              const refused = s?.reasons.find((r) => r.reason === "schedule_mismatch" && r.item_id === item.id);
              return (
                <div key={item.id} className="mt-3 text-sm" data-testid="calc-schedule">
                  <p>
                    Tableau d&apos;amortissement ({item.ref}) :{" "}
                    {sched
                      ? `${SCHEDULE_SOURCE[sched.source] ?? sched.source}, version ${sched.version}, ${sched.lines.length} échéances${replaced ? `, lu comme remplacé le ${frDate(replaced.day)} par ${replaced.kind === "rescheduling" ? "un rééchelonnement" : "un plan ou des mesures de surendettement"} ; ${asked ? `le tableau du dernier rééchelonnement ${last} est à importer` : "ses prochaines échéances ne sont plus affichées"}` : ""}.`
                      : refused
                        ? "aucun importé ; reconstitution refusée : l'échéance enregistrée dans les conditions du contrat diffère de celle du tableau reconstitué, importez le tableau du contrat."
                        : `aucun importé ; reconstitué à partir des conditions du contrat pour un seul prêt au dossier${loans.length > 1 ? " (ce dossier en a plusieurs : importez le tableau de chacun)" : ""}, à échéances mensuelles sans différé, quand elles donnent le capital emprunté, le taux, la durée et la première échéance.`}
                  </p>
                  {next.length > 0 ? <p className="text-xs">Échéances du tableau à partir du {frDate(card.today)} :</p> : null}
                  {next.length > 0 ? (
                    <ul className="list-disc pl-5 text-xs">
                      {next.map((l) => (
                        <li key={l.seq}>
                          n° {l.seq} au {frDate(l.due_date)} : capital {money(l.capital_minor, cur)}, intérêts {money(l.interest_minor, cur)},
                          capital restant dû {money(l.crd_after_minor, cur)}
                        </li>
                      ))}
                    </ul>
                  ) : null}
                  {card.can_act ? (
                    <details className="mt-2 rounded-md border border-zinc-200 p-3 dark:border-zinc-800">
                      <summary className="cursor-pointer text-sm font-medium">Importer le tableau d&apos;amortissement</summary>
                      <ScheduleImport
                        accountId={card.account.id}
                        itemId={item.id}
                        version={latest}
                        documents={docs}
                        idempotencyKey={randomUUID()}
                      />
                    </details>
                  ) : null}
                </div>
              );
            })
          : null}
        {loan && card.refused_direct_payments.length > 0 ? (
          <div className="mt-3 text-sm" data-testid="calc-refused-direct-payments">
            <p>Paiements directs refusés à la comptabilisation, lus comme non imputés tant qu&apos;ils ne sont pas classés :</p>
            <ul className="flex flex-col gap-1">
              {card.refused_direct_payments.map((d) => (
                <li key={d.id}>
                  {money(d.amount_minor, cur)} payé le {frDate(d.paid_on)}
                  {card.can_act ? (
                    <SettleDirectPayment
                      accountId={card.account.id}
                      directPaymentId={d.id}
                      idempotencyKey={randomUUID()}
                      label={`paiement direct de ${money(d.amount_minor, cur)} du ${frDate(d.paid_on)}`}
                    />
                  ) : null}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
      </Section>
    </>
  );
}
