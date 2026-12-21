import { expect, test, type BrowserContext, type Page } from "@playwright/test";

// A NOTA EM PAPEL DO FECHAMENTO, NA PÁGINA DE VERDADE (DEV-2026-1496).
//
// Quem decide que a DANFE é devida é a venda (`invoicePapersDue`, matriz do
// DEV-2026-1488); quem a ENTREGA à impressora é o `watch` da página
// (`pages/index.vue`). Sem ele a matriz segue verde e o papel nunca sai. Este spec
// monta o PDV inteiro (build de produção contra o mock da venda), fecha uma venda
// com "Nota impressa" ligada e prova o que o operador vê em cada resposta do
// agente do balcão, que aqui é a rota do navegador para a loopback.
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
      return route.fulfill({
        json: answer === "confirmed"
          ? { ok: true, queue: "TM-T20", job_id: "42", paper: "confirmed", paper_reason: "" }
          : { ok: true, queue: "TM-T20", job_id: "42", paper: "unconfirmed", paper_reason: "a impressora não informa o estado nesta estação" },
      });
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

  test("sem confirmação de papel: atenção, o gesto e Imprimir de novo", async ({ page, context, baseURL }) => {
    const agent = await counterWithPrinter(context, baseURL!, "unconfirmed");
    await sellWithPrintedInvoice(page);

    const line = page.locator("[data-danfe-paper]");
    await expect(line).toContainText("Confira se o papel saiu; se não saiu, toque em Imprimir de novo.");
    await expect(line).toHaveAttribute("data-danfe-paper", "check");
    await expect(line.getByRole("button", { name: "Imprimir de novo" })).toBeVisible();
    await expect(page.locator("[data-sonner-toast]")).toHaveCount(0);

    await line.getByRole("button", { name: "Imprimir de novo" }).click();
    await expect.poll(() => agent.prints.length).toBe(2);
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
