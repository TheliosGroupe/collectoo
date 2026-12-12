/**
 * M3b-3 (plan docs/design/m3b-3-plan.md §4; ROADMAP M3-07): the amortisation table ops import from the contract, typed
 * or pasted one instalment per line — « n ; date ; capital ; intérêts ; assurance ; capital restant dû » (assurance
 * optional), dates « jj/mm/aaaa » or ISO, amounts in euros (« 1 234,56 » or « 1234.56 »). Pure: amounts are converted to
 * integer cents through BigInt, never a float. public.import_schedule checks the table again (a whole table, never an
 * extract); this parser only says which line it cannot read.
 */

export type ScheduleLineInput = {
  seq: number;
  due_date: string;
  capital_minor: number;
  interest_minor: number;
  insurance_minor: number;
  crd_after_minor: number;
};

export type Parsed = { lines: ScheduleLineInput[] } | { error: string };

const FR_DATE = /^(\d{2})\/(\d{2})\/(\d{4})$/;
const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})$/;

/** « 05/09/2025 » or « 2025-09-05 » → « 2025-09-05 », a real calendar day only. */
export function isoDate(text: string): string | null {
  const t = text.trim();
  const fr = FR_DATE.exec(t);
  const iso = fr ? `${fr[3]}-${fr[2]}-${fr[1]}` : ISO_DATE.test(t) ? t : null;
  if (!iso) return null;
  const d = new Date(`${iso}T00:00:00Z`);
  return !Number.isNaN(d.getTime()) && d.toISOString().slice(0, 10) === iso ? iso : null;
}

/** « 1 234,56 » (spaces, non-breaking spaces, a comma or a point) → 123456 cents; null if not an amount ≥ 0 with at
 * most two decimals. */
export function cents(text: string): number | null {
  const t = text.replace(/[\s  ]/g, "").replace(",", ".");
  const m = /^(\d+)(?:\.(\d{1,2}))?$/.exec(t);
  if (!m) return null;
  const value = BigInt(m[1]) * BigInt(100) + BigInt((m[2] ?? "").padEnd(2, "0"));
  return value <= BigInt(Number.MAX_SAFE_INTEGER) ? Number(value) : null;
}

/** The table's lines, or the first line it cannot read (« Ligne 3 : … »). */
export function parseSchedule(text: string): Parsed {
  const rows = text
    .split(/\r?\n/)
    .map((r) => r.trim())
    .filter((r) => r !== "");
  if (rows.length === 0) return { error: "Aucune ligne." };
  const lines: ScheduleLineInput[] = [];
  for (const [i, row] of rows.entries()) {
    const cells = row.split(/[;\t]/).map((c) => c.trim());
    const where = `Ligne ${i + 1}`;
    if (cells.length !== 5 && cells.length !== 6) {
      return { error: `${where} : 5 ou 6 colonnes attendues (n ; date ; capital ; intérêts ; [assurance ;] capital restant dû).` };
    }
    const [n, day, capital, interest, ...rest] = cells;
    const insurance = rest.length === 2 ? rest[0] : "0";
    const crd = rest[rest.length - 1];
    if (!/^\d{1,4}$/.test(n)) return { error: `${where} : numéro d'échéance illisible.` };
    const due = isoDate(day);
    if (!due) return { error: `${where} : date illisible (jj/mm/aaaa).` };
    const amounts = [capital, interest, insurance, crd].map(cents);
    if (amounts.some((a) => a === null)) return { error: `${where} : montant illisible (en euros, deux décimales au plus).` };
    const [c, it, ins, after] = amounts as number[];
    lines.push({ seq: Number(n), due_date: due, capital_minor: c, interest_minor: it, insurance_minor: ins, crd_after_minor: after });
  }
  return { lines };
}
