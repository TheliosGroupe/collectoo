/**
 * M3a-1 (ROADMAP M3-01; plan docs/design/m3a-1-plan.md §2.5): « Taux » — the rate tables as the engine reads them
 * (collectoo_worker.engine.rates): per index, semester by semester, the row starting the semester (a legal rate's
 * semester row; the ECB's 1 January / 1 July observation, C. com. L441-10 II). Rates arrive as integer micro-percent
 * text (`rate_micro::text`) and are formatted by string arithmetic: never a JS number, never a float.
 */

export const RATE_INDEX_LABEL: Record<string, string> = {
  legal_rate_consumer_creditor:
    "Taux de l'intérêt légal — créancier personne physique n'agissant pas pour des besoins professionnels",
  legal_rate_other: "Taux de l'intérêt légal — autres cas",
  ecb_mro: "Taux de la BCE (opérations principales de refinancement)",
};

/** The order « Taux » lists the indices in. */
export const RATE_INDICES = ["legal_rate_consumer_creditor", "legal_rate_other", "ecb_mro"] as const;

export type RateRow = {
  id: string;
  rate_index: string;
  valid_from: string;
  valid_to: string;
  revision: number;
  /** integer micro-percent, as text */
  rate: string;
  source_title: string;
  source_url: string;
  source_article: string | null;
  source_reference: string | null;
  source_published_on: string | null;
  source_quote: string;
  corrigendum_title: string | null;
  corrigendum_url: string | null;
  corrigendum_reference: string | null;
  corrigendum_published_on: string | null;
  corrigendum_quote: string | null;
  note: string | null;
  read_on: string;
  supersedes_id: string | null;
  reason: string | null;
  recorded_at: string;
};

export type MissingSemester = { rate_index: string; semester: string; first_day: string; p0: boolean };

/** « 6840000 » → « 6,84 % »: at least two decimals, up to six. */
export function formatRateMicro(micro: string): string {
  if (!/^[0-9]+$/.test(micro)) throw new Error(`not an integer micro-percent: ${micro}`);
  const padded = micro.padStart(7, "0");
  const whole = padded.slice(0, -6).replace(/^0+(?=[0-9])/, "");
  const frac = padded.slice(-6).replace(/0+$/, "").padEnd(2, "0");
  return `${whole},${frac} %`;
}

/** « 2026-11-30 » → « 2026-H2 ». */
export function semesterOf(day: string): string {
  const month = Number(day.slice(5, 7));
  return `${day.slice(0, 4)}-H${month <= 6 ? 1 : 2}`;
}

export function semesterStart(semester: string): string {
  return `${semester.slice(0, 4)}-${semester.endsWith("H1") ? "01" : "07"}-01`;
}

export function nextSemester(semester: string): string {
  const year = Number(semester.slice(0, 4));
  return semester.endsWith("H1") ? `${year}-H2` : `${year + 1}-H1`;
}

function previousSemester(semester: string): string {
  const year = Number(semester.slice(0, 4));
  return semester.endsWith("H2") ? `${year}-H1` : `${year - 1}-H2`;
}

/** « 2027-H1 » → « 1ᵉʳ semestre 2027 ». */
export function semesterLabel(semester: string): string {
  return `${semester.endsWith("H1") ? "1ᵉʳ" : "2ᵉ"} semestre ${semester.slice(0, 4)}`;
}

/** Today in Paris (the business calendar), « YYYY-MM-DD ». */
export function parisToday(now: Date = new Date()): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Paris" }).format(now);
}

/** « 2027-01-01 » → « 01/01/2027 ». */
export function frenchDay(day: string): string {
  return `${day.slice(8, 10)}/${day.slice(5, 7)}/${day.slice(0, 4)}`;
}

/** A superseded row and the row that corrected it (its own reason: review CDU-2). */
export type Correction = { row: RateRow; by?: RateRow };

export type SemesterEntry = {
  semester: string;
  label: string;
  status: "loaded" | "missing";
  /** the current row (the latest revision) */
  row?: RateRow;
  /** the rows it corrected, latest first, each with the row that superseded it */
  history: Correction[];
};

/** The rows of one period: the current one (not superseded) and the ones it corrected. */
function chains(rows: RateRow[]): Map<string, { current: RateRow; history: Correction[] }> {
  const superseded = new Set(rows.map((r) => r.supersedes_id).filter((x): x is string => x !== null));
  const byStart = new Map<string, RateRow[]>();
  for (const r of rows) byStart.set(r.valid_from, [...(byStart.get(r.valid_from) ?? []), r]);
  const out = new Map<string, { current: RateRow; history: Correction[] }>();
  for (const [start, of] of byStart) {
    const current = of.find((r) => !superseded.has(r.id)) ?? of[of.length - 1];
    const history = of
      .filter((r) => r.id !== current.id)
      .sort((a, b) => b.revision - a.revision)
      .map((row) => ({ row, by: of.find((r) => r.supersedes_id === row.id) }));
    out.set(start, { current, history });
  }
  return out;
}

/** « Révision 1 (2,75 %) corrigée par la révision 2 — motif : … »: each line names its own correction's reason. */
export function correctionLine(c: Correction): string {
  const head = `Révision ${c.row.revision} (${formatRateMicro(c.row.rate)}) corrigée`;
  return c.by ? `${head} par la révision ${c.by.revision} — motif : ${c.by.reason ?? "—"}` : head;
}

/**
 * One index, semester by semester, the latest first: from its first loaded semester through today's (and any later
 * loaded one, and the next one when `missing` lists it: the alert's window). A semester with no row starting it is
 * « missing », never filled from another.
 */
export function semesterTable(index: string, rows: RateRow[], today: string, missing: MissingSemester[]): SemesterEntry[] {
  const own = rows.filter((r) => r.rate_index === index);
  const starts = own.filter((r) => r.valid_from === semesterStart(semesterOf(r.valid_from)));
  if (starts.length === 0) return [];
  const byStart = chains(starts);
  const loaded = [...byStart.keys()].map(semesterOf).sort();
  let last = [semesterOf(today), loaded[loaded.length - 1]].sort()[1];
  for (const m of missing) if (m.rate_index === index && m.semester > last) last = m.semester;
  const out: SemesterEntry[] = [];
  for (let s = last; s >= loaded[0]; s = previousSemester(s)) {
    const chain = byStart.get(semesterStart(s));
    out.push(
      chain
        ? { semester: s, label: semesterLabel(s), status: "loaded", row: chain.current, history: chain.history }
        : { semester: s, label: semesterLabel(s), status: "missing", history: [] },
    );
  }
  return out;
}

/** The ECB observations of other days than 1 January / 1 July (kept with their sources, never read), latest first. */
export function otherObservations(rows: RateRow[]): RateRow[] {
  const others = rows.filter((r) => r.rate_index === "ecb_mro" && r.valid_from !== semesterStart(semesterOf(r.valid_from)));
  return [...chains(others).values()].map((c) => c.current).sort((a, b) => (a.valid_from < b.valid_from ? 1 : -1));
}

/**
 * The banner of « Taux » (public.rate_semesters_missing): priority once a semester has begun without its rate. It
 * names the missing indices themselves, semester by semester (review CDU-4: on 1 January the arrêté is usually loaded
 * and only the ECB's notice is awaited).
 */
export function missingBanner(missing: MissingSemester[]): { priority: boolean; text: string } | null {
  if (missing.length === 0) return null;
  const semesters = [...new Set(missing.map((m) => m.semester))].sort();
  const priority = missing.some((m) => m.p0);
  const clauses = semesters.map((s, i) => {
    const of = missing.filter((m) => m.semester === s).map((m) => RATE_INDEX_LABEL[m.rate_index] ?? m.rate_index);
    const lead = priority ? (i === 0 ? "Prioritaire : non chargé" : "Non chargé") : "Pas encore chargé";
    return `${lead}${of.length > 1 ? "s" : ""} pour le ${semesterLabel(s)} : ${of.join(" ; ")}.`;
  });
  if (priority) {
    return {
      priority,
      text: `${clauses.join(" ")} Les intérêts qui en dépendent ne peuvent pas être calculés au-delà du dernier jour connu tant que la valeur publiée n'est pas chargée.`,
    };
  }
  return {
    priority,
    text: `${clauses.join(" ")} La valeur publiée (arrêté au Journal officiel ; avis au Journal officiel de l'Union européenne pour le taux de la BCE) est à charger dès sa publication, par une modification relue de Collectoo.`,
  };
}

/** « Contrôles »: the rate_next_semester_missing alert from its row's details. */
export function rateMissingCheck(d: Record<string, unknown>): { label: string; help: string } | null {
  const semester = typeof d.semester === "string" ? d.semester : null;
  const index = typeof d.index === "string" ? d.index : null;
  const firstDay = typeof d.first_day === "string" ? d.first_day : null;
  if (!semester || !index || !firstDay) return null;
  const name = RATE_INDEX_LABEL[index] ?? index;
  const label = `Taux du ${semesterLabel(semester)} non chargé${d.p0 === true ? " (prioritaire)" : ""}`;
  const help =
    d.p0 === true
      ? `${name} : le semestre a commencé le ${frenchDay(firstDay)} sans taux chargé ; les intérêts qui en dépendent ne peuvent pas être calculés au-delà du dernier jour connu. La valeur publiée est chargée par une modification relue de Collectoo : prévenez le support.`
      : `${name} : le semestre commence le ${frenchDay(firstDay)} et sa valeur n'est pas encore chargée. Elle est chargée dès sa publication, par une modification relue de Collectoo : prévenez le support si elle tarde.`;
  return { label, help };
}
