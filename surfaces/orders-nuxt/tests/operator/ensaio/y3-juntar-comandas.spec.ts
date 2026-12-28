import { expect, test } from "@playwright/test";
import { adds, backToTheBoard, CounterAgent, counterOpens, goesToPayment, logsRefusals, paysWith, takesNextTab, validates, visible } from "../support/counter";
import { capture, settled } from "../support/stack";

// Y3, juntar comandas: a mesa vira uma conta só. Os itens vão, a comanda vazia se libera, e o
// desconto lançado na que some não passa calado: a tela diz onde lançar de novo.
test("Y3: juntar duas comandas, com desconto na que some", async ({ browser }, testInfo) => {
  test.setTimeout(900_000);
  const { context, pos } = await counterOpens(browser, { agent: new CounterAgent() });
  logsRefusals(pos, "Y3");
  const stays = await takesNextTab(pos);
  await adds(pos, "Espresso");
  await backToTheBoard(pos);
  const leaves = await takesNextTab(pos);
  expect(leaves).not.toBe(stays);
  await adds(pos, "Cappuccino");

  await goesToPayment(pos);
  await visible(pos.getByRole("button", { name: /^Desconto/ })).click();
  const discount = pos.getByRole("dialog", { name: "Desconto" });
  const value = discount.getByPlaceholder("0");
  await value.click();
  await value.pressSequentially("10");
  const reason = discount.getByRole("button", { name: "Cortesia", exact: true });
  if (await reason.isVisible().catch(() => false)) await reason.click();
  await discount.getByRole("button", { name: "Voltar ao pagamento" }).click();
  await expect(discount).toBeHidden({ timeout: 30_000 });
  await capture(pos, testInfo, "desconto-lancado");
  await pos.keyboard.press("Escape");
  await expect(visible(pos.getByPlaceholder(/Buscar produto/))).toBeVisible({ timeout: 30_000 });
  await settled(pos);

  await visible(pos.getByRole("button", { name: /^Transferir/ })).click();
  const move = pos.getByRole("dialog", { name: "Transferir" });
  const target = move.locator("[data-pos-move-target]").filter({ hasText: stays });
  await expect(target.first()).toBeVisible({ timeout: 30_000 });
  await target.first().click();
  await capture(pos, testInfo, "transferir-para-a-outra");
  // Abrir e desistir não tira o desconto nem o repete: R$ 12,00 menos 10% é R$ 10,80.
  await move.getByRole("button", { name: "Cancelar" }).click();
  await expect(visible(pos.locator("[data-item-select]"))).toBeVisible();
  await pos.waitForTimeout(4_000);
  await expect(visible(pos.getByRole("button", { name: /^Pagamento/ }))).toContainText("10,80");
  await expect(pos.getByText(/10,92|9,72/), "10% de novo sobre o que já caiu 10%").toHaveCount(0);
  await capture(pos, testInfo, "desistir-mantem-o-desconto");
  await visible(pos.getByRole("button", { name: /^Transferir/ })).click();
  await expect(target.first()).toBeVisible({ timeout: 30_000 });
  await target.first().click();
  await move.locator("[data-pos-move-submit]").click();
  const said = pos.getByText(/ficou vazia e foi liberada\./).first();
  await expect(said).toBeVisible({ timeout: 30_000 });
  console.log(`Y3 aviso: ${await said.textContent()}`);
  await expect(said).toContainText("O desconto dela não foi junto: se ainda vale, lance na outra comanda.");
  await capture(pos, testInfo, "aviso-do-desconto");

  // A comanda que fica tem as duas linhas e recebe uma vez.
  await backToTheBoard(pos);
  await visible(pos.getByRole("button", { name: new RegExp(`#?${stays}\\b`) })).click();
  for (const product of ["Espresso", "Cappuccino"]) {
    await expect(visible(pos.locator("[data-item-select]").filter({ hasText: product }))).toBeVisible({ timeout: 30_000 });
  }
  await capture(pos, testInfo, "conta-junta");
  await goesToPayment(pos);
  await paysWith(pos, "cash");
  await validates(pos);
  await expect(visible(pos.locator("[data-sale-result]"))).toContainText("Venda concluída", { timeout: 60_000 });
  await capture(pos, testInfo, "concluida");
  await context.close();
});
