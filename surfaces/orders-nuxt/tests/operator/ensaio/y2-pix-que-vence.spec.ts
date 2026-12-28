import { expect, test, type Page } from "@playwright/test";
import { backToStackTime, controlDir, stackNow, travelTo } from "../support/clock";
import { adds, backToTheBoard, CounterAgent, counterOpens, goesToPayment, logsRefusals, paysWith, takesNextTab, validates, visible } from "../support/counter";
import { operatorUnlocksWithPin } from "../support/operator";
import { capture, cast } from "../support/stack";

// Y2, o Pix que ninguém paga: o prazo vence, o servidor cancela a venda, e a tela diz que nada
// foi cobrado e manda vender de novo. Nunca manda receber pelo pedido cancelado.
test.skip(!controlDir, "pede o relógio de teste da pilha (OPERATOR_CONTROL_DIR; README)");
test.beforeEach(() => backToStackTime());
test.afterAll(() => backToStackTime());

const PAST_THE_DEADLINE_MS = 20 * 60_000;

/** O posto trava com 60 s sem toque: quem volta ao balcão destrava antes de ler a tela. */
const backAtTheCounter = async (pos: Page): Promise<void> => {
  const lock = pos.getByRole("heading", { name: "Identifique-se para operar" });
  if (await lock.waitFor({ timeout: 30_000 }).then(() => true, () => false)) await operatorUnlocksWithPin(pos, cast.cashier);
};

test("Y2a: o Pix vence na tela da venda", async ({ browser }, testInfo) => {
  test.setTimeout(900_000);
  const { context, pos } = await counterOpens(browser, { agent: new CounterAgent() });
  logsRefusals(pos, "Y2a");
  await takesNextTab(pos);
  await adds(pos, "Espresso");
  await goesToPayment(pos);
  await paysWith(pos, "pix");
  const ref = await validates(pos);
  const result = visible(pos.locator("[data-sale-result]"));
  await expect(result).toContainText("Aguardando Pix", { timeout: 60_000 });
  await capture(pos, testInfo, "aguardando-pix");

  await travelTo(new Date(stackNow().getTime() + PAST_THE_DEADLINE_MS).toISOString(), [context]);
  await capture(pos, testInfo, "logo-depois-do-prazo");
  await backAtTheCounter(pos);
  await expect(result, `o pedido ${ref} cancelado pelo prazo`).toContainText("Venda cancelada", { timeout: 180_000 });
  await expect(result).toContainText(/[Nn]ada foi cobrado/);
  await expect(result).not.toContainText(/Receba de outra forma|segue em aberto|em aberto/);
  await capture(pos, testInfo, "venda-cancelada");

  // Vender de novo, agora em dinheiro.
  await backToTheBoard(pos);
  await takesNextTab(pos);
  await adds(pos, "Espresso");
  await goesToPayment(pos);
  await paysWith(pos, "cash");
  expect(await validates(pos)).not.toBe(ref);
  await expect(visible(pos.locator("[data-sale-result]"))).toContainText("Venda concluída", { timeout: 60_000 });
  await context.close();
});

test("Y2b: o Pix vence enquanto o balcão já está em outra venda", async ({ browser }, testInfo) => {
  test.setTimeout(900_000);
  const { context, pos } = await counterOpens(browser, { agent: new CounterAgent() });
  logsRefusals(pos, "Y2b");
  await takesNextTab(pos);
  await adds(pos, "Espresso");
  await goesToPayment(pos);
  await paysWith(pos, "pix");
  const ref = await validates(pos);
  await expect(visible(pos.locator("[data-sale-result]"))).toContainText("Aguardando Pix", { timeout: 60_000 });
  await backToTheBoard(pos);
  await takesNextTab(pos);
  await adds(pos, "Cappuccino");
  await travelTo(new Date(stackNow().getTime() + PAST_THE_DEADLINE_MS).toISOString(), [context]);
  await backAtTheCounter(pos);
  await expect(pos.getByText(`O Pix do pedido ${ref} não foi pago e o pedido foi cancelado. Nada foi cobrado.`).first()).toBeVisible({ timeout: 180_000 });
  await capture(pos, testInfo, "aviso-em-outra-venda");
  await expect(visible(pos.locator("[data-item-select]")), "a venda em curso segue").toContainText("Cappuccino");
  await context.close();
});
