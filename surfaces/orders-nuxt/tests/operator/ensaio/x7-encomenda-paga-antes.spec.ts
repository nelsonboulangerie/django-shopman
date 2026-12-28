import { expect, test } from "@playwright/test";
import { atCounterHour, backToStackTime, controlDir, shopDate, shopInstant, travelTo } from "../support/clock";
import { adds, CounterAgent, counterOpens, goesToPayment, kitchenCard, kitchenFinishes, kitchenOpens, paysWith, startsPreorder, validates, visible } from "../support/counter";
import { simulatedNote } from "../support/fiscal";
import { gestorOpens, revealCard, shortCode } from "../support/gestor";
import { capture, settled } from "../support/stack";

// X7, a encomenda paga antes: hoje o balcão registra a retirada de amanhã e recebe em
// dinheiro; amanhã ela chega à Cozinha, fica pronta, aparece no Gestor já paga, e a entrega
// ao cliente não cobra outra vez.
test.skip(!controlDir, "pede o relógio de teste da pilha (OPERATOR_CONTROL_DIR; README)");
test.afterAll(() => backToStackTime());

const PRODUCT = "Croissant";
const CUSTOMER = { name: "Ana Ferreira", phone: "43995555555" };

test("X7: encomenda de amanhã paga hoje, pronta e entregue sem cobrar de novo", async ({ browser, baseURL }, testInfo) => {
  test.setTimeout(900_000);
  const today = await atCounterHour();
  const agent = new CounterAgent();
  const counter = await counterOpens(browser, { agent, clockAt: today });
  await startsPreorder(counter.pos, { customer: CUSTOMER, day: "Amanhã", fulfillment: "Retirada" });
  await adds(counter.pos, PRODUCT, 2);
  await goesToPayment(counter.pos);
  await paysWith(counter.pos, "cash");
  await capture(counter.pos, testInfo, "pdv-paga-agora");
  const ref = await validates(counter.pos);
  await expect(visible(counter.pos.getByText(/Encomenda registrada/))).toBeVisible({ timeout: 60_000 });
  await expect(visible(counter.pos.getByRole("button", { name: /Imprimir Via Pedido|Imprimir de novo/ }))).toBeVisible();
  await capture(counter.pos, testInfo, "pdv-encomenda-registrada");
  expect(simulatedNote(ref), "a nota da encomenda sai na retirada, não agora").toBeNull();
  await counter.context.close();

  // O dia seguinte.
  const tomorrow = shopInstant(shopDate(1), 10, 16);
  await travelTo(tomorrow);
  const { context: kitchenContext, kitchen } = await kitchenOpens(browser, "Separação", tomorrow);
  const card = await kitchenCard(kitchen, shortCode(ref));
  await capture(kitchen, testInfo, "separacao-no-dia");
  await kitchenFinishes(card);

  const { context: gestorContext, gestor } = await gestorOpens(browser, baseURL!, undefined, tomorrow);
  const board = await revealCard(gestor, ref);
  await expect(board.getByRole("button", { name: /^Entregar a / }), "paga antes: o cartão entrega, não cobra").toBeVisible({ timeout: 60_000 });
  await capture(gestor, testInfo, "gestor-pronto-e-pago");

  // A cliente chega ao balcão: o PDV entrega sem cobrar.
  const { context, pos } = await counterOpens(browser, { agent, clockAt: tomorrow });
  await pos.goto(`/preorders/${encodeURIComponent(ref)}`);
  await settled(pos);
  const handOver = pos.locator("[data-preorder-hand-over], [data-preorder-hand-over-bar] button").filter({ visible: true }).first();
  await expect(handOver).toBeVisible({ timeout: 60_000 });
  await expect(handOver, "paga antes: o gesto não fala em receber").not.toContainText(/Receber/);
  await capture(pos, testInfo, "pdv-entregar-sem-cobrar");
  const kicks = agent.kicks.length;
  await handOver.click();
  const sure = pos.getByRole("alertdialog").or(pos.getByRole("dialog")).filter({ hasText: /Entregar a encomenda de/ });
  await expect(sure).toContainText("A encomenda já está paga.");
  await sure.getByRole("button", { name: "Entregar", exact: true }).dblclick();
  await expect(board, "entregue no PDV, sai do painel do Gestor").toHaveCount(0, { timeout: 90_000 });
  expect(agent.kicks.length, "nada entra na gaveta na entrega").toBe(kicks);
  // O PDV volta para de onde veio. Aqui se chegou pelo endereço, então a volta carrega a página de novo.
  await expect(pos).toHaveURL((url) => url.pathname === "/", { timeout: 30_000 });
  await expect(visible(pos.getByRole("button", { name: /Próxima livre/ }))).toBeVisible({ timeout: 60_000 });
  await settled(pos);
  await capture(pos, testInfo, "pdv-entregue");
  await gestor.goto(`/${encodeURIComponent(ref)}`);
  await settled(gestor);
  await expect(visible(gestor.getByText("Concluído", { exact: true }))).toBeVisible({ timeout: 90_000 });
  await capture(gestor, testInfo, "gestor-concluido");
  await context.close();
  await gestorContext.close();
  await kitchenContext.close();
});
