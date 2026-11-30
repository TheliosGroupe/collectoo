import { randomUUID } from "node:crypto";
import Link from "next/link";
import { notFound } from "next/navigation";
import { ActionForm } from "@/components/action-form";
import { IdentityFields } from "@/components/identity-fields";
import { Badge, InfoNote, Section, WidePage, buttonClass, dangerButtonClass, inputClass } from "@/components/ui";
import { staffSession } from "@/lib/auth/staff";
import { frenchDate } from "@/lib/payments/bank-accounts";
import {
  BILLING_IDENTITY_COLUMNS,
  type BillingIdentity,
  CONFIRMED_VIA,
  DOCUMENT_KIND,
  EVENT_BLOCKERS,
  GAP_LABEL,
  PAYOUT_STATUS,
  addressText,
  earliestTermsStart,
  parisToday,
  readinessReason,
  readinessText,
  scheduleInWords,
  termsInWords,
} from "@/lib/remittance/terms";
import {
  confirmPayoutAccount,
  proposePayoutAccount,
  rejectPayoutAccount,
  retirePayoutAccount,
  saveBillingIdentity,
  setInsuranceClause,
  setMandateTerms,
} from "../../actions";
import { parseClientRepaymentRequests, stillRequestedParam, withdrawnAdvancesParam } from "@/lib/remittance/requests";
import { parseOpenDocuments } from "@/lib/remittance/settlements";
import { PAYOUT_KIND, declarableDocuments, parseClientEvents } from "@/lib/remittance/client-events";
import { ClientEventsSection } from "./client-events-section";
import { CreditorTermsBlock, MandateAccessories } from "./accessories-section";
import type { ClaimPolicy, CreditorTerms } from "@/lib/calc/accessories";
import { ClientOwes } from "./client-owes";
import { ClientDocumentUpload } from "./document-upload";

type Payout = {
  id: string;
  currency: string;
  iban_masked: string;
  holder_name: string;
  bic: string | null;
  kind: string;
  status: string;
  proposed_at: string;
  proposed_by_name: string | null;
  proposed_by_me: boolean;
  confirmed_at: string | null;
  confirmed_via: string | null;
  confirmed_by_name: string | null;
  closed_reason: string | null;
  evidence_document_id: string;
  paid_before: boolean;
};
type Terms = {
  id: string;
  mandate_id: string;
  valid_from: string;
  valid_to: string | null;
  remittance_max_days: number;
  commission_schedule: unknown;
  commission_clause_ref: string | null;
  remittance_terms: unknown;
  remittance_clause_ref: string | null;
  document_id: string | null;
  schedule_sha256: string | null;
};

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

const SCHEDULE_TEMPLATE = {
  schema: "commission-1",
  basis: {
    families: "all",
    forwards: { file_recalled: false, before_servicing_start: false, client_ratification: false },
    on_reversal: "credit",
  },
  rules: [{ id: "tout", tier_key: "tout", label_fr: "Toutes créances", match: {}, rate: { kind: "flat", rate: "0.15" } }],
};

function frenchDateTime(iso: string | null): string {
  if (!iso) return "";
  return new Intl.DateTimeFormat("fr-FR", { timeZone: "Europe/Paris", dateStyle: "short", timeStyle: "short" }).format(new Date(iso));
}

/**
 * M2c-2 (design §17.4): one client's billing identity, its documents, its payout IBAN under dual control (founder #10: a
 * second person confirms — the client's administrator in the client space, or another admin of the servicer, typing
 * the IBAN read on the RIB), the money terms of its mandates (R124-3 2°–4°, versions in words) and its status events
 * (C. civ. 2003, C. com. L622-7, L641-9), with what still keeps each portfolio from being confirmed (§9.1).
 */
export default async function ClientRemittancePage({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { id } = await params;
  const query = await searchParams;
  if (!UUID.test(id)) notFound();
  const { supabase, claims } = await staffSession();
  const { data: client } = await supabase
    .from("organization")
    .select("id, legal_name, siren, kind, servicer_organization_id")
    .eq("id", id)
    .maybeSingle();
  if (!client || client.kind === "servicer" || !client.servicer_organization_id) notFound();
  const { data: memberships } = await supabase
    .from("membership")
    .select("role")
    .eq("user_id", claims.sub ?? "")
    .eq("organization_id", client.servicer_organization_id);
  const role = memberships?.[0]?.role ?? null;
  const isAdmin = role === "admin";
  const isMoney = isAdmin || role === "ops_manager";

  const [identityRes, gapsRes, readinessRes, payoutRes, docsRes, mandatesRes, claimTypesRes, owesRes, requestsRes, eventsViewRes,
    policiesRes, creditorRes, componentsRes] = await Promise.all([
    // the capital as text: integer minor units never pass through a JS number (review M2c-2)
    supabase.from("billing_identity").select(BILLING_IDENTITY_COLUMNS).eq("organization_id", id).maybeSingle(),
    supabase.rpc("billing_identity_gaps", { p_organization_id: id }),
    supabase.rpc("client_readiness", { p_client_organization_id: id }),
    isMoney ? supabase.rpc("payout_accounts", { p_client_organization_id: id }) : Promise.resolve({ data: [] }),
    supabase
      .from("document")
      .select("id, kind, file_name, created_at")
      .eq("client_organization_id", id)
      .in("kind", ["payout_rib", "mandate_document", "client_status_evidence", "payout_authority_evidence"])
      .order("created_at", { ascending: false }),
    supabase
      .from("mandate")
      .select("id, reference, signed_on, insurance_clause_ref, mandate_terms(*)")
      .eq("client_organization_id", id)
      .order("signed_on"),
    supabase.from("claim_type").select("code, label_fr"),
    // M2c-7c-1 (plan §5.5): what the client owes the servicer and what it owes the client back (money staff)
    isMoney
      ? supabase.rpc("client_open_documents", { p_client_organization_id: id, p_currency: "EUR" })
      : Promise.resolve({ data: null }),
    // M2c-7c-2 (plan §5.5): its repayment requests (money staff)
    isMoney
      ? supabase.rpc("client_repayment_requests", { p_client_organization_id: id })
      : Promise.resolve({ data: null }),
    // M2c-7d-1 (plan §6.4): its events, who acts for it, the payee they require, the letters' addressees (money staff)
    isMoney ? supabase.rpc("client_events_view", { p_client_organization_id: id }) : Promise.resolve({ data: null }),
    // M3a-3 (design §13): the mandates' accessories, the client's CGV clause, the components' French labels
    supabase
      .from("claim_policy")
      .select(
        "id, mandate_id, portfolio_id, account_id, claim_item_id, version, effective_from, claimed_components, pre_cutoff, waiver_scope, mandate_clause_ref, recorded_at",
      )
      .eq("client_organization_id", id),
    supabase
      .from("creditor_terms")
      // the rate as text (::text): a rate never passes through a JS number
      .select("id, portfolio_id, applies_to_invoices_issued_from, penalty_clause, cgv_rate_percent::text, cgv_legal_multiple::text, supersedes_id, recorded_at")
      .eq("client_organization_id", id),
    supabase.from("ledger_component").select("code, label_fr"),
  ]);
  const eventsView = parseClientEvents(eventsViewRes.data);
  const accountReview = new Map((eventsView?.accounts ?? []).map((a) => [a.payout_account_id, a]));
  const owes = parseOpenDocuments(owesRes.data);
  const requests = parseClientRepaymentRequests(requestsRes.data)?.rows ?? [];
  const identity = identityRes.data as unknown as BillingIdentity | null;
  const gaps = (gapsRes.data ?? []) as string[];
  const readiness = (readinessRes.data ?? []) as { portfolio_id: string; portfolio_name: string; blockers: string[] }[];
  const payouts = (payoutRes.data ?? []) as Payout[];
  const docs = docsRes.data ?? [];
  const mandates = (mandatesRes.data ?? []) as unknown as {
    id: string;
    reference: string;
    signed_on: string;
    insurance_clause_ref: string | null;
    mandate_terms: Terms[];
  }[];
  const claimLabels = Object.fromEntries((claimTypesRes.data ?? []).map((c) => [c.code, c.label_fr]));
  const today = parisToday();
  const firstStart = earliestTermsStart(); // review M2c-2: a new version starts tomorrow at the earliest, never today
  const ribs = docs.filter((d) => d.kind === "payout_rib");
  const mandateDocs = docs.filter((d) => d.kind === "mandate_document");
  const evidence = docs.filter((d) => d.kind === "client_status_evidence");
  const authority = docs.filter((d) => d.kind === "payout_authority_evidence");
  const courtAccounts = payouts.filter((p) => p.kind === "court_appointed");
  const docName = new Map(docs.map((d) => [d.id, d.file_name ?? DOCUMENT_KIND[d.kind]]));
  const policies = (policiesRes.data ?? []) as unknown as ClaimPolicy[];
  const creditorTerms = (creditorRes.data ?? []) as unknown as CreditorTerms[];
  const componentLabels = new Map((componentsRes.data ?? []).map((c) => [c.code, c.label_fr]));

  return (
    <WidePage title={client.legal_name} back={{ href: "/backoffice/clients", label: "Clients" }}>
      <Section title="Prêt pour la confirmation des portefeuilles" testId="client-readiness">
        {readiness.length === 0 ? (
          <p className="text-sm text-zinc-600 dark:text-zinc-400">Aucun portefeuille pour ce client.</p>
        ) : (
          <ul className="flex flex-col gap-3">
            {readiness.map((r) => (
              <li key={r.portfolio_id} className="flex flex-col gap-1" data-testid="portfolio-readiness">
                <span className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{r.portfolio_name}</span>
                  {r.blockers.length === 0 ? <Badge tone="ok">Prêt</Badge> : <Badge tone="action">À compléter</Badge>}
                </span>
                {r.blockers.length > 0 ? (
                  <ul className="list-disc pl-5 text-sm text-zinc-700 dark:text-zinc-300">
                    {r.blockers.map((b) => (
                      <li key={b}>
                        {readinessText(b)}
                        {isMoney && EVENT_BLOCKERS.includes(readinessReason(b).code) ? (
                          <>
                            {" · "}
                            <a href="#evenements" className="underline underline-offset-4">
                              voir les événements
                            </a>
                          </>
                        ) : null}
                      </li>
                    ))}
                  </ul>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </Section>

      <Section title="Identité de facturation" testId="client-identity">
        {identity ? (
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
            <dt className="text-zinc-600 dark:text-zinc-400">SIREN</dt>
            <dd className="font-mono">{client.siren ?? "—"}</dd>
            <dt className="text-zinc-600 dark:text-zinc-400">Siège</dt>
            <dd>{addressText(identity.registered_office)}</dd>
            {identity.billing_address ? (
              <>
                <dt className="text-zinc-600 dark:text-zinc-400">Facturation</dt>
                <dd>{addressText(identity.billing_address)}</dd>
              </>
            ) : null}
            <dt className="text-zinc-600 dark:text-zinc-400">Factures PDF</dt>
            <dd>{identity.invoice_acceptance_ref ?? "non acceptées : envoi postal"}</dd>
          </dl>
        ) : null}
        {gaps.length > 0 ? (
          <div className="mt-2">
            <InfoNote>
              <span data-testid="client-identity-gaps">À compléter : {gaps.map((g) => GAP_LABEL[g] ?? g).join(", ")}.</span>
            </InfoNote>
          </div>
        ) : (
          <div className="mt-2">
            <Badge tone="ok">Complète</Badge>
          </div>
        )}
        {isAdmin ? (
          <details className="mt-3 rounded-md border border-zinc-200 p-3 dark:border-zinc-800" open={!identity}>
            <summary className="cursor-pointer text-sm font-medium">Modifier l&apos;identité</summary>
            <ActionForm
              action={saveBillingIdentity}
              submitLabel="Enregistrer l'identité"
              pendingLabel="Enregistrement…"
              buttonClassName={buttonClass}
              className="mt-3 flex max-w-2xl flex-col gap-4"
              testId="client-identity-form"
            >
              <input type="hidden" name="organization_id" value={id} readOnly />
              <input type="hidden" name="idempotency_key" value={randomUUID()} readOnly />
              <IdentityFields kind="client" legalName={client.legal_name} siren={client.siren} identity={identity} />
            </ActionForm>
          </details>
        ) : null}
      </Section>

      {owes ? (
        <ClientOwes
          docs={owes}
          servicerId={client.servicer_organization_id}
          clientName={client.legal_name}
          refunded={query.remboursement === "1"}
          requests={requests}
          requested={typeof query.demande === "string" ? query.demande : null}
          withdrawn={typeof query.retrait === "string" ? query.retrait : null}
          stillRequested={stillRequestedParam(query.reste)}
          withdrawnAdvances={withdrawnAdvancesParam(query.avances)}
        />
      ) : null}

      {isMoney ? (
        <Section title="Documents du client" testId="client-documents">
          {docs.length === 0 ? (
            <p className="text-sm text-zinc-600 dark:text-zinc-400">Aucun document joint.</p>
          ) : (
            <ul className="mb-3 flex flex-col gap-1 text-sm">
              {docs.map((d) => (
                <li key={d.id} data-testid="client-document">
                  {DOCUMENT_KIND[d.kind] ?? d.kind} ·{" "}
                  <a href={`/backoffice/documents/${d.id}`} className="underline underline-offset-4">
                    {d.file_name ?? "fichier"}
                  </a>{" "}
                  · {frenchDateTime(d.created_at)}
                </li>
              ))}
            </ul>
          )}
          <details className="rounded-md border border-zinc-200 p-3 dark:border-zinc-800">
            <summary className="cursor-pointer text-sm font-medium">Joindre un document</summary>
            <div className="mt-3">
              <ClientDocumentUpload servicerId={client.servicer_organization_id} clientId={id} />
            </div>
          </details>
        </Section>
      ) : null}

      {isMoney ? (
        <Section title="Compte de reversement" testId="payout-accounts">
          <p className="mb-3 text-sm text-zinc-600 dark:text-zinc-400">
            L&apos;IBAN figure sur le RIB du client. Une seconde personne le confirme en saisissant l&apos;IBAN lu sur le RIB :
            l&apos;administrateur du client dans son espace, ou un autre administrateur du cabinet. Le premier virement vers un
            nouvel IBAN est signalé.
          </p>
          {payouts.length === 0 ? (
            <p className="text-sm text-zinc-600 dark:text-zinc-400">Aucun IBAN de reversement.</p>
          ) : (
            <ul className="mb-3 flex flex-col divide-y divide-zinc-200 dark:divide-zinc-800">
              {payouts.map((p) => (
                <li key={p.id} className="flex flex-col gap-2 py-3" data-testid="payout-account">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono" data-testid="payout-iban">
                      {p.iban_masked}
                    </span>
                    <span className="flex flex-wrap gap-2">
                      <Badge tone={p.status === "active" ? "ok" : p.status === "proposed" ? "action" : "neutral"} testId="payout-status">
                        {PAYOUT_STATUS[p.status] ?? p.status}
                      </Badge>
                      {p.status === "active" && !p.paid_before ? <Badge tone="action">Nouvel IBAN : premier virement à vérifier</Badge> : null}
                    </span>
                  </div>
                  {p.kind !== "client" ? (
                    <p className="text-sm font-medium" data-testid="payout-kind">
                      {PAYOUT_KIND[p.kind] ?? p.kind}
                    </p>
                  ) : null}
                  {accountReview.get(p.id) ? (
                    // M2c-7d-1 (plan §6.2.7, [check 1] gap 10): the holder's name beside the client's, as the payout file
                    // writes them, the explanation and the document that proves who may receive — for the second admin
                    <p className="text-sm" data-testid="payout-names">
                      Titulaire du RIB : {p.holder_name} · Nom du client : {accountReview.get(p.id)!.client_name} —{" "}
                      {accountReview.get(p.id)!.names_match ? "même nom" : "noms différents"}
                      {accountReview.get(p.id)!.holder_attestation
                        ? ` · Explication : ${accountReview.get(p.id)!.holder_attestation}`
                        : ""}
                      {accountReview.get(p.id)!.authority_document_id ? (
                        <>
                          {" · "}
                          <a
                            href={`/backoffice/documents/${accountReview.get(p.id)!.authority_document_id}`}
                            className="underline underline-offset-4"
                          >
                            Pièce désignant qui peut recevoir
                          </a>
                        </>
                      ) : null}
                    </p>
                  ) : null}
                  <p className="text-sm text-zinc-600 dark:text-zinc-400">
                    {p.holder_name} · {p.currency}
                    {p.kind === "court_appointed" ? " · mandataire de justice" : ""} · proposé par {p.proposed_by_name ?? "—"} le{" "}
                    {frenchDateTime(p.proposed_at)}
                    {p.confirmed_at
                      ? ` · confirmé ${CONFIRMED_VIA[p.confirmed_via ?? ""] ?? ""} (${p.confirmed_by_name ?? "—"}) le ${frenchDateTime(p.confirmed_at)}`
                      : ""}
                    {p.closed_reason ? ` · ${p.closed_reason}` : ""} ·{" "}
                    <a href={`/backoffice/documents/${p.evidence_document_id}`} className="underline underline-offset-4">
                      RIB
                    </a>
                  </p>
                  {p.status === "proposed" && isAdmin && !p.proposed_by_me ? (
                    <details className="rounded-md border border-zinc-200 p-3 dark:border-zinc-800">
                      <summary className="cursor-pointer text-sm font-medium">Confirmer (second administrateur)</summary>
                      <ActionForm
                        action={confirmPayoutAccount}
                        submitLabel="Confirmer l'IBAN"
                        pendingLabel="Confirmation…"
                        buttonClassName={buttonClass}
                        className="mt-3 flex flex-col gap-2"
                        testId="confirm-payout-form"
                      >
                        <input type="hidden" name="payout_account_id" value={p.id} readOnly />
                        <input type="hidden" name="client_organization_id" value={id} readOnly />
                        <input type="hidden" name="idempotency_key" value={randomUUID()} readOnly />
                        <label className="flex flex-col gap-1 text-sm">
                          IBAN lu sur le RIB
                          <input name="iban_typed" required autoComplete="off" spellCheck={false} className={`${inputClass} font-mono`} />
                        </label>
                      </ActionForm>
                    </details>
                  ) : null}
                  {p.status === "proposed" ? (
                    <details className="rounded-md border border-zinc-200 p-3 dark:border-zinc-800">
                      <summary className="cursor-pointer text-sm font-medium">Refuser</summary>
                      <ActionForm
                        action={rejectPayoutAccount}
                        submitLabel="Refuser la proposition"
                        pendingLabel="Enregistrement…"
                        buttonClassName={dangerButtonClass}
                        className="mt-3 flex flex-col gap-2"
                      >
                        <input type="hidden" name="payout_account_id" value={p.id} readOnly />
                        <input type="hidden" name="client_organization_id" value={id} readOnly />
                        <input type="hidden" name="idempotency_key" value={randomUUID()} readOnly />
                        <label className="flex flex-col gap-1 text-sm">
                          Motif
                          <input name="reason" required maxLength={2000} className={inputClass} />
                        </label>
                      </ActionForm>
                    </details>
                  ) : null}
                  {(p.status === "active" || p.status === "returned") && isAdmin ? (
                    <details className="rounded-md border border-zinc-200 p-3 dark:border-zinc-800">
                      <summary className="cursor-pointer text-sm font-medium">Retirer ce compte</summary>
                      <ActionForm
                        action={retirePayoutAccount}
                        submitLabel="Retirer"
                        pendingLabel="Enregistrement…"
                        buttonClassName={dangerButtonClass}
                        className="mt-3 flex flex-col gap-2"
                      >
                        <input type="hidden" name="payout_account_id" value={p.id} readOnly />
                        <input type="hidden" name="client_organization_id" value={id} readOnly />
                        <input type="hidden" name="idempotency_key" value={randomUUID()} readOnly />
                        <p className="text-sm text-zinc-600 dark:text-zinc-400">Les reversements attendront un nouvel IBAN confirmé.</p>
                        <label className="flex flex-col gap-1 text-sm">
                          Motif
                          <input name="reason" required maxLength={2000} className={inputClass} />
                        </label>
                      </ActionForm>
                    </details>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
          <details className="rounded-md border border-zinc-200 p-3 dark:border-zinc-800">
            <summary className="cursor-pointer text-sm font-medium">Proposer un IBAN de reversement</summary>
            {ribs.length === 0 ? (
              <p className="mt-2 text-sm text-zinc-600 dark:text-zinc-400">Joignez d&apos;abord le RIB du client (« Documents du client »).</p>
            ) : (
              <ActionForm
                action={proposePayoutAccount}
                submitLabel="Proposer l'IBAN"
                pendingLabel="Enregistrement…"
                buttonClassName={buttonClass}
                className="mt-3 flex max-w-xl flex-col gap-3"
                resetOnSuccess
                testId="propose-payout-form"
              >
                <input type="hidden" name="client_organization_id" value={id} readOnly />
                <input type="hidden" name="idempotency_key" value={randomUUID()} readOnly />
                <label className="flex flex-col gap-1 text-sm">
                  RIB
                  <select name="evidence_document_id" className={inputClass}>
                    {ribs.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.file_name ?? "RIB"} · {frenchDateTime(d.created_at)}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="flex flex-col gap-1 text-sm">
                  IBAN (tel qu&apos;il figure sur le RIB)
                  <input name="iban" required autoComplete="off" spellCheck={false} className={`${inputClass} font-mono`} />
                </label>
                <div className="grid gap-3 sm:grid-cols-2">
                  <label className="flex flex-col gap-1 text-sm">
                    Titulaire (tel qu&apos;il figure sur le RIB)
                    <input name="holder_name" required maxLength={70} className={inputClass} />
                  </label>
                  <label className="flex flex-col gap-1 text-sm">
                    BIC (facultatif)
                    <input name="bic" maxLength={11} autoComplete="off" className={`${inputClass} font-mono`} />
                  </label>
                </div>
                <label className="flex flex-col gap-1 text-sm">
                  Compte de
                  <select name="kind" defaultValue="client" className={inputClass}>
                    {Object.entries(PAYOUT_KIND).map(([k, label]) => (
                      <option key={k} value={k}>
                        {label}
                      </option>
                    ))}
                  </select>
                </label>
                {/* M2c-7d-1 (plan §6.2.7): after an event, the document that proves who may receive, and why the RIB's
                    holder is not written as the client's name (a protected adult's account is in the client's name) */}
                <label className="flex flex-col gap-1 text-sm">
                  Pièce désignant qui peut recevoir
                  <select name="authority_document_id" defaultValue="" className={inputClass}>
                    <option value="">— (compte du client)</option>
                    {authority.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.file_name ?? "pièce"} · {frenchDateTime(d.created_at)}
                      </option>
                    ))}
                  </select>
                </label>
                <p className="text-sm text-zinc-600 dark:text-zinc-400">
                  Nom du client : {client.legal_name}. Un compte de majeur protégé est à son nom (art. 427 C. civ.) : si le
                  RIB l&apos;écrit autrement, expliquez pourquoi.
                </p>
                <label className="flex flex-col gap-1 text-sm">
                  Explication (facultative, 500 caractères au plus)
                  <textarea name="holder_attestation" maxLength={500} rows={2} className={inputClass} />
                </label>
                <input type="hidden" name="currency" value="EUR" readOnly />
              </ActionForm>
            )}
          </details>
        </Section>
      ) : null}

      <Section title="Mandats et conditions financières" testId="mandates">
        {mandates.length === 0 ? (
          <p className="text-sm text-zinc-600 dark:text-zinc-400">Aucun mandat.</p>
        ) : (
          mandates.map((m) => {
            const versions = [...m.mandate_terms].sort((a, b) => a.valid_from.localeCompare(b.valid_from));
            const latest = versions[versions.length - 1];
            return (
              <article key={m.id} className="mb-4 flex flex-col gap-3" data-testid="mandate">
                <header>
                  <p className="font-medium">
                    {m.reference} · signé le {frenchDate(m.signed_on)}
                  </p>
                  <p className="text-sm text-zinc-600 dark:text-zinc-400" data-testid="insurance-clause">
                    Garantie (R124-3 2°) : {m.insurance_clause_ref ?? "clause non renseignée"}
                  </p>
                </header>
                {isAdmin ? (
                  <details className="rounded-md border border-zinc-200 p-3 dark:border-zinc-800">
                    <summary className="cursor-pointer text-sm font-medium">Clause de garantie</summary>
                    <ActionForm
                      action={setInsuranceClause}
                      submitLabel="Enregistrer la clause"
                      pendingLabel="Enregistrement…"
                      buttonClassName={buttonClass}
                      className="mt-3 flex flex-col gap-2"
                    >
                      <input type="hidden" name="mandate_id" value={m.id} readOnly />
                      <input type="hidden" name="client_organization_id" value={id} readOnly />
                      <input type="hidden" name="idempotency_key" value={randomUUID()} readOnly />
                      <input type="hidden" name="expected" value={m.insurance_clause_ref ?? ""} readOnly />
                      <label className="flex flex-col gap-1 text-sm">
                        Référence de la clause
                        <input name="clause_ref" required maxLength={200} defaultValue={m.insurance_clause_ref ?? ""} className={inputClass} />
                      </label>
                    </ActionForm>
                  </details>
                ) : null}
                <ol className="flex flex-col gap-3">
                  {versions.map((v) => (
                    <li key={v.id} className="rounded-md bg-zinc-50 p-3 text-sm dark:bg-zinc-900" data-testid="terms-version">
                      <p className="font-medium">
                        Du {frenchDate(v.valid_from)}
                        {v.valid_to ? ` au ${frenchDate(v.valid_to)} (exclu)` : ""}
                        {v.valid_from > today ? " · à venir" : !v.valid_to || v.valid_to > today ? " · en vigueur" : " · terminée"}
                      </p>
                      <p className="text-zinc-600 dark:text-zinc-400">
                        Rémunération (R124-3 3°) : {v.commission_clause_ref ?? "clause non renseignée"} · Reversements (R124-3
                        4°) : {v.remittance_clause_ref ?? "clause non renseignée"}
                        {v.document_id ? (
                          <>
                            {" · "}
                            <a href={`/backoffice/documents/${v.document_id}`} className="underline underline-offset-4">
                              {docName.get(v.document_id) ?? "mandat signé"}
                            </a>
                          </>
                        ) : (
                          " · mandat signé non joint"
                        )}
                      </p>
                      <ul className="mt-2 list-disc pl-5" data-testid="schedule-words">
                        {scheduleInWords(v.commission_schedule, claimLabels).map((l) => (
                          <li key={l}>{l}</li>
                        ))}
                        {termsInWords(v.remittance_terms, v.remittance_max_days).map((l) => (
                          <li key={l}>{l}</li>
                        ))}
                        {!v.commission_schedule ? <li>Barème non renseigné</li> : null}
                        {!v.remittance_terms ? <li>Conditions de reversement non renseignées</li> : null}
                      </ul>
                    </li>
                  ))}
                </ol>
                <MandateAccessories
                  mandateId={m.id}
                  clientId={id}
                  policies={policies}
                  labels={componentLabels}
                  mandateDocs={mandateDocs}
                  isAdmin={isAdmin}
                  today={today}
                  firstStart={firstStart}
                />
                {isAdmin ? (
                  <details className="rounded-md border border-zinc-200 p-3 dark:border-zinc-800">
                    <summary className="cursor-pointer text-sm font-medium">Nouvelles conditions financières</summary>
                    {mandateDocs.length === 0 ? (
                      <p className="mt-2 text-sm text-zinc-600 dark:text-zinc-400">
                        Joignez d&apos;abord le mandat signé ou l&apos;avenant (« Documents du client »).
                      </p>
                    ) : (
                      <ActionForm
                        action={setMandateTerms}
                        submitLabel="Enregistrer la version"
                        pendingLabel="Enregistrement…"
                        buttonClassName={buttonClass}
                        className="mt-3 flex max-w-2xl flex-col gap-3"
                        testId="terms-form"
                      >
                        <input type="hidden" name="mandate_id" value={m.id} readOnly />
                        <input type="hidden" name="client_organization_id" value={id} readOnly />
                        <input type="hidden" name="idempotency_key" value={randomUUID()} readOnly />
                        <input type="hidden" name="expected_latest_id" value={latest?.id ?? ""} readOnly />
                        <p className="text-sm text-zinc-600 dark:text-zinc-400">
                          Une version s&apos;applique aux encaissements à partir de sa date, jamais avant : la version en vigueur
                          prend fin ce jour-là. Elle commence au plus tôt demain, le {frenchDate(firstStart)} : les encaissements
                          d&apos;aujourd&apos;hui restent aux conditions en vigueur.
                        </p>
                        <div className="grid gap-3 sm:grid-cols-2">
                          <label className="flex flex-col gap-1 text-sm">
                            En vigueur à partir du
                            <input
                              type="date"
                              name="valid_from"
                              required
                              min={firstStart}
                              defaultValue={firstStart}
                              className={inputClass}
                            />
                          </label>
                          <label className="flex flex-col gap-1 text-sm">
                            Délai de reversement (jours, 30 au plus : engagement du cabinet)
                            <input
                              name="remittance_max_days"
                              inputMode="numeric"
                              defaultValue={latest?.remittance_max_days ?? 30}
                              className={inputClass}
                            />
                          </label>
                          <label className="flex flex-col gap-1 text-sm">
                            Clause de rémunération
                            <input
                              name="commission_clause_ref"
                              required
                              maxLength={200}
                              defaultValue={latest?.commission_clause_ref ?? ""}
                              placeholder="art. 6 — Rémunération"
                              className={inputClass}
                            />
                          </label>
                          <label className="flex flex-col gap-1 text-sm">
                            Clause de reversement
                            <input
                              name="remittance_clause_ref"
                              required
                              maxLength={200}
                              defaultValue={latest?.remittance_clause_ref ?? ""}
                              placeholder="art. 7 — Reversements"
                              className={inputClass}
                            />
                          </label>
                          <label className="flex flex-col gap-1 text-sm">
                            Fréquence
                            <select
                              name="frequency"
                              defaultValue={(latest?.remittance_terms as { frequency?: string } | null)?.frequency ?? "twice_monthly"}
                              className={inputClass}
                            >
                              <option value="twice_monthly">Deux fois par mois (1er et 16)</option>
                              <option value="weekly">Chaque semaine</option>
                            </select>
                          </label>
                          <label className="flex flex-col gap-1 text-sm">
                            Jour (hebdomadaire)
                            <select
                              name="weekday"
                              defaultValue={String((latest?.remittance_terms as { weekday?: number } | null)?.weekday ?? 2)}
                              className={inputClass}
                            >
                              <option value="1">Lundi</option>
                              <option value="2">Mardi</option>
                              <option value="3">Mercredi</option>
                              <option value="4">Jeudi</option>
                              <option value="5">Vendredi</option>
                            </select>
                          </label>
                          <label className="flex flex-col gap-1 text-sm">
                            Clause de compensation (vide : aucune)
                            <input
                              name="netting_clause"
                              maxLength={200}
                              defaultValue={
                                (latest?.remittance_terms as { netting?: { clause_ref?: string } | null } | null)?.netting?.clause_ref ?? ""
                              }
                              className={inputClass}
                            />
                          </label>
                          <label className="flex flex-col gap-1 text-sm">
                            Clause de reprise des avances (vide : aucune)
                            <input
                              name="clawback_clause"
                              maxLength={200}
                              defaultValue={
                                (latest?.remittance_terms as { clawback?: { clause_ref?: string } | null } | null)?.clawback?.clause_ref ??
                                ""
                              }
                              className={inputClass}
                            />
                          </label>
                          <label className="flex flex-col gap-1 text-sm">
                            Paiement des factures dues (jours, 45 au plus)
                            <input
                              name="invoice_payment_days"
                              inputMode="numeric"
                              defaultValue={
                                (latest?.remittance_terms as { invoice_payment_days?: number } | null)?.invoice_payment_days ?? 30
                              }
                              className={inputClass}
                            />
                          </label>
                          <label className="flex flex-col gap-1 text-sm">
                            Mandat signé ou avenant
                            <select name="document_id" defaultValue={latest?.document_id ?? mandateDocs[0]?.id} className={inputClass}>
                              {mandateDocs.map((d) => (
                                <option key={d.id} value={d.id}>
                                  {d.file_name ?? "mandat"} · {frenchDateTime(d.created_at)}
                                </option>
                              ))}
                            </select>
                          </label>
                        </div>
                        <label className="flex flex-col gap-1 text-sm">
                          Barème de commission (commission-1, JSON : taux en texte, montants en centimes)
                          <textarea
                            name="commission_schedule"
                            rows={14}
                            spellCheck={false}
                            defaultValue={JSON.stringify(latest?.commission_schedule ?? SCHEDULE_TEMPLATE, null, 2)}
                            className={`${inputClass} font-mono text-xs`}
                          />
                        </label>
                      </ActionForm>
                    )}
                  </details>
                ) : null}
              </article>
            );
          })
        )}
        <CreditorTermsBlock clientId={id} terms={creditorTerms} mandateDocs={mandateDocs} isAdmin={isAdmin} />
        {/* M2c-7d-2 (plan §6.4): what the runs set off once the client's events are read — the servicer's rule */}
        <div className="mt-3" data-testid="set-off-rule">
          <InfoNote>
            Compensations et reprises d&apos;avances par les reversements (règle du cabinet) : rien n&apos;est compensé
            après une fin de mandat (décès, tutelle, révocation ou renonciation),
            ni en liquidation, ni pendant une saisie entre les mains du cabinet ; en procédure collective, une facture
            née avant le jugement (au premier encaissement qu&apos;elle facture) n&apos;est pas compensée, et aucune
            avance n&apos;est reprise ni demandée : elles sont à déclarer. Les avoirs s&apos;imputent toujours sur leurs
            factures. Si la situation change après la validation d&apos;un reversement, son virement n&apos;entre dans
            aucun fichier (annulez-le et préparez-en un nouveau), ou, déjà téléchargé, la compensation est retenue à
            son débit et rendue au client par le reversement suivant. Questions ouvertes : OQ-41, OQ-91, OQ-92.
          </InfoNote>
        </div>
      </Section>

      {isMoney && eventsView ? (
        <ClientEventsSection
          clientId={id}
          view={eventsView}
          evidence={evidence}
          authority={authority}
          courtAccounts={courtAccounts}
          declarable={declarableDocuments(owes)}
          isAdmin={isAdmin}
          today={today}
        />
      ) : null}

      <p className="text-sm">
        <Link href="/backoffice/parametres/facturation" className="underline underline-offset-4">
          Identité de facturation du cabinet
        </Link>
      </p>
    </WidePage>
  );
}
