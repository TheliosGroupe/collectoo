import { expect, test, type Locator, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";
import { adminClient, createClientDocument, createMandate, createMember, createTenant, type Tenant } from "./support/admin";
import { firstMissingSemester } from "./support/semesters";
import { loginAsStaff } from "./support/session";
import { reviewElementShot, reviewShot } from "./screenshot";

/**
 * M3b-2 (design docs/design/m3-calculation.md §17 row M3b-2; plan docs/design/m3b-2-plan.md §6, §8): a consumer's
 * invoice (example 4: 480,00 €, issued 10/01/2026, due 10/02/2026) boarded from a tape without a SIREN — the B2C claim
 * type. Without a mise en demeure recorded with its document, its legal interest is 0 and the card says why (« 0 with
 * the reason »), the file « Calcul à jour », no €40; the fact form words an acknowledgement's and a court claim's effect
 * from the B2C pack's own prescriptions (brief B8); the notice recorded, the interest runs from the day after its
 * receipt. Review round 1: the form says a notice claims nothing while no mandate claims legal interest (LAW-4); the
 * client's CGV are said to have no effect on this pack, never listed with the B2B floor (UI-1); the card says that the
 * pack reads no money pending (LAW-8); a judge's delay quotes C. civ. 1343-5 al. 4 and never words an empty end date
 * (LAW-3, UI-4). Review round 7: a waiver from origin stored as public.set_claim_policy stores it (from the scope's
 * first version) lowers the portfolio's version 2 dated after it: the interest drops to 0 and « Conditions » shows version
 * 2 claiming nothing, and why. Synthetic data; the worker consumes the engine queue during the run (scripts/e2e.sh, CI).
 */
const FIXTURE = {
  name: "Factures particuliers.csv",
  mimeType: "text/csv",
  buffer: readFileSync(path.resolve(__dirname, "fixtures/factures-particuliers.csv")),
};

function parisToday(): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Paris" }).format(new Date());
}

function addDays(iso: string, days: number): string {
  const d = new Date(`${iso}T12:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

async function boardAndConfirm(page: Page) {
  await page.goto("/backoffice/reprises/nouveau");
  await page.getByLabel("Date d'arrêté du portefeuille").fill("2026-09-30");
  await page.getByLabel("Fichiers").setInputFiles(FIXTURE);
  await page.getByLabel("Encours restant dû à la date d'arrêté (€)").fill("480,00");
  await page.getByLabel("Nombre de lignes du fichier").fill("1");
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

/** The consumer's file (client account C4800) and a document of that file. */
async function fileAndEvidence(tenant: Tenant): Promise<{ id: string; document: string }> {
  const admin = adminClient();
  const { data: account, error } = await admin
    .from("account")
    .select("id, organization_id, client_organization_id, claim_type_code, legal_regime")
    .eq("portfolio_id", tenant.portfolioId)
    .eq("external_ref", "C4800")
    .single();
  if (error) throw error;
  expect([account.claim_type_code, account.legal_regime]).toEqual(["b2c_invoice", "consumer_b2c"]);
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
    file_name: "Mise en demeure LRAR.pdf",
  });
  if (e2) throw e2;
  return { id: account.id as string, document };
}

/** The local stack's database (`supabase status`), never another one. */
function localDb(): string {
  const url = process.env.DB_URL ?? "postgresql://postgres:postgres@127.0.0.1:54322/postgres";
  const u = new URL(url);
  if (!["127.0.0.1", "localhost"].includes(u.hostname) || u.port !== "54322")
    throw new Error(`file-calculation-b2c.spec.ts writes its fixture on the local stack only (127.0.0.1:54322), not ${u.host}`);
  return url;
}

/** A card row's « Calculé au » cell (its second column is « Dont comptabilisé », the ledger's). */
function computed(card: Locator, key: string): Locator {
  return card.getByTestId(`calc-row-${key}`).locator("td").first();
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/** The mandate claims legal interest from its legal start, through psql on the local stack (a fixture: the command
 * makes a policy prospective, from tomorrow at the earliest). */
async function claimLegalInterest(tenant: Tenant, mandate: string) {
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
       values ('${mandate}', '${tenant.portfolioId}', 1, '2026-01-01', array['legal_interest'], 'from_legal_start',
               'art. 4.2', '${doc}', 'Intérêts au taux légal réclamés (fixture E2E)')`,
    ],
    { encoding: "utf-8" },
  );
}

/** Review round 7: the portfolio's version 2 from 2026-05-01 claiming legal interest, then a waiver from origin claiming
 * nothing, dated 2026-01-01 as public.set_claim_policy dates it (from the scope's first version, `claimLegalInterest`'s),
 * through psql on the local stack (the command makes a version prospective, and no page records a waiver yet). */
async function waiveFromOrigin(tenant: Tenant, mandate: string) {
  const doc = await createClientDocument(tenant, "mandate_document", "Mandat — renonciation.pdf");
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
         waiver_scope, mandate_clause_ref, evidence_document_id, reason)
       values ('${mandate}', '${tenant.portfolioId}', 2, '2026-05-01', array['legal_interest'], 'from_servicing_start',
               null, 'art. 4.3', '${doc}', 'Intérêts au taux légal réclamés (fixture E2E)'),
              ('${mandate}', '${tenant.portfolioId}', 3, '2026-01-01', array[]::text[], 'from_servicing_start',
               'from_origin', 'art. 8', '${doc}', 'Renonciation depuis l''origine (fixture E2E)')`,
    ],
    { encoding: "utf-8" },
  );
}

/** The card's status once the notice is recorded: legal interest (« autres cas », the client a professional) from the
 * day after its receipt, 21/03/2026, through yesterday; « Provisoire » at the first semester public.rate_value lacks. */
async function statusWithNotice(): Promise<string> {
  const { data: rates, error } = await adminClient().from("rate_value").select("valid_from").eq("rate_index", "legal_rate_other");
  if (error) throw error;
  const missing = firstMissingSemester("2026-03-21", addDays(parisToday(), -1), rates.map((r) => r.valid_from as string));
  if (missing === null) return "Calcul à jour";
  const [year, half] = missing.split("-H");
  return `Provisoire : taux d'intérêt légal du ${half === "1" ? "1ᵉʳ" : "2ᵈ"} semestre ${year} non chargé`;
}

/** A date field's parts in the order the browser shows them, read from its accessibility tree (the field's own words, in
 * the browser's language): « Jour », « Mois », « Année » for a French browser's jj/mm/aaaa (review round 1, UI-10). */
async function dateFieldParts(page: Page, label: string): Promise<string[]> {
  const cdp = await page.context().newCDPSession(page);
  try {
    const { nodes } = await cdp.send("Accessibility.getFullAXTree");
    const byId = new Map(nodes.map((n) => [n.nodeId, n]));
    const parts: string[] = [];
    const walk = (id: string) => {
      const node = byId.get(id);
      if (node === undefined) return;
      if (node.role?.value === "spinbutton") parts.push(String(node.name?.value ?? "").split(" ")[0]);
      (node.childIds ?? []).forEach(walk);
    };
    nodes.filter((n) => n.name?.value === label).forEach((n) => (n.childIds ?? []).forEach(walk));
    return parts;
  } finally {
    await cdp.detach();
  }
}

test("a consumer's invoice: no notice, interest 0 with the reason; the B2C prescriptions; the notice recorded, the interest runs", async ({
  page,
}, testInfo) => {
  test.setTimeout(420_000);
  const tenant = await createTenant();
  const mandate = await createMandate(tenant);
  await loginAsStaff(page, await createMember(tenant.servicerId, "admin"));
  await boardAndConfirm(page);
  const file = await fileAndEvidence(tenant);

  // the client's CGV, a rate as written: no effect on a consumer's invoice (review round 1, UI-1)
  await page.goto(`/backoffice/clients/${tenant.clientId}/reversement`);
  const cgv = page.getByTestId("creditor-terms");
  await cgv.getByText("Enregistrer la clause des CGV").click();
  const cgvForm = cgv.getByTestId("creditor-terms-form");
  await cgvForm.getByLabel("Taux des CGV", { exact: true }).check();
  await cgvForm.getByLabel(/^Taux des CGV \(% par an/).fill("5");
  await cgvForm.getByLabel("Pour les factures émises à partir du").fill("2025-01-01");
  await cgvForm.getByRole("button", { name: "Enregistrer la clause" }).click();
  await expect(cgv.getByTestId("creditor-terms-current")).toContainText("Pénalités : taux des CGV 5,00 %");

  // no mandate claims legal interest yet: the notice is recorded, nothing is computed (review round 1, LAW-4)
  await page.goto(`/backoffice/dossiers/${file.id}`);
  const early = page.getByTestId("calc-facts");
  await early.getByText("Ajouter un fait").click();
  await early.getByTestId("fact-form").getByLabel("Fait").selectOption("formal_notice");
  await early.getByTestId("fact-form").getByLabel("Date de réception de la mise en demeure").fill("2026-03-20");
  await expect(early.getByTestId("fact-form").getByTestId("fact-effect")).toHaveText(
    "Intérêts au taux légal non réclamés selon le mandat : la mise en demeure est enregistrée, rien n'est calculé.",
  );
  await claimLegalInterest(tenant, mandate);

  await page.goto(`/backoffice/dossiers/${file.id}`);
  const card = page.getByTestId("calc-card");
  // no notice: the figures, the interest 0, the reason — never « bloqué », never « non enregistrée »
  await expect(card.getByTestId("calc-notes")).toHaveText(
    "FAC-2026-480 : intérêts au taux légal non comptés : aucune mise en demeure saisie avec sa pièce (C. civ. 1231-6).",
    { timeout: 30_000 },
  );
  await expect(card.getByTestId("calc-status")).toHaveText("Calcul à jour");
  await expect(card.getByTestId("calc-pack")).toContainText("b2c_invoice.consumer_b2c du 01/10/2016 (r1) à valider");
  await expect(card).not.toContainText("Solde dû");
  await expect(computed(card, "principal")).toHaveText("480,00 €");
  await expect(computed(card, "interest")).toHaveText("0,00 €");
  await expect(computed(card, "indemnity")).toHaveText("0,00 €"); // no €40 for a consumer
  await expect(card.getByTestId("calc-unallocated")).toHaveText(
    "Paiements rattachés au dossier mais non encore imputés : ce barème ne les lit pas, ils ne figurent dans aucun montant.",
  );
  const terms = page.getByTestId("calc-terms");
  await expect(terms.getByTestId("calc-cgv")).toHaveText(
    "CGV du client : sans effet sur ce barème (intérêts au taux légal à partir du lendemain de la réception de la mise en demeure, C. civ. 1231-6).",
  );
  await expect(terms).not.toContainText("Pénalités");
  await expect(terms).not.toContainText("plancher");
  // M3b-2 review round 10: the days before our start (the batch's cut-off) from the version in force at it
  await expect(terms.getByTestId("calc-policy-before")).toHaveText(
    "Avant la date de reprise (30/09/2026) : intérêts au taux légal, depuis leur point de départ légal (mandat, art. 4.2).",
  );
  await card.scrollIntoViewIfNeeded();
  await reviewShot(page, testInfo, "m3-b2c-file-calc");

  // the fact form: the B2C pack's two prescriptions, from its own lines
  const facts = page.getByTestId("calc-facts");
  await facts.getByText("Ajouter un fait").click();
  const form = facts.getByTestId("fact-form");
  await form.getByLabel("Fait").selectOption("acknowledgement");
  await form.getByLabel("Date de la reconnaissance").fill("2026-11-02");
  await expect(form.getByTestId("fact-effect")).toHaveText(
    "Prescription de deux ans (C. conso L218-2) : interrompue par la reconnaissance du 02/11/2026 si son délai court ce jour-là ; un nouveau délai de deux ans court alors de cette date (C. civ. 2240, 2231). Prescription d'un an des prestations de communications électroniques d'un opérateur (C. postes et comm. électr. L34-2) : date indicative inchangée, la reconnaissance n'est pas retenue pour ce délai (question ouverte OQ-105). Recalcul automatique.",
  );
  await form.getByLabel("Fait").selectOption("court_claim_filed");
  await expect(form.getByTestId("fact-effect")).toHaveText(
    "Prescriptions de deux ans (C. conso L218-2) et d'un an des prestations de communications électroniques d'un opérateur (C. postes et comm. électr. L34-2) : interrompues par la demande en justice du 02/11/2026 si leur délai court ce jour-là, jusqu'à l'extinction de l'instance (C. civ. 2241, 2242). Recalcul automatique.",
  );
  // a judge's delay (no reduced rate): its end not yet entered, then entered; C. civ. 1343-5 al. 4 quoted (LAW-3, UI-4)
  await form.getByLabel("Fait").selectOption("judicial_delay");
  const quoted =
    "; C. civ. 1343-5 al. 4 : « Les majorations d'intérêts ou les pénalités prévues en cas de retard ne sont pas encourues pendant le délai fixé par le juge. » — l'intérêt au taux légal n'est pas traité comme tel, à vérifier (question ouverte OQ-59). Recalcul automatique.";
  await expect(form.getByTestId("fact-effect")).toHaveText(
    `Intérêts au taux légal : comptés pendant le délai du 02/11/2026 à sa fin (à saisir) ${quoted}`,
  );
  await form.getByLabel("Fin du délai").fill("2027-02-01");
  await expect(form.getByTestId("fact-effect")).toHaveText(
    `Intérêts au taux légal : comptés pendant le délai du 02/11/2026 au 01/02/2027 ${quoted}`,
  );
  await expect(form.getByTestId("fact-effect")).not.toContainText("ne suspend que");
  // the notice, received 20/03/2026, with its document
  await form.getByLabel("Fait").selectOption("formal_notice");
  await form.getByLabel("Date de réception de la mise en demeure").fill("2026-03-20");
  await form.getByLabel("Pièce du dossier").selectOption(file.document);
  await expect(form.getByTestId("fact-effect")).toHaveText(
    "Intérêts au taux légal (C. civ. 1231-6) : à partir du lendemain de la réception, pour les factures échues avant elle (question ouverte OQ-102). Recalcul automatique.",
  );
  // the screenshot shows the date fields as a French user sees them, jj/mm/aaaa (review round 1, UI-10)
  expect(await dateFieldParts(page, "Date de réception de la mise en demeure")).toEqual(["Jour", "Mois", "Année"]);
  await facts.scrollIntoViewIfNeeded();
  await reviewShot(page, testInfo, "m3-b2c-file-facts");
  await form.getByRole("button", { name: "Enregistrer le fait" }).click();
  await expect(card.getByTestId("calc-notes")).toHaveCount(0, { timeout: 20_000 });
  await expect(card.getByTestId("calc-status")).toHaveText(await statusWithNotice());
  await expect(computed(card, "interest")).not.toHaveText("0,00 €");
  await expect(computed(card, "interest")).toHaveText(/^\d[\d\s]*,\d\d\s€$/); // \s: the formatter's no-break spaces
  await expect(computed(card, "indemnity")).toHaveText("0,00 €");
  await expect(facts.getByTestId("fact-row")).toContainText("Mise en demeure");
  await expect(facts.getByTestId("fact-row")).toContainText("20/03/2026");

  // review round 7: the waiver from origin, dated from the portfolio's first version, lowers version 2 dated after it
  // (65ae754 kept version 2's legal interest and showed it in force claiming it)
  await waiveFromOrigin(tenant, mandate);
  await page.goto(`/backoffice/dossiers/${file.id}`);
  await expect(computed(card, "interest")).toHaveText("0,00 €", { timeout: 30_000 });
  await expect(card.getByTestId("calc-notes")).toHaveText("FAC-2026-480 : accessoire non réclamé selon le mandat.");
  await expect(terms.getByTestId("calc-policy")).toHaveText(
    "Accessoires réclamés depuis le 01/05/2026 : aucun (mandat, art. 4.3) ; non réclamés depuis l'origine (renonciation, mandat, art. 8) : intérêts au taux légal.",
  );
  // review round 10: version 2, in force at our start, lowered by the waiver: nothing before it, the waiver's clause cited
  await expect(terms.getByTestId("calc-policy-before")).toHaveText(
    "Avant la date de reprise (30/09/2026) : seuls les montants déclarés par le cédant (aucun accessoire réclamé à cette date : renonciation depuis l'origine, mandat, art. 8).",
  );
  await reviewElementShot(terms, testInfo, "m3-b2c-file-waiver");
});
