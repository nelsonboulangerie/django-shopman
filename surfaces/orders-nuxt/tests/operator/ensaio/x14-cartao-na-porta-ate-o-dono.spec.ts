import { expect, test, type Page } from "@playwright/test";
import { managerBindsStation, managerSignsIn } from "../support/operator";
import { atCounterHour, backToStackTime, controlDir } from "../support/clock";
import { adds, backToTheBoard, CounterAgent, counterOpens, goesToPayment, kitchenCard, kitchenFinishes, kitchenOpens, logsRefusals, managerSigns, paysWith, startsPreorder, switchesTo, takesNextTab, validates, visible } from "../support/counter";
import { gestorOpens, revealCard, shortCode } from "../support/gestor";
import { capture, cast, roleContext, settled, stack } from "../support/stack";

// X14, o cartão na porta até a conferência do dono: num caixa novo, uma venda em dinheiro e uma
// entrega da casa paga no débito na porta; a maquininha volta, a Gerente conta a gaveta e o
// relatório da maquininha às cegas e fecha o dia; e o dono lê, no Fim do dia, que os dois batem.
test.skip(!controlDir, "pede o relógio de teste da pilha (OPERATOR_CONTROL_DIR; README)");
test.afterAll(() => backToStackTime());

const CUSTOMER = { name: "Maria Santos", phone: "43991111111" };
// O dono só entra para ler a conferência: é o único do elenco que a vê (setup_operators).
const OWNER = { ...cast.manager, username: "admin", name: "Admin", password: "admin" };
const FLOAT_Q = 20000;

const money = (q: number) => (q / 100).toFixed(2).replace(".", ",");
const total = async (pos: Page) => {
  const text = (await visible(pos.locator("[data-pos-total]")).textContent()) || "";
  return Number(/(\d+),(\d{2})/.exec(text)!.slice(1).join(""));
};

/** Conta a gaveta cédula por cédula, da maior para a menor. */
async function countsDrawer(pos: Page, q: number): Promise<void> {
  const bills: Array<[number, string]> = [[20000, "notas de 200"], [10000, "notas de 100"], [5000, "notas de 50"], [2000, "notas de 20"], [1000, "notas de 10"], [500, "notas de 5"], [200, "notas de 2"], [100, "moedas de 1"], [50, "moedas de 0,50"], [25, "moedas de 0,25"], [10, "moedas de 0,10"], [5, "moedas de 0,05"]];
  for (const [value, label] of bills) {
    const pieces = Math.floor(q / value);
    if (pieces) await visible(pos.getByLabel(`Quantidade de ${label}`, { exact: true })).fill(String(pieces));
    q -= pieces * value;
  }
}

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
  await pos.goto("/session");
  await settled(pos);
  const closing = pos.getByRole("dialog", { name: "Fechar caixa" });
  await visible(pos.getByRole("button", { name: /^Fechar caixa/ })).click();
  await closing.getByLabel("Valor contado").fill("200,00");
  await closing.getByRole("button", { name: "Conferir e fechar" }).click();
  await closing.getByRole("button", { name: "Fechar o caixa" }).click();
  await expect(closing).toBeHidden({ timeout: 60_000 });
  await pos.goto("/session?open=1");
  await settled(pos);
  const opening = pos.getByRole("dialog", { name: "Abrir caixa" });
  await opening.getByLabel("Fundo de troco").fill(money(FLOAT_Q));
  await opening.getByRole("button", { name: "Abrir caixa e vender" }).click();
  await expect(visible(pos.getByRole("button", { name: /Próxima livre/ }))).toBeVisible({ timeout: 60_000 });

  // 2 · A Caixa: uma venda em dinheiro, e a encomenda para entregar, débito na porta.
  await switchesTo(pos, cast.cashier);
  await takesNextTab(pos);
  await adds(pos, "Espresso");
  await goesToPayment(pos);
  await paysWith(pos, "cash");
  const cashQ = await total(pos);
  await validates(pos);
  agent.open = false;
  await backToTheBoard(pos);
  await startsPreorder(pos, { customer: CUSTOMER, day: "Hoje", fulfillment: "Entrega" });
  await adds(pos, "Croissant", 3);
  await goesToPayment(pos);
  await visible(pos.getByRole("button", { name: "Na entrega", exact: true })).click();
  await paysWith(pos, "debit");
  const doorQ = await total(pos);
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
  await pos.goto("/session");
  await settled(pos);
  await visible(pos.getByRole("button", { name: /^Fechar caixa/ })).click();
  await expect(closing).toBeVisible();
  await capture(pos, testInfo, "fechar-caixa-com-a-entrega-na-rua");
  console.log(`X14: fechar com a entrega na rua diz: ${(await closing.innerText()).replace(/\s+/g, " ").slice(0, 600)}`);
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
  await pos.goto("/session/closing");
  await settled(pos);
  await countsDrawer(pos, FLOAT_Q + cashQ);
  await visible(pos.locator("[data-noncash-card] input, input[data-noncash-card]")).fill(money(doorQ));
  await capture(pos, testInfo, "gaveta-e-maquininha-contadas");
  await visible(pos.locator("[data-closing-cash-confirm]")).click();
  await pos.getByRole("alertdialog").or(pos.getByRole("dialog")).filter({ hasText: `Fechar o caixa com R$ ${money(FLOAT_Q + cashQ)} contados?` })
    .getByRole("button", { name: "Fechar o caixa", exact: true }).click();
  const review = visible(pos.locator("[data-closing-review]"));
  await expect(review).toBeVisible({ timeout: 90_000 });
  // 7 · O dono lê a conferência, com o dia ainda aberto.
  const ownerContext = await roleContext(browser, stack.pos, false, at);
  const owner = await ownerContext.newPage();
  await managerSignsIn(owner, OWNER);
  await managerBindsStation(owner, "PDV principal");
  const ours = owner.locator("[data-closing-cash-review-shift]").filter({ visible: true, hasText: `contado R$ ${money(doorQ)}` });
  const ownerReads = async () => {
    await expect(ours, "a conferência do caixa").toBeVisible({ timeout: 30_000 });
    await expect(ours).toContainText(`Cartão: contado R$ ${money(doorQ)}, esperado R$ ${money(doorQ)}, diferença R$ 0,00`);
    await expect(ours).toContainText("Diferença: R$ 0,00");
    await expect(ours.locator("[data-closing-noncash-verdict='outside'], [data-closing-cash-verdict='outside']")).toHaveCount(0);
  };
  await owner.goto("/session/closing");
  await settled(owner);
  const ownerLeftovers = owner.getByRole("textbox", { name: /^(Sobras|Vencido) de / }).filter({ visible: true });
  for (let i = 0; i < (await ownerLeftovers.count()); i += 1) await ownerLeftovers.nth(i).fill("0");
  await visible(owner.locator("[data-closing-review]")).click();
  await ownerReads();
  await capture(owner, testInfo, "dono-antes-de-fechar-o-dia");

  // 8 · A Gerente fecha o dia, e a conferência continua à mão do dono.
  const leftovers = pos.getByRole("textbox", { name: /^(Sobras|Vencido) de / }).filter({ visible: true });
  for (let i = 0; i < (await leftovers.count()); i += 1) await leftovers.nth(i).fill("0");
  await review.click();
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
  await ownerReads();

  for (const opened of [ownerContext, kitchenContext, context, gestorContext]) await opened.close();
});
