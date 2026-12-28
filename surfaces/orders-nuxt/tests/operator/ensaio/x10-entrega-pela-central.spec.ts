import { expect, test } from "@playwright/test";
import { atCounterHour, backToStackTime, controlDir } from "../support/clock";
import { adds, CounterAgent, counterOpens, goesToPayment, kitchenCard, kitchenFinishes, kitchenOpens, paysWith, startsPreorder, validates, visible } from "../support/counter";
import { courierSays, courierStack } from "../support/courier";
import { gestorOpens, revealCard, shortCode } from "../support/gestor";
import { capture, settled } from "../support/stack";

// X10, a entrega pela central com o débito na porta: o Gestor chama o entregador do cartão
// Pronto e vê o que ele leva e quanto custa; os avisos da central mudam a tela sozinha; e o
// fim da corrida não conclui o pedido enquanto a maquininha não voltar.
test.skip(!controlDir, "pede o relógio de teste da pilha (OPERATOR_CONTROL_DIR; README)");
test.skip(!courierStack, "pede a central simulada (OPERATOR_TAON=1; README)");
test.afterAll(() => backToStackTime());

const CUSTOMER = { name: "Maria Santos", phone: "43991111111" };

test("X10: a central leva a maquininha e o pedido espera a volta", async ({ browser, baseURL }, testInfo) => {
  test.setTimeout(900_000);
  const at = await atCounterHour();
  const started = Date.now();
  // A hora do aviso é a do relógio da pilha agora: aviso mais velho que a chamada é ignorado.
  const now = () => new Date(Date.parse(at) + (Date.now() - started) + 1_000).toISOString();
  const { context: gestorContext, gestor } = await gestorOpens(browser, baseURL!, undefined, at);
  const out = gestor.locator("[data-equipment-out-menu]").filter({ visible: true });
  await expect(out).toHaveText(/1 maquininha na rua/, { timeout: 60_000 });
  await out.click();
  await gestor.locator("[data-equipment-out-back]").first().click();
  await expect(out).toHaveCount(0, { timeout: 60_000 });

  const { context, pos } = await counterOpens(browser, { agent: new CounterAgent(), clockAt: at });
  await startsPreorder(pos, { customer: CUSTOMER, day: "Hoje", fulfillment: "Entrega" });
  await adds(pos, "Croissant", 3); // passa do pedido mínimo para entrega
  await goesToPayment(pos);
  await visible(pos.getByRole("button", { name: "Na entrega", exact: true })).click();
  await paysWith(pos, "debit");
  const ref = await validates(pos);
  const { context: kitchenContext, kitchen } = await kitchenOpens(browser, "Separação", at);
  await kitchenFinishes(await kitchenCard(kitchen, shortCode(ref)));

  // 1 · Chama do cartão Pronto: o que leva e quanto custa, antes do toque que gasta.
  await gestor.bringToFront();
  const card = await revealCard(gestor, ref);
  await expect(card.getByRole("button", { name: /Chamar entregador/ }).first()).toBeVisible({ timeout: 90_000 });
  await capture(gestor, testInfo, "gestor-pronto-com-a-central");
  await card.getByRole("button", { name: /Chamar entregador/ }).first().click();
  const custody = gestor.locator("[data-call-sheet-custody]");
  await expect(custody).toContainText("Maquininha", { timeout: 30_000 });
  await expect(gestor.locator("[data-call-sheet-quote]")).toContainText(/R\$/, { timeout: 60_000 });
  await capture(gestor, testInfo, "gestor-chamar-entregador");
  const confirm = gestor.locator("[data-call-sheet-confirm]");
  await expect(confirm).toHaveText(/Chamar entregador para/);
  await confirm.dblclick();
  await expect(confirm).toBeHidden({ timeout: 60_000 });

  // 2 · A corrida anda pelos avisos da central.
  await gestor.goto(`/${encodeURIComponent(ref)}`);
  await settled(gestor);
  await expect(visible(gestor.getByText("Procurando entregador"))).toBeVisible({ timeout: 90_000 });
  await capture(gestor, testInfo, "gestor-procurando");
  await courierSays(ref, "A", now());
  await expect(visible(gestor.getByText(/a caminho da loja/i))).toBeVisible({ timeout: 90_000 });
  await capture(gestor, testInfo, "gestor-a-caminho");
  await gestor.waitForTimeout(3_000);
  await courierSays(ref, "E", now());
  await expect(visible(gestor.getByText("Saiu para entrega"))).toBeVisible({ timeout: 90_000 });
  await capture(gestor, testInfo, "gestor-saiu");
  await gestor.goto("/");
  await settled(gestor);
  await expect(out).toHaveText(/1 maquininha na rua/, { timeout: 90_000 });
  await capture(gestor, testInfo, "gestor-maquininha-na-rua");
  await gestor.goto(`/${encodeURIComponent(ref)}`);
  await settled(gestor);

  // 3 · Terminou: entregue, mas o pedido fica.
  await gestor.waitForTimeout(3_000);
  await courierSays(ref, "F", now());
  const returned = visible(gestor.getByRole("button", { name: "Entregador voltou" }));
  await expect(returned).toBeVisible({ timeout: 90_000 });
  await gestor.reload();
  await settled(gestor);
  await expect(returned).toBeVisible({ timeout: 60_000 });
  await expect(gestor.getByText("Concluído", { exact: true }).filter({ visible: true })).toHaveCount(0);
  await capture(gestor, testInfo, "gestor-entregue-espera-a-volta");
  await returned.click();
  const back = gestor.getByRole("dialog", { name: "Entregador voltou" });
  await expect(back).toContainText(/maquininha/i);
  await back.getByRole("button", { name: "Conferido" }).click();
  await expect(back).toBeHidden({ timeout: 60_000 });
  await expect(async () => {
    await gestor.goto(`/${encodeURIComponent(ref)}`);
    await settled(gestor);
    await expect(visible(gestor.getByText("Concluído", { exact: true }))).toBeVisible({ timeout: 5_000 });
  }).toPass({ timeout: 90_000 });
  await capture(gestor, testInfo, "gestor-concluido");

  await kitchenContext.close();
  await context.close();
  await gestorContext.close();
});
