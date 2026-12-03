/**
 * Legal-rate semesters as the engine reads them (worker collectoo_worker.engine.rates, rating.py, replay.py `_value`).
 * Pure: no I/O, no clock. Days and semester starts are ISO dates (« 2026-07-01 »); a semester is named « 2026-H2 ».
 */

/** The semester of a day: « 2026-03-12 » → « 2026-H1 » (rates.semester_of). */
export function semesterOf(day: string): string {
  return `${day.slice(0, 4)}-H${Number(day.slice(5, 7)) <= 6 ? 1 : 2}`;
}

/** The first day of a semester: « 2026-H2 » → « 2026-07-01 ». */
function semesterStart(semester: string): string {
  return `${semester.slice(0, 4)}-${semester.endsWith("H1") ? "01" : "07"}-01`;
}

/** The semester after « 2026-H2 »: « 2027-H1 ». */
function nextSemester(semester: string): string {
  const year = Number(semester.slice(0, 4));
  return semester.endsWith("H1") ? `${year}-H2` : `${year + 1}-H1`;
}

/**
 * The semester the engine names when a legal-rate stream running from `firstDay` through `lastDay` (both included)
 * meets a semester public.rate_value lacks: the engine values the stream in day order (its first day, then each
 * semester's first day) and, at the first day whose semester has no row, records `rate_missing` « index semester » and
 * ends the stream there (replay.py `_value`, RateGap). So it names the EARLIEST missing semester, even with later
 * semesters loaded (a gap in the middle). `loaded`: the semesters' first days the index has a row for. Null when
 * every semester from `firstDay`'s through `lastDay`'s is loaded, or when the stream has no day.
 */
export function firstMissingSemester(firstDay: string, lastDay: string, loaded: Iterable<string>): string | null {
  if (firstDay > lastDay) return null;
  const have = new Set(loaded);
  const last = semesterOf(lastDay);
  for (let s = semesterOf(firstDay); s <= last; s = nextSemester(s)) {
    if (!have.has(semesterStart(s))) return s;
  }
  return null;
}
