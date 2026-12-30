import { expect, test, type Locator } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { adminClient, createClientDocument, createMandate, createMember, createTenant, type Tenant } from "./support/admin";
import { loginAsStaff } from "./support/session";
import { reviewShot } from "./screenshot";

/**
 * M3b-4 (design docs/design/m3-calculation.md §17 row M3b-4; plan docs/design/m3b-4-plan.md §6, §8): example 1's
 * consumer instalment loan (CALCULATION_RULES §6), concluded on 01/03/2023 (the pre-CCD2 pack, ord. 2025-880 art. 99),
 * our servicing start 20/08/2025 with the capital remaining after #29; its contract terms carry the capital lent, so the
 * schedule is rebuilt. The notice (15 days to regularise) and the acceleration recorded on the fact form: the card
 * shows the « indemnité légale de défaillance » (8 % of the capital remaining after the last instalment due, 270,86 €)
 * and says the 15 days are not judged (Cass. 1re civ. 29 mai 2024; OQ-61). On the same form a rescheduling is the one
 * « conclu entre les intéressés », dated on the agreement and proved by the signed agreement (R312-35; OQ-113); its effect
 * says the table it puts in place must be imported (review round 1, UI-3); one recorded after the acceleration does not
 * move the forclusion, and the card says so with the acceleration's date (LAW-4, UI-2); its table not imported, nothing
 * more is computed of the loan from its date and the card is provisional (review round 5). Synthetic data; the worker
 * consumes the engine queue.
 */

/** The local stack's database (`supabase status`), never another one. */
function localDb(): string {
  const url = process.env.DB_URL ?? "postgresql://postgres:postgres@127.0.0.1:54322/postgres";
  const u = new URL(url);
  if (!["127.0.0.1", "localhost"].includes(u.hostname) || u.port !== "54322")
    throw new Error(`file-calculation-consumer-loan.spec.ts writes its fixture on the local stack only (127.0.0.1:54322), not ${u.host}`);
  return url;
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/** Example 1's loan as a confirmed consumer file, through psql on the local stack (a fixture: no tape boards a consumer
 * loan's terms yet), with its claim policy and its contract terms (the capital lent: the schedule is rebuilt). */
function consumerFile(tenant: Tenant, mandate: string, policyDoc: string): { account: string; item: string } {
  const account = randomUUID();
  const item = randomUUID();
  const party = randomUUID();
  const contract = randomUUID();
  for (const id of [account, item, party, contract, mandate, policyDoc, tenant.portfolioId, tenant.servicerId, tenant.clientId])
    if (!UUID.test(id)) throw new Error(`not a uuid: ${id}`);
  const sql = `
    insert into public.account (id, organization_id, client_organization_id, portfolio_id, claim_type_code, external_ref,
                                legal_regime, currency, status, contract_date)
    values ('${account}', '${tenant.servicerId}', '${tenant.clientId}', '${tenant.portfolioId}', 'consumer_instalment_loan',
            'CONSO-2023-1', 'consumer_credit_pre_ccd2', 'EUR', 'in_collection', '2023-03-01');
    insert into public.party (id, organization_id, client_organization_id, kind, display_name)
    values ('${party}', '${tenant.servicerId}', '${tenant.clientId}', 'natural_person', 'Camille Exemple');
    insert into public.account_party (account_id, party_id, role, capacity)
    values ('${account}', '${party}', 'borrower', 'consumer');
    insert into public.claim_item (id, account_id, kind, ref, issue_date, original_minor)
    values ('${item}', '${account}', 'loan_principal', 'CONSO-2023-1', '2023-03-01', 1000000);
    insert into public.claim_ownership_period (account_id, owner_organization_id, servicer_organization_id, mandate_type,
                                               valid_from)
    values ('${account}', '${tenant.clientId}', '${tenant.servicerId}', 'mandate_amicable', '2025-08-20');
    select private.ledger_post('${tenant.servicerId}', 'adjustment', '2025-08-20', 'opening:${account}',
      '[{"book": "debtor_receivable", "amount_minor": 424666, "currency": "EUR", "claim_item_id": "${item}", "component": "principal"},
        {"book": "owner_claim", "amount_minor": -424666, "currency": "EUR", "component": "principal"}]'::jsonb,
      '{"account_id": "${account}", "reason": "ouverture (fixture E2E)"}'::jsonb);
    insert into public.claim_policy (mandate_id, portfolio_id, account_id, version, effective_from, claimed_components,
                                     pre_cutoff, mandate_clause_ref, evidence_document_id, reason)
    values ('${mandate}', '${tenant.portfolioId}', '${account}', 1, '2025-08-20',
            array['contractual_interest', 'late_interest', 'statutory_indemnity'],
            'from_servicing_start', 'art. 4.2', '${policyDoc}', 'Accessoires du prêt (fixture E2E)');
    insert into public.document (id, organization_id, client_organization_id, account_id, kind, storage_bucket, storage_path,
                                 sha256, mime_type, file_name)
    values ('${contract}', '${tenant.servicerId}', '${tenant.clientId}', '${account}', 'evidence', 'documents',
            'account/${account}/${contract}.pdf', repeat('c', 64), 'application/pdf', 'Offre de crédit.pdf');
    insert into public.contract_terms (account_id, terms, evidence_document_id, source, reason)
    values ('${account}', '{"principal_minor": 1000000, "contract_rate_percent": "6", "rate_type": "fixed", "term_months": 48,
              "first_due_date": "2023-04-05", "instalment_minor": 23485, "payment_frequency": "monthly",
              "statutory_indemnity_clause": true}', '${contract}', 'ops', 'conditions du contrat (fixture E2E)');`;
  execFileSync("psql", [localDb(), "-X", "-q", "-v", "ON_ERROR_STOP=1", "-c", sql], { encoding: "utf-8" });
  return { account, item };
}

async function evidence(tenant: Tenant, account: string, name: string): Promise<string> {
  const document = randomUUID();
  const { error } = await adminClient().from("document").insert({
    id: document,
    organization_id: tenant.servicerId,
    client_organization_id: tenant.clientId,
    account_id: account,
    kind: "evidence",
    storage_bucket: "documents",
    storage_path: `account/${account}/${document}.pdf`,
    sha256: "e".repeat(64),
    mime_type: "application/pdf",
    file_name: name,
  });
  if (error) throw error;
  return document;
}

function computed(card: Locator, key: string): Locator {
  return card.getByTestId(`calc-row-${key}`).locator("td").first();
}

test("a consumer loan: the D312-16 indemnity, the notice's delay not judged, a rescheduling on the fact form", async ({
  page,
}, testInfo) => {
  test.setTimeout(420_000);
  const tenant = await createTenant();
  const mandate = await createMandate(tenant);
  const policyDoc = await createClientDocument(tenant, "mandate_document", "Mandat — accessoires.pdf");
  const file = consumerFile(tenant, mandate, policyDoc);
  const noticeDoc = await evidence(tenant, file.account, "Mise en demeure LRAR.pdf");
  const agreementDoc = await evidence(tenant, file.account, "Avenant de rééchelonnement signé.pdf");
  await loginAsStaff(page, await createMember(tenant.servicerId, "admin"));

  await page.goto(`/backoffice/dossiers/${file.account}`);
  const card = page.getByTestId("calc-card");
  // the schedule rebuilt from the terms; the pre-CCD2 pack by the contract's date
  await expect(card.getByTestId("calc-status")).toHaveText("Calcul à jour", { timeout: 30_000 });
  await expect(card.getByTestId("calc-pack")).toContainText("consumer_instalment_loan.consumer_credit_pre_ccd2 du 01/10/2016 (r1) à valider");
  await expect(card.getByTestId("calc-notes")).toContainText("dont capital non échu");
  await expect(card).not.toContainText("Solde dû");

  // the notice, received 20/11/2025, fifteen days to regularise
  const facts = page.getByTestId("calc-facts");
  await facts.getByText("Ajouter un fait").click();
  const form = facts.getByTestId("fact-form");
  await form.getByLabel("Fait").selectOption("formal_notice");
  await form.getByLabel("Date de réception de la mise en demeure").fill("2025-11-20");
  await form.getByLabel(/Délai de régularisation laissé \(jours\)/).fill("15");
  await form.getByLabel("Pièce du dossier").selectOption(noticeDoc);
  await form.getByRole("button", { name: "Enregistrer le fait" }).click();
  await expect(facts.getByTestId("fact-row")).toContainText("délai de 15 jours", { timeout: 20_000 });

  // the acceleration on 10/12/2025 on that notice (the « Ajouter un fait » panel stays open after a save)
  const panel = facts.locator("details").filter({ has: page.getByText("Ajouter un fait") });
  if (!(await panel.evaluate((d) => (d as HTMLDetailsElement).open))) await facts.getByText("Ajouter un fait").click();
  await form.getByLabel("Fait").selectOption("acceleration");
  await form.getByLabel("Date de la déchéance du terme").fill("2025-12-10");
  await form.getByTestId("fact-notice").selectOption({ label: "20/11/2025 — reçue, délai 15 j" });
  await form.getByLabel("Pièce du dossier").selectOption(noticeDoc);
  await form.getByRole("button", { name: "Enregistrer le fait" }).click();
  await expect(facts.getByTestId("fact-row").filter({ hasText: "Déchéance du terme" })).toContainText(
    "sur la mise en demeure reçue le 20/11/2025 (délai de 15 jours)",
    { timeout: 20_000 },
  );
  // counted: #30-#33 unpaid at the end of the delay; the D312-16 indemnity on the capital remaining after #33
  // (8 % of 3 385,76 €); the fifteen days not judged
  await expect(computed(card, "indemnity")).toHaveText("270,86 €", { timeout: 30_000 });
  await expect(card.getByTestId("calc-status")).toHaveText("Calcul à jour");
  await expect(card.getByTestId("calc-notes")).toContainText(
    "déchéance du terme retenue après une mise en demeure laissant 15 jours pour régulariser : le calcul n'apprécie pas si ce délai est raisonnable (Cass. 1re civ. 29 mai 2024), à vérifier (question ouverte OQ-61).",
  );
  await expect(card.getByTestId("calc-notes")).not.toContainText("dont capital non échu");
  await card.scrollIntoViewIfNeeded();
  await reviewShot(page, testInfo, "m3-consumer-loan-file-calc");

  // a rescheduling: « conclu entre les intéressés », dated on the agreement, its pièce the signed agreement (OQ-113)
  if (!(await panel.evaluate((d) => (d as HTMLDetailsElement).open))) await facts.getByText("Ajouter un fait").click();
  await form.getByLabel("Fait").selectOption("rescheduling");
  await expect(form.getByLabel("Fait").locator("option:checked")).toHaveText("Rééchelonnement");
  await form.getByLabel("Date de conclusion de l'avenant entre les intéressés").fill("2026-01-15");
  await expect(form.getByTestId("fact-effect")).toHaveText(
    "Seul le premier réaménagement ou rééchelonnement conclu entre les intéressés, avant toute déchéance du terme, reporte le point de départ de la forclusion (C. conso R312-35) au premier incident non régularisé qui le suit, si elle n'est pas déjà acquise (questions ouvertes OQ-112, OQ-113), lu sur le tableau d'amortissement qu'il met en place : importez ce tableau une fois ce fait enregistré, même s'il l'a été avant ; s'il y a eu d'autres réaménagements depuis et avant l'arrêt éventuel du calcul, importez le tableau du dernier seulement (« Importer le tableau d'amortissement », dans « Conditions »). D'ici là, rien n'est plus calculé du prêt à partir du 15/01/2026, sinon l'imputation des paiements sur ce qui était échu la veille (calcul provisoire), sauf si le tableau enregistré est celui d'un rééchelonnement postérieur, et la date indicative part du premier incident non régularisé que nos données datent avant lui s'il en est un, sinon aucune n'est calculée, à vérifier. Un tableau importé dont la première échéance tombe le jour même de l'avenant peut être le sien comme celui qu'il remplace, nos données ne le disent pas : le calcul reste provisoire à partir de ce jour et aucune date indicative n'est calculée, à vérifier. Quand nos données ne permettent pas d'écarter une forclusion acquise avant le réaménagement (daté au plus tard du jour de la reprise, ou le tableau d'avant n'étant plus lu une fois le sien importé), aucune date indicative n'est calculée, à vérifier. Une fois ce tableau importé, une déchéance du terme antérieure à ce jour, ou reposant sur une mise en demeure reçue au plus tard ce jour-là, n'est pas comptée, à vérifier. Si le calcul du dossier s'arrête ce jour-là ou avant, à un jugement par exemple, n'importez pas ce tableau : le calcul perdrait ce que le tableau précédent y compte. Joignez l'avenant signé. Recalcul automatique.",
  );
  await form.getByLabel("Avenant signé entre les intéressés (pièce du dossier)").selectOption(agreementDoc);
  await facts.scrollIntoViewIfNeeded();
  await reviewShot(page, testInfo, "m3-consumer-loan-file-facts");
  await form.getByRole("button", { name: "Enregistrer le fait" }).click();
  await expect(facts.getByTestId("fact-row").filter({ hasText: "Rééchelonnement" })).toHaveCount(1, { timeout: 20_000 });
  // after the acceleration: no effect on the forclusion, said on the card (Cass. 1re civ. 1er oct. 2014; OQ-112)
  await expect(card.getByTestId("calc-notes")).toContainText(
    "réaménagement ou rééchelonnement du 15/01/2026, postérieur à la déchéance du terme du 10/12/2025 : sans effet sur la forclusion (Cass. 1re civ. 1er oct. 2014 ; question ouverte OQ-112).",
    { timeout: 30_000 },
  );
  await expect(computed(card, "indemnity")).toHaveText("270,86 €");
  // review round 5 (new:figures-read-a-replaced-table): its table not imported, nothing more is computed of the loan
  // from it — the late interest stops on 15/01/2026, the indemnity of the acceleration before it stays —, provisional;
  // review round 6: but for the imputation of payments on what was due the day before (all of it: counted acceleration)
  await expect(card.getByTestId("calc-status")).toHaveText(
    "Provisoire : réaménagement ou rééchelonnement du 15/01/2026 (CONSO-2023-1) : le tableau d'amortissement qu'il met en place (celui du dernier réaménagement, s'il y en a eu d'autres depuis et avant l'arrêt éventuel du calcul) est à importer ; rien n'est plus calculé du prêt à partir de cette date, sinon l'imputation des paiements sur ce qui était échu la veille : importez ce tableau, dont la première échéance est postérieure à cette date, même s'il l'a été avant l'enregistrement de ce fait (« Importer le tableau d'amortissement », dans « Conditions »)",
  );
});
