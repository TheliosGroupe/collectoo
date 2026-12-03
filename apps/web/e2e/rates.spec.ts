import { expect, test } from "@playwright/test";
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

/**
 * The semesters « Taux » must show as « Non chargé » today (public.rate_semesters_missing's rule on the loaded rows,
 * 2015-H1 → 2026-H2): every semester after 2026-H2 through today's, and the next one from 1 June / 1 December.
 */
function missingToday(): number {
  const today = new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Paris" }).format(new Date());
  const year = Number(today.slice(0, 4));
  const month = Number(today.slice(5, 7));
  const index = (y: number, half: number) => y * 2 + half; // half 0 = H1, 1 = H2
  const current = index(year, month <= 6 ? 0 : 1);
  const shown = month === 6 || month === 12 ? current + 1 : current;
  return Math.max(0, shown - index(2026, 1));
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
  // the latest four semesters are shown, the earlier ones folded: with two semesters or more « Non chargé » above
  // 2026-H2 and 2026-H1, 2025-H2 is folded (and 2026-H2 with four), so they are opened first
  const folded = missingToday() >= 2;
  await expect(other.getByTestId("rates-older").locator('[data-semester="2025-H2"]')).toHaveCount(folded ? 1 : 0);
  if (folded) await other.getByTestId("rates-older-toggle").click();

  const h2026 = other.locator('[data-testid="rate-semester"][data-semester="2026-H2"]');
  await expect(h2026.getByTestId("rate-value")).toHaveText("2,75 %");
  await expect(h2026.getByRole("link", { name: /Arrêté du 26 juin 2026/ })).toHaveAttribute(
    "href",
    "https://librejustice.fr/norm/fr/arrete-du-26-juin-2026-relatif-a-la-fixation-du-taux-de-l-interet-legal",
  );
  const c2026 = consumer.locator('[data-testid="rate-semester"][data-semester="2026-H2"]');
  await expect(c2026.getByTestId("rate-value")).toHaveText("6,84 %");

  // the verbatim quote unfolds
  const h2025 = other.locator('[data-testid="rate-semester"][data-semester="2025-H2"]');
  await expect(h2025.getByTestId("rate-value")).toHaveText("2,76 %");
  await h2025.getByText("Citation").click();
  await expect(h2025.getByTestId("rate-quote")).toContainText("2° Pour tous les autres cas : à 2,76 %.");

  if (missingToday() > 0) await expect(page.getByTestId("rates-banner")).toBeVisible();
  else await expect(page.getByTestId("rates-banner")).toHaveCount(0);

  // the review screenshot: the page as it opens (the latest four semesters of each index, one quote unfolded)
  await page.evaluate(() => window.scrollTo(0, 0));
  await reviewShot(page, testInfo, "m3-rates");

  // the earlier semesters are folded: open them
  if (!folded) await other.getByTestId("rates-older-toggle").click();
  await consumer.getByTestId("rates-older-toggle").click();
  const h2015 = other.locator('[data-testid="rate-semester"][data-semester="2015-H1"]');
  await expect(h2015.getByTestId("rate-value")).toHaveText("0,93 %");
  await expect(consumer.locator('[data-testid="rate-semester"][data-semester="2015-H1"]').getByTestId("rate-value")).toHaveText(
    "4,06 %",
  );
  // 24 semesters 2015-H1 → 2026-H2, none missing in between
  await expect(other.locator('[data-testid="rate-semester"][data-status="loaded"]')).toHaveCount(24);
  await expect(other.locator('[data-testid="rate-semester"][data-status="missing"]')).toHaveCount(missingToday());

  // ECB at 1 January / 1 July; the other monthly notices folded apart
  await ecb.getByTestId("rates-older-toggle").click();
  const e2023 = ecb.locator('[data-testid="rate-semester"][data-semester="2023-H1"]');
  await expect(e2023.getByTestId("rate-value")).toHaveText("2,50 %");
  await expect(ecb.locator('[data-testid="rate-semester"][data-status="loaded"]')).toHaveCount(16);
  await expect(ecb.getByTestId("ecb-status")).toContainText("16 semestres");
  // L441-10 II in full: the default penalty rate is the ECB rate plus 10 points, the values shown are the ECB's
  await expect(ecb.getByTestId("ecb-status")).toContainText("majoré de 10 points de pourcentage");
  await expect(ecb.getByTestId("ecb-status")).toContainText("sans ces 10 points");
  await ecb.getByText("Autres avis mensuels").click();
  const aug2022 = ecb.locator('[data-testid="rate-observation"][data-day="2022-08-01"]');
  await expect(aug2022.getByTestId("rate-value")).toHaveText("0,50 %");
  await expect(aug2022).toContainText("rectificatif");
});
