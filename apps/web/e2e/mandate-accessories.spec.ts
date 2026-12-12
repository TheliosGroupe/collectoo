import { expect, test } from "@playwright/test";
import { createMandate, createMember, createTenant } from "./support/admin";
import { loginAsStaff } from "./support/session";
import { reviewShot } from "./screenshot";

/**
 * M3a-3 (design docs/design/m3-calculation.md §13, D3, D4; plan docs/design/m3a-3-plan.md §6): on the client's page, each
 * mandate's « Accessoires réclamés » — one explicit choice per accessory, none pre-selected (CPCE R124-3 1°), the
 * treatment before our cut-off, the mandate's clause, from tomorrow at the earliest — and the client's « Taux des
 * pénalités (CGV) » by the invoices' issue date, with the CGV. Synthetic data.
 */

/** Tomorrow in Europe/Paris (YYYY-MM-DD): the earliest start of a choice of accessories. */
function parisTomorrow(): string {
  const today = new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Paris" }).format(new Date());
  const [y, m, d] = today.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d + 1)).toISOString().slice(0, 10);
}
const fr = (iso: string) => iso.split("-").reverse().join("/");

test("an admin chooses the accessories a mandate claims and records the client's CGV rate", async ({ page }, testInfo) => {
  test.setTimeout(120_000);
  const tenant = await createTenant();
  await createMandate(tenant);
  await loginAsStaff(page, await createMember(tenant.servicerId, "admin"));
  await page.goto(`/backoffice/clients/${tenant.clientId}/reversement`);

  const section = page.getByTestId("mandate-accessories");
  await expect(section.getByTestId("accessories-current")).toContainText(
    "Aucun choix en vigueur : seuls le principal et les montants déclarés par le cédant sont réclamés.",
  );

  // one explicit choice per accessory: nothing is checked when the form opens
  await section.getByText("Choisir les accessoires réclamés").click();
  const form = section.getByTestId("accessories-form");
  await expect(form.locator('input[type="radio"]:checked')).toHaveCount(0);
  await expect(form.locator('input[type="radio"][value="claimed"]')).toHaveCount(10);
  for (const c of ["late_penalty", "b2b_flat_indemnity"]) {
    await form.getByTestId(`accessory-${c}`).getByLabel("Réclamé", { exact: true }).check();
  }
  for (const c of [
    "contractual_interest",
    "late_interest",
    "legal_interest",
    "capitalised_interest",
    "statutory_indemnity",
    "contractual_indemnity",
    "procedure_cost",
    "enforcement_cost",
  ]) {
    await form.getByTestId(`accessory-${c}`).getByLabel("Non réclamé").check();
  }
  // M3b-2 review round 13: « Oui » before the cut-off concerns the claimed accessories each file's pack computes
  await expect(form).toContainText(
    "Avec « Oui », s'ils sont réclamés : pour les factures professionnelles, pénalités de retard, indemnité forfaitaire pour frais de recouvrement, depuis leur point de départ légal ; pour les factures de particuliers, intérêts au taux légal, seulement depuis une mise en demeure prouvée ; pour toute autre créance, dont les prêts, seuls les montants déclarés par le cédant.",
  );
  await form.getByLabel("Clause du mandat").fill("art. 4.2 — Accessoires");
  await expect(form.getByLabel("À partir du")).toHaveValue(parisTomorrow());
  await form.getByRole("button", { name: "Enregistrer les accessoires" }).click();
  const next = section.getByTestId("accessories-next");
  await expect(next).toContainText(`À partir du ${fr(parisTomorrow())}`);
  await expect(next).toContainText(
    "Accessoires réclamés selon le mandat, art. 4.2 — Accessoires : Pénalités de retard, Indemnité forfaitaire pour frais de recouvrement.",
  );
  await expect(next).toContainText("Avant la date de reprise (dossiers repris pendant que ce choix est en vigueur) : seuls les montants déclarés par le cédant.");

  // the client's CGV: a rate as written, for the invoices issued from a date, with the CGV
  const cgv = page.getByTestId("creditor-terms");
  await expect(cgv).toContainText("Aucune clause enregistrée");
  await cgv.getByText("Enregistrer la clause des CGV").click();
  const cgvForm = cgv.getByTestId("creditor-terms-form");
  await cgvForm.getByLabel("Taux des CGV", { exact: true }).check();
  await cgvForm.getByLabel(/^Taux des CGV \(% par an/).fill("10,5");
  await cgvForm.getByLabel("Pour les factures émises à partir du").fill("2026-01-01");
  await cgvForm.getByRole("button", { name: "Enregistrer la clause" }).click();
  await expect(cgv.getByTestId("creditor-terms-current")).toContainText(
    "Pénalités : taux des CGV 10,50 % (factures émises à partir du 01/01/2026).",
  );

  // the review screenshot: the page reloaded, the form opened again — still nothing pre-selected
  await page.reload();
  await section.getByText("Choisir les accessoires réclamés").click();
  await expect(form.locator('input[type="radio"]:checked')).toHaveCount(0);
  await section.scrollIntoViewIfNeeded();
  await reviewShot(page, testInfo, "m3-mandate-accessories");
});

test("a collector reads the accessories and the CGV, with no form", async ({ page }) => {
  test.setTimeout(120_000);
  const tenant = await createTenant();
  await createMandate(tenant);
  await loginAsStaff(page, await createMember(tenant.servicerId, "collector"));
  await page.goto(`/backoffice/clients/${tenant.clientId}/reversement`);
  await expect(page.getByTestId("mandate-accessories")).toBeVisible();
  await expect(page.getByTestId("creditor-terms")).toBeVisible();
  await expect(page.getByTestId("accessories-form")).toHaveCount(0);
  await expect(page.getByTestId("creditor-terms-form")).toHaveCount(0);
});
