/**
 * M3b-3 (plan docs/design/m3b-3-plan.md §4; ROADMAP M3-07): the amortisation table ops import from the contract, typed
 * or pasted one instalment per line — « n ; date ; capital ; intérêts ; assurance ; capital restant dû » (assurance
 * optional), dates « jj/mm/aaaa » or ISO, amounts in euros (« 1 234,56 » or « 1234.56 »). Pure: amounts are converted to
 * integer cents through BigInt, never a float. public.import_schedule checks the table again (a whole table, never an
 * extract); this parser only says which line it cannot read.
 */

import { money } from "@/lib/payments/statements";
import { frDate } from "./card";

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

/** The table's lines, or the first line it cannot read (« Ligne 3 : date illisible (jj/mm/aaaa). »). */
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

/** public.import_schedule's refusal in French, with the line it names (M3b-3 review round 1, UI-11); null for one this
 * page does not word (the error's own text then says what to check). */
export function scheduleRefusal(message: string): string | null {
  const line = /line (\d+): (.*)/.exec(message);
  if (line) {
    const [, n, what] = line;
    const where = `Ligne ${n} :`;
    if (what.startsWith("seq")) return what.includes("expected") ? `${where} numéro ${n} attendu (de 1 à la dernière, sans trou).` : `${where} colonnes manquantes.`;
    if (what.includes("strictly increasing")) return `${where} date antérieure ou égale à celle de la ligne précédente.`;
    if (what.includes("capital remaining")) return `${where} le capital restant dû n'est pas celui de la ligne précédente moins le capital de cette ligne.`;
    if (what.includes("minor units")) return `${where} montant illisible.`;
    if (what.includes("ISO due date")) return `${where} date illisible.`;
    return `${where} ligne illisible.`;
  }
  const first = /make (\d+), not the capital lent (\d+)/.exec(message);
  if (first) {
    return `La première ligne n'est pas la première échéance du tableau : son capital et le capital restant dû après elle font ${money(first[1], "EUR")}, pas le capital indiqué (${money(first[2], "EUR")}). Importez le tableau entier, jamais un extrait.`;
  }
  const terms = /differs from the contract terms' \((.*)\)/.exec(message);
  if (terms) {
    // the table a rescheduling (20261211090600) or a plan or measures (20261213090200) put in place has its own capital
    // and first due date
    const own = "le tableau d'un rééchelonnement ou de mesures de surendettement s'importe une fois ce fait enregistré, daté au plus tard de sa première échéance.";
    return message.includes("first due date")
      ? `La première échéance diffère de celle des conditions du contrat (${frDate(terms[1])}) : ${own}`
      : `Le capital emprunté diffère de celui des conditions du contrat (${money(terms[1], "EUR")}) : ${own}`;
  }
  if (message.includes("never an extract")) return "La dernière ligne doit laisser un capital restant dû de 0 : importez le tableau entier, jamais un extrait.";
  if (message.includes("1 to 1200 lines")) return "De 1 à 1 200 lignes.";
  if (message.includes("capital lent is required")) return "Indiquez le capital emprunté.";
  return null;
}
