import { describe, expect, it } from "vitest";
import { awaitsAllocation, awaitsDebitJob, awaitsMatching, figuresPending, isBankCharge } from "./pending";

const payment = (status: string, review_reason: string | null = null) => ({ status, review_reason });
const STATUSES = ["unmatched", "matched", "allocated", "partially_allocated", "refund_pending", "refunded", "returned"];

describe("the worker's next step on a payment", () => {
  it("is the matching while the payment has neither a file nor a reason", () => {
    expect(STATUSES.filter((s) => awaitsMatching(payment(s)))).toEqual(["unmatched"]);
  });

  it("is the allocation once it is matched, or allocated in part with no reason said", () => {
    expect(STATUSES.filter((s) => awaitsAllocation(payment(s)))).toEqual(["matched", "partially_allocated"]);
  });

  it("is none once a job said why it left the payment to ops (the page is settled: no polling)", () => {
    expect(STATUSES.filter((s) => awaitsMatching(payment(s, "no_match")) || awaitsAllocation(payment(s, "overpayment")))).toEqual([]);
  });
});

describe("a step that changes a file's figures", () => {
  it("is a payment matched to the file and not allocated yet, or a direct payment to be booked", () => {
    expect(figuresPending({ payments: [payment("allocated"), payment("matched")] })).toBe(true);
    expect(figuresPending({ payments: [], direct_payments: [{ status: "booked" }, { status: "requested" }] })).toBe(true);
  });

  it("is over once every payment is allocated or left to ops, every direct payment booked or refused", () => {
    expect(
      figuresPending({
        payments: [payment("allocated"), payment("partially_allocated", "overpayment"), payment("matched", "hold_blocks_allocation")],
        direct_payments: [{ status: "booked" }, { status: "refused" }],
      }),
    ).toBe(false);
    expect(figuresPending({ payments: [] })).toBe(false);
  });
});

describe("the debit job's next step on a line of « Débits et retours »", () => {
  const line = (kind: string, review_reason: string | null = null) => ({ kind, direction: "debit", review_reason });

  it("reads a bank's own charge as the job does (ISO sub-family CHRG or FEES, never a proprietary code)", () => {
    expect(["PMNT/MDOP/CHRG", "ACMT/MCOP/FEES"].map(isBankCharge)).toEqual([true, true]);
    expect(["PMNT/ICDT/ESCT", "PRTRY:PMNT/MDOP/CHRG", "CHRG", "PMNT/CHRG", "PMNT/MDOP/CHRG2", "", null].map(isBankCharge)).toEqual(
      Array(7).fill(false),
    );
  });

  it("is every line to classify with no reason said yet: the job links it, books it or says why not", () => {
    for (const kind of ["return", "refund_out", "transfer_out", "own_transfer_in", "client_transfer_in", "label_reference", "batch_unsplit"])
      expect(awaitsDebitJob("a-classer", line(kind))).toBe(true);
    expect(awaitsDebitJob("a-classer", line("return", "no_candidate"))).toBe(false);
  });

  it("is, among the other debits, a bank's charge only: the others wait for ops, and no page polls for them", () => {
    expect(awaitsDebitJob("frais", line("other_debit"), "PMNT/MDOP/CHRG")).toBe(true);
    expect(awaitsDebitJob("frais", line("other_debit"), "PMNT/ICDT/ESCT")).toBe(false);
    expect(awaitsDebitJob("frais", line("other_debit"), null)).toBe(false);
    expect(awaitsDebitJob("frais", line("other_debit"))).toBe(false);
    expect(awaitsDebitJob("frais", line("other_debit", "changed"), "PMNT/MDOP/CHRG")).toBe(false);
  });

  it("is none on the possible duplicates (ops') nor on the lines decided", () => {
    expect(awaitsDebitJob("doublons", line("suspected_duplicate"), "PMNT/MDOP/CHRG")).toBe(false);
    expect(awaitsDebitJob("traites", line("return"), "PMNT/MDOP/CHRG")).toBe(false);
  });
});
