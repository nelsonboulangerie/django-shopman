import { expect, test } from "@playwright/test";
import { adds, backToTheBoard, CounterAgent, counterOpens, goesToPayment, managerSigns, paysWith, takesNextTab, validates, visible } from "../support/counter";
import { capture, cast, settled } from "../support/stack";

// X9, o fim do dia: a Gerente conta a gaveta, fecha o caixa, zera as sobras, e fecha o dia
// com produção aberta, com o motivo e o PIN. A tela não mostra a diferença do caixa, recarregar
// no meio não reabre o caixa, e o dia fecha uma vez só, e não reabre.
test("X9: o fim do dia, da gaveta ao dia fechado", async ({ browser }, testInfo) => {
  test.setTimeout(900_000);
  const agent = new CounterAgent();
  const { context, pos } = await counterOpens(browser, { who: cast.manager, agent });
  await takesNextTab(pos);
  await adds(pos, "Espresso");
  await goesToPayment(pos);
  await paysWith(pos, "cash");
  await validates(pos);
  await backToTheBoard(pos);
  agent.open = false;

  // No computador o Fim do dia mora dentro do Caixa, com o nome "Fechamento do dia".
  await visible(pos.getByRole("link", { name: /^Caixa/ })).click();
  await settled(pos);
  await capture(pos, testInfo, "caixa");
  await visible(pos.getByRole("button", { name: /^Fechamento do dia/ })).click();
  await settled(pos);
  await capture(pos, testInfo, "passo-1-gaveta");

  // 1 · A gaveta, às cegas.
  const cash = visible(pos.locator("[data-closing-cash-confirm]"));
  await expect(cash).toBeVisible({ timeout: 60_000 });
  await visible(pos.getByLabel("Quantidade de notas de 200")).fill("1");
  await expect(cash).toContainText("200,00");
  await capture(pos, testInfo, "passo-1-contado");
  await expect(pos.getByText(/(esperado|diferença)[^.]*R\$/i).filter({ visible: true })).toHaveCount(0);
  await cash.click();
  const sure = pos.getByRole("alertdialog").or(pos.getByRole("dialog")).filter({ hasText: "Fechar o caixa com R$ 200,00 contados?" });
  await sure.getByRole("button", { name: "Fechar o caixa", exact: true }).click();
  const review = visible(pos.locator("[data-closing-review]"));
  await expect(review).toBeVisible({ timeout: 90_000 });
  await capture(pos, testInfo, "passo-2-sobras");

  // 2 · As sobras: zero em todas. Recarregar no meio volta às sobras, com o caixa já fechado. Hoje a
  // contagem se perde e a pessoa conta de novo; quando a #6319 fechar, o segundo zero sai daqui.
  const fields = pos.getByRole("textbox", { name: /^(Sobras|Vencido) de / }).filter({ visible: true });
  const total = await fields.count();
  expect(total, "há sobras a contar").toBeGreaterThan(0);
  const countsZero = async () => {
    for (let i = 0; i < total; i += 1) await fields.nth(i).fill("0");
  };
  await countsZero();
  await capture(pos, testInfo, "passo-2-zerado");
  await expect(review).toBeEnabled({ timeout: 30_000 });
  await pos.reload();
  await settled(pos);
  await capture(pos, testInfo, "passo-2-recarregado");
  await expect(fields, "volta às mesmas sobras").toHaveCount(total);
  await expect(pos.locator("[data-closing-cash-confirm]").filter({ visible: true }), "o caixa segue fechado").toHaveCount(0);
  await countsZero();
  await review.click();

  // 3 · O dia.
  const seal = visible(pos.locator("[data-closing-seal]"));
  await expect(seal).toBeVisible({ timeout: 60_000 });
  await capture(pos, testInfo, "passo-3-o-dia");
  await expect(pos.locator("[data-closing-cash-difference]")).toHaveCount(0);
  const sealed: number[] = [];
  pos.on("response", (response) => {
    if (/\/closing\//.test(response.url()) && response.request().method() === "POST") sealed.push(response.status());
  });
  await seal.click();
  const reason = visible(pos.locator("[data-closing-release-reason]"));
  await expect(reason, "há produção aberta: pede o motivo").toBeVisible({ timeout: 30_000 });
  await reason.fill("Ensaio: lotes do teste seguem abertos");
  await capture(pos, testInfo, "passo-3-motivo");
  await visible(pos.locator("[data-closing-release-ask]")).click();
  await managerSigns(pos);
  await expect(visible(pos.getByText(/Dia fechado/i))).toBeVisible({ timeout: 90_000 });
  await capture(pos, testInfo, "dia-fechado");

  // 4 · Não fecha duas vezes: um pedido só ao servidor, e a tela não oferece outro.
  expect(sealed, "um fechamento").toEqual([200]);
  await pos.goto("/session/closing");
  await settled(pos);
  await expect(pos.locator("[data-closing-seal]").filter({ visible: true })).toHaveCount(0);
  await capture(pos, testInfo, "dia-ja-fechado");
  await context.close();
});
