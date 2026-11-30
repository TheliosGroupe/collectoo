import { Badge, InfoNote, Section, WidePage } from "@/components/ui";
import { staffSession } from "@/lib/auth/staff";
import {
  type MissingSemester,
  RATE_INDICES,
  type RateRow,
  type SemesterEntry,
  correctionLine,
  formatRateMicro,
  frenchDay,
  missingBanner,
  otherObservations,
  parisToday,
  semesterLabel,
  semesterOf,
  semesterTable,
} from "@/lib/rates";

type IndexRow = { code: string; label_fr: string; legal_basis: string; legal_url: string };

const VALUE_COLUMNS =
  "id, rate_index, valid_from, valid_to, revision, rate:rate_micro::text, source_title, source_url, source_article, " +
  "source_reference, source_published_on, source_quote, corrigendum_title, corrigendum_url, corrigendum_reference, " +
  "corrigendum_published_on, corrigendum_quote, note, read_on, supersedes_id, reason, recorded_at";

const MONTH = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"];

/** The semesters listed open, the latest first; the earlier ones are folded (a phone's screen). */
const RECENT = 4;

function olderSummary(older: SemesterEntry[]): string {
  const missing = older.filter((s) => s.status === "missing").length;
  const range = `du ${older[older.length - 1].label} au ${older[0].label}`;
  return `Semestres précédents (${older.length}, ${range}${missing > 0 ? `, dont ${missing} non chargés` : ""})`;
}

/** « 2026-07-01 » → « 1er juillet 2026 ». */
function firstOfMonth(day: string): string {
  return `1er ${MONTH[Number(day.slice(5, 7)) - 1]} ${day.slice(0, 4)}`;
}

function Source({ r }: { r: RateRow }) {
  const ecb = r.rate_index === "ecb_mro";
  const article = ecb ? "" : r.source_article ? `, art. ${r.source_article}` : " (publié par extrait)";
  return (
    <div className="flex flex-col gap-1 text-sm break-words">
      <p>
        <a
          href={r.source_url}
          className="font-medium underline underline-offset-4"
          target="_blank"
          rel="noopener noreferrer"
          lang={ecb ? "en" : "fr"}
        >
          {r.source_title}
        </a>
        {article}
      </p>
      <p className="text-zinc-600 dark:text-zinc-400">
        {[
          r.source_reference,
          r.source_published_on ? `publié le ${frenchDay(r.source_published_on)}` : null,
          `lu le ${frenchDay(r.read_on)}`,
        ]
          .filter((x) => x)
          .join(" · ")}
      </p>
      {r.corrigendum_url && r.corrigendum_title && r.corrigendum_published_on ? (
        <p data-testid="rate-corrigendum">
          Valeur corrigée par un rectificatif publié le {frenchDay(r.corrigendum_published_on)} :{" "}
          <a
            href={r.corrigendum_url}
            className="underline underline-offset-4"
            target="_blank"
            rel="noopener noreferrer"
            lang="en"
          >
            {r.corrigendum_title}
          </a>
          {r.corrigendum_reference ? ` (${r.corrigendum_reference})` : ""}
        </p>
      ) : null}
      <details className="rounded-md border border-zinc-200 p-2 dark:border-zinc-800">
        <summary className="cursor-pointer font-medium">Citation</summary>
        <blockquote className="mt-2 whitespace-pre-line border-l-2 border-zinc-300 pl-3 dark:border-zinc-700" data-testid="rate-quote" lang={ecb ? "en" : "fr"}>
          {r.source_quote}
        </blockquote>
        {r.corrigendum_quote ? (
          <blockquote className="mt-2 whitespace-pre-line border-l-2 border-amber-300 pl-3" lang="en">
            {r.corrigendum_quote}
          </blockquote>
        ) : null}
        {r.note ? <p className="mt-2 text-zinc-600 dark:text-zinc-400">Note : {r.note}</p> : null}
      </details>
    </div>
  );
}

function Semester({ s, ecb }: { s: SemesterEntry; ecb: boolean }) {
  const start = s.row?.valid_from ?? `${s.semester.slice(0, 4)}-${s.semester.endsWith("H1") ? "01" : "07"}-01`;
  return (
    <li className="flex flex-col gap-2 py-3" data-testid="rate-semester" data-semester={s.semester} data-status={s.status}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <span className="font-medium">
          {s.label}
          {ecb ? <span className="font-normal text-zinc-600 dark:text-zinc-400"> · en vigueur au {firstOfMonth(start)}</span> : null}
        </span>
        {s.row ? (
          <span className="text-lg font-semibold tabular-nums" data-testid="rate-value">
            {formatRateMicro(s.row.rate)}
          </span>
        ) : (
          <Badge tone="action" testId="rate-missing">
            Non chargé
          </Badge>
        )}
      </div>
      {s.row ? (
        <>
          <Source r={s.row} />
          {s.history.map((h) => (
            <p key={h.row.id} className="text-sm text-zinc-600 dark:text-zinc-400" data-testid="rate-history">
              {correctionLine(h)}
            </p>
          ))}
        </>
      ) : (
        <p className="text-sm text-zinc-600 dark:text-zinc-400">
          Aucune valeur chargée pour ce semestre : rien n&apos;est calculé avec ce taux pour ses jours.
        </p>
      )}
    </li>
  );
}

/**
 * M3a-1 « Taux » (ROADMAP M3-01; design §13; plan docs/design/m3a-1-plan.md §2.5): read-only, every staff member. The
 * legal interest rates (CMF L313-2, two rates per semester) and the ECB rate at 1 January / 1 July (C. com. L441-10
 * II), each value with its source link and its verbatim quote; a semester without a row reads « Non chargé »; the
 * banner names the semesters public.rate_semesters_missing lists (from 1 June / 1 December, prioritaire once begun).
 * Rates are never typed here: each value comes by a reviewed change (worker/rate_tables, `make rates`).
 */
export default async function RatesPage() {
  const { supabase, claims } = await staffSession();
  const back = { href: "/backoffice", label: "Back-office" };
  const { data: memberships } = await supabase
    .from("membership")
    .select("organization_id, organization:organization_id(kind)")
    .eq("user_id", claims.sub ?? "");
  if (!(memberships ?? []).some((m) => m.organization?.kind === "servicer")) {
    return (
      <WidePage title="Taux" back={back}>
        <InfoNote>Réservé au personnel du cabinet.</InfoNote>
      </WidePage>
    );
  }
  const today = parisToday();
  const [{ data: indexRows }, { data: valueRows }, { data: missingRows }] = await Promise.all([
    supabase.from("rate_index").select("code, label_fr, legal_basis, legal_url"),
    supabase.from("rate_value").select(VALUE_COLUMNS).order("valid_from", { ascending: false }).limit(5000),
    supabase.rpc("rate_semesters_missing", { p_today: today }),
  ]);
  const indices = new Map(((indexRows ?? []) as IndexRow[]).map((i) => [i.code, i]));
  const rows = (valueRows ?? []) as unknown as RateRow[];
  const missing = (missingRows ?? []) as MissingSemester[];
  const banner = missingBanner(missing);

  return (
    <WidePage title="Taux" back={back}>
      <InfoNote>
        Les taux ne se saisissent pas dans Collectoo : chaque valeur est chargée par une modification relue, avec le texte
        d&apos;où elle vient et sa citation exacte. Un calcul lit, pour un jour, la valeur du semestre qui le contient ;
        sans valeur chargée pour ce semestre, il s&apos;arrête au dernier jour connu.
      </InfoNote>
      {banner ? (
        <p
          role={banner.priority ? "alert" : "status"}
          className={
            banner.priority
              ? "rounded-md bg-red-50 px-3 py-2 text-sm text-red-900 dark:bg-red-950 dark:text-red-200"
              : "rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-950 dark:text-amber-200"
          }
          data-testid="rates-banner"
        >
          {banner.text}
        </p>
      ) : null}
      {RATE_INDICES.map((code) => {
        const index = indices.get(code);
        if (!index) return null;
        const ecb = code === "ecb_mro";
        const table = semesterTable(code, rows, today, missing);
        const loaded = table.filter((s) => s.status === "loaded").map((s) => s.semester).sort();
        const others = ecb ? otherObservations(rows) : [];
        const span =
          loaded.length > 0
            ? `${loaded.length} semestres chargés, du ${semesterLabel(loaded[0])} au ${semesterLabel(loaded[loaded.length - 1])}`
            : "Aucun semestre chargé";
        return (
          <Section key={code} title={index.label_fr} testId={`rates-${code}`} id={code}>
            <p className="mb-2 text-sm text-zinc-600 dark:text-zinc-400">
              <a href={index.legal_url} className="underline underline-offset-4" target="_blank" rel="noopener noreferrer">
                {index.legal_basis}
              </a>
            </p>
            {ecb ? (
              <InfoNote testId="ecb-status">
                {span}. Sauf disposition contraire (qui ne peut fixer un taux inférieur à trois fois le taux de l&apos;intérêt
                légal), le taux des pénalités de retard entre professionnels est le taux de la BCE majoré de 10 points de
                pourcentage ; le taux de la BCE retenu pour un semestre est celui en vigueur au 1er janvier ou au 1er juillet
                (art. L441-10 II du code de commerce). Les valeurs ci-dessous sont celles de la BCE, sans ces 10 points.
                Chaque valeur vient de l&apos;avis
                publié chaque mois au Journal officiel de l&apos;Union européenne (série C), qui donne le taux « au 1er » du
                mois ; ces avis ne donnent pas la date à laquelle la BCE a changé son taux, et Collectoo n&apos;en déduit
                aucune valeur entre deux avis.{loaded.length > 0 ? ` Avant le ${semesterLabel(loaded[0])} : non chargé.` : ""}
              </InfoNote>
            ) : (
              <InfoNote testId={`legal-status-${code}`}>
                {span}, chacun d&apos;après l&apos;arrêté qui le fixe.
                {loaded.length > 0 ? ` Avant le ${semesterLabel(loaded[0])} : non chargé.` : ""}
              </InfoNote>
            )}
            <ul className="flex flex-col divide-y divide-zinc-200 dark:divide-zinc-800">
              {table.slice(0, RECENT).map((s) => (
                <Semester key={s.semester} s={s} ecb={ecb} />
              ))}
            </ul>
            {table.length > RECENT ? (
              <details className="mt-3 rounded-md border border-zinc-200 p-3 dark:border-zinc-800" data-testid="rates-older">
                <summary className="cursor-pointer text-sm font-medium" data-testid="rates-older-toggle">
                  {olderSummary(table.slice(RECENT))}
                </summary>
                <ul className="flex flex-col divide-y divide-zinc-200 dark:divide-zinc-800">
                  {table.slice(RECENT).map((s) => (
                    <Semester key={s.semester} s={s} ecb={ecb} />
                  ))}
                </ul>
              </details>
            ) : null}
            {others.length > 0 ? (
              <details className="mt-3 rounded-md border border-zinc-200 p-3 dark:border-zinc-800">
                <summary className="cursor-pointer text-sm font-medium">
                  Autres avis mensuels relevés ({others.length}, non utilisés pour les pénalités L441-10)
                </summary>
                <ul className="flex flex-col divide-y divide-zinc-200 dark:divide-zinc-800">
                  {others.map((r) => (
                    <li key={r.id} className="flex flex-col gap-2 py-3" data-testid="rate-observation" data-day={r.valid_from}>
                      <div className="flex flex-wrap items-baseline justify-between gap-2">
                        <span className="font-medium">
                          Au {firstOfMonth(r.valid_from)}{" "}
                          <span className="font-normal text-zinc-600 dark:text-zinc-400">({semesterLabel(semesterOf(r.valid_from))})</span>
                        </span>
                        <span className="font-semibold tabular-nums" data-testid="rate-value">
                          {formatRateMicro(r.rate)}
                        </span>
                      </div>
                      <Source r={r} />
                    </li>
                  ))}
                </ul>
              </details>
            ) : null}
          </Section>
        );
      })}
    </WidePage>
  );
}
