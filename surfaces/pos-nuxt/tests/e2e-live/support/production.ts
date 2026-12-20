// A Produção na pilha do PDV ao vivo (J-P5, WP-F13): a Cozinha lê o pedido à Produção
// no Planejamento e planeja. Desbloquear com o PIN é o gesto do kit, o mesmo de todo app de
// operador, que `./operator` reexporta (#3407); aqui fica só o que é da Produção. Não se
// importa da suíte de operador da Produção porque o módulo de pilha dela lê as variáveis
// dela ao carregar.
import { expect, type Page } from "@playwright/test";

import { managerSignsIn, settled } from "./operator";

export const productionUrl = (process.env.PDV_LIVE_PRODUCTION_URL || "").replace(/\/$/, "");

/** A Gerente libera um dispositivo novo da Produção, sem posto (a Produção não pede). */
export async function managerReleasesProductionDevice(page: Page): Promise<void> {
  await managerSignsIn(page);
  for (const name of ["Usar sem vincular", "Agora não"]) {
    const skip = page.getByRole("button", { name, exact: true }).first();
    if (await skip.isVisible().catch(() => false)) {
      await skip.click();
      await skip.waitFor({ state: "hidden", timeout: 30_000 });
    }
  }
  await settled(page);
}

/** O Planejamento da data, aberto pela URL que o atalho da Produção carrega. */
export async function opensPlanning(page: Page, iso: string): Promise<void> {
  await page.goto(`/plan?date=${iso}`);
  await settled(page);
  await expect(page.locator("[data-plan-table], [data-plan-empty], [data-plan-promised-band]").first()).toBeVisible({ timeout: 60_000 });
}

/**
 * Quem pode cancelar lote tira do plano da data o lote do `sku`, pelo Planejamento: o item
 * planejado, "Corrigir quantidade", zero, o motivo e "Remover do plano" (o gesto da J-P3).
 * Antes, a encomenda que dependia dele já saiu: o diálogo diz que nenhuma depende.
 */
export async function removesFromPlan(page: Page, iso: string, sku: string): Promise<void> {
  await opensPlanning(page, iso);
  await page.locator("[data-planned-toggle]").click();
  await page.locator(`[data-planned-row][data-sku="${sku}"]`).click();
  await page.getByRole("menuitem", { name: "Corrigir quantidade" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible({ timeout: 30_000 });
  await dialog.getByRole("textbox", { name: "Quantidade planejada" }).fill("0");
  await expect(dialog.locator("[data-lot-stakes-free]"), "nenhuma encomenda depende do lote").toBeVisible({ timeout: 30_000 });
  await dialog.getByRole("button", { name: "Planejado a mais", exact: true }).click();
  const removed = page.waitForResponse((r) => /\/production\/.*plan/.test(r.url()) && r.request().method() === "POST", { timeout: 60_000 });
  await dialog.getByRole("button", { name: "Remover do plano" }).click();
  expect((await removed).ok(), "o lote saiu do plano").toBe(true);
  await expect(dialog).toBeHidden({ timeout: 30_000 });
  await expect(page.locator(`[data-planned-row][data-sku="${sku}"]`)).toHaveCount(0, { timeout: 60_000 });
}
