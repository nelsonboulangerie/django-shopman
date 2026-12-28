import { expect, test } from "@playwright/test";
import { adds, backToTheBoard, CounterAgent, counterOpens, goesToPayment, logsRefusals, paysWith, takesNextTab, validates, visible } from "../support/counter";
import { capture, settled } from "../support/stack";

// X11, a fila apertada: a Caixa lança o último item, volta às comandas e abre a próxima antes de
// a gravação automática (1,2 s) sair. Três vezes seguidas. Depois recarrega, para a tela só ter
// o que o servidor guardou, e confere: cada comanda tem os dois itens, e a venda cobra os dois.
const FIRST = "Espresso";
const LAST = "Cappuccino";

test("X11: trocar de comanda logo depois do último item não perde o item", async ({ browser }, testInfo) => {
  test.setTimeout(600_000);
  const { context, pos } = await counterOpens(browser, { agent: new CounterAgent() });
  logsRefusals(pos, "X11");
  const back = visible(pos.getByRole("button", { name: "Voltar para comandas" }));
  const next = visible(pos.getByRole("button", { name: /Próxima livre/ }));
  const title = visible(pos.getByRole("heading", { name: /^#\d+$/ }));
  const items = pos.locator("[data-item-select]").filter({ visible: true });

  const tabs = [await takesNextTab(pos)];
  const rush: number[] = [];
  for (let round = 0; round < 3; round += 1) {
    await adds(pos, FIRST);
    await pos.waitForTimeout(2_500); // a conversa com o cliente: o primeiro item já foi gravado
    await adds(pos, LAST);
    const from = Date.now();
    await back.click();
    await next.click();
    rush.push(Date.now() - from);
    if (round === 0) await capture(pos, testInfo, "a-troca");
    await expect(visible(pos.getByPlaceholder(/Buscar produto/))).toBeVisible({ timeout: 60_000 });
    await expect(title, "a próxima é outra comanda").not.toHaveText(`#${tabs[round]}`, { timeout: 30_000 });
    await settled(pos);
    tabs.push(((await title.textContent()) || "").replace(/\D/g, ""));
  }
  console.log(`X11: comandas ${tabs.join(", ")}; da volta ao toque na próxima: ${rush.join(", ")} ms`);
  expect(Math.min(...rush), "ao menos uma troca antes da gravação automática").toBeLessThan(1_000);

  await backToTheBoard(pos);
  await pos.reload();
  await settled(pos);
  const found: Record<string, string[]> = {};
  for (const tab of tabs.slice(0, 3)) {
    await backToTheBoard(pos);
    await pos.locator("[data-pos-tab-card]").and(pos.getByRole("button", { name: new RegExp(`^Comanda #${tab},`) })).filter({ visible: true }).click();
    await expect(visible(pos.getByPlaceholder(/Buscar produto/))).toBeVisible({ timeout: 60_000 });
    await settled(pos);
    await expect(items.first()).toBeVisible({ timeout: 30_000 });
    const texts = (await items.allTextContents()).join(" ");
    found[tab] = [FIRST, LAST].filter((name) => texts.includes(name));
    await capture(pos, testInfo, `comanda-${tab}`);
  }
  expect(found, "cada comanda com os dois itens").toEqual(Object.fromEntries(tabs.slice(0, 3).map((tab) => [tab, [FIRST, LAST]])));

  // A venda da última conferida cobra os dois itens, uma vez.
  await goesToPayment(pos);
  await paysWith(pos, "cash");
  await validates(pos);
  await expect(visible(pos.locator("[data-sale-result]"))).toContainText("Venda concluída", { timeout: 60_000 });
  await capture(pos, testInfo, "venda-concluida");
  await context.close();
});
