import { expect, test } from "@playwright/test";
import { atCounterHour, backToStackTime, controlDir } from "../support/clock";
import { countsAndCloses, countsLeftovers, money, opensFreshDrawer, ownerOpensClosing, ownerReadsBalanced, saleTotalQ } from "../support/closing";
import { adds, backToTheBoard, CounterAgent, counterOpens, goesToPayment, kitchenCard, kitchenFinishes, kitchenOpens, logsRefusals, paysWith, startsPreorder, switchesTo, validates, visible } from "../support/counter";
import { gestorOpens, revealCard, shortCode } from "../support/gestor";
import { capture, cast, settled } from "../support/stack";

// X16, duas entregas numa saída: uma paga no débito na porta, a outra em dinheiro com troco. O
// entregador leva a maquininha e o troco, volta, um gesto fecha as duas, e o caixa bate.
test.skip(!controlDir, "pede o relógio de teste da pilha (OPERATOR_CONTROL_DIR; README)");
test.afterAll(() => backToStackTime());

const CARD = { name: "Maria Santos", phone: "43991111111" };
const CASH = { name: "Ana Ferreira", phone: "43995555555" };
const FLOAT_Q = 20000;

test("X16: duas entregas numa saída, débito e dinheiro com troco, até o caixa bater", async ({ browser, baseURL }, testInfo) => {
  test.setTimeout(1_200_000);
  const at = await atCounterHour();
  const agent = new CounterAgent();
  const { context: gestorContext, gestor } = await gestorOpens(browser, baseURL!, undefined, at);
  const out = gestor.locator("[data-equipment-out-menu]").filter({ visible: true });
  await out.click();
  await gestor.locator("[data-equipment-out-back]").first().click();
  await expect(out, "a maquininha do seed voltou").toHaveCount(0, { timeout: 60_000 });
  const { context, pos } = await counterOpens(browser, { who: cast.manager, agent, clockAt: at });
  logsRefusals(pos, "X16 PDV");
  logsRefusals(gestor, "X16 Gestor");
  await opensFreshDrawer(pos, FLOAT_Q);

  // 1 · A Caixa registra as duas encomendas de hoje.
  await switchesTo(pos, cast.cashier);
  const registers = async (customer: typeof CARD, method: "debit" | "cash", croissants: number) => {
    await startsPreorder(pos, { customer, day: "Hoje", fulfillment: "Entrega" });
    await adds(pos, "Croissant", croissants);
    await goesToPayment(pos);
    await visible(pos.getByRole("button", { name: "Na entrega", exact: true })).click();
    await paysWith(pos, method);
    if (method === "cash") for (const key of "100") await visible(pos.getByRole("button", { name: `Dígito ${key}`, exact: true })).click();
    const totalQ = await saleTotalQ(pos);
    const ref = await validates(pos);
    await backToTheBoard(pos);
    return { ref, totalQ };
  };
  const card = await registers(CARD, "debit", 3);
  const cash = await registers(CASH, "cash", 4);
  console.log(`X16: débito ${card.ref} ${money(card.totalQ)}, dinheiro ${cash.ref} ${money(cash.totalQ)}`);

  // 2 · As duas ficam prontas.
  const { context: kitchenContext, kitchen } = await kitchenOpens(browser, "Separação", at);
  for (const { ref } of [card, cash]) await kitchenFinishes(await kitchenCard(kitchen, shortCode(ref)));

  // 3 · Uma saída só: a maquininha para uma, o troco para a outra.
  await gestor.bringToFront();
  await expect((await revealCard(gestor, cash.ref)).getByRole("button", { name: /^Despachar/ })).toBeVisible({ timeout: 90_000 });
  const board = await revealCard(gestor, card.ref);
  await board.getByRole("button", { name: /^Despachar/ }).click({ timeout: 90_000 });
  const trip = gestor.getByRole("dialog", { name: "Saída para entrega" });
  await trip.locator("[data-dispatch-together]").getByRole("checkbox", { name: new RegExp(shortCode(cash.ref)) }).click();
  await expect(trip.getByRole("textbox", { name: /^Troco que o entregador leva/ })).toHaveValue(money(10000 - cash.totalQ));
  await capture(gestor, testInfo, "gestor-duas-numa-saida");
  await trip.getByRole("button", { name: /^Saiu/ }).click();
  await expect(trip).toBeHidden({ timeout: 60_000 });

  // 4 · O entregador voltou: um gesto fecha as duas.
  await gestor.goto(`/${encodeURIComponent(card.ref)}`);
  await settled(gestor);
  await visible(gestor.getByRole("button", { name: "Entregador voltou" })).click();
  const back = gestor.getByRole("dialog", { name: "Entregador voltou" });
  await expect(back, "a nota de cem volta inteira").toContainText("100,00");
  await expect(back).toContainText(/maquininha/i);
  await capture(gestor, testInfo, "gestor-conferir-as-duas");
  await back.getByRole("button", { name: "Conferido" }).dblclick();
  await expect(back).toBeHidden({ timeout: 60_000 });
  for (const { ref } of [card, cash]) {
    await expect(async () => {
      await gestor.goto(`/${encodeURIComponent(ref)}`);
      await settled(gestor);
      await expect(visible(gestor.getByText("Concluído", { exact: true }))).toBeVisible({ timeout: 5_000 });
    }, `${ref} concluído`).toPass({ timeout: 90_000 });
  }

  // 5 · A gaveta tem o fundo e a entrega em dinheiro; a maquininha, a do débito.
  await switchesTo(pos, cast.manager);
  await countsAndCloses(pos, FLOAT_Q + cash.totalQ, card.totalQ, () => capture(pos, testInfo, "gaveta-e-maquininha-contadas"));
  const owner = await ownerOpensClosing(browser, at);
  await countsLeftovers(owner);
  await ownerReadsBalanced(owner, card.totalQ);

  for (const opened of [owner.context(), kitchenContext, context, gestorContext]) await opened.close();
});
