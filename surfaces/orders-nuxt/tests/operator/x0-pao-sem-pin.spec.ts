import { expect, test } from "@playwright/test";
import { shopDate } from "./support/clock";
import { logsRefusals, signature } from "./support/counter";
import { lockDevice, managerSignsIn } from "./support/operator";
import { operatorUnlocksWithPin } from "../../../operator-kit/tests/support/operatorGestures";
import { capture, cast, roleContext, settled, stack } from "./support/stack";

// X0, o pão do dia sem gerente: quem produz confirma o lote planejado e finaliza, sem
// registrar a massa e sem PIN de gerente em nenhum passo.
const PRODUCT = "Baguette de Tradition";
const QUANTITY = 10;

test.skip(!stack.production, "pede a Produção na pilha (OPERATOR_PRODUCTION_URL)");

test("X0: o lote do pão fecha sem PIN de gerente", async ({ browser }, testInfo) => {
  test.setTimeout(900_000);
  const context = await roleContext(browser, stack.production);
  const page = await context.newPage();
  logsRefusals(page, "X0");
  await managerSignsIn(page);
  const unbound = page.getByRole("button", { name: "Usar sem vincular" });
  await unbound.waitFor({ timeout: 20_000 }).then(() => unbound.click(), () => undefined);
  await lockDevice(page);
  await operatorUnlocksWithPin(page, cast.production);
  const today = shopDate();

  // O plano do dia: mais um lote do pão, como o roteiro pede.
  await page.goto(`/plan?date=${today}`);
  await settled(page);
  await page.locator("[data-planned-toggle]").click();
  await page.getByRole("button", { name: new RegExp(`^${PRODUCT}, .*: corrigir`) }).first().click();
  await page.getByRole("menuitem", { name: "Planejar novo lote" }).click();
  const plan = page.getByRole("dialog");
  await plan.getByRole("textbox", { name: "Quantidade planejada" }).fill(String(QUANTITY));
  await capture(page, testInfo, "planejar-dez");
  await plan.getByRole("button", { name: "Confirmar novo lote" }).click();
  await page.waitForTimeout(1_500);
  await capture(page, testInfo, "planejou");
  await expect(plan).toBeHidden({ timeout: 30_000 });

  await page.goto(`/?date=${today}`);
  await settled(page);
  await capture(page, testInfo, "producao");
  await page.getByRole("button", { name: `Confirmar ${PRODUCT}`, exact: true }).first().click();
  const quantity = page.getByRole("textbox", { name: "Quantidade prevista" }).filter({ visible: true }).first();
  await expect(quantity).toBeVisible();
  await quantity.fill(String(QUANTITY));
  const sure = page.getByRole("button", { name: "O número está certo" }).filter({ visible: true }).first();
  if (await sure.isVisible({ timeout: 2_000 }).catch(() => false)) await sure.click();
  await capture(page, testInfo, "confirmar-dez");
  await page.getByRole("button", { name: new RegExp(`^Confirmar ${QUANTITY}`) }).filter({ visible: true }).first().click();
  await expect(quantity).toBeHidden({ timeout: 30_000 });
  await expect(signature(page), "confirmar não pede PIN").toHaveCount(0);

  await page.goto(`/close?date=${today}`);
  await settled(page);
  await page.getByRole("button", { name: `Finalizar o lote de ${PRODUCT}` }).first().click();
  await expect(page.getByText(`Previsto: ${QUANTITY} un.`)).toBeVisible();
  await capture(page, testInfo, "finalizacao");
  await page.getByRole("button", { name: "Finalizar", exact: true }).filter({ visible: true }).first().click();
  await expect(page.getByText(`Lote de ${PRODUCT} finalizado.`).first(), "finaliza sem pedir PIN").toBeVisible({ timeout: 30_000 });
  await expect(signature(page)).toHaveCount(0);
  await capture(page, testInfo, "lote-finalizado");
  await context.close();
});
