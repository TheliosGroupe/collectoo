"use server";

import { revalidatePath } from "next/cache";
import { staffSession } from "@/lib/auth/staff";
import type { ActionResult, ErrorCode } from "@/lib/boarding/forms";
import { EVENT_KINDS, eventDetailsFromForm } from "@/lib/calc/card";
import { parseSchedule } from "@/lib/calc/schedule";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const DATE = /^\d{4}-\d{2}-\d{2}$/;

/** A refusal of the event commands, by its message (public.record_account_event, public.void_account_event). */
function factErrorCode(message: string): ErrorCode {
  if (message.includes("stale page") || message.includes("lock timeout")) return "fact_stale";
  // public.account_event_guard (M3b-3, brief B2): its own French message
  if (message.includes("postérieure à la déchéance")) return "fact_notice_after_acceleration";
  if (message.includes("never dated in the future")) return "fact_future";
  if (message.includes("is a document of the file") || message.includes("evidence is required")) return "fact_evidence";
  if (message.includes("the details do not fit")) return "fact_details";
  if (message.includes("a void needs a reason")) return "fact_void_reason";
  if (message.includes("not allowed")) return "unknown";
  return "fact_refused";
}

/**
 * M3b-1 « Faits de calcul » (design §13): a fact of the file with its legal date, its details and a document of the
 * file (public.record_account_event, admin or ops manager at aal2; the compare and set on the latest fact the page
 * showed). The engine queue recomputes the file's summary within seconds.
 */
export async function recordAccountEvent(formData: FormData): Promise<ActionResult> {
  const key = String(formData.get("idempotency_key") ?? "");
  const account = String(formData.get("account_id") ?? "");
  const kind = String(formData.get("kind") ?? "");
  const day = String(formData.get("event_date") ?? "");
  const evidence = String(formData.get("evidence_document_id") ?? "");
  const last = String(formData.get("expected_last_event_id") ?? "");
  if (!UUID.test(key) || !UUID.test(account)) return { error: "unknown" };
  if (!(EVENT_KINDS as readonly string[]).includes(kind) || !DATE.test(day)) return { error: "fact_details" };
  const details = eventDetailsFromForm(kind, formData);
  if (!details) return { error: "fact_details" };
  if (!UUID.test(evidence)) return { error: "fact_evidence" };
  const { supabase } = await staffSession();
  const { error } = await supabase.rpc("record_account_event", {
    p_idempotency_key: key,
    p_account_id: account,
    p_kind: kind,
    p_event_date: day,
    p_details: details as never,
    p_evidence_document_id: evidence,
    p_reason: (String(formData.get("reason") ?? "").trim() || null) as unknown as string,
    p_expected_last_event_id: (UUID.test(last) ? last : null) as unknown as string,
  });
  if (error) {
    console.error("account event command failed", { error: error.message });
    return { error: factErrorCode(error.message) };
  }
  revalidatePath(`/backoffice/dossiers/${account}`);
  return { ok: true };
}

/** « Corriger »: the fact voided with a reason (a voiding event: the fact stays, append-only). */
export async function voidAccountEvent(formData: FormData): Promise<ActionResult> {
  const key = String(formData.get("idempotency_key") ?? "");
  const account = String(formData.get("account_id") ?? "");
  const event = String(formData.get("event_id") ?? "");
  const reason = String(formData.get("reason") ?? "").trim();
  if (!UUID.test(key) || !UUID.test(account) || !UUID.test(event)) return { error: "unknown" };
  if (!reason) return { error: "fact_void_reason" };
  const { supabase } = await staffSession();
  const { error } = await supabase.rpc("void_account_event", { p_idempotency_key: key, p_event_id: event, p_reason: reason });
  if (error) {
    console.error("account event void failed", { error: error.message });
    return { error: factErrorCode(error.message) };
  }
  revalidatePath(`/backoffice/dossiers/${account}`);
  return { ok: true };
}

/**
 * M3b-3 (plan docs/design/m3b-3-plan.md §4): a loan's amortisation table, typed or pasted from the contract, with a
 * document of the file (public.import_schedule: a whole table, the next version, compare and set on the version the page
 * showed).
 */
export async function importSchedule(formData: FormData): Promise<ActionResult> {
  const key = String(formData.get("idempotency_key") ?? "");
  const account = String(formData.get("account_id") ?? "");
  const item = String(formData.get("claim_item_id") ?? "");
  const evidence = String(formData.get("evidence_document_id") ?? "");
  const version = String(formData.get("expected_version") ?? "");
  if (!UUID.test(key) || !UUID.test(account) || !UUID.test(item)) return { error: "unknown" };
  if (!UUID.test(evidence)) return { error: "fact_evidence" };
  const parsed = parseSchedule(String(formData.get("lines") ?? ""));
  if ("error" in parsed) return { error: "schedule_lines" };
  const { supabase } = await staffSession();
  const { error } = await supabase.rpc("import_schedule", {
    p_idempotency_key: key,
    p_account_id: account,
    p_claim_item_id: item,
    p_lines: parsed.lines as never,
    p_evidence_document_id: evidence,
    p_expected_version: (/^\d+$/.test(version) ? Number(version) : null) as unknown as number,
  });
  if (error) {
    console.error("schedule import failed", { error: error.message });
    return { error: error.message.includes("not allowed") ? "unknown" : "schedule_refused" };
  }
  revalidatePath(`/backoffice/dossiers/${account}`);
  return { ok: true };
}

/** M3b-3 (brief B3; founder question 23): a direct payment refused at booking, classified by ops once settled (the
 * client confirms it was not received, or it was recorded again and booked): no longer money pending. */
export async function settleRefusedDirectPayment(formData: FormData): Promise<ActionResult> {
  const key = String(formData.get("idempotency_key") ?? "");
  const account = String(formData.get("account_id") ?? "");
  const payment = String(formData.get("direct_payment_id") ?? "");
  const reason = String(formData.get("reason") ?? "").trim();
  if (!UUID.test(key) || !UUID.test(account) || !UUID.test(payment)) return { error: "unknown" };
  if (!reason) return { error: "fact_void_reason" };
  const { supabase } = await staffSession();
  const { error } = await supabase.rpc("settle_refused_direct_payment", {
    p_idempotency_key: key,
    p_direct_payment_id: payment,
    p_reason: reason,
  });
  if (error) {
    console.error("direct payment settlement failed", { error: error.message });
    return { error: error.message.includes("not allowed") ? "unknown" : "settlement_refused" };
  }
  revalidatePath(`/backoffice/dossiers/${account}`);
  return { ok: true };
}
