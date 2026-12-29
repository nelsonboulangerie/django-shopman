import { expect, type Browser, type BrowserContext, type Locator, type Page } from "@playwright/test";
import {
  lockDevice,
  managerBindsStation,
  managerSignsIn,
  operatorUnlocksWithPin,
} from "../../../../operator-kit/tests/support/operatorGestures";
import { cast, roleContext, settled, stack } from "./stack";

// Os gestos do balcão no PDV para as jornadas do Gestor que começam ou terminam lá.

/** O programa da impressora e da gaveta: quem responde é a jornada, e `open` diz se a gaveta está aberta. */
export interface CounterAgent {
  open: boolean;
}

/** O agente da loopback no lugar do programa da loja: sensor medido, papel confirmado, gaveta fechada. */
export async function counterAgent(page: Page): Promise<CounterAgent> {
  const agent: CounterAgent = { open: false };
  await page.route("http://127.0.0.1:47811/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/kick") {
      // A gaveta abre com o pulso, e a pessoa a fecha em seguida.
      agent.open = true;
      setTimeout(() => { agent.open = false; }, 4_000);
    }
    const body = path === "/drawer"
      ? { ok: true, known: true, open: agent.open, raw: agent.open ? "01" : "00", calibrated: true }
      : path === "/print"
        ? { ok: true, job_id: "1", paper: "confirmed" }
        : { ok: true, queue: "balcao", build: "jornada", drawer_lock: { calibrated: true } };
    await route.fulfill({ json: body, headers: { "access-control-allow-origin": "*" } });
  });
  return agent;
}

/** O PDV no posto do seed, com a Caixa operando no quadro de comandas. */
export async function cashierAtPos(browser: Browser, phone: boolean): Promise<{ context: BrowserContext; page: Page; agent: CounterAgent }> {
  const context = await roleContext(browser, stack.pos, phone);
  const page = await context.newPage();
  const agent = await counterAgent(page);
  await managerSignsIn(page);
  await managerBindsStation(page, "PDV principal");
  await lockDevice(page);
  await operatorUnlocksWithPin(page, cast.cashier);
  await seesBoard(page);
  return { context, page, agent };
}

const seen = (locator: Locator): Locator => locator.filter({ visible: true }).first();

export async function seesBoard(page: Page): Promise<void> {
  await expect(seen(page.getByRole("button", { name: /Próxima livre/ }))).toBeVisible({ timeout: 60_000 });
}

/** A próxima comanda livre, pronta para receber itens. */
export async function opensFreeTab(page: Page): Promise<void> {
  await seen(page.getByRole("button", { name: /Próxima livre/ })).click();
  await expect(seen(page.getByPlaceholder(/Buscar produto/))).toBeVisible({ timeout: 30_000 });
}

/** O produto à venda, pelo nome exato (há "Croissant Mini" ao lado do "Croissant"). */
export function tileOf(page: Page, product: string): Locator {
  return seen(page.locator('button[data-pos-product]:not([aria-disabled="true"])')
    .filter({ has: page.locator(`[data-pos-product-name][title="${product}"]`) }));
}

/** No celular a comanda é a folha de baixo; no balcão ela já está à vista. */
export async function showsTheTab(page: Page): Promise<void> {
  const sheet = seen(page.getByRole("button", { name: "Ver a comanda" }));
  if (await sheet.isVisible().catch(() => false)) await sheet.click();
}

/** Os itens da comanda, na ordem em que estão. */
export async function tabItems(page: Page): Promise<string[]> {
  const names = await page.locator("[data-pos-line-name]").filter({ visible: true }).allTextContents();
  return names.map((name) => name.trim());
}

/** "Cliente" no cabeçalho da comanda, a busca e o cadastro escolhido. O diálogo fica aberto. */
export async function choosesCustomer(page: Page, name: string): Promise<Locator> {
  const chip = seen(page.locator('[data-context-entry="customer"]'));
  await chip.click();
  const dialog = page.getByRole("dialog", { name: "Cliente" });
  await dialog.getByRole("combobox", { name: "Buscar cliente" }).pressSequentially(name.split(" ")[0]!);
  await dialog.getByRole("option", { name: new RegExp(name) }).first().click();
  await expect(dialog.locator("[data-customer-state]")).toContainText(name);
  return dialog;
}

export async function concludesCustomer(dialog: Locator): Promise<void> {
  await dialog.locator("[data-pos-customer-conclude]").click();
  await expect(dialog).toBeHidden();
}

/** Do carrinho ao Pagamento. */
export async function opensPayment(page: Page): Promise<void> {
  await showsTheTab(page);
  await seen(page.getByRole("button", { name: /^Pagamento|^Outras formas|^Cobrar/ })).click();
  await expect(seen(page.locator('[data-pos-total][data-pos-total-state="confirmed"]'))).toBeVisible();
  await settled(page);
}
