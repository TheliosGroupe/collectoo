"use client";

import { useState } from "react";
import { ActionForm } from "@/components/action-form";
import { buttonClass, inlineButtonClass, inputClass } from "@/components/ui";
import {
  EVENT_KINDS,
  type FormPack,
  type NoticeChoice,
  eventDateLabel,
  eventEffect,
  eventKindLabel,
  evidenceLabel,
  isLoanPack,
  noticeChoices,
  noticeLabel,
} from "@/lib/calc/card";
import { recordAccountEvent, voidAccountEvent } from "./calc-actions";

type Doc = { id: string; file_name: string };

/**
 * « Ajouter un fait » (M3b-1, design §13): the kind, its legal date (named for the kind), the details the kind needs and a
 * document of the file; the effect on the calculation of the file's pack is said before sending (eventEffect), from every
 * detail the engine reads (a judge's delay with a reduced rate or payments on capital first: hors calcul; an
 * acknowledgement and a court claim from the pack's prescriptions, M3b-2). Saved, the
 * form empties (resetOnSuccess and its state): a second click never records the same fact twice.
 *
 * On a loan pack (M3b-3, brief B7): a notice records the delay it gave the debtor (0 to 365 days, needed for a
 * déchéance du terme); an acceleration names its « Mise en demeure préalable », required, chosen among the file's live
 * notices recorded with their document and dated on or before the acceleration (re-filtered when the date changes), or
 * « Aucune », which says the déchéance will not be counted.
 *
 * M3b-4 (OQ-113, OQ-115): on a consumer instalment loan a rescheduling is the one « conclu entre les intéressés », its
 * date the agreement's and its pièce the signed agreement (evidenceLabel); measures' date is the day they bind, never
 * the commission's recommendation (eventDateLabel, eventEffect) — the pack's words, never another pack's (review
 * round 1, UI-9).
 */
export function FactForm({
  accountId,
  lastEventId,
  documents,
  today,
  idempotencyKey,
  pack,
  notices = [],
}: {
  accountId: string;
  lastEventId: string | null;
  documents: Doc[];
  today: string;
  idempotencyKey: string;
  pack: FormPack | null;
  notices?: NoticeChoice[];
}) {
  const [kind, setKind] = useState("");
  const [day, setDay] = useState("");
  const [delayTo, setDelayTo] = useState("");
  const [reducedRate, setReducedRate] = useState(false);
  const [capitalFirst, setCapitalFirst] = useState(false);
  const [regularisation, setRegularisation] = useState("");
  const [notice, setNotice] = useState("");
  const loan = isLoanPack(pack?.code);
  const choices = noticeChoices(notices, day);
  const details: Record<string, unknown> =
    kind === "judicial_delay"
      ? { from: day, to: delayTo, reduced_rate: reducedRate, capital_first: capitalFirst }
      : kind === "formal_notice" && /^\d{1,3}$/.test(regularisation)
        ? { regularisation_days: Number(regularisation) }
        : kind === "acceleration" && notice && notice !== "none"
          ? { notice_event_id: notice }
          : {};
  const waitsForNotice = loan && kind === "acceleration" && notice === "";
  // the chosen notice's own checks (review round 1, UI-9): a notice without receipt or delay, or one whose delay is not
  // over by the date, is said before saving
  const chosen = kind === "acceleration" ? (notices.find((n) => n.id === notice) ?? null) : null;
  const effect = kind && day && !waitsForNotice ? eventEffect(kind, day, details, pack, chosen) : null;
  const changeDay = (value: string) => {
    setDay(value);
    // a notice dated after the new date is no longer a choice (B7): the select starts again from « Choisissez… »
    if (notice && notice !== "none" && !noticeChoices(notices, value).some((n) => n.id === notice)) setNotice("");
  };
  const clear = () => {
    setKind("");
    setDay("");
    setDelayTo("");
    setReducedRate(false);
    setCapitalFirst(false);
    setRegularisation("");
    setNotice("");
  };
  return (
    <ActionForm
      action={recordAccountEvent}
      submitLabel="Enregistrer le fait"
      pendingLabel="Enregistrement…"
      buttonClassName={buttonClass}
      className="mt-3 flex max-w-2xl flex-col gap-3 text-sm"
      testId="fact-form"
      resetOnSuccess
      onDone={clear}
    >
      <input type="hidden" name="account_id" value={accountId} readOnly />
      <input type="hidden" name="idempotency_key" value={idempotencyKey} readOnly />
      <input type="hidden" name="expected_last_event_id" value={lastEventId ?? ""} readOnly />
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="flex flex-col gap-1">
          Fait
          <select name="kind" value={kind} onChange={(e) => setKind(e.target.value)} required className={inputClass}>
            <option value="">Choisir</option>
            {EVENT_KINDS.map((k) => (
              <option key={k} value={k}>
                {eventKindLabel(k)}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1">
          {kind ? eventDateLabel(kind, pack) : "Date retenue"}
          <input type="date" name="event_date" max={today} value={day} onChange={(e) => changeDay(e.target.value)} required className={inputClass} />
        </label>
        {kind === "formal_notice" ? (
          <>
            <label className="flex flex-col gap-1">
              Date d&apos;envoi (facultatif)
              <input type="date" name="sent_on" max={today} className={inputClass} />
            </label>
            <label className="flex flex-col gap-1">
              Mode d&apos;envoi
              <select name="method" defaultValue="lrar" className={inputClass}>
                <option value="lrar">Lettre recommandée avec AR</option>
                <option value="lre">Lettre recommandée électronique</option>
                <option value="bailiff">Commissaire de justice</option>
                <option value="letter">Lettre simple</option>
                <option value="hand">Remise en main propre</option>
                <option value="unknown">Inconnu</option>
              </select>
            </label>
            {loan ? (
              <label className="flex flex-col gap-1">
                Délai de régularisation laissé (jours), nécessaire pour une déchéance du terme
                <input
                  type="number"
                  name="regularisation_days"
                  min={0}
                  max={365}
                  step={1}
                  inputMode="numeric"
                  value={regularisation}
                  onChange={(e) => setRegularisation(e.target.value)}
                  className={inputClass}
                  data-testid="fact-regularisation-days"
                />
              </label>
            ) : null}
          </>
        ) : null}
        {kind === "acceleration" && loan ? (
          <label className="flex flex-col gap-1 sm:col-span-2">
            Mise en demeure préalable
            <select
              name="notice_event_id"
              value={notice}
              onChange={(e) => setNotice(e.target.value)}
              required
              className={inputClass}
              data-testid="fact-notice"
            >
              <option value="">Choisissez…</option>
              {choices.map((n) => (
                <option key={n.id} value={n.id}>
                  {noticeLabel(n)}
                </option>
              ))}
              <option value="none">Aucune — la déchéance ne sera pas comptée</option>
            </select>
          </label>
        ) : null}
        {kind === "judgment" ? (
          <>
            <label className="flex flex-col gap-1">
              Juridiction
              <input name="court" maxLength={200} className={inputClass} />
            </label>
            <label className="flex flex-col gap-1">
              Numéro de l&apos;affaire
              <input name="case_ref" maxLength={100} className={inputClass} />
            </label>
          </>
        ) : null}
        {kind === "judicial_delay" ? (
          <>
            <label className="flex flex-col gap-1">
              Fin du délai
              <input type="date" name="delay_to" value={delayTo} onChange={(e) => setDelayTo(e.target.value)} className={inputClass} />
            </label>
            <label className="flex items-center gap-2">
              <input type="checkbox" name="reduced_rate" checked={reducedRate} onChange={(e) => setReducedRate(e.target.checked)} /> Taux
              réduit par le juge
            </label>
            <label className="flex items-center gap-2">
              <input type="checkbox" name="capital_first" checked={capitalFirst} onChange={(e) => setCapitalFirst(e.target.checked)} />{" "}
              Paiements imputés d&apos;abord sur le capital
            </label>
          </>
        ) : null}
        {kind === "judgment_enforceable" ? (
          <label className="flex flex-col gap-1 sm:col-span-2">
            Fondement du caractère exécutoire
            <input name="basis" maxLength={500} className={inputClass} />
          </label>
        ) : null}
        {kind === "jex_decision" ? (
          <label className="flex flex-col gap-1">
            Majoration retenue (points)
            <input name="majoration_pp" inputMode="decimal" placeholder="5" className={inputClass} />
          </label>
        ) : null}
        {kind === "surendettement_measures" ? (
          <label className="flex flex-col gap-1">
            Nature des mesures
            <input name="measures_kind" maxLength={100} className={inputClass} />
          </label>
        ) : null}
        <label className="flex flex-col gap-1">
          {evidenceLabel(kind, pack)}
          <select name="evidence_document_id" defaultValue="" required className={inputClass}>
            <option value="">Choisir une pièce</option>
            {documents.map((d) => (
              <option key={d.id} value={d.id}>
                {d.file_name}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1">
          Motif interne (facultatif)
          <input name="reason" maxLength={2000} className={inputClass} />
        </label>
      </div>
      {documents.length === 0 ? (
        <p className="text-xs text-zinc-600 dark:text-zinc-400">Aucune pièce dans ce dossier : classez d&apos;abord la pièce qui prouve le fait.</p>
      ) : null}
      {effect ? (
        <p className="rounded-md bg-zinc-50 p-2 dark:bg-zinc-900" data-testid="fact-effect">
          {effect}
        </p>
      ) : null}
    </ActionForm>
  );
}

/** « Corriger »: voids a fact, with a reason (the fact stays listed, struck through). `label` names the fact for assistive
 * technologies (« Corriger : Jugement du 02/11/2026 »). */
export function VoidFact({
  accountId,
  eventId,
  idempotencyKey,
  label,
}: {
  accountId: string;
  eventId: string;
  idempotencyKey: string;
  label: string;
}) {
  const [open, setOpen] = useState(false);
  if (!open) {
    return (
      <button type="button" className={inlineButtonClass} onClick={() => setOpen(true)} aria-label={`Corriger : ${label}`}>
        Corriger
      </button>
    );
  }
  return (
    <ActionForm
      action={voidAccountEvent}
      submitLabel="Annuler ce fait"
      pendingLabel="Annulation…"
      buttonClassName={inlineButtonClass}
      className="mt-2 flex flex-wrap items-end gap-2"
    >
      <input type="hidden" name="account_id" value={accountId} readOnly />
      <input type="hidden" name="event_id" value={eventId} readOnly />
      <input type="hidden" name="idempotency_key" value={idempotencyKey} readOnly />
      <label className="flex flex-col gap-1">
        Motif de la correction
        <input name="reason" maxLength={2000} required className={inputClass} />
      </label>
    </ActionForm>
  );
}
