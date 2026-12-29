import { expect, test, type Page } from "@playwright/test";
import {
  cashierAtPos,
  choosesCustomer,
  concludesCustomer,
  opensFreeTab,
  opensPayment,
  seesBoard,
  showsTheTab,
  tabItems,
  tileOf,
} from "./support/pos";
import { capture, settled, stack } from "./support/stack";

// E2 (#6407): a Fran monta uma venda no PDV, abre as Entregas, que são uma tela do Gestor, e volta à
// MESMA comanda, com o cliente e todos os itens, inclusive o que ela lançou no instante de sair. E o
// PDV não sai quando a venda ficaria para trás: sem conexão e com o pagamento aberto. Com a gaveta
// aberta, a ida é livre, e na volta a comanda espera a gaveta fechar.
const CUSTOMER = "Maria Santos";
const FIRST = ["Cappuccino", "Espresso"];
const LAST = "Chocolate Quente";

test.skip(!stack.pos, "pede o PDV na pilha (OPERATOR_POS_URL)");

const deliveries = (page: Page) => page.getByRole("button", { name: /^Entregas/ }).filter({ visible: true }).first();
const backToPos = (page: Page) => page.getByRole("link", { name: "Voltar ao PDV" }).filter({ visible: true }).first();

/** No celular a comanda cobre a barra de baixo: a Fran a fecha para tocar em Entregas. */
async function leavesTheSheet(page: Page, phone: boolean): Promise<void> {
  if (phone) await page.keyboard.press("Escape");
}

/** No Gestor: a tela das Entregas, com a saída de volta. */
async function seesDeliveries(page: Page): Promise<void> {
  await expect(page.locator("[data-deliveries-page]")).toBeVisible({ timeout: 90_000 });
  await settled(page);
  await expect(backToPos(page)).toBeVisible();
}

/** De volta ao PDV: a comanda aberta, com o cliente e os itens, na ordem. */
async function seesTheSameTab(page: Page, items: string[]): Promise<void> {
  await expect(page.getByPlaceholder(/Buscar produto/).filter({ visible: true }).first()).toBeVisible({ timeout: 90_000 });
  await showsTheTab(page);
  await expect.poll(() => tabItems(page), { message: "a mesma comanda, com os mesmos itens" }).toEqual(items);
  await expect(page.locator('[data-context-entry="customer"]').filter({ visible: true }).first()).toContainText("Maria");
}

for (const phone of [true, false]) {
  test(`E2: das Entregas à mesma comanda, ${phone ? "375 px" : "1366 px"}`, async ({ browser }, testInfo) => {
    test.setTimeout(900_000);
    const { context, page, agent } = await cashierAtPos(browser, phone);

    // 1 · A comanda com dois itens e a cliente.
    await opensFreeTab(page);
    for (const product of FIRST) await tileOf(page, product).click();
    await concludesCustomer(await choosesCustomer(page, CUSTOMER));

    // 2 · O terceiro item e, na mesma hora, as Entregas.
    await tileOf(page, LAST).click();
    await deliveries(page).click();
    await seesDeliveries(page);
    const items = [...FIRST, LAST];
    const tab = new URL(page.url()).searchParams.get("tab");
    expect(tab, "as Entregas sabem de que comanda a Fran saiu").toBeTruthy();
    // Já no servidor, e não só no rascunho deste dispositivo: outra estação que abra a comanda vê os três.
    const saved = await context.request.get(`${stack.pos}/api/v1/backstage/pos/tabs/${encodeURIComponent(tab!)}/open/`);
    expect(((await saved.json()) as { items: { name: string }[] }).items.map((item) => item.name), "gravado antes de sair").toEqual(items);
    await capture(page, testInfo, "entregas-no-gestor");

    // 3 · A volta: a mesma comanda, com os três.
    await backToPos(page).click();
    await seesTheSameTab(page, items);
    await capture(page, testInfo, "a-mesma-comanda");

    // 4 · Sem conexão, o PDV não sai, e diz por quê.
    await leavesTheSheet(page, phone);
    await context.setOffline(true);
    await expect(page.getByText("Sem conexão: a venda espera a rede voltar.", { exact: true }).filter({ visible: true }).first()).toBeVisible();
    await deliveries(page).click();
    await expect(page.getByText("As Entregas precisam de internet.")).toBeVisible();
    await capture(page, testInfo, "sem-conexao");
    expect(page.url()).toContain(stack.pos);
    await context.setOffline(false);
    await expect(page.getByText("Sem conexão: a venda espera a rede voltar.", { exact: true }).filter({ visible: true })).toHaveCount(0);

    // 5 · Com o pagamento aberto, também não.
    await opensPayment(page);
    if (await deliveries(page).isVisible()) {
      await deliveries(page).click();
      await expect(page.getByText("Termine o pagamento, ou saia dele, antes de abrir as Entregas.")).toBeVisible();
      expect(page.url()).toContain(stack.pos);
    }
    await capture(page, testInfo, "pagamento-aberto");
    await page.goto("/");
    await settled(page);
    await seesBoard(page);

    // 6 · Com a gaveta aberta: a ida é livre; na volta a comanda espera a gaveta fechar.
    await page.goto(`/?tab=${encodeURIComponent(tab!)}`);
    await seesTheSameTab(page, items);
    await leavesTheSheet(page, phone);
    agent.open = true;
    await deliveries(page).click();
    await seesDeliveries(page);
    await backToPos(page).click();
    const drawer = page.getByRole("alertdialog", { name: "Gaveta aberta" });
    await expect(drawer).toBeVisible({ timeout: 90_000 });
    await capture(page, testInfo, "gaveta-aberta-na-volta");
    agent.open = false;
    await expect(drawer).toBeHidden();
    await seesTheSameTab(page, items);
    await capture(page, testInfo, "gaveta-fechada-a-mesma-comanda");
    await context.close();
  });
}
