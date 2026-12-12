import { randomUUID } from "node:crypto";
import { ActionForm } from "@/components/action-form";
import { buttonClass, inputClass } from "@/components/ui";
import {
  BEFORE_START_LABEL,
  ENGINE_COMPONENTS,
  type ClaimPolicy,
  type CreditorTerms,
  beforeStartByKind,
  creditorTermsInWords,
  currentCreditorTerms,
  mandateVersions,
  policyInWords,
  policyState,
} from "@/lib/calc/accessories";
import { frenchDate } from "@/lib/payments/bank-accounts";
import { recordCreditorTerms, setClaimPolicy } from "../../actions";

type Doc = { id: string; file_name: string | null };

/**
 * M3a-3 (design §13, D3): « Accessoires réclamés » of one mandate (R124-3 1° « […] avec l'indication distincte des
 * différents éléments de la ou des créances à recouvrer […] »). What the mandate claims, in words, and for an admin a form with one
 * explicit choice per component — « Réclamé » or « Non réclamé », none pre-selected — the treatment before our cut-off,
 * the mandate's clause and document, from tomorrow at the earliest (a choice never re-allocates earlier payments).
 */
export function MandateAccessories({
  mandateId,
  clientId,
  policies,
  labels,
  mandateDocs,
  isAdmin,
  today,
  firstStart,
}: {
  mandateId: string;
  clientId: string;
  policies: ClaimPolicy[];
  labels: Map<string, string>;
  mandateDocs: Doc[];
  isAdmin: boolean;
  today: string;
  firstStart: string;
}) {
  const versions = mandateVersions(policies, mandateId);
  const { current, upcoming } = policyState(versions, today);
  return (
    <section className="flex flex-col gap-2 rounded-md border border-zinc-200 p-3 text-sm dark:border-zinc-800" data-testid="mandate-accessories">
      <h3 className="font-medium">Accessoires réclamés</h3>
      {current ? (
        <ul className="list-disc pl-5" data-testid="accessories-current">
          {policyInWords(current, labels).map((l) => (
            <li key={l}>{l}</li>
          ))}
        </ul>
      ) : (
        <p className="text-zinc-600 dark:text-zinc-400" data-testid="accessories-current">
          Aucun choix en vigueur : seuls le principal et les montants déclarés par le cédant sont réclamés.
        </p>
      )}
      {upcoming.map((next) => (
        <div data-testid="accessories-next" key={`${next.version}-${next.effective_from}`}>
          <p className="font-medium">À partir du {frenchDate(next.effective_from)} :</p>
          <ul className="list-disc pl-5">
            {policyInWords(next, labels).map((l) => (
              <li key={l}>{l}</li>
            ))}
          </ul>
        </div>
      ))}
      {isAdmin ? (
        <details className="rounded-md border border-zinc-200 p-3 dark:border-zinc-800">
          <summary className="cursor-pointer font-medium">Choisir les accessoires réclamés</summary>
          {mandateDocs.length === 0 ? (
            <p className="mt-2 text-zinc-600 dark:text-zinc-400">
              Joignez d&apos;abord le mandat signé ou l&apos;avenant (« Documents du client »).
            </p>
          ) : (
            <ActionForm
              action={setClaimPolicy}
              submitLabel="Enregistrer les accessoires"
              pendingLabel="Enregistrement…"
              buttonClassName={buttonClass}
              className="mt-3 flex max-w-2xl flex-col gap-3"
              testId="accessories-form"
            >
              <input type="hidden" name="mandate_id" value={mandateId} readOnly />
              <input type="hidden" name="client_organization_id" value={clientId} readOnly />
              <input type="hidden" name="idempotency_key" value={randomUUID()} readOnly />
              <input type="hidden" name="expected_version" value={versions[0]?.version ?? ""} readOnly />
              <p className="text-zinc-600 dark:text-zinc-400">
                Un choix par accessoire, rien n&apos;est coché d&apos;avance : seuls ceux que le mandat prévoit sont réclamés
                (CPCE R124-3 1°). Le calcul ne retient ensuite que ceux que la loi permet pour chaque créance.
              </p>
              <fieldset className="flex flex-col gap-2">
                <legend className="font-medium">Accessoires</legend>
                {ENGINE_COMPONENTS.map((c) => (
                  <div key={c} className="flex flex-wrap items-center justify-between gap-2" data-testid={`accessory-${c}`}>
                    <span>{labels.get(c) ?? c}</span>
                    <span className="flex gap-4">
                      <label className="flex items-center gap-1">
                        <input type="radio" name={`component_${c}`} value="claimed" required /> Réclamé
                      </label>
                      <label className="flex items-center gap-1">
                        <input type="radio" name={`component_${c}`} value="not_claimed" required /> Non réclamé
                      </label>
                    </span>
                  </div>
                ))}
              </fieldset>
              <label className="flex flex-col gap-1">
                {BEFORE_START_LABEL}
                <select
                  name="pre_cutoff"
                  aria-describedby={`pre-cutoff-help-${mandateId}`}
                  defaultValue="from_servicing_start"
                  className={inputClass}
                >
                  <option value="from_servicing_start">Non : seuls les montants déclarés par le cédant</option>
                  <option value="from_legal_start">Oui : les accessoires réclamés que le barème du dossier calcule</option>
                </select>
              </label>
              <p id={`pre-cutoff-help-${mandateId}`} className="text-zinc-600 dark:text-zinc-400">
                {`Avec « Oui », s'ils sont réclamés : ${beforeStartByKind(ENGINE_COMPONENTS, labels)}`}
              </p>
              <div className="grid gap-3 sm:grid-cols-2">
                <label className="flex flex-col gap-1">
                  Clause du mandat
                  <input name="clause_ref" required maxLength={200} placeholder="art. 4.2 — Accessoires" className={inputClass} />
                </label>
                <label className="flex flex-col gap-1">
                  À partir du
                  <input type="date" name="effective_from" required min={firstStart} defaultValue={firstStart} className={inputClass} />
                </label>
                <label className="flex flex-col gap-1 sm:col-span-2">
                  Mandat signé ou avenant
                  <select name="document_id" defaultValue={mandateDocs[0]?.id} className={inputClass}>
                    {mandateDocs.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.file_name ?? "mandat"}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
            </ActionForm>
          )}
        </details>
      ) : null}
    </section>
  );
}

/**
 * M3a-3 (design §2.2 #5, §13, D4): « Taux des pénalités (CGV) » of the client, by the invoices' issue date — the CGV rate
 * as written, « pas de clause » (the statutory rate: ECB + 10 points) or « inconnue » (the lower of 3 × the legal rate and
 * ECB + 10) — never re-rating an earlier invoice; an admin records a version or corrects one, with the CGV.
 */
export function CreditorTermsBlock({
  clientId,
  terms,
  mandateDocs,
  isAdmin,
}: {
  clientId: string;
  terms: CreditorTerms[];
  mandateDocs: Doc[];
  isAdmin: boolean;
}) {
  const current = currentCreditorTerms(terms);
  return (
    <section className="mt-3 flex flex-col gap-2 rounded-md border border-zinc-200 p-3 text-sm dark:border-zinc-800" data-testid="creditor-terms">
      <h3 className="font-medium">Taux des pénalités (CGV)</h3>
      {current.length === 0 ? (
        <p className="text-zinc-600 dark:text-zinc-400">
          Aucune clause enregistrée : les pénalités des factures professionnelles ne sont pas calculées tant qu&apos;elle ne
          l&apos;est pas.
        </p>
      ) : (
        <ul className="list-disc pl-5" data-testid="creditor-terms-current">
          {current.map((t) => (
            <li key={t.id}>{creditorTermsInWords(t)}</li>
          ))}
        </ul>
      )}
      {isAdmin ? (
        <details className="rounded-md border border-zinc-200 p-3 dark:border-zinc-800">
          <summary className="cursor-pointer font-medium">Enregistrer la clause des CGV</summary>
          <ActionForm
            action={recordCreditorTerms}
            submitLabel="Enregistrer la clause"
            pendingLabel="Enregistrement…"
            buttonClassName={buttonClass}
            className="mt-3 flex max-w-2xl flex-col gap-3"
            testId="creditor-terms-form"
          >
            <input type="hidden" name="client_organization_id" value={clientId} readOnly />
            <input type="hidden" name="idempotency_key" value={randomUUID()} readOnly />
            <fieldset className="flex flex-col gap-1">
              <legend className="font-medium">Clause de pénalités</legend>
              <label className="flex items-center gap-2">
                <input type="radio" name="penalty_clause" value="cgv_rate" required /> Taux des CGV
              </label>
              <label className="flex items-center gap-2">
                <input type="radio" name="penalty_clause" value="legal_rate_multiple" required /> Multiple du taux légal (CGV)
              </label>
              <label className="flex items-center gap-2">
                <input type="radio" name="penalty_clause" value="no_clause" required /> Pas de clause dans les CGV
              </label>
              <label className="flex items-center gap-2">
                <input type="radio" name="penalty_clause" value="unknown" required /> Clause inconnue
              </label>
            </fieldset>
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="flex flex-col gap-1">
                Taux des CGV (% par an, tel qu&apos;écrit)
                <input name="cgv_rate" inputMode="decimal" placeholder="10,00" className={inputClass} />
              </label>
              <label className="flex flex-col gap-1">
                Multiple du taux d&apos;intérêt légal (tel qu&apos;écrit, ex. « 3 fois »)
                <input name="cgv_legal_multiple" inputMode="decimal" placeholder="3" className={inputClass} />
              </label>
              <label className="flex flex-col gap-1">
                Pour les factures émises à partir du
                <input type="date" name="applies_from" className={inputClass} />
              </label>
              <label className="flex flex-col gap-1">
                Corriger une version
                <select name="supersedes_id" defaultValue="" className={inputClass}>
                  <option value="">Non, nouvelle date</option>
                  {current.map((t) => (
                    <option key={t.id} value={t.id}>
                      Version du {frenchDate(t.applies_to_invoices_issued_from)}
                    </option>
                  ))}
                </select>
              </label>
              <label className="flex flex-col gap-1">
                CGV (mandat ou avenant)
                <select name="document_id" defaultValue={mandateDocs[0]?.id ?? ""} className={inputClass}>
                  <option value="">Aucune pièce (clause inconnue)</option>
                  {mandateDocs.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.file_name ?? "mandat"}
                    </option>
                  ))}
                </select>
              </label>
              <label className="flex flex-col gap-1 sm:col-span-2">
                Motif
                <input name="reason" maxLength={2000} placeholder="CGV jointes au mandat" className={inputClass} />
              </label>
            </div>
            {current.map((t) => (
              <input key={t.id} type="hidden" name={`from_${t.id}`} value={t.applies_to_invoices_issued_from} readOnly />
            ))}
          </ActionForm>
        </details>
      ) : null}
    </section>
  );
}
