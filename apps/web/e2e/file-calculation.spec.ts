import { expect, test, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";
import { adminClient, createClientDocument, createMandate, createMember, createTenant, type Tenant } from "./support/admin";
import { camt053, ibanFr } from "./support/camt";
import { firstMissingSemester } from "./support/semesters";
import { loginAsStaff } from "./support/session";
import { expectOwnImport } from "./support/statements";
import { reviewElementShot, reviewShot } from "./screenshot";

/**
 * M3b-1 (design docs/design/m3-calculation.md §13, §17 row M3b-1; plan docs/design/m3b-1-plan.md §6): a boarded B2B
 * file's page shows « Solde et calcul » (the engine's figures beside the ledger's, « Calcul indicatif » while the
 * b2b_invoice pack is to validate — never a balance owed), « Faits de calcul » and « Conditions ». The client's CGV
 * clause « 3 × le taux légal » is recorded on the client's page (« Multiple du taux légal »); a judgment recorded in
 * « Faits de calcul » turns the card « Hors calcul » within seconds (the engine queue, no reload by hand); « Corriger »
 * brings it back. Synthetic data; the worker consumes the engine queue during the run (scripts/e2e.sh, CI).
 */
const FIXTURE = {
  name: "Créances calcul.csv",
  mimeType: "text/csv",
  buffer: readFileSync(path.resolve(__dirname, "fixtures/factures-imputation.csv")),
};

function parisToday(): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Paris" }).format(new Date());
}
const fr = (iso: string) => iso.split("-").reverse().join("/");

async function boardAndConfirm(page: Page) {
  await page.goto("/backoffice/reprises/nouveau");
  await page.getByLabel("Date d'arrêté du portefeuille").fill("2026-09-30");
  await page.getByLabel("Fichiers").setInputFiles(FIXTURE);
  await page.getByLabel("Encours restant dû à la date d'arrêté (€)").fill("4 800,00");
  await page.getByLabel("Nombre de lignes du fichier").fill("8");
  await page.getByRole("button", { name: "Déposer et analyser" }).click();
  const status = page.getByTestId("batch-status");
  await expect(status).toHaveText("Mapping à valider", { timeout: 60_000 });
  await page.getByRole("button", { name: "Valider le mapping" }).click();
  await expect(status).toHaveText("Prêt à intégrer", { timeout: 60_000 });
  await page.getByRole("button", { name: "Intégrer le lot" }).click();
  await expect(status).toHaveText("Intégré, à confirmer", { timeout: 60_000 });
  await page.getByRole("button", { name: "Confirmer le lot" }).click();
  await expect(status).toHaveText("Confirmé", { timeout: 60_000 });
}

/** The file of client account C2929 (one invoice of 1 000,00 €, due 11/03/2026) and a document of that file. */
async function fileAndEvidence(tenant: Tenant): Promise<{ id: string; document: string }> {
  const admin = adminClient();
  const { data: account, error } = await admin
    .from("account")
    .select("id, organization_id, client_organization_id")
    .eq("portfolio_id", tenant.portfolioId)
    .eq("external_ref", "C2929")
    .single();
  if (error) throw error;
  const document = randomUUID();
  const { error: e2 } = await admin.from("document").insert({
    id: document,
    organization_id: account.organization_id,
    client_organization_id: account.client_organization_id,
    account_id: account.id,
    kind: "evidence",
    storage_bucket: "documents",
    storage_path: `account/${account.id}/${document}.pdf`,
    sha256: "e".repeat(64),
    mime_type: "application/pdf",
    file_name: "Jugement TC Lyon.pdf",
  });
  if (e2) throw e2;
  return { id: account.id as string, document };
}

/** The local stack's database (`supabase status`), never another one. */
function localDb(): string {
  const url = process.env.DB_URL ?? "postgresql://postgres:postgres@127.0.0.1:54322/postgres";
  const u = new URL(url);
  if (!["127.0.0.1", "localhost"].includes(u.hostname) || u.port !== "54322")
    throw new Error(`file-calculation.spec.ts writes its fixture on the local stack only (127.0.0.1:54322), not ${u.host}`);
  return url;
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/**
 * The mandate claims the penalties and the €40 from their legal start, written directly through psql on the local stack
 * (a fixture, as in the worker's tests: public.set_claim_policy makes a policy prospective, from tomorrow at the
 * earliest, and the API roles cannot insert it).
 */
async function claimFromLegalStart(tenant: Tenant, mandate: string) {
  const doc = await createClientDocument(tenant, "mandate_document", "Mandat — accessoires.pdf");
  for (const id of [mandate, tenant.portfolioId, doc]) if (!UUID.test(id)) throw new Error(`not a uuid: ${id}`);
  execFileSync(
    "psql",
    [
      localDb(),
      "-X",
      "-q",
      "-v",
      "ON_ERROR_STOP=1",
      "-c",
      `insert into public.claim_policy (mandate_id, portfolio_id, version, effective_from, claimed_components, pre_cutoff,
         mandate_clause_ref, evidence_document_id, reason)
       values ('${mandate}', '${tenant.portfolioId}', 1, '2026-01-01', array['late_penalty', 'b2b_flat_indemnity'],
               'from_legal_start', 'art. 4.2', '${doc}', 'Accessoires réclamés (fixture E2E)')`,
    ],
    { encoding: "utf-8" },
  );
}

function addDays(iso: string, days: number): string {
  const d = new Date(`${iso}T12:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

/**
 * The card's status today, as the engine names it. The file's one invoice bears penalties at 3 × the legal rate
 * (« autres cas », the client a professional; claimed from their legal start) from the day after its due date (the
 * pack's first_day_offset, C. com. L441-10 II) through yesterday, today excluded. The engine reads the semesters' rates
 * in day order and, at the first semester public.rate_value lacks, stops the penalties and names THAT semester, even
 * with later semesters loaded (support/semesters.ts; never an earlier semester's rate). So the card is « Calcul à jour »
 * only while every semester from the first day's through yesterday's is loaded (the stack's reference data).
 */
async function expectedStatus(fileId: string): Promise<string> {
  const admin = adminClient();
  const { data: items, error } = await admin.from("claim_item").select("kind, due_date").eq("account_id", fileId);
  if (error) throw error;
  if (items.length !== 1 || items[0].kind !== "invoice" || !items[0].due_date)
    throw new Error(`file-calculation.spec.ts expects one invoice with a due date on the file, not ${JSON.stringify(items)}`);
  const { data: rates, error: e2 } = await admin.from("rate_value").select("valid_from").eq("rate_index", "legal_rate_other");
  if (e2) throw e2;
  const missing = firstMissingSemester(
    addDays(items[0].due_date as string, 1),
    addDays(parisToday(), -1),
    rates.map((r) => r.valid_from as string),
  );
  if (missing === null) return "Calcul à jour";
  const [year, half] = missing.split("-H");
  return `Provisoire : taux d'intérêt légal du ${half === "1" ? "1ᵉʳ" : "2ᵈ"} semestre ${year} non chargé`;
}

function tomorrow(): string {
  return addDays(parisToday(), 1);
}

/** A claim-policy version 2 from tomorrow that claims nothing and a version 3 ten days later claiming the penalties again
 * (the command's prospective rule), through psql. */
function scheduleNoAccessories(tenant: Tenant, mandate: string) {
  for (const id of [mandate, tenant.portfolioId]) if (!UUID.test(id)) throw new Error(`not a uuid: ${id}`);
  execFileSync(
    "psql",
    [
      localDb(),
      "-X",
      "-q",
      "-v",
      "ON_ERROR_STOP=1",
      "-c",
      `insert into public.claim_policy (mandate_id, portfolio_id, version, effective_from, claimed_components, pre_cutoff,
         mandate_clause_ref, evidence_document_id, reason)
       select mandate_id, portfolio_id, 2, '${tomorrow()}'::date, '{}'::text[], 'from_servicing_start', 'art. 4.3',
              evidence_document_id, 'Plus d''accessoires (fixture E2E)'
       from public.claim_policy where mandate_id = '${mandate}' and version = 1
       union all
       select mandate_id, portfolio_id, 3, '${addDays(tomorrow(), 10)}'::date, array['late_penalty'], 'from_servicing_start',
              'art. 4.4', evidence_document_id, 'Pénalités de nouveau (fixture E2E)'
       from public.claim_policy where mandate_id = '${mandate}' and version = 1`,
    ],
    { encoding: "utf-8" },
  );
}

test("a B2B file's calculation, its facts and its conditions; a judgment changes the page within seconds", async ({ page }, testInfo) => {
  test.setTimeout(420_000);
  const tenant = await createTenant();
  const mandate = await createMandate(tenant);
  await loginAsStaff(page, await createMember(tenant.servicerId, "admin"));
  await boardAndConfirm(page);
  const file = await fileAndEvidence(tenant);
  await claimFromLegalStart(tenant, mandate);

  // the client's CGV: « 3 × le taux légal », recorded as written
  await page.goto(`/backoffice/clients/${tenant.clientId}/reversement`);
  const cgv = page.getByTestId("creditor-terms");
  await cgv.getByText("Enregistrer la clause des CGV").click();
  const cgvForm = cgv.getByTestId("creditor-terms-form");
  await cgvForm.getByLabel("Multiple du taux légal (CGV)", { exact: true }).check();
  await cgvForm.getByLabel(/^Multiple du taux d'intérêt légal/).fill("3");
  await cgvForm.getByLabel("Pour les factures émises à partir du").fill("2025-01-01");
  await cgvForm.getByRole("button", { name: "Enregistrer la clause" }).click();
  await expect(cgv.getByTestId("creditor-terms-current")).toContainText(
    "Pénalités : 3 fois le taux d'intérêt légal selon les CGV, celui de chaque semestre (factures émises à partir du 01/01/2025).",
  );

  // « Solde et calcul »: computed by the worker within seconds of the CGV, indicative while the pack is to validate
  await page.goto(`/backoffice/dossiers/${file.id}`);
  const card = page.getByTestId("calc-card");
  const calcStatus = await expectedStatus(file.id);
  await expect(card.getByTestId("calc-status")).toHaveText(calcStatus, { timeout: 30_000 });
  await expect(card.getByTestId("calc-headline")).toHaveText(`Calcul indicatif au ${fr(parisToday())}`);
  await expect(card.getByTestId("calc-pack")).toContainText("à valider : ces montants sont indicatifs et ne sont pas un solde dû.");
  await expect(card).not.toContainText("Solde dû");
  await expect(card.getByTestId("calc-row-principal")).toContainText("1 000,00 €");
  // the €40 from the day after the due date, penalties at 3 × the legal rate from then (claimed from the legal start)
  await expect(card.getByTestId("calc-row-indemnity")).toContainText("40,00 €");
  await expect(card.getByTestId("calc-row-interest")).not.toContainText("–");
  // the invoice packs read no money pending (brief B3; M3b-2 review round 1, LAW-8)
  await expect(card.getByTestId("calc-unallocated")).toHaveText(
    "Paiements rattachés au dossier mais non encore imputés : ce barème ne les lit pas, ils ne figurent dans aucun montant.",
  );
  await expect(page.getByTestId("calc-terms")).toContainText("3 fois le taux d'intérêt légal");
  // the floor (3 × the legal rate): a clause of 3 times it complies
  await expect(page.getByTestId("calc-terms")).toContainText("plancher légal : 3 fois le taux d'intérêt légal : conforme");
  // the claim policy in force today, the mandate's clause named (UIO-2, UIO-10)
  const policy = page.getByTestId("calc-policy");
  await expect(policy).toContainText("Accessoires réclamés depuis le 01/01/2026 : pénalités de retard");
  await expect(policy).toContainText("(mandat, art. 4.2)");
  // the days before our start (the batch's cut-off, 30/09/2026) said once, from the version in force at it, never on a
  // version's own line
  const beforeStart = page.getByTestId("calc-policy-before");
  const fromLegalStart =
    "Avant la date de reprise (30/09/2026) : pénalités de retard, indemnité forfaitaire pour frais de recouvrement, depuis leur point de départ légal (mandat, art. 4.2).";
  await expect(beforeStart).toHaveText(fromLegalStart);
  await expect(policy).not.toContainText("avant la reprise");
  await card.scrollIntoViewIfNeeded();
  await reviewShot(page, testInfo, "m3-file-calc");
  // a new version from tomorrow claiming nothing: the card keeps today's, the new one shown apart, the €40 still counted;
  // every scheduled version listed in the order they take over (M3b-2 review round 8: the card showed the first only)
  scheduleNoAccessories(tenant, mandate);
  await page.reload();
  await expect(policy).toContainText("Accessoires réclamés depuis le 01/01/2026 : pénalités de retard");
  const scheduled = page.getByTestId("calc-policy-next");
  await expect(scheduled).toHaveCount(2);
  await expect(scheduled.nth(0)).toHaveText(`À partir du ${fr(tomorrow())} : aucun (mandat, art. 4.3).`);
  await expect(scheduled.nth(1)).toHaveText(`À partir du ${fr(addDays(tomorrow(), 10))} : pénalités de retard (mandat, art. 4.4).`);
  // version 1 still decides the days before our start, whatever the versions to come (4f47ee0: once a later version took
  // over, the card said nothing of them while version 1's pre-start penalties stayed in the figures)
  await expect(beforeStart).toHaveText(fromLegalStart);
  await expect(card.getByTestId("calc-row-indemnity")).toContainText("40,00 €");
  await reviewElementShot(page.getByTestId("calc-terms"), testInfo, "m3-file-terms");

  // « Faits de calcul »: a judgment, with a document of the file, its effect said before sending
  const facts = page.getByTestId("calc-facts");
  await expect(facts).toContainText("Aucun fait enregistré");
  await facts.getByText("Ajouter un fait").click();
  const form = facts.getByTestId("fact-form");
  // an acknowledgement and a court claim, said for the B2B pack's two prescriptions (M3b-1 review round 2)
  await form.getByLabel("Fait").selectOption("acknowledgement");
  await form.getByLabel("Date de la reconnaissance").fill("2026-11-02");
  await expect(form.getByTestId("fact-effect")).toHaveText(
    "Prescription de cinq ans (C. com. L110-4 ou C. civ. 2224) : interrompue par la reconnaissance du 02/11/2026 si son délai court ce jour-là ; un nouveau délai de cinq ans court alors de cette date (C. civ. 2240, 2231). Prescription d'un an des prestations de communications électroniques d'un opérateur (C. postes et comm. électr. L34-2) : date indicative inchangée, la reconnaissance n'est pas retenue pour ce délai (question ouverte OQ-105). Recalcul automatique.",
  );
  await form.getByLabel("Fait").selectOption("court_claim_filed");
  await expect(form.getByTestId("fact-effect")).toHaveText(
    "Prescriptions de cinq ans (C. com. L110-4 ou C. civ. 2224) et d'un an des prestations de communications électroniques d'un opérateur (C. postes et comm. électr. L34-2) : interrompues par la demande en justice du 02/11/2026 si leur délai court ce jour-là, jusqu'à l'extinction de l'instance (C. civ. 2241, 2242). Recalcul automatique.",
  );
  await form.getByLabel("Fait").selectOption("judgment");
  await form.getByLabel("Date du jugement").fill("2026-11-02");
  await form.getByLabel("Juridiction").fill("Tribunal des activités économiques de Lyon");
  await form.getByLabel("Numéro de l'affaire").fill("2026F01234");
  await form.getByLabel("Pièce du dossier").selectOption(file.document);
  await expect(form.getByTestId("fact-effect")).toHaveText(
    "Le dossier passe hors calcul à partir du 02/11/2026 : plus rien n'est calculé après cette date. Recalcul automatique.",
  );
  await form.getByRole("button", { name: "Enregistrer le fait" }).click();
  const started = Date.now();
  await expect(card.getByTestId("calc-status")).toHaveText("Hors calcul : jugement du 02/11/2026", { timeout: 20_000 });
  expect(Date.now() - started).toBeLessThan(20_000);
  // saved, the form is empty: a second click records nothing twice (UIO-6)
  await expect(form.getByLabel("Fait")).toHaveValue("");
  await expect(form.getByTestId("fact-effect")).toHaveCount(0);
  await expect(facts.getByTestId("fact-row")).toHaveCount(1);
  await expect(facts.getByTestId("fact-row")).toContainText("Jugement");
  await expect(facts.getByTestId("fact-row")).toContainText("02/11/2026");
  await expect(facts.getByTestId("fact-row")).toContainText("Jugement TC Lyon.pdf");
  await facts.scrollIntoViewIfNeeded();
  await reviewShot(page, testInfo, "m3-file-events");

  // « Corriger »: the fact voided with a reason, the calculation back
  await facts.getByRole("button", { name: "Corriger" }).click();
  await facts.getByLabel("Motif de la correction").fill("Jugement saisi sur le mauvais dossier");
  await facts.getByRole("button", { name: "Annuler ce fait" }).click();
  await expect(card.getByTestId("calc-status")).toHaveText(calcStatus, { timeout: 20_000 });
  await expect(facts).toContainText("Annulé : Jugement saisi sur le mauvais dossier");
});

test("a collector reads the cards, with no form", async ({ page }) => {
  test.setTimeout(300_000);
  const tenant = await createTenant();
  await createMandate(tenant);
  const admin = await createMember(tenant.servicerId, "admin");
  await loginAsStaff(page, admin);
  await boardAndConfirm(page);
  const file = await fileAndEvidence(tenant);
  await page.context().clearCookies();
  await loginAsStaff(page, await createMember(tenant.servicerId, "collector"));
  await page.goto(`/backoffice/dossiers/${file.id}`);
  await expect(page.getByTestId("calc-card")).toBeVisible();
  await expect(page.getByTestId("calc-facts")).toBeVisible();
  await expect(page.getByTestId("fact-form")).toHaveCount(0);
  await expect(page.getByText("Ajouter un fait")).toHaveCount(0);
});

/**
 * M3b-1 follow-up (brief B4; founder question 25; OQ-62): a bank payment whose value date is earlier than its booking
 * date counts from the value date — the earlier of the two — when, so read, the file claims no more on the calculation
 * date than at its booking dates (review rounds 5 and 6, value_dates.choose: here one payment, read ten days earlier,
 * bears ten days' penalties less; C. com. L441-9 I: « Le règlement est réputé réalisé à la date à laquelle les fonds
 * sont mis, par le client, à la disposition du bénéficiaire ou de son subrogé. ») — and the card says so, à vérifier.
 * Synthetic statement: 300,00 € booked 16/11/2026, valued 06/11/2026, paid to C2929 by its RF reference.
 */
test("a payment valued before its booking counts from its value date, the card says so to be checked", async ({ page }, testInfo) => {
  test.setTimeout(300_000);
  const tenant = await createTenant();
  const mandate = await createMandate(tenant);
  const bank = ibanFr(929292);
  const { error } = await adminClient().from("bank_account").insert({
    organization_id: tenant.servicerId,
    iban: bank,
    currency: "EUR",
    label: "Fonds de tiers – Banque V",
    feed: "camt053",
    opened_on: "2026-01-01",
  });
  if (error) throw error;
  await loginAsStaff(page, await createMember(tenant.servicerId, "admin"));
  await boardAndConfirm(page);
  // the client's CGV « 3 × le taux légal », so the card computes (as above)
  await page.goto(`/backoffice/clients/${tenant.clientId}/reversement`);
  const cgv = page.getByTestId("creditor-terms");
  await cgv.getByText("Enregistrer la clause des CGV").click();
  const cgvForm = cgv.getByTestId("creditor-terms-form");
  await cgvForm.getByLabel("Multiple du taux légal (CGV)", { exact: true }).check();
  await cgvForm.getByLabel(/^Multiple du taux d'intérêt légal/).fill("3");
  await cgvForm.getByLabel("Pour les factures émises à partir du").fill("2025-01-01");
  await cgvForm.getByRole("button", { name: "Enregistrer la clause" }).click();
  await expect(cgv.getByTestId("creditor-terms-current")).toContainText("3 fois le taux d'intérêt légal");
  // the penalties claimed from their legal start (as above): the payment's day changes what they come to
  await claimFromLegalStart(tenant, mandate);
  const admin = adminClient();
  const { data: account, error: e2 } = await admin
    .from("account")
    .select("id")
    .eq("portfolio_id", tenant.portfolioId)
    .eq("external_ref", "C2929")
    .single();
  if (e2) throw e2;
  const { data: ref, error: e3 } = await admin
    .from("payment_reference")
    .select("rf")
    .eq("account_id", account.id)
    .eq("status", "active")
    .single();
  if (e3) throw e3;

  await page.goto("/backoffice/encaissements");
  const form = page.getByTestId("statement-upload");
  await form.getByLabel("Relevé CAMT.053 (XML)").setInputFiles({
    name: "releve-date-de-valeur.xml",
    mimeType: "application/xml",
    buffer: Buffer.from(
      camt053(bank, "2026-11-16", [
        { ref: "VD-1", amountMinor: BigInt(30000), name: "DIALLO", iban: ibanFr(29), rf: ref.rf, valueDate: "2026-11-06" },
      ]),
      "utf-8",
    ),
  });
  await form.getByRole("button", { name: "Importer le relevé" }).click();
  await expectOwnImport(page);
  await expect(page.getByTestId("match-counts")).toContainText("Rapprochés automatiquement 100 %", { timeout: 60_000 });
  // the worker allocates the payment after matching it: the figures read below are those after the payment (a page
  // opened between the two says « Recalcul en cours… » and follows: worker-steps.spec.ts)
  await expect
    .poll(async () => (await admin.from("payment").select("status").eq("account_id", account.id).single()).data?.status, {
      timeout: 60_000,
    })
    .toBe("allocated");

  await page.goto(`/backoffice/dossiers/${account.id}`);
  const card = page.getByTestId("calc-card");
  // computed (never « Bloqué » or « À compléter »), the payment counted from its value date
  await expect(card.getByTestId("calc-status")).toHaveText(await expectedStatus(account.id), { timeout: 30_000 });
  await expect(card.getByTestId("calc-notes")).toContainText(
    "paiement comptabilisé le 16/11/2026, de date de valeur antérieure (06/11/2026) : retenu à sa date de valeur, à vérifier (question ouverte OQ-62).",
    { timeout: 30_000 },
  );
  await expect(card.getByTestId("calc-row-principal")).toContainText("700,00 €");
  await expect(card.getByTestId("calc-row-interest")).not.toContainText("–");
  await reviewElementShot(card, testInfo, "m3-file-calc-value-date");
});
