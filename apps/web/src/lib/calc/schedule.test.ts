import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { errorText } from "@/lib/boarding/forms";
import { money } from "@/lib/payments/statements";
import { cents, isoDate, parseSchedule, scheduleRefusal } from "./schedule";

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

  it("says the database's refusal in French, with its line (review round 1, UI-11; ENG-6)", () => {
    const db = (m: string) => scheduleRefusal(`schedule: the lines do not fit: ${m}`);
    expect(db("line 2: seq 2 expected (no gap)")).toBe("Ligne 2 : numéro 2 attendu (de 1 à la dernière, sans trou).");
    expect(db("line 3: due dates strictly increasing")).toBe("Ligne 3 : date antérieure ou égale à celle de la ligne précédente.");
    expect(db("line 4: the capital remaining is the previous line's less this line's capital")).toBe(
      "Ligne 4 : le capital restant dû n'est pas celui de la ligne précédente moins le capital de cette ligne.",
    );
    expect(db("the last line leaves no capital remaining (a whole table, never an extract)")).toBe(
      "La dernière ligne doit laisser un capital restant dû de 0 : importez le tableau entier, jamais un extrait.",
    );
    expect(
      scheduleRefusal(
        "schedule: the first line is not the contract's first instalment: its capital and the capital remaining after it make 1698079, not the capital lent 5000000 (a whole table, never an extract)",
      ),
    ).toBe(
      `La première ligne n'est pas la première échéance du tableau : son capital et le capital restant dû après elle font ${money("1698079", "EUR")}, pas le capital indiqué (${money("5000000", "EUR")}). Importez le tableau entier, jamais un extrait.`,
    );
    expect(scheduleRefusal("schedule: the capital lent differs from the contract terms' (5000000)")).toBe(
      `Le capital emprunté diffère de celui des conditions du contrat (${money("5000000", "EUR")}) : le tableau d'un rééchelonnement ou de mesures de surendettement s'importe une fois ce fait enregistré, daté au plus tard de sa première échéance.`,
    );
    expect(scheduleRefusal("schedule: the first due date differs from the contract terms' (2022-07-10)")).toBe(
      "La première échéance diffère de celle des conditions du contrat (10/07/2022) : le tableau d'un rééchelonnement ou de mesures de surendettement s'importe une fois ce fait enregistré, daté au plus tard de sa première échéance.",
    );
  });

  it("the import keeps the parser's line, refuses a stale page with its own words; « Classer » asks its own motif (UI-11)", () => {
    const actions = readFileSync(join(__dirname, "../../app/backoffice/dossiers/[id]/calc-actions.ts"), "utf-8");
    expect(actions).toContain('return { error: "schedule_lines", detail: parsed.error };');
    expect(actions).toContain('return { error: "schedule_stale" };');
    expect(actions).toContain('if (!reason) return { error: "settlement_reason" };');
    expect(actions).toMatch(/p_expected_version: \(\/\^\\d\+\$\/\.test\(version\) \? Number\(version\) : null\)/);
    expect(errorText("settlement_reason")).toBe("Indiquez pourquoi ce paiement direct est classé : non reçu par le client, ou enregistré de nouveau.");
    expect(errorText("schedule_stale")).toContain("Un autre tableau a été importé");
    const form = readFileSync(join(__dirname, "../../app/backoffice/dossiers/[id]/schedule-form.tsx"), "utf-8");
    expect(form).toContain('placeholder="1 ; 10/07/2022 ; 750,35 ; 175,00 ; 0 ; 49 249,65"');
    expect(form).toContain('name="principal" required');
    const actionForm = readFileSync(join(__dirname, "../../components/action-form.tsx"), "utf-8");
    expect(actionForm).toContain("result.detail");
  });
});
