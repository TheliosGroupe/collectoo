/**
 * The worker's next step on what a page shows, told from what the page already reads (M3b-1 follow-up). A page opened
 * between two steps — imported and not matched, matched and not allocated, a line on the statement and not decided by the
 * debit job — reloads itself (AutoRefresh, bounded) while one is still to run, and never once a job said why it left the
 * payment or the line to ops: that page is settled.
 */
type PaymentStep = { status: string; review_reason: string | null };

/** The matching rules have not read this payment yet (after them it has a file, or a reason). */
export function awaitsMatching(p: PaymentStep): boolean {
  return p.status === "unmatched" && p.review_reason === null;
}

/** Matched, not allocated yet: the allocation job posts it or says why not (its `ready` payments). */
export function awaitsAllocation(p: PaymentStep): boolean {
  return (p.status === "matched" || p.status === "partially_allocated") && p.review_reason === null;
}

/** Whether a step that changes the file's figures is still to run: a payment of the file to allocate, or a payment made
 * to the client directly to book. */
export function figuresPending(d: { payments: PaymentStep[]; direct_payments?: { status: string }[] | null }): boolean {
  return d.payments.some(awaitsAllocation) || (d.direct_payments ?? []).some((x) => x.status === "requested");
}

/** A bank's own charge, which the debit job books by itself: ISO bank transaction code DOMAIN/FAMILY/SUBFAMILY, its
 * sub-family CHRG or FEES (worker payments/debits.charge_code; proprietary codes are not read). */
export function isBankCharge(code: string | null | undefined): boolean {
  if (!code || code.startsWith("PRTRY:")) return false;
  return ["CHRG", "FEES"].includes(code.split("/")[2] ?? "");
}

/** Whether the debit job still has this line of « Débits et retours » to decide. « À classer »: it links or books every
 * line, or says why not. « Frais et autres débits »: it books the bank's charges only (`bankTxCode`), the others wait for
 * ops. « Doublons possibles » waits for ops, « Traités » for nothing. */
export function awaitsDebitJob(tab: string, line: { review_reason: string | null }, bankTxCode?: string | null): boolean {
  if (line.review_reason !== null) return false;
  return tab === "a-classer" || (tab === "frais" && isBankCharge(bankTxCode));
}
