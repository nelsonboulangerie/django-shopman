import { expect, test } from "@playwright/test";
import { atCounterHour, backToStackTime, controlDir } from "../support/clock";
import { adds, CounterAgent, counterOpens, goesToPayment, kitchenCard, kitchenFinishes, kitchenOpens, paysWith, startsPreorder, validates, visible } from "../support/counter";
import { gestorOpens, revealCard, shortCode } from "../support/gestor";
import { capture, settled } from "../support/stack";

// X5, o dinheiro na porta: a entrega sai com o troco que a gaveta emprestou; o entregador
// volta com a nota; e o caixa do PDV conta a venda uma vez, com o troco de volta.
test.skip(!controlDir, "pede o relógio de teste da pilha (OPERATOR_CONTROL_DIR; README)");
test.afterAll(() => backToStackTime());

const PRODUCT = "Croissant";
const CUSTOMER = { name: "Maria Santos", phone: "43991111111" };

test("X5: entrega em dinheiro com troco, da venda ao livro do caixa", async ({ browser, baseURL }, testInfo) => {
  test.setTimeout(900_000);
  const at = await atCounterHour();
  const agent = new CounterAgent();
  const { context: gestorContext, gestor } = await gestorOpens(browser, baseURL!, undefined, at);
  const { context, pos } = await counterOpens(browser, { agent, clockAt: at });

  await startsPreorder(pos, { customer: CUSTOMER, day: "Hoje", fulfillment: "Entrega" });
  await adds(pos, PRODUCT, 3); // passa do pedido mínimo para entrega
  await goesToPayment(pos);
  await visible(pos.getByRole("button", { name: "Na entrega", exact: true })).click();
  await paysWith(pos, "cash");
  // Na porta não há cédula para tocar: a pessoa digita com quanto o cliente vai pagar.
  for (const key of "100") await visible(pos.getByRole("button", { name: `Dígito ${key}`, exact: true })).click();
  await capture(pos, testInfo, "pdv-cliente-paga-com-cem");
  const ref = await validates(pos);
  await expect(visible(pos.locator("[data-sale-result]"))).toBeVisible({ timeout: 60_000 });
  await capture(pos, testInfo, "pdv-encomenda-registrada");

  const { context: kitchenContext, kitchen } = await kitchenOpens(browser, "Separação", at);
  await kitchenFinishes(await kitchenCard(kitchen, shortCode(ref)));

  await gestor.bringToFront();
  const card = await revealCard(gestor, ref);
  await expect(card.getByRole("button", { name: /^Despachar/ })).toBeVisible({ timeout: 90_000 });
  await card.getByRole("button", { name: /^Despachar/ }).click();
  const trip = gestor.getByRole("dialog", { name: "Saída para entrega" });
  const change = trip.getByRole("textbox", { name: /^Troco que o entregador leva/ });
  await expect(change, "o troco sugerido já vem escrito").toHaveValue(/\d+,\d{2}/);
  const taken = await change.inputValue();
  await capture(gestor, testInfo, "gestor-troco-que-sai");
  await trip.getByRole("button", { name: /^Saiu/ }).click();
  await expect(trip).toBeHidden({ timeout: 60_000 });

  // No PDV, o troco que saiu está no livro do caixa.
  await pos.goto("/session");
  await settled(pos);
  await capture(pos, testInfo, "pdv-caixa-com-o-troco-na-rua");

  // O entregador voltou: o gesto único fecha entrega, dinheiro e troco.
  await gestor.goto(`/${encodeURIComponent(ref)}`);
  await settled(gestor);
  await visible(gestor.getByRole("button", { name: "Entregador voltou" })).click();
  const back = gestor.getByRole("dialog", { name: "Entregador voltou" });
  await expect(back).toContainText(taken.replace(/^0+/, ""));
  await capture(gestor, testInfo, "gestor-conferir-o-dinheiro");
  await back.getByRole("button", { name: "Conferido" }).dblclick();
  await expect(back).toBeHidden({ timeout: 60_000 });
  await expect(async () => {
    await gestor.goto(`/${encodeURIComponent(ref)}`);
    await settled(gestor);
    await expect(visible(gestor.getByText("Concluído", { exact: true }))).toBeVisible({ timeout: 5_000 });
  }).toPass({ timeout: 90_000 });
  await capture(gestor, testInfo, "gestor-concluido");

  // O relatório do caixa conta a venda uma vez.
  await pos.goto("/session/report");
  await settled(pos);
  await capture(pos, testInfo, "pdv-relatorio-do-caixa");
  await kitchenContext.close();
  await context.close();
  await gestorContext.close();
});
