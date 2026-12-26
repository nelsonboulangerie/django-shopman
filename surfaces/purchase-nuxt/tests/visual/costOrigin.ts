import type { Page } from "@playwright/test";

/** A tabela do fornecedor só salva com a origem do preço declarada (#5972). */
export async function declareCostOrigin(page: Page): Promise<void> {
  const fields = page.locator("[data-cost-batch] [data-cost-origin]");
  await fields.locator("[data-cost-origin-kind]").click();
  await page.getByRole("option", { name: "Cotação", exact: true }).click();
  await fields.getByRole("spinbutton").first().click();
  await page.keyboard.type("10102026");
}
