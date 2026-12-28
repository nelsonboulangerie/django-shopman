import { expect, test } from "@playwright/test";
import { adds, backToTheBoard, CounterAgent, counterOpens, goesToPayment, kitchenCard, kitchenFinishes, kitchenOpens, paysWith, takesNextTab, validateButton, visible, watchesCloses } from "../support/counter";
import { capture, settled } from "../support/stack";

// X3, o lanche que muda depois de enviado: a comanda vai à Cozinha, a Cozinha começa, e o
// cliente pede mais um. O segundo envio (com o toque duplo de quem tem pressa) chega à
// estação sem repetir o primeiro. A página recarregada no meio da venda volta com a comanda
// inteira. Pronto na Cozinha, a comanda acende no quadro, e a venda recebe em dinheiro, uma
// vez só, mesmo com dois toques no Validar.
const LUNCH = "Croque Monsieur";
const SECOND = "Croque Madame";

test("X3: lanche na Cozinha, alterado depois de enviado, pronto, e recebido uma vez", async ({ browser }, testInfo) => {
  test.setTimeout(900_000);
  const agent = new CounterAgent();
  const { context, pos } = await counterOpens(browser, { agent });
  const closes = watchesCloses(pos);
  const fires: number[] = [];
  pos.on("response", (response) => {
    if (/\/pos\/tabs\/fire\//.test(response.url()) && response.request().method() === "POST") fires.push(response.status());
  });
  const { context: kitchenContext, kitchen } = await kitchenOpens(browser, "Lanches");

  // 1 · O Croque vai à Cozinha.
  const tab = await takesNextTab(pos);
  expect(tab).not.toBe("");
  await adds(pos, LUNCH);
  const fire = visible(pos.getByRole("button", { name: /Enviar à cozinha/ }));
  await fire.dblclick();
  await expect.poll(() => fires.length, { timeout: 60_000 }).toBeGreaterThan(0);
  await expect(visible(pos.getByText("Na cozinha"))).toBeVisible({ timeout: 30_000 });
  await capture(pos, testInfo, "pdv-na-cozinha");
  const card = await kitchenCard(kitchen, tab);
  await expect(card).toContainText(LUNCH);
  await expect(card.getByText(LUNCH)).toHaveCount(1);
  await capture(kitchen, testInfo, "cozinha-pedido-novo");
  await card.locator("[data-kds-action]").click();
  await expect(card.locator("[data-kds-action]")).toContainText("Pronto", { timeout: 30_000 });

  // 2 · O PDV recarrega no meio, e a comanda volta inteira.
  await pos.reload();
  await settled(pos);
  await backToTheBoard(pos);
  const tile = pos.locator("[data-pos-tab-card]").and(pos.getByRole("button", { name: new RegExp(`^Comanda #${tab},`) })).filter({ visible: true });
  await expect(tile).toHaveAttribute("aria-label", /Não pago/, { timeout: 60_000 });
  await tile.click();
  await expect(visible(pos.getByPlaceholder(/Buscar produto/))).toBeVisible({ timeout: 60_000 });
  await expect(visible(pos.locator("[data-item-select]"))).toContainText(LUNCH);

  // 3 · O cliente pediu mais um: só o novo vai à Cozinha.
  await adds(pos, SECOND);
  await visible(pos.getByRole("button", { name: /Enviar à cozinha/ })).dblclick();
  await capture(pos, testInfo, "pdv-segundo-envio");
  await expect(async () => {
    const cards = kitchen.locator("article[data-status]").filter({ has: kitchen.getByRole("button", { name: `Ver o detalhe do pedido ${tab}`, exact: true }) });
    await expect(cards.getByText(SECOND)).toHaveCount(1, { timeout: 3_000 });
    await expect(cards.getByText(LUNCH)).toHaveCount(1, { timeout: 3_000 });
  }, "o segundo lanche chega uma vez, e o primeiro não se repete").toPass({ timeout: 60_000 });
  await capture(kitchen, testInfo, "cozinha-com-o-segundo");

  // 4 · Pronto em tudo: a comanda acende sozinha.
  await backToTheBoard(pos);
  const mine = kitchen.locator("article[data-status]").filter({ has: kitchen.getByRole("button", { name: `Ver o detalhe do pedido ${tab}`, exact: true }) });
  for (let left = await mine.count(); left > 0; left -= 1) {
    await kitchenFinishes(await kitchenCard(kitchen, tab));
    await kitchen.waitForTimeout(8_000); // a janela do Desfazer
  }
  await expect(tile, "tudo pronto acende no quadro").toHaveAttribute("aria-label", /Tudo pronto/, { timeout: 90_000 });
  await capture(pos, testInfo, "pdv-tudo-pronto");

  // 5 · Dinheiro, com dois toques no Validar: uma venda.
  await tile.click();
  await goesToPayment(pos);
  await paysWith(pos, "cash");
  await validateButton(pos).dblclick();
  await expect(visible(pos.locator("[data-sale-result]"))).toContainText("Venda concluída", { timeout: 60_000 });
  await pos.waitForTimeout(3_000);
  expect(closes.map((close) => close.status), "dois toques, um fechamento").toEqual([200]);
  await capture(pos, testInfo, "pdv-venda-concluida");
  await kitchenContext.close();
  await context.close();
});
