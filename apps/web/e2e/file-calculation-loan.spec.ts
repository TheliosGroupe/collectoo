import { expect, test, type Locator } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { adminClient, createClientDocument, createMandate, createMember, createTenant, type Tenant } from "./support/admin";
import { loginAsStaff } from "./support/session";
import { reviewShot } from "./screenshot";

/**
 * M3b-3 (design docs/design/m3-calculation.md §17 row M3b-3; plan docs/design/m3b-3-plan.md §4, §6): example 2's
 * professional loan (CALCULATION_RULES §6), our servicing start 20/08/2025 with the capital remaining after #38. Its
 * contract terms lack the capital lent, so no schedule is rebuilt: the card says what to do (« tableau d'amortissement
 * manquant », what to record or import) and ops import the contract's table on « Conditions », with the capital lent it
 * states (review round 1, ENG-6); a second import from the page then showing version 1 is version 2, one from a page left
 * open before the first is refused (compare and set). A direct payment refused at booking is money pending until ops
 * classify it (« Classer », its own motif). The fact form on a loan
 * pack (brief B7): the notice records the delay it gave; the acceleration names its « Mise en demeure préalable »,
 * starting at « Choisissez… », re-filtered when the date changes, « Aucune » saying it will not be counted; a fact row
 * shows a notice's delay and the notice an acceleration rests on. On the stack: the loan then rescheduled — the figures
 * stop at the agreement until its table is imported, and an acceleration before it is not read on that table.
 * Synthetic data; the worker consumes the engine queue.
 */

/** The local stack's database (`supabase status`), never another one. */
function localDb(): string {
  const url = process.env.DB_URL ?? "postgresql://postgres:postgres@127.0.0.1:54322/postgres";
  const u = new URL(url);
  if (!["127.0.0.1", "localhost"].includes(u.hostname) || u.port !== "54322")
    throw new Error(`file-calculation-loan.spec.ts writes its fixture on the local stack only (127.0.0.1:54322), not ${u.host}`);
  return url;
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/** Example 2's loan as a confirmed professional file, through psql on the local stack (a fixture: no tape boards a
 * professional loan's terms yet), with its claim policy and its contract terms without the capital lent. */
function loanFile(tenant: Tenant, mandate: string, policyDoc: string): { account: string; item: string } {
  const account = randomUUID();
  const item = randomUUID();
  const party = randomUUID();
  const contract = randomUUID();
  const direct = randomUUID();
  for (const id of [account, item, party, contract, direct, mandate, policyDoc, tenant.portfolioId, tenant.servicerId, tenant.clientId])
    if (!UUID.test(id)) throw new Error(`not a uuid: ${id}`);
  const sql = `
    insert into public.account (id, organization_id, client_organization_id, portfolio_id, claim_type_code, external_ref,
                                legal_regime, currency, status, contract_date)
    values ('${account}', '${tenant.servicerId}', '${tenant.clientId}', '${tenant.portfolioId}', 'professional_loan',
            'PRO-2022-7', 'professional_credit', 'EUR', 'in_collection', '2022-06-01');
    insert into public.party (id, organization_id, client_organization_id, kind, display_name)
    values ('${party}', '${tenant.servicerId}', '${tenant.clientId}', 'legal_entity', 'Atelier Martin SARL');
    insert into public.account_party (account_id, party_id, role, capacity)
    values ('${account}', '${party}', 'borrower', 'legal_entity');
    insert into public.claim_item (id, account_id, kind, ref, issue_date, original_minor)
    values ('${item}', '${account}', 'loan_principal', 'PRO-2022-7', '2022-06-01', 5000000);
    insert into public.claim_ownership_period (account_id, owner_organization_id, servicer_organization_id, mandate_type,
                                               valid_from)
    values ('${account}', '${tenant.clientId}', '${tenant.servicerId}', 'mandate_amicable', '2025-08-20');
    select private.ledger_post('${tenant.servicerId}', 'adjustment', '2025-08-20', 'opening:${account}',
      '[{"book": "debtor_receivable", "amount_minor": 1956047, "currency": "EUR", "claim_item_id": "${item}", "component": "principal"},
        {"book": "owner_claim", "amount_minor": -1956047, "currency": "EUR", "component": "principal"}]'::jsonb,
      '{"account_id": "${account}", "reason": "ouverture (fixture E2E)"}'::jsonb);
    insert into public.claim_policy (mandate_id, portfolio_id, account_id, version, effective_from, claimed_components,
                                     pre_cutoff, mandate_clause_ref, evidence_document_id, reason)
    values ('${mandate}', '${tenant.portfolioId}', '${account}', 1, '2025-08-20',
            array['contractual_interest', 'late_interest', 'capitalised_interest', 'contractual_indemnity'],
            'from_servicing_start', 'art. 4.2', '${policyDoc}', 'Accessoires du prêt (fixture E2E)');
    insert into public.document (id, organization_id, client_organization_id, account_id, kind, storage_bucket, storage_path,
                                 sha256, mime_type, file_name)
    values ('${contract}', '${tenant.servicerId}', '${tenant.clientId}', '${account}', 'evidence', 'documents',
            'account/${account}/${contract}.pdf', repeat('c', 64), 'application/pdf', 'Contrat de prêt.pdf');
    insert into public.contract_terms (account_id, terms, evidence_document_id, source, reason)
    values ('${account}', '{"contract_rate_percent": "4.2", "rate_type": "fixed", "term_months": 60,
              "first_due_date": "2022-07-10", "instalment_minor": 92535, "payment_frequency": "monthly",
              "late_margin_pp": "3", "contractual_indemnity": {"percent": "5", "base": ["principal", "contractual_interest"]},
              "capitalisation_clause": true}', '${contract}', 'ops', 'conditions du contrat (fixture E2E)');
    -- a direct payment the client reported, refused at booking (more than due): money pending until ops classify it
    insert into public.direct_payment (id, organization_id, client_organization_id, portfolio_id, account_id, currency,
                                       amount_minor, paid_on, evidence_document_id, reason, requested_by)
    values ('${direct}', '${tenant.servicerId}', '${tenant.clientId}', '${tenant.portfolioId}', '${account}', 'EUR', 10000,
            '2025-09-20', '${contract}', 'relevé du client (fixture E2E)', gen_random_uuid());
    update public.direct_payment set status = 'refused', decided_at = now(), refusal_code = 'more_than_due'
    where id = '${direct}';`;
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

/** Example 2's whole table (60 instalments of 925,35 € from 10/07/2022, 4,20 %): the contract's, as ops paste it. */
function exampleTable(): string {
  const lines: string[] = [];
  let crd = BigInt(5000000);
  const rate = { num: BigInt(42), den: BigInt(12000) }; // 4,2 % / 12
  for (let k = 1; k <= 60; k += 1) {
    // interest = CRD × r, half-up to the cent (exact integers, as engine.schedule.rebuild)
    const num = crd * rate.num;
    const interest = (BigInt(2) * num + rate.den) / (BigInt(2) * rate.den);
    const capital = k === 60 ? crd : BigInt(92535) - interest;
    crd -= capital;
    const due = new Date(Date.UTC(2022, 6 + k - 1, 10)).toISOString().slice(0, 10).split("-").reverse().join("/");
    const eur = (c: bigint) => `${c / BigInt(100)},${(c % BigInt(100)).toString().padStart(2, "0")}`;
    lines.push(`${k} ; ${due} ; ${eur(capital)} ; ${eur(interest)} ; 0 ; ${eur(crd)}`);
  }
  return lines.join("\n");
}

function computed(card: Locator, key: string): Locator {
  return card.getByTestId(`calc-row-${key}`).locator("td").first();
}

test("a professional loan: the schedule imported, the notice's delay and the acceleration's notice on the fact form", async ({
  page,
}, testInfo) => {
  test.setTimeout(420_000);
  const tenant = await createTenant();
  const mandate = await createMandate(tenant);
  const policyDoc = await createClientDocument(tenant, "mandate_document", "Mandat — accessoires.pdf");
  const file = loanFile(tenant, mandate, policyDoc);
  const tableDoc = await evidence(tenant, file.account, "Tableau d'amortissement du contrat.pdf");
  const noticeDoc = await evidence(tenant, file.account, "Mise en demeure LRAR.pdf");
  await loginAsStaff(page, await createMember(tenant.servicerId, "admin"));

  await page.goto(`/backoffice/dossiers/${file.account}`);
  const card = page.getByTestId("calc-card");
  // no schedule: the card says what to do, never a guess (review round 1, UI-6: the terms lack the capital lent)
  await expect(card.getByTestId("calc-status")).toHaveText(
    "Bloqué : tableau d'amortissement manquant (PRO-2022-7) : importez celui du contrat, ou enregistrez dans ses conditions le capital emprunté, le taux, la durée et la première échéance (il est alors reconstitué)",
    { timeout: 30_000 },
  );
  // a page left open before the import (its version: none)
  const stale = await page.context().newPage();
  await stale.goto(`/backoffice/dossiers/${file.account}`);
  // the import, on « Conditions »
  const terms = page.getByTestId("calc-terms");
  await expect(terms.getByTestId("calc-schedule")).toContainText("aucun importé");
  // the loan's terms in words (never a code or « [object Object] »)
  const contract = terms.getByTestId("calc-contract-terms");
  await expect(contract).toContainText("type de taux : fixe ;");
  await expect(contract).toContainText("périodicité : mensuelle ;");
  await expect(contract).toContainText("indemnité contractuelle : 5 % (assiette : principal, intérêts conventionnels échus)");
  await expect(contract).not.toContainText("object");
  await terms.getByText("Importer le tableau d'amortissement").click();
  const importForm = terms.getByTestId("schedule-import");
  // a line the parser cannot read is named (review round 1, UI-11)
  await importForm.getByLabel(/Capital emprunté/).fill("50 000,00");
  await importForm.getByLabel(/Lignes du tableau/).fill(exampleTable().replace("10/08/2022", "31/09/2022"));
  await importForm.getByLabel("Pièce du dossier (le tableau du contrat ou du rééchelonnement)").selectOption(tableDoc);
  await importForm.getByRole("button", { name: "Importer le tableau" }).click();
  await expect(importForm.getByRole("alert")).toContainText("Ligne 2 : date illisible (jj/mm/aaaa).");
  await importForm.scrollIntoViewIfNeeded();
  await reviewShot(page, testInfo, "m3-loan-file-schedule-error");
  await importForm.getByLabel(/Lignes du tableau/).fill(exampleTable());
  await importForm.getByRole("button", { name: "Importer le tableau" }).click();
  await expect(terms.getByTestId("calc-schedule")).toContainText("importé, version 1, 60 échéances.", { timeout: 20_000 });
  // again from this page (it shows version 1): version 2 (the compare and set on the version shown)
  const importPanel = terms.locator("details").filter({ has: page.getByText("Importer le tableau d'amortissement") });
  if (!(await importPanel.evaluate((d) => (d as HTMLDetailsElement).open))) await terms.getByText("Importer le tableau d'amortissement").click();
  await importForm.getByLabel(/Capital emprunté/).fill("50 000,00");
  await importForm.getByLabel(/Lignes du tableau/).fill(exampleTable());
  await importForm.getByLabel("Pièce du dossier (le tableau du contrat ou du rééchelonnement)").selectOption(tableDoc);
  await importForm.getByRole("button", { name: "Importer le tableau" }).click();
  await expect(terms.getByTestId("calc-schedule")).toContainText("importé, version 2, 60 échéances.", { timeout: 20_000 });
  // the page left open before the first import is refused, in words
  const staleTerms = stale.getByTestId("calc-terms");
  await staleTerms.getByText("Importer le tableau d'amortissement").click();
  const staleForm = staleTerms.getByTestId("schedule-import");
  await staleForm.getByLabel(/Capital emprunté/).fill("50 000,00");
  await staleForm.getByLabel(/Lignes du tableau/).fill(exampleTable());
  await staleForm.getByLabel("Pièce du dossier (le tableau du contrat ou du rééchelonnement)").selectOption(tableDoc);
  await staleForm.getByRole("button", { name: "Importer le tableau" }).click();
  await expect(staleForm.getByRole("alert")).toHaveText(
    "Un autre tableau a été importé pour ce dossier depuis l'ouverture de la page : rechargez-la et recommencez.",
  );
  await stale.close();
  await expect(terms.getByTestId("calc-schedule")).toContainText("Échéances du tableau à partir du ");
  // computed now: the loan runs on its schedule, the capital not yet due held (no acceleration yet)
  await expect(card.getByTestId("calc-status")).toHaveText("Calcul à jour", { timeout: 30_000 });
  await expect(card.getByTestId("calc-pack")).toContainText("professional_loan.professional_credit du 01/10/2016 (r2) à valider");
  // the refused direct payment is money pending, in no figure (it never changes an acceleration not yet recorded)
  await expect(card.getByTestId("calc-notes")).toContainText(
    "1 paiement non imputé au dossier : du 20/09/2025 (paiement direct refusé à la comptabilisation, à classer). Il n'entre dans aucun montant ci-dessus.",
  );
  await expect(card.getByTestId("calc-notes")).toContainText("dont capital non échu");
  await expect(card).not.toContainText("Solde dû");
  await expect(card.getByTestId("calc-unallocated")).toHaveCount(0); // a loan pack reads money pending (B3)
  await terms.scrollIntoViewIfNeeded();
  await reviewShot(page, testInfo, "m3-loan-file-terms");

  // the notice, received 15/09/2025, eight days to regularise (B7)
  const facts = page.getByTestId("calc-facts");
  await facts.getByText("Ajouter un fait").click();
  const form = facts.getByTestId("fact-form");
  await form.getByLabel("Fait").selectOption("formal_notice");
  await form.getByLabel("Date de réception de la mise en demeure").fill("2025-09-15");
  await expect(form.getByTestId("fact-effect")).toHaveText(
    "Sans délai de régularisation, aucune déchéance du terme ne pourra être retenue sur cette mise en demeure (Cass. 1re civ. 3 juin 2015). Recalcul automatique.",
  );
  await form.getByLabel(/Délai de régularisation laissé \(jours\)/).fill("8");
  await expect(form.getByTestId("fact-effect")).toHaveText(
    "Délai de régularisation de 8 jours à partir de la réception : une déchéance du terme n'est retenue qu'après son dernier jour, si l'arriéré n'a pas été réglé dans ce délai. Recalcul automatique.",
  );
  await form.getByLabel("Pièce du dossier").selectOption(noticeDoc);
  await form.getByRole("button", { name: "Enregistrer le fait" }).click();
  await expect(facts.getByTestId("fact-row")).toContainText("délai de 8 jours", { timeout: 20_000 });
  // an earlier notice sent without a delay (review round 1, UI-9): offered, its effect said before saving
  const panel0 = facts.locator("details").filter({ has: page.getByText("Ajouter un fait") });
  if (!(await panel0.evaluate((d) => (d as HTMLDetailsElement).open))) await facts.getByText("Ajouter un fait").click();
  await form.getByLabel("Fait").selectOption("formal_notice");
  await form.getByLabel("Date de réception de la mise en demeure").fill("2025-09-05");
  await form.getByLabel("Pièce du dossier").selectOption(noticeDoc);
  await form.getByRole("button", { name: "Enregistrer le fait" }).click();
  await expect(facts.getByTestId("fact-row").filter({ hasText: "05/09/2025" })).toContainText("sans délai de régularisation", {
    timeout: 20_000,
  });

  // the acceleration: its notice required, from « Choisissez… », only notices on or before its date (the « Ajouter un
  // fait » panel stays open after a save: opened only if closed)
  const panel = facts.locator("details").filter({ has: page.getByText("Ajouter un fait") });
  if (!(await panel.evaluate((d) => (d as HTMLDetailsElement).open))) await facts.getByText("Ajouter un fait").click();
  await form.getByLabel("Fait").selectOption("acceleration");
  const notice = form.getByTestId("fact-notice");
  await expect(notice).toHaveValue("");
  await form.getByLabel("Date de la déchéance du terme").fill("2025-09-01");
  await expect(notice.locator("option")).toHaveText(["Choisissez…", "Aucune — la déchéance ne sera pas comptée"]);
  await form.getByLabel("Date de la déchéance du terme").fill("2025-09-30");
  await expect(notice.locator("option")).toHaveText([
    "Choisissez…",
    "15/09/2025 — reçue, délai 8 j",
    "05/09/2025 — reçue, sans délai",
    "Aucune — la déchéance ne sera pas comptée",
  ]);
  await expect(form.getByTestId("fact-effect")).toHaveCount(0); // nothing said before the notice is chosen
  await notice.selectOption({ label: "05/09/2025 — reçue, sans délai" });
  await expect(form.getByTestId("fact-effect")).toHaveText(
    "La déchéance du terme ne sera pas comptée : la mise en demeure choisie n'indique pas de délai de régularisation. Recalcul automatique.",
  );
  await notice.selectOption({ label: "15/09/2025 — reçue, délai 8 j" });
  // the chosen option keeps its year on a phone (review round 1, UI-3): measured in the select's own font
  const fit = await notice.evaluate((el) => {
    const select = el as HTMLSelectElement;
    const s = getComputedStyle(select);
    const ctx = document.createElement("canvas").getContext("2d") as CanvasRenderingContext2D;
    ctx.font = `${s.fontStyle} ${s.fontWeight} ${s.fontSize} ${s.fontFamily}`;
    const text = select.options[select.selectedIndex].text;
    const arrow = 24;
    return { text, width: ctx.measureText(text).width, room: select.clientWidth - parseFloat(s.paddingLeft) - parseFloat(s.paddingRight) - arrow };
  });
  expect(fit.text).toContain("2025");
  expect(fit.width).toBeLessThanOrEqual(fit.room);
  await expect(form.getByTestId("fact-effect")).toHaveText(
    "Le capital restant ne devient exigible au 30/09/2025 que si une échéance était impayée à la réception de la mise en demeure choisie et que son délai a expiré avant cette date sans que l'arriéré soit réglé ; le calcul lit aussi les autres mises en demeure du prêt et les paiements du dossier, et dit si la déchéance est comptée, non comptée ou indéterminée. Recalcul automatique.",
  );
  // moved before the notice: the choice is dropped, back to « Choisissez… »
  await form.getByLabel("Date de la déchéance du terme").fill("2025-09-14");
  await expect(notice).toHaveValue("");
  await form.getByLabel("Date de la déchéance du terme").fill("2025-09-30");
  await notice.selectOption({ label: "15/09/2025 — reçue, délai 8 j" });
  await form.getByLabel("Pièce du dossier").selectOption(noticeDoc);
  await facts.scrollIntoViewIfNeeded();
  await reviewShot(page, testInfo, "m3-loan-file-facts");
  await form.getByRole("button", { name: "Enregistrer le fait" }).click();
  await expect(facts.getByTestId("fact-row").filter({ hasText: "Déchéance du terme" })).toContainText(
    "sur la mise en demeure reçue le 15/09/2025 (délai de 8 jours)",
    { timeout: 20_000 },
  );
  // counted: #39 unpaid at the end of the delay (23/09/2025) in every reading of the refused direct payment (100,00 €,
  // rejected or paid on 20/09/2025); late interest and the indemnity (981,45 €)
  await expect(card.getByTestId("calc-status")).toHaveText("Calcul à jour", { timeout: 30_000 });
  await expect(computed(card, "indemnity")).toHaveText("981,45 €");
  await card.scrollIntoViewIfNeeded();
  await reviewShot(page, testInfo, "m3-loan-file-calc");

  // « Classer » the refused direct payment: its own motif required (review round 1, UI-11), then no longer pending
  const refused = terms.getByTestId("calc-refused-direct-payments");
  await expect(refused).toContainText("100,00 € payé le 20/09/2025");
  await refused.getByRole("button", { name: /Classer/ }).click();
  await refused.getByLabel(/Motif/).fill("   ");
  await refused.getByRole("button", { name: "Classer ce paiement" }).click();
  await expect(refused.getByRole("alert")).toHaveText(
    "Indiquez pourquoi ce paiement direct est classé : non reçu par le client, ou enregistré de nouveau.",
  );
  await refused.scrollIntoViewIfNeeded();
  await reviewShot(page, testInfo, "m3-loan-file-refused-payment");
  await refused.getByLabel(/Motif/).fill("le client confirme n'avoir rien reçu");
  await refused.getByRole("button", { name: "Classer ce paiement" }).click();
  await expect(terms.getByTestId("calc-refused-direct-payments")).toHaveCount(0, { timeout: 20_000 });
  await expect(card.getByTestId("calc-notes")).toHaveCount(0, { timeout: 30_000 });

  // the loan rescheduled on 20/10/2025 (on the stack): the form asks for the new table before the fact is saved, the
  // figures stop at that day until it is imported
  const panel1 = facts.locator("details").filter({ has: page.getByText("Ajouter un fait") });
  if (!(await panel1.evaluate((d) => (d as HTMLDetailsElement).open))) await facts.getByText("Ajouter un fait").click();
  await form.getByLabel("Fait").selectOption("rescheduling");
  await form.getByLabel("Date du réaménagement ou rééchelonnement").fill("2025-10-20");
  await expect(form.getByTestId("fact-effect")).toContainText(
    "importez-le une fois ce fait enregistré, même s'il l'a été avant ; s'il y a eu d'autres réaménagements depuis et avant l'arrêt éventuel du calcul, importez le tableau du dernier seulement (« Importer le tableau d'amortissement », dans « Conditions ») ; d'ici là, rien n'est plus calculé du prêt à partir du 20/10/2025",
  );
  await form.getByLabel("Pièce du dossier").selectOption(tableDoc);
  await form.getByRole("button", { name: "Enregistrer le fait" }).click();
  await expect(card.getByTestId("calc-status")).toHaveText(
    "Provisoire : réaménagement ou rééchelonnement du 20/10/2025 (PRO-2022-7) : le tableau d'amortissement qu'il met en place (celui du dernier réaménagement, s'il y en a eu d'autres depuis et avant l'arrêt éventuel du calcul) est à importer ; rien n'est plus calculé du prêt à partir de cette date, sinon l'imputation des paiements sur ce qui était échu la veille : importez ce tableau, dont la première échéance est postérieure à cette date, même s'il l'a été avant l'enregistrement de ce fait (« Importer le tableau d'amortissement », dans « Conditions »)",
    { timeout: 30_000 },
  );
  // 68,46 € of #39's interest, 73,31 € of late interest from 01/10 to 20/10/2025
  await expect(computed(card, "interest")).toHaveText("141,77 €");
  await expect(computed(card, "indemnity")).toHaveText("981,45 €");
  // no day is counted after 20/10/2025: the card never says that those before today are (fix round 3)
  await expect(card.getByTestId("calc-pending")).toHaveText(/^Couru, non comptabilisé : \S+\s\d{3},\d{2}\s€\.$/);
  await card.scrollIntoViewIfNeeded();
  await reviewShot(page, testInfo, "m3-loan-file-rescheduled");
  await expect(terms.getByTestId("calc-schedule")).toContainText(
    "importé, version 2, 60 échéances, lu comme remplacé le 20/10/2025 par un rééchelonnement ; le tableau du dernier rééchelonnement enregistré est à importer.",
  );
  // its table imported: the acceleration of 30/09/2025 was another table's, never « aucune échéance n'était impayée »
  if (!(await importPanel.evaluate((d) => (d as HTMLDetailsElement).open))) await terms.getByText("Importer le tableau d'amortissement").click();
  await importForm.getByLabel(/Capital emprunté/).fill("19 560,47");
  const nextYear = new Date(Date.now() + 400 * 86_400_000).toISOString().slice(0, 10).split("-").reverse().join("/");
  await importForm.getByLabel(/Lignes du tableau/).fill(
    ["1 ; 20/11/2025 ; 9000,00 ; 68,46 ; 0 ; 10560,47", `2 ; ${nextYear} ; 10560,47 ; 100,00 ; 0 ; 0,00`].join("\n"),
  );
  await importForm.getByLabel("Pièce du dossier (le tableau du contrat ou du rééchelonnement)").selectOption(tableDoc);
  await importForm.getByRole("button", { name: "Importer le tableau" }).click();
  await expect(terms.getByTestId("calc-schedule")).toContainText("importé, version 3, 2 échéances.", { timeout: 20_000 });
  await expect(card.getByTestId("calc-status")).toHaveText("Calcul à jour", { timeout: 30_000 });
  await expect(card.getByTestId("calc-notes")).toContainText(
    "déchéance du terme du 30/09/2025, antérieure au réaménagement ou rééchelonnement du 20/10/2025 : non comptée",
  );
  await expect(card).not.toContainText("aucune échéance n'était impayée");
  await expect(computed(card, "total")).toHaveText(/^19\s628,93\s€$/);
  // rescheduled again before that table's first instalment (fix round 3): recorded since it was imported, never read as
  // the one that put it in place
  if (!(await panel1.evaluate((d) => (d as HTMLDetailsElement).open))) await facts.getByText("Ajouter un fait").click();
  await form.getByLabel("Fait").selectOption("rescheduling");
  await form.getByLabel("Date du réaménagement ou rééchelonnement").fill("2025-11-10");
  await form.getByLabel("Pièce du dossier").selectOption(tableDoc);
  await form.getByRole("button", { name: "Enregistrer le fait" }).click();
  await expect(card.getByTestId("calc-status")).toContainText(
    "Provisoire : réaménagement ou rééchelonnement du 10/11/2025 (PRO-2022-7) : le tableau d'amortissement qu'il met en place",
    { timeout: 30_000 },
  );
  await expect(computed(card, "total")).toHaveText(/^19\s560,47\s€$/);
});
