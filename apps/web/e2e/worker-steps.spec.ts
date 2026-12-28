import { devices, expect, test, type Page } from "@playwright/test";
import { type ChildProcessWithoutNullStreams, spawn } from "node:child_process";
import { readFileSync } from "node:fs";
import path from "node:path";
import { adminClient, createMandate, createMember, createTenant, type Tenant } from "./support/admin";
import { camt053Lines, ibanFr } from "./support/camt";
import { loginAsStaff } from "./support/session";

/**
 * M3b-1 follow-up: a page opened between two steps of the worker follows it, with no reload by hand. One statement (a
 * payment of a file by its reference, a bank charge, a return nobody can name) is imported while each of its steps — the
 * import, the matching, the debit job, the allocation — is held in turn: a psql session of the local stack holds the
 * advisory lock the step's job takes first, so the page is open before the step on any machine, however fast or loaded.
 *  - « Débits et retours », opened before the import, lists the lines once it is done, then what the debit job made of
 *    them (the return left to ops with its reason, the charge booked by itself);
 *  - the payment's page, opened before the matching, says « Rapprochement en cours » beside « Sans dossier », then
 *    follows the matching and the allocation;
 *  - « Paiements à traiter », opened before the matching, lists the payment, which leaves it once matched; its tab
 *    « Rapprochés », opened before the allocation, shows the payment matched, then « Imputé »;
 *  - the file's page, opened between the matching and the allocation, says « Recalcul en cours… », never « Calcul à
 *    jour », of the figures from before the payment, then shows those after it.
 * The worker runs every queue in turn, so a held step holds them all: this spec's project runs after the others, alone
 * (playwright.config.ts), and opens a desktop and a phone itself. Synthetic data.
 */
const FIXTURE = {
  name: "Créances suivi.csv",
  mimeType: "text/csv",
  buffer: readFileSync(path.resolve(__dirname, "fixtures/factures-imputation.csv")),
};
const BANK_IBAN = ibanFr(717171);
/** What the worker's next steps are given to finish once let go (the queue is this spec's alone). */
const STEP = { timeout: 60_000 };

/** The database of the local stack under test (`supabase status`: the API's port + 1), never another one. */
function localDb(): string {
  const api = new URL(process.env.NEXT_PUBLIC_SUPABASE_URL ?? "http://127.0.0.1:54321");
  const db = process.env.DB_URL ?? "postgresql://postgres:postgres@127.0.0.1:54322/postgres";
  const u = new URL(db);
  if (![api, u].every((x) => ["127.0.0.1", "localhost"].includes(x.hostname)) || Number(u.port) !== Number(api.port) + 1)
    throw new Error(`worker-steps.spec.ts holds the worker's locks on the local stack only, not ${u.host}`);
  return db;
}

/** Holds a step of the worker before it runs: the advisory lock its job takes first, by a session kept open until it is
 * let go (idempotent). */
async function hold(key: string): Promise<() => Promise<void>> {
  if (!/^[a-z_]+:[0-9a-f-]{36}$/.test(key)) throw new Error(`not a lock's key: ${key}`);
  const session: ChildProcessWithoutNullStreams = spawn("psql", [localDb(), "-X", "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1"]);
  const ended = new Promise<void>((resolve) => session.once("close", () => resolve()));
  const held = new Promise<void>((resolve, reject) => {
    session.stdout.on("data", (d: Buffer) => (d.toString().includes("held") ? resolve() : undefined));
    session.once("close", (code) => reject(new Error(`psql ended (${code}) before it held ${key}`)));
  });
  session.stdin.write(`begin;\nselect 'held' from (select pg_advisory_xact_lock(hashtext('${key}'))) x;\n`);
  await held;
  return async () => {
    if (session.exitCode === null && !session.stdin.writableEnded) session.stdin.end("rollback;\n");
    await ended;
  };
}

/** Marks the document as opened: a reload, by hand or by the test, would lose the mark; the page's own refresh keeps it. */
const mark = (page: Page) => page.evaluate(() => void Object.assign(window, { openedOnce: true }));
const neverReloaded = (page: Page) => page.evaluate(() => "openedOnce" in window);

async function boardAndConfirm(page: Page) {
  await page.goto("/backoffice/reprises/nouveau");
  await page.getByLabel("Date d'arrêté du portefeuille").fill("2026-09-30");
  await page.getByLabel("Fichiers").setInputFiles(FIXTURE);
  await page.getByLabel("Encours restant dû à la date d'arrêté (€)").fill("4 800,00");
  await page.getByLabel("Nombre de lignes du fichier").fill("8");
  await page.getByRole("button", { name: "Déposer et analyser" }).click();
  const status = page.getByTestId("batch-status");
  await expect(status).toHaveText("Mapping à valider", STEP);
  await page.getByRole("button", { name: "Valider le mapping" }).click();
  await expect(status).toHaveText("Prêt à intégrer", STEP);
  await page.getByRole("button", { name: "Intégrer le lot" }).click();
  await expect(status).toHaveText("Intégré, à confirmer", STEP);
  await page.getByRole("button", { name: "Confirmer le lot" }).click();
  await expect(status).toHaveText("Confirmé", STEP);
}

/** The client's CGV « 3 × le taux légal », so the file's card computes. */
async function recordCgv(page: Page, tenant: Tenant) {
  await page.goto(`/backoffice/clients/${tenant.clientId}/reversement`);
  const cgv = page.getByTestId("creditor-terms");
  await cgv.getByText("Enregistrer la clause des CGV").click();
  const form = cgv.getByTestId("creditor-terms-form");
  await form.getByLabel("Multiple du taux légal (CGV)", { exact: true }).check();
  await form.getByLabel(/^Multiple du taux d'intérêt légal/).fill("3");
  await form.getByLabel("Pour les factures émises à partir du").fill("2025-01-01");
  await form.getByRole("button", { name: "Enregistrer la clause" }).click();
  await expect(cgv.getByTestId("creditor-terms-current")).toContainText("3 fois le taux d'intérêt légal");
}

/** The file of client account C2929 (one invoice of 1 000,00 €) and its payment reference. */
async function fileOf(tenant: Tenant): Promise<{ id: string; rf: string }> {
  const admin = adminClient();
  const { data: account, error } = await admin
    .from("account")
    .select("id")
    .eq("portfolio_id", tenant.portfolioId)
    .eq("external_ref", "C2929")
    .single();
  if (error) throw error;
  const { data: ref, error: e2 } = await admin
    .from("payment_reference")
    .select("rf")
    .eq("account_id", account.id)
    .eq("status", "active")
    .single();
  if (e2) throw e2;
  return { id: account.id as string, rf: ref.rf as string };
}

test("pages opened before the worker's next step follow it: payment, file, debits", async ({ page: desk, browser }) => {
  test.setTimeout(600_000);
  const tenant = await createTenant();
  await createMandate(tenant);
  const admin = adminClient();
  const { data: bank, error } = await admin
    .from("bank_account")
    .insert({
      organization_id: tenant.servicerId,
      iban: BANK_IBAN,
      currency: "EUR",
      label: "Fonds de tiers – Banque S",
      feed: "camt053",
      opened_on: "2026-01-01",
    })
    .select("id")
    .single();
  if (error) throw error;
  await loginAsStaff(desk, await createMember(tenant.servicerId, "admin"));
  await boardAndConfirm(desk);
  await recordCgv(desk, tenant);
  const file = await fileOf(tenant);
  const phone = await browser.newContext({ ...devices["Pixel 7"], baseURL: test.info().project.use.baseURL });
  const hand = await phone.newPage();
  await loginAsStaff(hand, await createMember(tenant.servicerId, "ops_manager"));

  // the file's status with nothing pending: « Calcul à jour », or « Provisoire : … » once a semester's rate is missing
  const statusOf = (p: Page) => p.getByTestId("calc-card").getByTestId("calc-status");
  await desk.goto(`/backoffice/dossiers/${file.id}`);
  await expect(statusOf(desk)).toHaveText(/^(Calcul à jour|Provisoire)/, STEP);
  await expect(desk.getByTestId("calc-card")).not.toContainText("Recalcul en cours…", STEP);
  const settled = (await statusOf(desk).textContent()) ?? "";
  await expect(desk.getByTestId("calc-row-principal")).toContainText("1 000,00 €");

  const holds: (() => Promise<void>)[] = [];
  const held = async (key: string) => {
    const letGo = await hold(key);
    holds.push(letGo);
    return letGo;
  };
  try {
    const letImport = await held(`bank_import:${bank.id}`);
    const letMatch = await held(`payments_match:${tenant.servicerId}`);
    const letDebits = await held(`debits:${tenant.servicerId}`);
    const letAllocate = await held(`payments:${tenant.servicerId}`);

    await desk.goto("/backoffice/encaissements");
    const form = desk.getByTestId("statement-upload");
    await form.getByLabel("Relevé CAMT.053 (XML)").setInputFiles({
      name: "releve-suivi.xml",
      mimeType: "application/xml",
      buffer: Buffer.from(
        camt053Lines(
          BANK_IBAN,
          "2026-11-16",
          [{ ref: "WS-1", amountMinor: BigInt(30000), name: "DIALLO", iban: ibanFr(37), rf: file.rf }],
          [
            { ref: "WS-2", amountMinor: BigInt(4500), kind: "return", e2e: "E2E-INCONNU-0001" },
            { ref: "WS-3", amountMinor: BigInt(1200), kind: "fee" },
          ],
          BigInt(0),
        ),
        "utf-8",
      ),
    });
    await form.getByRole("button", { name: "Importer le relevé" }).click();
    await expect(desk).toHaveURL(/\/backoffice\/encaissements\/releves\/[0-9a-f-]{36}$/, STEP);

    // the import held: « Débits et retours » (its lines to classify on the desk, the bank's charges on the phone)
    const toClassify = await desk.context().newPage();
    const charges = await phone.newPage();
    await toClassify.goto("/backoffice/encaissements/debits");
    await charges.goto("/backoffice/encaissements/debits?onglet=frais");
    for (const p of [toClassify, charges]) {
      await expect(p.getByTestId("debit-list")).toContainText("Aucune ligne.");
      await mark(p);
    }
    await letImport();
    await expect(toClassify.getByTestId("debit-row")).toHaveCount(1, STEP);
    await expect(toClassify.getByTestId("debit-row")).toContainText("45,00");
    await expect(charges.getByTestId("debit-row")).toHaveCount(1, STEP);
    await expect(charges.getByTestId("debit-row")).toContainText("12,00");
    // the debit job held: no reason said yet, the charge still listed
    await expect(toClassify.getByTestId("debit-review")).toHaveCount(0);

    // the matching held: the payment has neither a file nor a reason
    const { data: payment, error: e2 } = await admin
      .from("payment")
      .select("id, status, review_reason")
      .eq("organization_id", tenant.servicerId)
      .single();
    if (e2) throw e2;
    expect(payment).toMatchObject({ status: "unmatched", review_reason: null });
    for (const [p, viewport] of [[desk, "desktop"], [hand, "mobile"]] as const) {
      await p.goto(`/backoffice/encaissements/paiements/${payment.id as string}`);
      await expect(p.getByTestId("payment-status")).toHaveText("Sans dossier");
      await expect(p.getByTestId("payment-reason")).toHaveText("Rapprochement en cours");
      await mark(p);
      await shot(p, "m3-payment-matching", viewport);
    }
    // « Paiements à traiter » too: the payment waits there for the matching rules, then leaves it for « Rapprochés »
    const queueDesk = await desk.context().newPage();
    const queueHand = await phone.newPage();
    for (const p of [queueDesk, queueHand]) {
      await p.goto("/backoffice/encaissements/a-traiter");
      await expect(p.getByTestId("queue-card")).toHaveCount(1);
      await expect(p.getByTestId("queue-card")).toContainText("DIALLO");
      await mark(p);
    }
    await letMatch();
    for (const p of [queueDesk, queueHand]) {
      await expect(p.getByText("Aucun paiement à traiter : tous les encaissements sont rattachés à un dossier.")).toBeVisible(STEP);
      await expect(p.getByTestId("queue-card")).toHaveCount(0);
      expect(await neverReloaded(p)).toBe(true);
    }
    for (const p of [desk, hand]) {
      await expect(p.getByTestId("payment-status")).toHaveText("Rapproché, non imputé", STEP);
      await expect(p.getByTestId("payment-reason")).toHaveText("Imputation en cours");
    }

    // the allocation held: « Rapprochés » names the rule that matched the payment, never « Imputé »
    for (const p of [queueDesk, queueHand]) {
      await p.goto("/backoffice/encaissements/a-traiter?onglet=rapproches");
      await expect(p.getByTestId("queue-card")).toHaveCount(1);
      await expect(p.getByTestId("queue-reason")).toHaveText("Référence RF (zone structurée)");
      await mark(p);
    }
    // the file's page, its figures from before the payment
    const fileDesk = await desk.context().newPage();
    const fileHand = await phone.newPage();
    for (const [p, viewport] of [[fileDesk, "desktop"], [fileHand, "mobile"]] as const) {
      await p.goto(`/backoffice/dossiers/${file.id}`);
      const card = p.getByTestId("calc-card");
      await expect(card).toContainText("Recalcul en cours…");
      await expect(card).not.toContainText("Calcul à jour");
      await expect(p.getByTestId("calc-row-principal")).toContainText("1 000,00 €");
      await mark(p);
      await shot(p, "m3-file-recalculating", viewport);
    }

    await letDebits();
    await letAllocate();
    // the debit job: nobody can name the return's payment (ops), the bank's charge is booked by itself
    await expect(toClassify.getByTestId("debit-review")).toHaveCount(1, STEP);
    await expect(charges.getByTestId("debit-list")).toContainText("Aucune ligne.", STEP);
    // the allocation, then the engine's calculation after it
    for (const p of [desk, hand]) await expect(p.getByTestId("payment-status")).toHaveText("Imputé", STEP);
    for (const p of [queueDesk, queueHand]) await expect(p.getByTestId("queue-reason")).toHaveText("Imputé", STEP);
    for (const p of [fileDesk, fileHand]) {
      await expect(p.getByTestId("calc-row-principal")).toContainText("700,00 €", STEP);
      await expect(statusOf(p)).toHaveText(settled, STEP);
      await expect(p.getByTestId("calc-card")).not.toContainText("Recalcul en cours…");
    }
    for (const p of [toClassify, charges, desk, hand, queueDesk, queueHand, fileDesk, fileHand]) expect(await neverReloaded(p)).toBe(true);
  } finally {
    for (const letGo of holds) await letGo();
    await phone.close();
  }
});

/** A full-page screenshot under docs/screenshots/<name>-<desktop|mobile>.png (this one project takes both). */
async function shot(page: Page, name: string, viewport: "desktop" | "mobile") {
  await page.screenshot({ path: path.resolve(__dirname, "../../../docs/screenshots", `${name}-${viewport}.png`), fullPage: true });
}
