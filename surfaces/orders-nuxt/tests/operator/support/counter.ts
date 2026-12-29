import { expect, type Browser, type BrowserContext, type Locator, type Page } from "@playwright/test";

import { lockDevice, managerBindsStation, managerSignsIn } from "./operator";
import { operatorUnlocksWithPin, type Person } from "../../../../operator-kit/tests/support/operatorGestures";
import { cast, roleContext, settled, stack } from "./stack";

// Os gestos do balcão (PDV) nas jornadas que atravessam as telas: abrir o dispositivo,
// montar a comanda, receber, e a assinatura da Gerente. E o agente do balcão simulado, o
// programa da impressora e da gaveta que atende o navegador em 127.0.0.1:47811.

export const STATION = "PDV principal";

/** O agente do balcão: o navegador fala com ele pela loopback do PC. Aqui quem responde é a
 *  jornada, com a gaveta que a pessoa abre e fecha com a mão (`open`). */
export class CounterAgent {
  open = false;
  calibrated = false;
  readonly kicks: string[] = [];
  readonly prints: string[] = [];

  async plugsInto(context: BrowserContext): Promise<void> {
    await context.route(/^http:\/\/127\.0\.0\.1:47811\//, async (route) => {
      const path = new URL(route.request().url()).pathname;
      const headers = { "access-control-allow-origin": "*", "access-control-allow-headers": "content-type" };
      if (route.request().method() === "OPTIONS") return route.fulfill({ status: 204, headers });
      const body = (route.request().postDataJSON() ?? {}) as Record<string, unknown>;
      return route.fulfill({ status: 200, headers, json: this.#answers(path, body) });
    });
  }

  #answers(path: string, body: Record<string, unknown>): Record<string, unknown> {
    if (path === "/kick") {
      this.kicks.push(String(body.reason ?? ""));
      this.open = true;
      return { ok: true };
    }
    if (path === "/print") {
      this.prints.push(String(body.title ?? ""));
      return { ok: true, paper: "confirmed", job_id: `papel-${this.prints.length}` };
    }
    if (path === "/drawer/calibrate") {
      const asked = body.step === "open";
      if (asked !== this.open) return { ok: false, reason: `a gaveta está ${this.open ? "aberta" : "fechada"}` };
      if (asked) this.calibrated = true;
      return { ok: true };
    }
    if (path === "/drawer") {
      return this.calibrated
        ? { ok: true, known: true, open: this.open, raw: this.open ? "0" : "1", calibrated: true }
        : { ok: true, known: false, reason: "esta estação nunca mediu a gaveta", calibrated: false };
    }
    return { ok: true, queue: "simulada", drawer_lock: { calibrated: this.calibrated } };
  }
}

export const visible = (locator: Locator): Locator => locator.filter({ visible: true }).first();

/** Um PDV no posto principal: a Gerente entra e vincula, e `who` opera. */
export async function counterOpens(
  browser: Browser,
  { who = cast.cashier as Person, agent, clockAt }: { who?: Person; agent?: CounterAgent; clockAt?: string } = {},
): Promise<{ context: BrowserContext; pos: Page }> {
  const context = clockAt ? await roleContext(browser, stack.pos, false, clockAt) : await roleContext(browser, stack.pos);
  if (agent) await agent.plugsInto(context);
  const pos = await context.newPage();
  await managerSignsIn(pos);
  await managerBindsStation(pos, STATION);
  await lockDevice(pos);
  await operatorUnlocksWithPin(pos, who);
  return { context, pos };
}

/** A próxima comanda livre, do quadro. Devolve o número dela. */
export async function takesNextTab(pos: Page): Promise<string> {
  const next = visible(pos.getByRole("button", { name: /Próxima livre/ }));
  await expect(next).toBeVisible({ timeout: 60_000 });
  await expect(async () => {
    if (await next.isVisible().catch(() => false)) await next.click({ timeout: 3_000 });
    await visible(pos.getByPlaceholder(/Buscar produto/)).waitFor({ timeout: 5_000 });
  }).toPass({ timeout: 60_000 });
  await settled(pos);
  // O número é o da comanda aberta: o servidor reserva, e pode não ser o do botão.
  const title = visible(pos.getByRole("heading", { name: /^#\d+$/ }));
  await expect(title).toBeVisible({ timeout: 30_000 });
  return ((await title.textContent()) || "").replace(/\D/g, "");
}

export async function adds(pos: Page, product: string, times = 1): Promise<void> {
  const search = visible(pos.getByPlaceholder(/Buscar produto/));
  await search.click();
  await search.fill(product);
  const tile = visible(
    pos.locator("button[data-pos-product]").filter({ has: pos.locator("[data-pos-product-name]", { hasText: new RegExp(`^\\s*${product}\\s*$`) }) }),
  );
  // O lanche com adicionais pergunta antes de lançar; a pessoa lança sem nenhum.
  const launch = visible(pos.getByRole("dialog").getByRole("button", { name: "Lançar", exact: true }));
  const line = visible(pos.locator("[data-item-select]").filter({ hasText: product }));
  for (let i = 0; i < times; i += 1) {
    await tile.click({ timeout: 30_000 });
    await expect(async () => {
      if (await launch.isVisible().catch(() => false)) await launch.click({ timeout: 2_000 });
      await expect(line).toBeVisible({ timeout: 2_000 });
      await expect(launch).toHaveCount(0, { timeout: 1_000 });
    }).toPass({ timeout: 30_000 });
  }
}

export async function goesToPayment(pos: Page): Promise<void> {
  await visible(pos.getByRole("button", { name: /^Pagamento|^Outras formas|^Cobrar/ })).click();
  await expect(pos.locator("[data-pos-total]")).toBeVisible({ timeout: 60_000 });
}

export async function paysWith(pos: Page, method: "cash" | "debit" | "credit" | "pix"): Promise<void> {
  await visible(pos.locator(`[data-payment-method="${method}"]`)).click();
}

export const validateButton = (pos: Page): Locator => visible(pos.locator("[data-payment-cta]"));

/** Volta ao quadro das comandas, da venda ou da tela do resultado. */
export async function backToTheBoard(pos: Page): Promise<void> {
  await expect(async () => {
    const next = visible(pos.getByRole("button", { name: /^Nova venda/ }));
    if (await next.isVisible().catch(() => false)) await next.click({ timeout: 3_000 });
    const back = visible(pos.getByRole("button", { name: "Voltar para comandas" }));
    if (await back.isVisible().catch(() => false)) await back.click({ timeout: 3_000 });
    await visible(pos.getByRole("button", { name: /Próxima livre/ })).waitFor({ timeout: 5_000 });
  }).toPass({ timeout: 60_000 });
}

/** Todo fechamento de venda que SAI do navegador, com o status da resposta. */
export function watchesCloses(pos: Page): Array<{ status: number | null; ref: string }> {
  const closes: Array<{ status: number | null; ref: string }> = [];
  pos.on("request", (request) => {
    if (request.method() !== "POST" || !request.url().includes("/sale/close/")) return;
    const sent = { status: null as number | null, ref: "" };
    closes.push(sent);
    void request.response().then(
      async (response) => {
        sent.status = response?.status() ?? null;
        sent.ref = String(((await response?.json().catch(() => ({}))) as { order_ref?: string })?.order_ref ?? "");
      },
      () => {},
    );
  });
  return closes;
}

/** O diálogo de assinatura do gerente (`OperatorManagerAuth` do operator-kit) aberto. */
export const signature = (page: Page): Locator =>
  page.locator("[data-drawer-manager-auth]").filter({ visible: true }).last();

/** A Gerente assina no diálogo aberto: o próprio nome e o PIN. */
export async function managerSigns(page: Page): Promise<void> {
  const dialog = signature(page);
  await expect(dialog, "o pedido de assinatura do gerente").toBeVisible({ timeout: 30_000 });
  const name = visible(dialog.getByRole("button", { name: new RegExp(cast.manager.name) }));
  // Com um gerente só, ou com quem já escolheu, o teclado do PIN vem direto.
  const firstDigit = visible(dialog.getByRole("button", { name: cast.manager.pin[0], exact: true }));
  await expect(name.or(firstDigit).first()).toBeVisible({ timeout: 30_000 });
  if (!(await firstDigit.isVisible())) await name.click();
  for (const digit of cast.manager.pin) await dialog.getByRole("button", { name: digit, exact: true }).click();
  const confirm = visible(dialog.getByRole("button", { name: /^Confirmar|^Autorizar/ }));
  await confirm.click({ timeout: 3_000 }).catch(() => undefined); // PIN de 4: o último dígito já envia.
  await expect(signature(page)).toHaveCount(0, { timeout: 60_000 });
}

/** A Gerente assume o dispositivo que a Caixa estava usando. */
export async function switchesTo(page: Page, who: Person): Promise<void> {
  await lockDevice(page);
  await operatorUnlocksWithPin(page, who);
}

/** A Cozinha na estação pedida: a Gerente inicia o dispositivo sem vincular, e a Cozinha opera. */
export async function kitchenOpens(browser: Browser, station: string, clockAt?: string): Promise<{ context: BrowserContext; kitchen: Page }> {
  const context = clockAt ? await roleContext(browser, stack.kitchen, false, clockAt) : await roleContext(browser, stack.kitchen);
  const kitchen = await context.newPage();
  await managerSignsIn(kitchen);
  await kitchen.getByRole("button", { name: "Usar sem vincular" }).click();
  await kitchen.getByRole("link", { name: new RegExp(`^${station}`) }).first().click();
  await expect(kitchen.getByRole("heading", { name: station, level: 1 })).toBeVisible();
  await lockDevice(kitchen);
  await operatorUnlocksWithPin(kitchen, cast.kitchen);
  return { context, kitchen };
}

/** O card do pedido (ou da comanda) na estação, com a fila inteira aberta. */
export async function kitchenCard(kitchen: Page, code: string): Promise<Locator> {
  const card = kitchen
    .locator("article[data-status]")
    .filter({ has: kitchen.getByRole("button", { name: `Ver o detalhe do pedido ${code}`, exact: true }) });
  await expect(async () => {
    const rest = kitchen.locator("[data-kds-rest]");
    if (await rest.isVisible().catch(() => false)) await rest.click();
    await expect(card.first()).toBeVisible({ timeout: 3_000 });
  }, `o card ${code} chega à Cozinha`).toPass({ timeout: 90_000 });
  return card.first();
}

/** Iniciar preparo e Pronto, no card. */
export async function kitchenFinishes(card: Locator): Promise<void> {
  const action = card.locator("[data-kds-action]");
  if (/Iniciar/.test((await action.textContent()) || "")) {
    await action.click();
    await expect(action).toContainText("Pronto", { timeout: 30_000 });
  }
  await action.click();
}

/** O assistente da encomenda, do quadro até a busca de produto: cliente do cadastro, o dia
 *  (`Hoje`, `Amanhã`), o primeiro horário que cabe e como recebe. */
export async function startsPreorder(
  pos: Page,
  order: { customer: { name: string; phone: string }; day: "Hoje" | "Amanhã"; fulfillment: "Retirada" | "Entrega" },
): Promise<void> {
  await visible(pos.getByRole("link", { name: /^Encomendas/ })).click();
  // A tela da encomenda registrada também tem "Nova encomenda": espera a seção abrir antes do toque.
  await expect(pos).toHaveURL((url) => url.pathname === "/preorders");
  await expect(pos.locator("[data-sale-result]").filter({ visible: true })).toHaveCount(0); // o endereço muda antes da tela
  await settled(pos);
  await visible(pos.getByRole("button", { name: /^Nova( encomenda)?$/ })).click();
  const start = pos.getByRole("dialog", { name: "Iniciar nova encomenda?" });
  await expect(async () => {
    if (await start.isVisible().catch(() => false)) await start.getByRole("button", { name: "Iniciar encomenda", exact: true }).click({ timeout: 2_000 });
    await expect(pos.getByRole("heading", { name: /Nova encomenda|Preparar encomenda/ })).toBeVisible({ timeout: 2_000 });
  }).toPass({ timeout: 60_000 });

  const customer = pos.locator("[data-order-step='customer']");
  const search = customer.getByRole("combobox", { name: "Buscar cliente" });
  await search.click();
  await search.pressSequentially(order.customer.phone);
  await customer.getByRole("option", { name: new RegExp(order.customer.name) }).first().click({ timeout: 30_000 });
  await customer.getByText(`Cadastro existente · ${order.customer.name}`).waitFor({ timeout: 30_000 });
  await pos.locator("[data-order-continue]").click();
  await expect(customer).toBeHidden({ timeout: 30_000 });

  const schedule = pos.locator("[data-order-step='schedule']");
  await visible(pos.getByRole("radio", { name: new RegExp(`^${order.day}`) })).click();
  await visible(
    schedule.getByRole("button").filter({ hasText: /\d{1,2}h|\d{2}:\d{2}|^O quanto antes/ }).and(pos.locator(":enabled")),
  ).click();
  await pos.getByRole("button", { name: "Continuar", exact: true }).click();
  await pos.locator("[data-order-fulfillment-options]").getByRole("radio", { name: new RegExp(`^${order.fulfillment}`) }).click();
  await pos.getByRole("button", { name: /Montar encomenda/ }).click();
  await expect(visible(pos.getByPlaceholder(/Buscar produto/))).toBeVisible({ timeout: 60_000 });
}

/** Valida a venda ou a encomenda e devolve o número do pedido. */
export async function validates(pos: Page): Promise<string> {
  const closed = pos.waitForResponse((r) => r.url().includes("/sale/close/") && r.request().method() === "POST", { timeout: 90_000 });
  await validateButton(pos).click();
  const charged = visible(pos.locator("[data-pos-machine-charged]"));
  await Promise.race([closed, charged.waitFor({ timeout: 90_000 })]);
  if (await charged.isVisible().catch(() => false)) await charged.click();
  const response = await closed;
  const body = (await response.json()) as { order_ref?: string };
  expect(response.status(), JSON.stringify(body).slice(0, 400)).toBe(200);
  return String(body.order_ref || "");
}

/** Toda recusa do servidor a um gesto da tela, com a frase dele: vai para o log da jornada. */
export function logsRefusals(page: Page, who: string): void {
  page.on("response", async (response) => {
    if (response.request().method() !== "POST" || response.status() < 400) return;
    const body = (await response.text().catch(() => "")).slice(0, 400);
    console.log(`${who}: ${new URL(response.url()).pathname} ${response.status()} ${body}`);
  });
}
