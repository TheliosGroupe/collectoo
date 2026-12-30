/**
 * M3b-4, on the stack (new:mutant-survivors-that-change-an-output, W07): what « Importer le tableau d'amortissement »
 * asks for, rendered. A rescheduling's table has its own capital, the one it starts from: asked « tel que le tableau du
 * contrat le donne » alone, ops would type the contract's and the table would be refused.
 */
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: () => undefined }) }));
vi.mock("./calc-actions", () => ({ importSchedule: vi.fn(), settleRefusedDirectPayment: vi.fn() }));

const { ScheduleImport } = await import("./schedule-form");

it("asks for the contract's table or a rescheduling's: its capital, its lines, its document", () => {
  const documents = [{ id: "d-1", file_name: "avenant.pdf" }];
  const props = { accountId: "acc-1", itemId: "a", version: null, documents, idempotencyKey: "k-1" };
  const html = renderToStaticMarkup(createElement(ScheduleImport, props)).replace(/&#x27;/g, "'");
  const labels = [...html.matchAll(/<label[^>]*>([^<]+)</g)].map((m) => m[1].trim());
  expect(labels).toEqual([
    "Capital emprunté, tel que le tableau du contrat le donne, ou capital dont part celui d'un rééchelonnement (en euros)",
    "Lignes du tableau, de la première échéance à la dernière (une par ligne : n ; date ; capital ; intérêts ; assurance ; capital restant dû)",
    "Pièce du dossier (le tableau du contrat ou du rééchelonnement)",
  ]);
});
