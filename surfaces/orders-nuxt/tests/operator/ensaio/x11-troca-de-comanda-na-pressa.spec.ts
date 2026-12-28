import { expect, test } from "@playwright/test";
import { adds, backToTheBoard, CounterAgent, counterOpens, goesToPayment, logsRefusals, paysWith, takesNextTab, validates, visible } from "../support/counter";
import { capture, settled } from "../support/stack";

// X11, a fila apertada: a Caixa lança o último item, volta às comandas e abre a próxima, cada vez
// com um tempo entre o toque no item e o toque na próxima. A gravação automática espera 1,2 s:
// quem sai antes dela não pode perder o item. Depois recarrega, para a tela só ter o que o
// servidor guardou, e confere: cada comanda tem os dois itens, e a venda cobra os dois.
const FIRST = "Espresso";
const LAST = "Cappuccino";
const PAUSES = (process.env.X11_PAUSES || "100,600,1000,1500").split(",").map(Number);

test("X11: trocar de comanda logo depois do último item não perde o item", async ({ browser }, testInfo) => {
  test.setTimeout(600_000);
  const { context, pos } = await counterOpens(browser, { agent: new CounterAgent() });
  logsRefusals(pos, "X11");
  const back = visible(pos.getByRole("button", { name: "Voltar para comandas" }));
  const next = visible(pos.getByRole("button", { name: /Próxima livre/ }));
  const title = visible(pos.getByRole("heading", { name: /^#\d+$/ }));
  const items = pos.locator("[data-item-select]").filter({ visible: true });

  const tabs = [await takesNextTab(pos)];
  const search = visible(pos.getByPlaceholder(/Buscar produto/));
  const last = visible(pos.locator("button[data-pos-product]").filter({ has: pos.locator("[data-pos-product-name]", { hasText: LAST }) }));
  const took: number[] = [];
  let from = 0;
  // Quando a gravação sai e volta, contado do toque no último item: é o que explica o que se perdeu.
  pos.on("request", (request) => {
    if (from && /\/pos\/tabs\/save\//.test(request.url())) console.log(`X11: gravação saiu ${Date.now() - from} ms depois do item`);
  });
  pos.on("response", (response) => {
    if (from && /\/pos\/tabs\/(save|open)\//.test(response.url())) console.log(`X11: ${response.url().includes("/save/") ? "gravação" : "abertura"} respondeu ${response.status()} em ${Date.now() - from} ms`);
  });
  for (const [round, pause] of PAUSES.entries()) {
    await adds(pos, FIRST);
    await search.fill(LAST);
    await expect(last).toBeVisible({ timeout: 30_000 });
    await pos.waitForTimeout(2_500); // a conversa com o cliente: o primeiro item já foi gravado
    await last.click();
    from = Date.now();
    await expect(items.filter({ hasText: LAST }).first()).toBeVisible({ timeout: 5_000 });
    await pos.waitForTimeout(Math.max(0, pause - 100 - (Date.now() - from)));
    await back.click();
    await next.click();
    took.push(Date.now() - from);
    if (round === 0) await capture(pos, testInfo, "a-troca");
    await expect(visible(pos.getByPlaceholder(/Buscar produto/))).toBeVisible({ timeout: 60_000 });
    await expect(title, "a próxima é outra comanda").not.toHaveText(`#${tabs[round]}`, { timeout: 30_000 });
    await settled(pos);
    tabs.push(((await title.textContent()) || "").replace(/\D/g, ""));
  }
  await backToTheBoard(pos);
  await pos.reload();
  await settled(pos);
  const found: Record<string, string[]> = {};
  for (const tab of tabs.slice(0, PAUSES.length)) {
    await backToTheBoard(pos);
    await pos.locator("[data-pos-tab-card]").and(pos.getByRole("button", { name: new RegExp(`^Comanda #${tab},`) })).filter({ visible: true }).click();
    await expect(visible(pos.getByPlaceholder(/Buscar produto/))).toBeVisible({ timeout: 60_000 });
    await settled(pos);
    await expect(items.first()).toBeVisible({ timeout: 30_000 });
    const texts = (await items.allTextContents()).join(" ");
    found[tab] = [FIRST, LAST].filter((name) => texts.includes(name));
    await capture(pos, testInfo, `comanda-${tab}`);
  }
  for (const [round, pause] of PAUSES.entries()) {
    console.log(`X11: saiu em ${took[round]} ms (pedido ${pause}), comanda ${tabs[round]}: ${found[tabs[round]!]!.includes(LAST) ? "guardou" : "PERDEU"} o último item`);
  }
  expect(took[0], "ao menos uma troca antes da gravação automática").toBeLessThan(1_000);
  expect(found, "cada comanda com os dois itens").toEqual(Object.fromEntries(tabs.slice(0, PAUSES.length).map((tab) => [tab, [FIRST, LAST]])));

  // A venda da última conferida cobra os dois itens, uma vez.
  await goesToPayment(pos);
  await paysWith(pos, "cash");
  await validates(pos);
  await expect(visible(pos.locator("[data-sale-result]"))).toContainText("Venda concluída", { timeout: 60_000 });
  await capture(pos, testInfo, "venda-concluida");
  await context.close();
});
