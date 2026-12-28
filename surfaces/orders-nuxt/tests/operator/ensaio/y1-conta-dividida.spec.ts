import { expect, test, type Page } from "@playwright/test";
import { adds, CounterAgent, counterOpens, goesToPayment, logsRefusals, paysWith, takesNextTab, validates, visible } from "../support/counter";
import { capture } from "../support/stack";

// Y1, a conta dividida: três amigos, cada um do seu jeito. As partes fecham no total, a tela diz
// quem falta, e a venda conclui com as três formas.
const share = async (pos: Page, people: number): Promise<void> => {
  await visible(pos.getByRole("button", { name: "Dividir conta" })).click();
  const modal = pos.getByRole("dialog", { name: "Dividir conta" });
  await modal.getByRole("button", { name: new RegExp(`^Dividir em ${people} pessoas`) }).click();
  await expect(modal).toBeHidden({ timeout: 10_000 });
};
const divided = (pos: Page, paid: number, people: number) =>
  visible(pos.getByRole("button", { name: `Conta dividida em ${people}, ${paid} de ${people} lançadas. Abrir para alterar` }));
const remaining = (pos: Page) => visible(pos.getByText("Restante", { exact: true }).locator(".."));

test("Y1a: três pessoas, dinheiro, débito e crédito", async ({ browser }, testInfo) => {
  test.setTimeout(900_000);
  const { context, pos } = await counterOpens(browser, { agent: new CounterAgent() });
  logsRefusals(pos, "Y1a");
  await takesNextTab(pos);
  await adds(pos, "Cappuccino", 3);
  await goesToPayment(pos);
  await share(pos, 3);
  await capture(pos, testInfo, "dividida-em-tres");
  for (const [index, method] of (["cash", "debit", "credit"] as const).entries()) {
    await paysWith(pos, method);
    await expect(divided(pos, index + 1, 3)).toBeVisible({ timeout: 15_000 });
  }
  const amounts = await pos.getByRole("button", { name: /^Editar .+ de / }).filter({ visible: true }).allInnerTexts();
  console.log(`Y1a partes: ${JSON.stringify(amounts)}`);
  expect(amounts).toHaveLength(3);
  expect(new Set(amounts.map((text) => text.match(/\d+,\d\d/)?.[0])).size, "três partes iguais").toBe(1);
  await expect(remaining(pos)).toContainText("R$ 0,00");
  await capture(pos, testInfo, "tres-partes");
  await validates(pos);
  await expect(visible(pos.locator("[data-sale-result]"))).toContainText("Venda concluída", { timeout: 60_000 });
  await capture(pos, testInfo, "concluida");
  await context.close();
});

test("Y1b: a primeira pessoa entrega uma nota maior que a parte dela", async ({ browser }, testInfo) => {
  test.setTimeout(900_000);
  const { context, pos } = await counterOpens(browser, { agent: new CounterAgent() });
  logsRefusals(pos, "Y1b");
  await takesNextTab(pos);
  await adds(pos, "Cappuccino", 3);
  await goesToPayment(pos);
  await share(pos, 3);
  await paysWith(pos, "cash");
  await visible(pos.getByRole("button", { name: /^Recebi nota de R\$\s20,00/ })).click();
  await capture(pos, testInfo, "nota-de-vinte-na-parte-de-doze");
  await paysWith(pos, "debit");
  await expect(divided(pos, 2, 3)).toBeVisible({ timeout: 15_000 });
  await paysWith(pos, "credit");
  await expect(divided(pos, 3, 3)).toBeVisible({ timeout: 15_000 });
  const amounts = await pos.getByRole("button", { name: /^Editar .+ de / }).filter({ visible: true }).allInnerTexts();
  console.log(`Y1b partes: ${JSON.stringify(amounts)}`);
  await capture(pos, testInfo, "o-que-sobra-para-os-outros");
  await context.close();
});
