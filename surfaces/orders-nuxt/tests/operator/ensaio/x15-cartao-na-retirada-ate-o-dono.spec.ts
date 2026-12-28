import { expect, test } from "@playwright/test";
import { atCounterHour, backToStackTime, controlDir } from "../support/clock";
import { countsAndCloses, countsLeftovers, money, opensFreshDrawer, ownerOpensClosing, ownerReadsBalanced, saleTotalQ } from "../support/closing";
import { adds, backToTheBoard, CounterAgent, counterOpens, goesToPayment, kitchenCard, kitchenFinishes, kitchenOpens, logsRefusals, paysWith, startsPreorder, switchesTo, takesNextTab, validates, validateButton, visible } from "../support/counter";
import { shortCode } from "../support/gestor";
import { capture, cast, settled } from "../support/stack";

// X15, o cartão na retirada até a conferência do dono: no mesmo caixa, uma venda de balcão já
// paga no débito e uma encomenda de hoje paga no crédito quando o cliente busca. O relatório da
// maquininha traz os dois, e o dono lê esse total uma vez só.
test.skip(!controlDir, "pede o relógio de teste da pilha (OPERATOR_CONTROL_DIR; README)");
test.afterAll(() => backToStackTime());

const CUSTOMER = { name: "Ana Ferreira", phone: "43995555555" };
const FLOAT_Q = 20000;

test("X15: cartão na retirada, do PDV à conferência do dono", async ({ browser }, testInfo) => {
  test.setTimeout(1_200_000);
  const at = await atCounterHour();
  const agent = new CounterAgent();
  const { context, pos } = await counterOpens(browser, { who: cast.manager, agent, clockAt: at });
  logsRefusals(pos, "X15 PDV");
  await opensFreshDrawer(pos, FLOAT_Q);

  // 1 · A Caixa: uma venda de balcão no débito e a encomenda, para pagar na retirada.
  await switchesTo(pos, cast.cashier);
  await takesNextTab(pos);
  await adds(pos, "Espresso");
  await goesToPayment(pos);
  await paysWith(pos, "debit");
  const counterQ = await saleTotalQ(pos);
  await validates(pos);
  await backToTheBoard(pos);
  await startsPreorder(pos, { customer: CUSTOMER, day: "Hoje", fulfillment: "Retirada" });
  await adds(pos, "Croissant", 3);
  await goesToPayment(pos);
  await visible(pos.getByRole("button", { name: "Na retirada", exact: true })).click();
  await paysWith(pos, "debit");
  const pickupQ = await saleTotalQ(pos);
  const ref = await validates(pos);
  console.log(`X15: balcão ${money(counterQ)}, retirada ${money(pickupQ)}, pedido ${ref}`);

  // 2 · Pronto na Separação.
  const { context: kitchenContext, kitchen } = await kitchenOpens(browser, "Separação", at);
  await kitchenFinishes(await kitchenCard(kitchen, shortCode(ref)));

  // 3 · O cliente busca e paga no crédito: receber e entregar num gesto.
  await pos.bringToFront();
  await pos.goto(`/preorders/${encodeURIComponent(ref)}`);
  await settled(pos);
  await pos.locator("[data-preorder-hand-over], [data-preorder-hand-over-bar] button").filter({ visible: true }).first().click({ timeout: 60_000 });
  await expect(pos.locator("[data-preorder-balance-payment]")).toBeVisible({ timeout: 60_000 });
  await paysWith(pos, "credit");
  await capture(pos, testInfo, "pdv-receber-na-retirada");
  const handedOver = pos.waitForResponse((r) => r.url().includes("/hand-over/") && r.request().method() === "POST", { timeout: 90_000 });
  await validateButton(pos).click();
  const charged = visible(pos.locator("[data-pos-machine-charged]"));
  await Promise.race([handedOver, charged.waitFor({ timeout: 90_000 })]);
  if (await charged.isVisible().catch(() => false)) await charged.click();
  expect((await handedOver).status(), "recebeu e entregou").toBe(200);

  // 4 · A Gerente conta às cegas: a gaveta só tem o fundo, e a maquininha tem as duas vendas.
  await switchesTo(pos, cast.manager);
  await countsAndCloses(pos, FLOAT_Q, counterQ + pickupQ, () => capture(pos, testInfo, "gaveta-e-maquininha-contadas"));

  // 5 · O dono lê o total das duas, uma vez só.
  const owner = await ownerOpensClosing(browser, at);
  await countsLeftovers(owner);
  await capture(owner, testInfo, "dono-conferencia");
  await ownerReadsBalanced(owner, counterQ + pickupQ);

  for (const opened of [owner.context(), kitchenContext, context]) await opened.close();
});
