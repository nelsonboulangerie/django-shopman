import { expect, test } from "@playwright/test";
import { atCounterHour, backToStackTime, controlDir } from "./support/clock";
import { adds, CounterAgent, counterOpens, goesToPayment, kitchenCard, kitchenFinishes, kitchenOpens, paysWith, startsPreorder, validates, visible } from "./support/counter";
import { gestorOpens, revealCard, shortCode } from "./support/gestor";
import { capture, settled } from "./support/stack";

// X4, a entrega da casa no débito: a maquininha que ficou na rua volta pelo cabeçalho do
// Gestor; o PDV registra a encomenda de hoje para entregar, a cobrar na porta; a Separação dá
// Pronto; o Gestor despacha com a maquininha; e "Entregue" não conclui o pedido enquanto o
// entregador não voltar com ela.
test.skip(!controlDir, "pede o relógio de teste da pilha (OPERATOR_CONTROL_DIR; README)");
test.afterAll(() => backToStackTime());

const PRODUCT = "Croissant";
const CUSTOMER = { name: "Maria Santos", phone: "43991111111" };

test("X4: entrega com débito na porta, do PDV à volta da maquininha", async ({ browser, baseURL }, testInfo) => {
  test.setTimeout(900_000);
  const at = await atCounterHour();
  const agent = new CounterAgent();
  const { context: gestorContext, gestor } = await gestorOpens(browser, baseURL!, undefined, at);

  // 1 · A maquininha presa volta pelo cabeçalho.
  const out = gestor.locator("[data-equipment-out-menu]").filter({ visible: true });
  await expect(out).toHaveText(/1 maquininha na rua/, { timeout: 60_000 });
  await out.click();
  await capture(gestor, testInfo, "gestor-maquininha-na-rua");
  await gestor.locator("[data-equipment-out-back]").first().click();
  await expect(out, "voltou: o botão some").toHaveCount(0, { timeout: 60_000 });

  // 2 · A encomenda de hoje, para entregar, débito na porta.
  const { context, pos } = await counterOpens(browser, { agent, clockAt: at });
  await startsPreorder(pos, { customer: CUSTOMER, day: "Hoje", fulfillment: "Entrega" });
  await adds(pos, PRODUCT, 3); // passa do pedido mínimo para entrega
  await goesToPayment(pos);
  await visible(pos.getByRole("button", { name: "Na entrega", exact: true })).click();
  await paysWith(pos, "debit");
  await capture(pos, testInfo, "pdv-cobrar-na-entrega");
  const ref = await validates(pos);
  await expect(visible(pos.getByText(/Encomenda registrada/))).toBeVisible({ timeout: 60_000 });
  await capture(pos, testInfo, "pdv-encomenda-registrada");
  expect(agent.kicks.length, "nada cobrado agora: a gaveta não abre").toBe(0);

  // 3 · A Separação dá Pronto, e o Gestor recebe o pedido em Prontos.
  const { context: kitchenContext, kitchen } = await kitchenOpens(browser, "Separação", at);
  await kitchenFinishes(await kitchenCard(kitchen, shortCode(ref)));
  await capture(kitchen, testInfo, "separacao-pronto");
  await gestor.bringToFront();
  const card = await revealCard(gestor, ref);
  const dispatch = card.getByRole("button", { name: /^Despachar/ });
  await expect(dispatch).toBeVisible({ timeout: 90_000 });
  await capture(gestor, testInfo, "gestor-pronto-para-despachar");

  // 4 · Sai com a maquininha.
  await dispatch.click();
  const trip = gestor.locator("[data-dispatch-dialog]");
  await expect(trip).toBeVisible();
  await capture(gestor, testInfo, "gestor-saida-para-entrega");
  await trip.getByRole("button", { name: /^Saiu com a / }).click();
  await expect(trip).toBeHidden({ timeout: 60_000 });
  await expect(gestor.locator("[data-equipment-out-menu]").filter({ visible: true })).toHaveText(/1 maquininha na rua/, { timeout: 60_000 });

  // 5 · Entregue: a tela não conclui antes da volta.
  await gestor.goto(`/${encodeURIComponent(ref)}`);
  await settled(gestor);
  await capture(gestor, testInfo, "gestor-na-rua");
  await gestor.locator("[data-action='advance-secondary']").filter({ hasText: /entregue/i }).click();
  await expect(visible(gestor.getByText("Entregue", { exact: true }))).toBeVisible({ timeout: 60_000 });
  await gestor.reload();
  await settled(gestor);
  await expect(visible(gestor.getByRole("button", { name: "Entregador voltou" }))).toBeVisible({ timeout: 60_000 });
  await expect(gestor.getByText("Concluído", { exact: true }).filter({ visible: true })).toHaveCount(0);
  await capture(gestor, testInfo, "gestor-entregue-espera-a-volta");

  // 6 · Voltou: confere, e agora conclui.
  await visible(gestor.getByRole("button", { name: "Entregador voltou" })).click();
  const back = gestor.locator("[data-courier-back-dialog]");
  await expect(back.locator("[data-courier-back-lines]")).toContainText(/maquininha/i);
  await capture(gestor, testInfo, "gestor-conferir-a-volta");
  await back.getByRole("button", { name: "Conferido" }).dblclick();
  await expect(back).toBeHidden({ timeout: 60_000 });
  await expect(async () => {
    await gestor.goto(`/${encodeURIComponent(ref)}`);
    await settled(gestor);
    await expect(visible(gestor.getByText("Concluído", { exact: true }))).toBeVisible({ timeout: 5_000 });
  }).toPass({ timeout: 90_000 });
  await capture(gestor, testInfo, "gestor-concluido");
  await gestor.goto("/");
  await settled(gestor);
  await expect(gestor.locator("[data-equipment-out-menu]").filter({ visible: true })).toHaveCount(0);

  await kitchenContext.close();
  await context.close();
  await gestorContext.close();
});
