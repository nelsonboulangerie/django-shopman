import { expect, test } from "@playwright/test";
import { atCounterHour, backToStackTime, controlDir } from "../support/clock";
import { asksToCloseDrawer, closeDialog, countsAndCloses, countsLeftovers, money, opensFreshDrawer, ownerOpensClosing, ownerReadsBalanced, saleTotalQ } from "../support/closing";
import { adds, backToTheBoard, CounterAgent, counterOpens, goesToPayment, kitchenCard, kitchenFinishes, kitchenOpens, logsRefusals, managerSigns, paysWith, startsPreorder, switchesTo, takesNextTab, validates, visible } from "../support/counter";
import { gestorOpens, revealCard, shortCode } from "../support/gestor";
import { capture, cast, settled } from "../support/stack";

// X14, o cartão na porta até a conferência do dono: num caixa novo, uma venda em dinheiro e uma
// entrega da casa paga no débito na porta; a maquininha volta, a Gerente conta a gaveta e o
// relatório da maquininha às cegas e fecha o dia; e o dono lê, no Fim do dia, que os dois batem.
test.skip(!controlDir, "pede o relógio de teste da pilha (OPERATOR_CONTROL_DIR; README)");
test.afterAll(() => backToStackTime());

const CUSTOMER = { name: "Maria Santos", phone: "43991111111" };
const FLOAT_Q = 20000;

test("X14: cartão na porta, do PDV à conferência do dono no fim do dia", async ({ browser, baseURL }, testInfo) => {
  test.setTimeout(1_200_000);
  const at = await atCounterHour();
  const agent = new CounterAgent();
  const { context: gestorContext, gestor } = await gestorOpens(browser, baseURL!, undefined, at);
  const out = gestor.locator("[data-equipment-out-menu]").filter({ visible: true });
  await out.click();
  await gestor.locator("[data-equipment-out-back]").first().click();
  await expect(out, "a maquininha do seed voltou").toHaveCount(0, { timeout: 60_000 });

  // 1 · Um caixa novo, para a conta ser só a desta jornada.
  const { context, pos } = await counterOpens(browser, { who: cast.manager, agent, clockAt: at });
  logsRefusals(pos, "X14 PDV");
  logsRefusals(gestor, "X14 Gestor");
  await opensFreshDrawer(pos, FLOAT_Q);

  // 2 · A Caixa: uma venda em dinheiro, e a encomenda para entregar, débito na porta.
  await switchesTo(pos, cast.cashier);
  await takesNextTab(pos);
  await adds(pos, "Espresso");
  await goesToPayment(pos);
  await paysWith(pos, "cash");
  const cashQ = await saleTotalQ(pos);
  await validates(pos);
  agent.open = false;
  await backToTheBoard(pos);
  await startsPreorder(pos, { customer: CUSTOMER, day: "Hoje", fulfillment: "Entrega" });
  await adds(pos, "Croissant", 3);
  await goesToPayment(pos);
  await visible(pos.getByRole("button", { name: "Na entrega", exact: true })).click();
  await paysWith(pos, "debit");
  const doorQ = await saleTotalQ(pos);
  const ref = await validates(pos);
  console.log(`X14: dinheiro ${money(cashQ)}, porta ${money(doorQ)}, pedido ${ref}`);

  // 3 · Pronto, e sai com a maquininha.
  const { context: kitchenContext, kitchen } = await kitchenOpens(browser, "Separação", at);
  await kitchenFinishes(await kitchenCard(kitchen, shortCode(ref)));
  await gestor.bringToFront();
  const card = await revealCard(gestor, ref);
  await card.getByRole("button", { name: /^Despachar/ }).click({ timeout: 90_000 });
  await expect(card).toContainText(/Saiu com a maquininha/i, { timeout: 60_000 });

  // 4 · Com a entrega na rua, o que o fechamento do caixa diz a quem vai contar.
  await switchesTo(pos, cast.manager);
  await asksToCloseDrawer(pos);
  await capture(pos, testInfo, "fechar-caixa-com-a-entrega-na-rua");
  console.log(`X14: fechar com a entrega na rua diz: ${(await closeDialog(pos).innerText()).replace(/\s+/g, " ").slice(0, 600)}`);
  await pos.keyboard.press("Escape");

  // 5 · O entregador voltou: maquininha e valor conferidos num gesto.
  await gestor.goto(`/${encodeURIComponent(ref)}`);
  await settled(gestor);
  await visible(gestor.getByRole("button", { name: "Entregador voltou" })).click();
  const back = gestor.getByRole("dialog", { name: "Entregador voltou" });
  await expect(back).toContainText(/maquininha/i);
  await capture(gestor, testInfo, "gestor-conferir-a-volta");
  await back.getByRole("button", { name: "Conferido" }).dblclick();
  await expect(back).toBeHidden({ timeout: 60_000 });
  await expect(async () => {
    await gestor.goto(`/${encodeURIComponent(ref)}`);
    await settled(gestor);
    await expect(visible(gestor.getByText("Concluído", { exact: true }))).toBeVisible({ timeout: 5_000 });
  }).toPass({ timeout: 90_000 });

  // 6 · A Gerente conta às cegas: a gaveta e o relatório da maquininha.
  await countsAndCloses(pos, FLOAT_Q + cashQ, doorQ, () => capture(pos, testInfo, "gaveta-e-maquininha-contadas"));

  // 7 · O dono lê a conferência, com o dia ainda aberto.
  const owner = await ownerOpensClosing(browser, at);
  await countsLeftovers(owner);
  await ownerReadsBalanced(owner, doorQ);
  await capture(owner, testInfo, "dono-antes-de-fechar-o-dia");

  // 8 · A Gerente fecha o dia, e a conferência continua à mão do dono.
  await countsLeftovers(pos);
  await visible(pos.locator("[data-closing-seal]")).click({ timeout: 60_000 });
  await visible(pos.locator("[data-closing-release-reason]")).fill("Ensaio: lotes do teste seguem abertos");
  await visible(pos.locator("[data-closing-release-ask]")).click();
  await managerSigns(pos);
  await expect(visible(pos.getByText(/Dia fechado/i))).toBeVisible({ timeout: 90_000 });
  await expect(pos.getByText(/esperado R\$|Diferença: /).filter({ visible: true }), "a gerência fecha às cegas").toHaveCount(0);
  await capture(pos, testInfo, "gerente-dia-fechado");

  await owner.goto("/session/closing");
  await settled(owner);
  await expect(visible(owner.getByText(/Dia fechado/i))).toBeVisible({ timeout: 60_000 });
  await capture(owner, testInfo, "dono-com-o-dia-fechado");
  await ownerReadsBalanced(owner, doorQ);

  for (const opened of [owner.context(), kitchenContext, context, gestorContext]) await opened.close();
});
