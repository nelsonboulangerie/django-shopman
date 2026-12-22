import { expect, test, type BrowserContext, type Page } from "@playwright/test";

// A NOTA EM PAPEL DO FECHAMENTO, NA PÁGINA DE VERDADE (DEV-2026-1496): quem entrega a
// DANFE devida à impressora é o `watch` de `pages/index.vue`; sem ele a matriz da venda
// segue verde e o papel nunca sai. O agente do balcão é a rota do navegador.
const AGENT = "http://127.0.0.1:27899";

type AgentAnswer = "confirmed" | "unconfirmed" | "down";

async function counterWithPrinter(context: BrowserContext, baseURL: string, answer: AgentAnswer) {
  // O mock dá ao terminal a impressora neste endereço e o bloco "Nota fiscal" (`withPaper`).
  await context.addCookies([{ name: "pos_e2e", value: "paper", url: baseURL }]);
  const prints: string[] = [];
  const outcomes: Array<Record<string, unknown>> = [];
  await context.route("**/api/v1/backstage/pos/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/sale/close/")) {
      const response = await route.fetch();
      const body = await response.json();
      // A NFC-e que já volta autorizada no fechamento (cartão, Pix na hora, contingência).
      return route.fulfill({ response, json: { ...body, fiscal_expected: true, fiscal_state: "authorized" } });
    }
    if (path.endsWith("/danfe-escpos/")) return route.fulfill({ json: { payload_b64: "QQ==", title: "DANFE" } });
    if (path.endsWith("/receipt-escpos/")) return route.fulfill({ json: { payload_b64: "QQ==", title: "Recibo" } });
    if (path.endsWith("/print-outcome/")) {
      outcomes.push(route.request().postDataJSON());
      return route.fulfill({ json: { ok: true } });
    }
    return route.continue();
  });
  await context.route(`${AGENT}/**`, async (route) => {
    if (answer === "down") return route.abort("connectionrefused");
    const path = new URL(route.request().url()).pathname;
    if (path === "/print") {
      prints.push(String(route.request().postDataJSON()?.title || ""));
      const paper = answer === "unconfirmed" ? "unconfirmed" : "confirmed";
      const reason = answer === "unconfirmed" ? "a impressora não informa o papel" : "";
      return route.fulfill({ json: { ok: true, queue: "TM-T20", job_id: "42", paper, paper_reason: reason } });
    }
    return route.fulfill({ json: { ok: true, queue: "TM-T20" } });
  });
  return { prints, outcomes };
}

async function sellWithPrintedInvoice(page: Page) {
  await page.goto("/");
  await page.getByText("#17", { exact: true }).last().click();
  await page.getByRole("button", { name: /Croissant R\$ 11,50/ }).first().click();
  await page.getByRole("button", { name: /Pagamento/ }).click();
  await page.locator('[data-payment-method="cash"]').click();
  const printed = page.getByRole("switch", { name: "Nota impressa" });
  await printed.click();
  await expect(printed).toBeChecked();
  await page.getByRole("button", { name: "Validar" }).click();
}

test.describe("PDV: a nota pedida em papel chega à impressora sem toque", () => {
  test("papel confirmado: a DANFE vai uma vez ao agente e a tela diz impressa", async ({ page, context, baseURL }) => {
    const agent = await counterWithPrinter(context, baseURL!, "confirmed");
    await sellWithPrintedInvoice(page);

    const line = page.locator("[data-danfe-paper]");
    await expect(line).toHaveText("DANFE impressa.");
    await expect(line).toHaveAttribute("data-danfe-paper", "ok");
    expect(agent.prints).toEqual(["DANFE"]);
    expect(agent.outcomes).toEqual([{ document: "danfe", status: "printed", detail: "" }]);
    // Um lugar só: na tela do pedido, a linha; nenhum aviso repetindo.
    await expect(page.locator("[data-sonner-toast]")).toHaveCount(0);
  });

  test("agente fora do ar: a falha fica na tela, na língua do balcão, com Imprimir de novo", async ({ page, context, baseURL }) => {
    const agent = await counterWithPrinter(context, baseURL!, "down");
    await sellWithPrintedInvoice(page);

    const line = page.locator("[data-danfe-paper]");
    await expect(line).toContainText(
      "A DANFE não saiu na impressora: O programa da impressora não está ligado neste computador. Reinicie o computador ou chame o gerente.",
    );
    await expect(line).toHaveAttribute("data-danfe-paper", "failed");
    await expect(line.getByRole("button", { name: "Imprimir de novo" })).toBeVisible();
    await expect.poll(() => agent.outcomes.map((outcome) => outcome.status)).toEqual(["failed"]);
    await expect(page.locator("[data-sonner-toast]")).toHaveCount(0);

    // Saiu da tela com a falha sem ação: a falha vira o aviso, que fica até alguém agir.
    await page.getByRole("button", { name: /Nova venda/ }).click();
    await expect(line).toHaveCount(0);
    const notice = page.locator('[data-sonner-toast][data-type="error"]');
    await expect(notice).toContainText("não saiu na impressora: O programa da impressora não está ligado neste computador.");
    await expect(notice.getByRole("button", { name: "Imprimir de novo" })).toBeVisible();
  });
});

// DEV-2026-1499 (#5638): a Via Recibo entregue sem confirmação de papel terminava calada.
async function sellInCash(page: Page) {
  await page.goto("/");
  await page.getByText("#17", { exact: true }).last().click();
  await page.getByRole("button", { name: /Croissant R\$ 11,50/ }).first().click();
  await page.getByRole("button", { name: /Pagamento/ }).click();
  await page.locator('[data-payment-method="cash"]').click();
  await page.getByRole("button", { name: "Validar" }).click();
}

test.describe("PDV: a Via Recibo sem confirmação de papel diz o gesto, num lugar só", () => {
  test("sem confirmação: a linha em atenção com Imprimir de novo, que manda o recibo outra vez", async ({ page, context, baseURL }) => {
    const agent = await counterWithPrinter(context, baseURL!, "unconfirmed");
    await sellInCash(page);

    await page.getByRole("button", { name: "Via Recibo" }).click();
    const line = page.locator("[data-receipt-paper]");
    await expect(line).toHaveAttribute("data-receipt-paper", "check");
    await expect(line).toContainText(
      "Recibo enviado à impressora, sem confirmação de papel. Confira se o papel saiu; se não saiu, toque em Imprimir de novo.",
    );
    // Um lugar só: a linha; nenhum aviso repetindo.
    await expect(page.locator("[data-sonner-toast]")).toHaveCount(0);

    await line.getByRole("button", { name: "Imprimir de novo" }).click();
    await expect.poll(() => agent.prints.filter((title) => title === "Recibo")).toHaveLength(2);
    await expect(line).toHaveAttribute("data-receipt-paper", "check");
  });

  test("agente fora do ar: o aviso de sempre e o diálogo do navegador, sem a linha", async ({ page, context, baseURL }) => {
    await counterWithPrinter(context, baseURL!, "down");
    await page.addInitScript(() => {
      (window as unknown as { printed: number }).printed = 0;
      window.print = () => { (window as unknown as { printed: number }).printed += 1; };
    });
    await sellInCash(page);

    await page.getByRole("button", { name: "Via Recibo" }).click();
    const notice = page.locator('[data-sonner-toast][data-type="warning"]');
    await expect(notice).toContainText(
      "A impressora do balcão não respondeu: O programa da impressora não está ligado neste computador. Reinicie o computador ou chame o gerente. O recibo saiu pelo diálogo do navegador.",
    );
    await expect.poll(() => page.evaluate(() => (window as unknown as { printed: number }).printed)).toBe(1);
    await expect(page.locator("[data-receipt-paper]")).toHaveCount(0);
  });
});
