import { expect, test } from "@playwright/test";
import { backToStackTime, controlDir, shopDate, shopInstant, travelTo } from "../support/clock";
import { adds, backToTheBoard, CounterAgent, counterOpens, goesToPayment, managerSigns, paysWith, switchesTo, takesNextTab, validates, visible, watchesCloses } from "../support/counter";
import { capture, cast, settled } from "../support/stack";

// X1, a manhã do balcão: o caixa de ontem ficou aberto. A Gerente o fecha contando a gaveta,
// sem ver a diferença; abre o de hoje; liga a trava da gaveta; e a venda em dinheiro abre a
// gaveta, imprime o recibo e prende a venda seguinte até alguém fechar a gaveta, ou até a
// Gerente assinar. O agente do balcão é o simulado (`CounterAgent`).
test.skip(!controlDir, "pede o relógio de teste da pilha (OPERATOR_CONTROL_DIR; README)");
test.afterAll(() => backToStackTime());

const PRODUCT = "Espresso";

test("X1: fechar o caixa de ontem, abrir o de hoje, ligar a trava e vender em dinheiro", async ({ browser }, testInfo) => {
  test.setTimeout(900_000);
  const at = shopInstant(shopDate(1), 9, 5);
  await travelTo(at);
  const agent = new CounterAgent();
  const { context, pos } = await counterOpens(browser, { who: cast.manager, agent, clockAt: at });
  const closes = watchesCloses(pos);

  // 1 · O caixa velho.
  await capture(pos, testInfo, "caixa-de-ontem-aberto");
  // A venda e o Caixa avisam; o caminho da pessoa é o Caixa.
  await visible(pos.getByRole("link", { name: /^Caixa/ })).click();
  await settled(pos);
  // No Caixa o aviso é um botão; na venda, um link.
  const stale = pos.getByRole("button", { name: /^Fechar o caixa de / }).or(pos.getByRole("link", { name: /^Fechar o caixa de / }));
  await expect(visible(stale)).toBeVisible({ timeout: 60_000 });
  await visible(stale).click();
  const closing = pos.getByRole("dialog", { name: "Fechar caixa" });
  await expect(closing).toBeVisible({ timeout: 60_000 });
  await closing.getByLabel("Valor contado").fill("200,00");
  await capture(pos, testInfo, "contagem-cega");
  await expect(closing).not.toContainText(/esperado: R\$|diferença: R\$/i);
  await closing.getByRole("button", { name: "Conferir e fechar" }).click();
  await closing.getByRole("button", { name: "Fechar o caixa" }).click();
  await expect(closing).toBeHidden({ timeout: 60_000 });
  await capture(pos, testInfo, "caixa-velho-fechado");
  await expect(pos.getByText(/Diferença: R\$/)).toHaveCount(0);

  // 2 · O caixa de hoje.
  await pos.goto("/session?open=1");
  await settled(pos);
  const opening = pos.getByRole("dialog", { name: "Abrir caixa" });
  await expect(opening).toBeVisible({ timeout: 60_000 });
  await opening.getByLabel("Fundo de troco").fill("150,00");
  await opening.getByRole("button", { name: "Abrir caixa e vender" }).click();
  await expect(visible(pos.getByRole("button", { name: /Próxima livre/ }))).toBeVisible({ timeout: 60_000 });
  await expect(stale, "o aviso do caixa de ontem sumiu").toHaveCount(0);
  await capture(pos, testInfo, "caixa-de-hoje");

  // 3 · A trava.
  await visible(pos.getByRole("button", { name: "Ligar a trava" })).click();
  const calibration = pos.locator("[data-drawer-calibration]");
  agent.open = false;
  await calibration.locator("[data-drawer-calibration-action]").click();
  await expect(calibration.locator("[data-drawer-calibration-message]")).toHaveText(
    "Trava ligada. Feche a gaveta: a próxima venda só começa com ela fechada.",
    { timeout: 60_000 },
  );
  expect(agent.open, "a medição abriu a gaveta uma vez").toBe(true);
  await capture(pos, testInfo, "trava-ligada");
  await calibration.locator("[data-drawer-calibration-action]").click();
  agent.open = false;

  // 4 · A venda em dinheiro, com a Caixa.
  await switchesTo(pos, cast.cashier);
  await takesNextTab(pos);
  await adds(pos, PRODUCT);
  await goesToPayment(pos);
  await paysWith(pos, "cash");
  const kicksBefore = agent.kicks.length;
  await validates(pos);
  await expect(visible(pos.locator("[data-sale-result]"))).toContainText("Venda concluída", { timeout: 60_000 });
  await expect.poll(() => agent.kicks.length, { message: "a venda em dinheiro abre a gaveta" }).toBeGreaterThan(kicksBefore);
  await visible(pos.getByRole("button", { name: "Via Recibo", exact: true })).click();
  await expect.poll(() => agent.prints.length, { message: "a Via Recibo sai no papel", timeout: 30_000 }).toBeGreaterThan(0);
  await capture(pos, testInfo, "venda-concluida");

  // 5 · A gaveta ficou aberta: a próxima venda não anda, e some sozinha ao fechar.
  const locked = pos.getByRole("alertdialog", { name: "Gaveta aberta" });
  await visible(pos.getByRole("button", { name: /^Nova venda/ })).click();
  await expect(async () => {
    if (!(await locked.isVisible().catch(() => false))) {
      await visible(pos.getByRole("button", { name: /Próxima livre/ })).click({ timeout: 2_000 }).catch(() => undefined);
    }
    await expect(locked).toBeVisible({ timeout: 2_000 });
  }, "a venda seguinte trava com a gaveta aberta").toPass({ timeout: 30_000 });
  await expect(locked).toContainText("Feche a gaveta para continuar.");
  await capture(pos, testInfo, "gaveta-aberta");
  agent.open = false;
  await expect(locked, "fechou a gaveta, o aviso some sozinho").toBeHidden({ timeout: 30_000 });

  // 6 · De novo, e agora a Gerente libera com a gaveta aberta.
  await expect(async () => {
    const free = visible(pos.getByRole("button", { name: /Próxima livre/ }));
    if (await free.isVisible().catch(() => false)) await free.click({ timeout: 2_000 });
    await expect(visible(pos.getByPlaceholder(/Buscar produto/))).toBeVisible({ timeout: 3_000 });
  }).toPass({ timeout: 60_000 });
  await adds(pos, PRODUCT);
  await goesToPayment(pos);
  await paysWith(pos, "cash");
  await validates(pos);
  await expect.poll(() => agent.open, { timeout: 30_000 }).toBe(true);
  await visible(pos.getByRole("button", { name: /^Nova venda/ })).click();
  await expect(async () => {
    if (!(await locked.isVisible().catch(() => false))) {
      await visible(pos.getByRole("button", { name: /Próxima livre/ })).click({ timeout: 2_000 }).catch(() => undefined);
    }
    await expect(locked).toBeVisible({ timeout: 2_000 });
  }).toPass({ timeout: 30_000 });
  await locked.locator("[data-drawer-lock-escape-hatch]").click();
  await capture(pos, testInfo, "gerente-assina-com-a-gaveta-aberta");
  await managerSigns(pos);
  await expect(locked).toBeHidden({ timeout: 30_000 });
  await expect(visible(pos.getByPlaceholder(/Buscar produto/)), "a venda segue com a gaveta aberta").toBeVisible({ timeout: 30_000 });
  await capture(pos, testInfo, "venda-segue");
  expect(closes.map((close) => close.status)).toEqual([200, 200]);

  // 7 · O computador reinicia: o dispositivo volta e a venda em dinheiro abre a gaveta.
  agent.open = false;
  await pos.goto("/");
  await settled(pos);
  await backToTheBoard(pos);
  await takesNextTab(pos);
  await adds(pos, PRODUCT);
  await goesToPayment(pos);
  await paysWith(pos, "cash");
  const kicks = agent.kicks.length;
  await validates(pos);
  await expect.poll(() => agent.kicks.length, { timeout: 30_000 }).toBeGreaterThan(kicks);
  await context.close();
});
