"use client";

import { useState } from "react";
import { ActionForm } from "@/components/action-form";
import { buttonClass, inlineButtonClass, inputClass } from "@/components/ui";
import { importSchedule, settleRefusedDirectPayment } from "./calc-actions";

type Doc = { id: string; file_name: string };

/**
 * M3b-3 (plan docs/design/m3b-3-plan.md §4): « Importer le tableau d'amortissement » of a loan — the contract's table,
 * or the one a recorded rescheduling put in place, typed or pasted, one instalment per line, and the document of the file
 * it comes from. The page showed `version` (the file's latest, null: none): a table imported meanwhile is refused (stale
 * page).
 */
export function ScheduleImport({
  accountId,
  itemId,
  version,
  documents,
  idempotencyKey,
}: {
  accountId: string;
  itemId: string;
  version: number | null;
  documents: Doc[];
  idempotencyKey: string;
}) {
  return (
    <ActionForm
      action={importSchedule}
      submitLabel="Importer le tableau"
      pendingLabel="Import…"
      buttonClassName={buttonClass}
      className="mt-2 flex max-w-2xl flex-col gap-2 text-sm"
      testId="schedule-import"
      resetOnSuccess
    >
      <input type="hidden" name="account_id" value={accountId} readOnly />
      <input type="hidden" name="claim_item_id" value={itemId} readOnly />
      <input type="hidden" name="idempotency_key" value={idempotencyKey} readOnly />
      <input type="hidden" name="expected_version" value={version ?? ""} readOnly />
      <p className="text-xs text-zinc-600 dark:text-zinc-400">
        Après un rééchelonnement, importez le tableau du dernier enregistré : un tableau importé est lu comme celui du dernier
        rééchelonnement, plan ou mesures de surendettement enregistré avant lui et daté avant sa première échéance. Si le calcul
        du dossier s&apos;arrête avant ce rééchelonnement ou le même jour, à un jugement par exemple, n&apos;importez pas son
        tableau : le calcul perdrait ce que le tableau précédent y compte.
      </p>
      <label className="flex flex-col gap-1">
        Capital emprunté, tel que le tableau du contrat le donne, ou capital dont part celui d&apos;un rééchelonnement (en euros)
        <input name="principal" required inputMode="decimal" className={inputClass} placeholder="50 000,00" data-testid="schedule-principal" />
      </label>
      <label className="flex flex-col gap-1">
        Lignes du tableau, de la première échéance à la dernière (une par ligne : n ; date ; capital ; intérêts ; assurance ;
        capital restant dû)
        <textarea
          name="lines"
          rows={6}
          required
          className={`${inputClass} font-mono text-xs`}
          placeholder="1 ; 10/07/2022 ; 750,35 ; 175,00 ; 0 ; 49 249,65"
        />
      </label>
      <label className="flex flex-col gap-1">
        Pièce du dossier (le tableau du contrat ou du rééchelonnement)
        <select name="evidence_document_id" defaultValue="" required className={inputClass}>
          <option value="">Choisir une pièce</option>
          {documents.map((d) => (
            <option key={d.id} value={d.id}>
              {d.file_name}
            </option>
          ))}
        </select>
      </label>
    </ActionForm>
  );
}

/** « Classer » a direct payment refused at booking (brief B3; founder question 23): money pending until ops classify it
 * — the client confirms it was not received, or it was recorded again and booked. */
export function SettleDirectPayment({
  accountId,
  directPaymentId,
  idempotencyKey,
  label,
}: {
  accountId: string;
  directPaymentId: string;
  idempotencyKey: string;
  label: string;
}) {
  const [open, setOpen] = useState(false);
  if (!open) {
    return (
      <button type="button" className={inlineButtonClass} onClick={() => setOpen(true)} aria-label={`Classer : ${label}`}>
        Classer
      </button>
    );
  }
  return (
    <ActionForm
      action={settleRefusedDirectPayment}
      submitLabel="Classer ce paiement"
      pendingLabel="Classement…"
      buttonClassName={inlineButtonClass}
      className="mt-2 flex flex-wrap items-end gap-2"
    >
      <input type="hidden" name="account_id" value={accountId} readOnly />
      <input type="hidden" name="direct_payment_id" value={directPaymentId} readOnly />
      <input type="hidden" name="idempotency_key" value={idempotencyKey} readOnly />
      <label className="flex flex-col gap-1">
        Motif (non reçu par le client, ou enregistré de nouveau)
        <input name="reason" maxLength={2000} required className={inputClass} />
      </label>
    </ActionForm>
  );
}
