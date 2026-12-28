import { expect, test, type Page } from "@playwright/test";
import { atCounterHour, backToStackTime, controlDir } from "../support/clock";
import { adds, backToTheBoard, CounterAgent, counterOpens, logsRefusals, startsPreorder, visible } from "../support/counter";
import { capture, settled } from "../support/stack";

// X13, juntar comandas (#6081): duas encomendas em montagem viram uma. A que some levava a
// observação do pedido ("alergia a castanha"), e a observação tem de ficar na que continua.
test.skip(!controlDir, "pede o relógio de teste da pilha (OPERATOR_CONTROL_DIR; README)");
test.afterAll(() => backToStackTime());

const NOTE = "Alergia a castanha";
const STAYS = { name: "Maria Santos", phone: "43991111111" };
const LEAVES = { name: "Ana Ferreira", phone: "43995555555" };

/** O Recebimento da encomenda, onde a observação do pedido se escreve e se lê. */
async function receiving(pos: Page) {
  await visible(pos.locator("[data-context-entry='fulfillment']")).click();
  const notes = visible(pos.locator("textarea[data-pos-order-notes], [data-pos-order-notes] textarea"));
  await expect(notes).toBeVisible({ timeout: 30_000 });
  return { notes, confirm: visible(pos.locator("[data-pos-fulfillment-confirm]")) };
}

test("X13: juntar comandas leva a observação do pedido", async ({ browser }, testInfo) => {
  test.setTimeout(600_000);
  const at = await atCounterHour();
  const { context, pos } = await counterOpens(browser, { agent: new CounterAgent(), clockAt: at });
  logsRefusals(pos, "X13");

  // 1 · A encomenda que fica, sem observação.
  await startsPreorder(pos, { customer: STAYS, day: "Hoje", fulfillment: "Retirada" });
  await adds(pos, "Croissant");
  await pos.waitForTimeout(4_000); // a gravação automática já foi: aqui a pergunta é outra
  await backToTheBoard(pos);

  // 2 · A que some, com a alergia escrita.
  await startsPreorder(pos, { customer: LEAVES, day: "Hoje", fulfillment: "Retirada" });
  await adds(pos, "Croissant");
  const writing = await receiving(pos);
  await writing.notes.fill(NOTE);
  await writing.confirm.click();
  await expect(writing.notes).toBeHidden();
  await pos.waitForTimeout(4_000);

  // 3 · Juntar: Transferir tudo para a outra.
  await visible(pos.locator("[data-pos-tab-transfer]")).click();
  const dialog = pos.getByRole("dialog", { name: "Transferir" });
  await dialog.locator("[data-pos-move-target]").filter({ hasText: STAYS.name }).click({ timeout: 60_000 });
  await capture(pos, testInfo, "pdv-juntar");
  await dialog.locator("[data-pos-move-submit]").click({ timeout: 30_000 });
  await expect(dialog).toBeHidden({ timeout: 60_000 });
  await capture(pos, testInfo, "pdv-juntou");

  // 4 · A que ficou tem os dois itens e a alergia.
  await backToTheBoard(pos);
  await pos.reload();
  await settled(pos);
  await backToTheBoard(pos);
  await expect(pos.locator("[data-pos-tab-card]").filter({ hasText: LEAVES.name }), "a comanda vazia foi liberada").toHaveCount(0);
  await pos.locator("[data-pos-tab-card]").filter({ hasText: STAYS.name, visible: true }).click();
  await expect(visible(pos.locator("[data-item-select]"))).toBeVisible({ timeout: 60_000 });
  await settled(pos);
  const reading = await receiving(pos);
  await capture(pos, testInfo, "pdv-observacao-da-que-ficou");
  await expect(reading.notes, "a alergia não pode sumir com a comanda").toHaveValue(new RegExp(NOTE), { timeout: 10_000 });

  await context.close();
});
