import { expect, type Locator, test } from "@playwright/test";
import { createMember, createTenant, type Tenant } from "./support/admin";
import { loginAsStaff } from "./support/session";
import { reviewShot } from "./screenshot";

/**
 * M3a-1 (ROADMAP M3-01; plan docs/design/m3a-1-plan.md §2.5): « Taux », read-only. Every staff member reads the legal
 * rates (CMF L313-2) semester by semester and the ECB rate at 1 January / 1 July (C. com. L441-10 II), each value with
 * its source link and its verbatim quote; a semester without a row reads « Non chargé »; from 1 June / 1 December the
 * next semester's missing rate is announced. The values asserted are the loaded arrêtés' and OJ notices'.
 */
let tenant: Tenant;

test.beforeAll(async () => {
  tenant = await createTenant();
});

/** The semesters loaded for an index, none missing in between. */
type Span = { first: string; last: string };
/**
 * What is loaded. A later load changes its index's line here and no other line of this file: the rows, their number, the
 * sentence that states them and the banner are all worked out from these spans.
 */
const LEGAL: Span = { first: "2015-H1", last: "2027-H1" }; // arrêté of 17 December 2026
const ECB: Span = { first: "2019-H1", last: "2026-H2" }; // OJ notice of 1 July 2026; 1 January 2027 is awaited
/** The semesters listed open, the latest first (page.tsx RECENT). */
const RECENT = 4;

/** « 2026-H2 » → its rank, one more per semester. */
function rank(semester: string): number {
  return Number(semester.slice(0, 4)) * 2 + (semester.endsWith("H1") ? 0 : 1);
}

/** « 2027-H1 » → « 1ᵉʳ semestre 2027 ». */
function inFrench(semester: string): string {
  return `${semester.endsWith("H1") ? "1ᵉʳ" : "2ᵉ"} semestre ${semester.slice(0, 4)}`;
}

/**
 * How many semesters « Taux » must show as « Non chargé » today for an index loaded to `last`: every one after it
 * through today's, and the next one from 1 June / 1 December (public.rate_semesters_missing's window). None while the
 * loaded rows are ahead of today.
 */
function missingToday({ last }: Span): number {
  const today = new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Paris" }).format(new Date());
  const month = Number(today.slice(5, 7));
  const current = rank(`${today.slice(0, 4)}-H${month <= 6 ? 1 : 2}`);
  return Math.max(0, (month === 6 || month === 12 ? current + 1 : current) - rank(last));
}

/** A semester's row, its fold opened when it is among the earlier ones: which ones are depends on the day. */
async function semesterRow(section: Locator, semester: string): Promise<Locator> {
  const row = section.locator(`[data-testid="rate-semester"][data-semester="${semester}"]`);
  await expect(row).toHaveCount(1);
  if (!(await row.isVisible())) await section.getByTestId("rates-older-toggle").click();
  await expect(row).toBeVisible();
  return row;
}

/**
 * An index's section: the sentence that states its span, every semester of the span loaded, those after it missing; the
 * latest four open, the rest folded.
 */
async function expectTable(section: Locator, span: Span): Promise<void> {
  const rows = section.locator('[data-testid="rate-semester"]');
  const loaded = rank(span.last) - rank(span.first) + 1;
  const missing = missingToday(span);
  await expect(section.getByTestId(/^(legal|ecb)-status/)).toContainText(
    `${loaded} semestres chargés, du ${inFrench(span.first)} au ${inFrench(span.last)}`,
  );
  await expect(rows.and(section.locator('[data-status="loaded"]'))).toHaveCount(loaded);
  await expect(rows.and(section.locator('[data-status="missing"]'))).toHaveCount(missing);
  await expect(section.getByTestId("rates-older").locator('[data-testid="rate-semester"]')).toHaveCount(
    loaded + missing - RECENT,
  );
}

test("a collector reads the legal and ECB rates with their sources", async ({ page }, testInfo) => {
  test.setTimeout(120_000);
  await loginAsStaff(page, await createMember(tenant.servicerId, "collector"));
  await page.getByTestId("rates-link").click();
  await expect(page).toHaveURL(/\/backoffice\/taux$/);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Taux");

  const consumer = page.getByTestId("rates-legal_rate_consumer_creditor");
  const other = page.getByTestId("rates-legal_rate_other");
  const ecb = page.getByTestId("rates-ecb_mro");
  await expectTable(consumer, LEGAL);
  await expectTable(other, LEGAL);
  await expectTable(ecb, ECB);

  // 2027-H1: the arrêté of 17 December 2026, its verbatim quote unfolded
  const h2027 = await semesterRow(other, "2027-H1");
  await expect(h2027.getByTestId("rate-value")).toHaveText("3,33 %");
  await expect(h2027.getByRole("link", { name: /Arrêté du 17 décembre 2026/ })).toHaveAttribute(
    "href",
    "https://librejustice.fr/norm/fr/arrete-du-17-decembre-2026-relatif-a-la-fixation-du-taux-de-l-interet-legal",
  );
  await expect(h2027).toContainText("JORF n°0300 du 24 décembre 2026, NOR ECOT2635111A · publié le 24/12/2026 · lu le 27/12/2026");
  await h2027.getByText("Citation").click();
  await expect(h2027.getByTestId("rate-quote")).toContainText("Pour le premier semestre 2027, le taux de l'intérêt légal est fixé :");
  await expect(h2027.getByTestId("rate-quote")).toContainText("2° Pour tous les autres cas : à 3,33 %.");
  await expect((await semesterRow(consumer, "2027-H1")).getByTestId("rate-value")).toHaveText("7,57 %");

  // the banner names the indices awaited, and no other
  const banner = page.getByTestId("rates-banner");
  const awaited = { legal: missingToday(LEGAL) > 0, ecb: missingToday(ECB) > 0 };
  await expect(banner).toHaveCount(awaited.legal || awaited.ecb ? 1 : 0);
  if (awaited.legal || awaited.ecb) {
    const text = await banner.innerText();
    expect(text.includes("Taux de la BCE (opérations principales de refinancement)")).toBe(awaited.ecb);
    expect(text.includes("Taux de l'intérêt légal — autres cas")).toBe(awaited.legal);
  }

  // the review screenshot: the page as it opens (the latest four semesters of each index, one quote unfolded)
  await page.evaluate(() => window.scrollTo(0, 0));
  await reviewShot(page, testInfo, "m3-rates");

  await expect((await semesterRow(consumer, "2026-H2")).getByTestId("rate-value")).toHaveText("6,84 %");
  const h2026 = await semesterRow(other, "2026-H2");
  await expect(h2026.getByTestId("rate-value")).toHaveText("2,75 %");
  await expect(h2026.getByRole("link", { name: /Arrêté du 26 juin 2026/ })).toHaveAttribute(
    "href",
    "https://librejustice.fr/norm/fr/arrete-du-26-juin-2026-relatif-a-la-fixation-du-taux-de-l-interet-legal",
  );
  const h2025 = await semesterRow(other, "2025-H2");
  await expect(h2025.getByTestId("rate-value")).toHaveText("2,76 %");
  await h2025.getByText("Citation").click();
  await expect(h2025.getByTestId("rate-quote")).toContainText("2° Pour tous les autres cas : à 2,76 %.");

  // the earlier semesters, folded
  await expect((await semesterRow(other, "2015-H1")).getByTestId("rate-value")).toHaveText("0,93 %");
  await expect((await semesterRow(consumer, "2015-H1")).getByTestId("rate-value")).toHaveText("4,06 %");

  // ECB at 1 January / 1 July; the other monthly notices folded apart
  await expect((await semesterRow(ecb, "2023-H1")).getByTestId("rate-value")).toHaveText("2,50 %");
  // L441-10 II in full: the default penalty rate is the ECB rate plus 10 points, the values shown are the ECB's
  await expect(ecb.getByTestId("ecb-status")).toContainText("majoré de 10 points de pourcentage");
  await expect(ecb.getByTestId("ecb-status")).toContainText("sans ces 10 points");
  await ecb.getByText("Autres avis mensuels").click();
  const aug2022 = ecb.locator('[data-testid="rate-observation"][data-day="2022-08-01"]');
  await expect(aug2022.getByTestId("rate-value")).toHaveText("0,50 %");
  await expect(aug2022).toContainText("rectificatif");
});
