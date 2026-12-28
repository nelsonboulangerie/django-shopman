import { expect, test, type Locator } from "@playwright/test";
import { atCounterHour, backToStackTime, controlDir } from "../support/clock";
import { adds, CounterAgent, counterOpens, goesToPayment, kitchenCard, kitchenOpens, paysWith, startsPreorder, validates, visible } from "../support/counter";
import { gestorOpens, shortCode } from "../support/gestor";
import { capture, settled } from "../support/stack";

// X12, a alergia que chega tarde (#6059): com o prato em preparo, o Gestor escreve a nota para a
// Cozinha. O card tem de pedir Visto, como em toda mudança depois do envio, em todas as telas da
// estação; o Visto dado numa apaga o aviso na outra, e a nota continua no card.
test.skip(!controlDir, "pede o relógio de teste da pilha (OPERATOR_CONTROL_DIR; README)");
test.afterAll(() => backToStackTime());

const NOTE = "Cliente alérgico a nozes";
const change = (card: Locator) => card.locator('[data-kds-change="note"]');
const action = (card: Locator) => card.locator("[data-kds-action]");

test("X12: a nota escrita com o prato em preparo chega à Cozinha pedindo Visto", async ({ browser, baseURL }, testInfo) => {
  test.setTimeout(900_000);
  const at = await atCounterHour();
  const { context, pos } = await counterOpens(browser, { agent: new CounterAgent(), clockAt: at });
  await startsPreorder(pos, { customer: { name: "Ana Ferreira", phone: "43995555555" }, day: "Hoje", fulfillment: "Retirada" });
  await adds(pos, "Croissant", 2);
  await goesToPayment(pos);
  await paysWith(pos, "cash");
  const ref = await validates(pos);
  const code = shortCode(ref);

  // 1 · Duas telas na mesma estação; uma começa o preparo.
  const first = await kitchenOpens(browser, "Separação", at);
  const second = await kitchenOpens(browser, "Separação", at);
  const card = await kitchenCard(first.kitchen, code);
  const other = await kitchenCard(second.kitchen, code);
  await expect(action(card)).toContainText("Iniciar");
  await action(card).click();
  await expect(action(card)).toContainText("Pronto", { timeout: 30_000 });

  // 2 · O Gestor escreve a nota.
  const { context: gestorContext, gestor } = await gestorOpens(browser, baseURL!, undefined, at);
  await gestor.goto(`/${encodeURIComponent(ref)}`);
  await settled(gestor);
  await visible(gestor.getByLabel("Nota para a cozinha")).fill(NOTE);
  const save = visible(gestor.getByRole("button", { name: "Salvar nota", exact: true }));
  await save.click();
  await expect(save, "a nota foi gravada").toHaveCount(0, { timeout: 30_000 });

  // 3 · Chega com alarde, nas duas telas.
  await expect(card, "a nota está no card").toContainText(NOTE, { timeout: 60_000 });
  await capture(first.kitchen, testInfo, "cozinha-nota-depois-do-envio");
  await expect(change(card), "a mudança pede atenção, não entra calada").toContainText(NOTE, { timeout: 15_000 });
  await expect(action(card)).toContainText("Visto");
  await expect(change(other), "a segunda tela também avisa").toContainText(NOTE, { timeout: 60_000 });

  // 4 · Um Visto basta para a estação, e a nota fica.
  await action(card).click();
  await expect(change(card)).toHaveCount(0, { timeout: 30_000 });
  await expect(change(other), "o Visto dado numa tela apaga o aviso na outra").toHaveCount(0, { timeout: 60_000 });
  await expect(card).toContainText(NOTE);
  await expect(action(card)).toContainText("Pronto");
  await capture(second.kitchen, testInfo, "cozinha-depois-do-visto");

  await gestorContext.close();
  await second.context.close();
  await first.context.close();
  await context.close();
});
