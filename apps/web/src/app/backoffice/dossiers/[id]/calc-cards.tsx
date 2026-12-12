import { randomUUID } from "node:crypto";
import { AutoRefresh } from "@/components/auto-refresh";
import { Badge, Section } from "@/components/ui";
import { type CreditorTerms, creditorTermsInWords } from "@/lib/calc/accessories";
import {
  type ClaimPolicyVersion,
  type LimitationLine,
  type Summary,
  cardLines,
  claimPolicyInForce,
  contractTermsWords,
  eventKindLabel,
  floorWords,
  frDate,
  headline,
  isLoanPack,
  multipleFloorWords,
  type NoticeChoice,
  noticeLabel,
  packLabel,
  packNotice,
  pendingWords,
  statusChip,
  summaryRows,
} from "@/lib/calc/card";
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
  pack: { code: string; effective_from: string; revision: number; state: string; limitation: LimitationLine[] } | null;
  summary: Summary | null;
  items: { id: string; ref: string; kind: string; issue_date: string | null; due_date: string | null }[];
  events: {
    id: string;
    kind: string;
    event_date: string;
    details: Record<string, unknown>;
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
  /** M3b-3: each loan's latest schedule (amounts as text) and the refused direct payments ops may classify. */
  schedule: {
    item_id: string;
    version: number;
    source: string;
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

/** The file's live notices recorded with their document (B7): what an acceleration may rest on. */
function notices(card: CalcCard): NoticeChoice[] {
  return card.events
    .filter((e) => e.kind === "formal_notice" && !e.voided && e.source !== "tape")
    .map((e) => ({
      id: e.id,
      event_date: e.event_date,
      received_on: typeof e.details?.received_on === "string" ? e.details.received_on : null,
      sent_on: typeof e.details?.sent_on === "string" ? e.details.sent_on : null,
      regularisation_days: typeof e.details?.regularisation_days === "number" ? e.details.regularisation_days : null,
    }));
}

/** What a fact row adds (B7): a notice's delay, the notice an acceleration rests on. */
function factDetail(e: CalcCard["events"][number], all: NoticeChoice[], loan: boolean): string | null {
  if (!loan) return null;
  if (e.kind === "formal_notice") {
    const days = e.details?.regularisation_days;
    return typeof days === "number" ? `délai de ${days} jour${days > 1 ? "s" : ""}` : "sans délai de régularisation";
  }
  if (e.kind === "acceleration") {
    const named = all.find((n) => n.id === e.details?.notice_event_id);
    if (named) return `sur la ${noticeLabel(named).charAt(0).toLowerCase()}${noticeLabel(named).slice(1)}`;
    return e.details?.notice_event_id ? "sur une mise en demeure annulée" : "sans mise en demeure rattachée";
  }
  return null;
}

const SCHEDULE_SOURCE: Record<string, string> = { imported: "importé du contrat", rebuilt: "reconstitué" };

/** « Accessoires réclamés … » of one claim-policy version. */
function policyWords(p: ClaimPolicyVersion): string {
  const claimed = p.claimed_components.map((c) => componentLabel(c).toLowerCase()).join(", ") || "aucun";
  const before = p.pre_cutoff === "from_legal_start" ? " ; avant la reprise, depuis leur point de départ légal" : "";
  const clause = p.mandate_clause_ref ? ` (mandat, ${p.mandate_clause_ref})` : "";
  return `${claimed}${before}${clause}`;
}

const STATE_LABEL: Record<string, string> = { to_validate: "à valider", validated: "validé, non activé", active: "activé" };
const KEYS = ["principal", "interest", "indemnity", "other", "total"] as const;
const CHIP_TONE = { ok: "ok", warn: "action", error: "error", neutral: "neutral" } as const;

/**
 * M3b-1 (design §13; plan docs/design/m3b-1-plan.md §6): « Solde et calcul », « Faits de calcul » and « Conditions » of a
 * file. The engine's figures come from public.account_engine_summary (the worker's `engine` queue): while the file is
 * marked to compute again the page reloads itself every two seconds, so a fact recorded here shows within seconds.
 */
export function CalcCards({ card }: { card: CalcCard }) {
  const cur = card.account.currency;
  const refs = new Map(card.items.map((i) => [i.id, i.ref]));
  const s = card.summary;
  const lines = s ? cardLines(s, refs, cur) : { reasons: [], notes: [] };
  const loan = isLoanPack(card.account.rule_pack_code);
  const choices = notices(card);
  const pendingNote = pendingWords(card.account.rule_pack_code);
  const loans = card.items.filter((i) => i.kind === "loan_principal");
  const chip = s ? statusChip(s, refs) : null;
  const notice = s ? packNotice(s) : null;
  const rows = s ? summaryRows(s, cur) : [];
  const docs = card.documents.map((d) => ({ id: d.id, file_name: d.file_name }));
  const policy = claimPolicyInForce(card.claim_policy, card.today);
  return (
    <>
      <AutoRefresh active={card.dirty} abandonable={false} everyMs={2000} maxMs={120_000} />
      <Section title="Solde et calcul" testId="calc-card">
        {!s ? (
          <p className="text-sm text-zinc-600 dark:text-zinc-400" data-testid="calc-status">
            {card.dirty ? "Calcul en cours…" : "Pas encore calculé."}
          </p>
        ) : (
          <div className="flex flex-col gap-2 text-sm">
            <div className="flex flex-wrap items-center gap-2" role="status" aria-live="polite">
              <span className="font-medium" data-testid="calc-headline">
                {headline(s)}
              </span>
              <Badge tone={chip ? CHIP_TONE[chip.tone] : "neutral"} testId="calc-status">
                {chip?.label}
              </Badge>
              {card.dirty ? <span className="text-xs text-zinc-600 dark:text-zinc-400">Recalcul en cours…</span> : null}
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
                Couru, non comptabilisé : {money(s.pending_minor, cur)}. Les jours avant le {frDate(s.as_of)} sont comptés.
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
            {pendingNote ? (
              <p className="text-xs text-zinc-600 dark:text-zinc-400" data-testid="calc-pending-money">
                {pendingNote}
              </p>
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
                  {factDetail(e, choices, loan) ? (
                    <span className="text-xs text-zinc-700 dark:text-zinc-300" data-testid="fact-detail">
                      {factDetail(e, choices, loan)}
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
              pack={card.pack ? { code: card.pack.code, limitation: card.pack.limitation } : null}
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
          {card.creditor_terms.length === 0 ? (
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
          {policy.next !== null ? (
            <li data-testid="calc-policy-next">
              À partir du {frDate(policy.next.effective_from)} : {policyWords(policy.next)}.
            </li>
          ) : null}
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
              const next = sched?.lines.filter((l) => l.due_date >= card.today).slice(0, 3) ?? [];
              return (
                <div key={item.id} className="mt-3 text-sm" data-testid="calc-schedule">
                  <p>
                    Tableau d&apos;amortissement ({item.ref}) :{" "}
                    {sched
                      ? `${SCHEDULE_SOURCE[sched.source] ?? sched.source}, version ${sched.version}, ${sched.lines.length} échéances.`
                      : "aucun importé ; reconstitué à partir des conditions du contrat quand elles donnent le capital emprunté, le taux, la durée et la première échéance."}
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
