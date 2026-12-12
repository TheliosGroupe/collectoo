import { describe, expect, it } from "vitest";
import { cents, isoDate, parseSchedule } from "./schedule";

describe("the amortisation table ops import (M3b-3, plan §4)", () => {
  it("reads example 2's lines #38 and #39 to the cent", () => {
    const parsed = parseSchedule("38 ; 10/08/2025 ; 853,90 ; 71,45 ; 0 ; 19 560,47\n39;10/09/2025;856,89;68,46;18703,58\n");
    expect(parsed).toEqual({
      lines: [
        { seq: 38, due_date: "2025-08-10", capital_minor: 85390, interest_minor: 7145, insurance_minor: 0, crd_after_minor: 1956047 },
        { seq: 39, due_date: "2025-09-10", capital_minor: 85689, interest_minor: 6846, insurance_minor: 0, crd_after_minor: 1870358 },
      ],
    });
  });

  it("converts through integers, never a float", () => {
    expect(cents("0,10")).toBe(10);
    expect(cents("1 234,5")).toBe(123450);
    expect(cents("19 560.47")).toBe(1956047);
    expect(cents("0.1")).toBe(10);
    expect(cents("1,234")).toBeNull();
    expect(cents("-5")).toBeNull();
    expect(cents("12a")).toBeNull();
  });

  it("reads real calendar days only", () => {
    expect(isoDate("29/02/2024")).toBe("2024-02-29");
    expect(isoDate("29/02/2025")).toBeNull();
    expect(isoDate("2025-09-10")).toBe("2025-09-10");
    expect(isoDate("10/9/2025")).toBeNull();
  });

  it("says which line it cannot read", () => {
    expect(parseSchedule("")).toEqual({ error: "Aucune ligne." });
    expect(parseSchedule("1;10/09/2025;1;2")).toEqual({
      error: "Ligne 1 : 5 ou 6 colonnes attendues (n ; date ; capital ; intérêts ; [assurance ;] capital restant dû).",
    });
    expect(parseSchedule("1;10/09/2025;1;2;3\nx;10/10/2025;1;2;3")).toEqual({ error: "Ligne 2 : numéro d'échéance illisible." });
    expect(parseSchedule("1;31/09/2025;1;2;3")).toEqual({ error: "Ligne 1 : date illisible (jj/mm/aaaa)." });
    expect(parseSchedule("1;10/09/2025;1,001;2;3")).toEqual({ error: "Ligne 1 : montant illisible (en euros, deux décimales au plus)." });
  });
});
