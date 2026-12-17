// JORNADA J4, a parte da Cozinha: o café vai à Cozinha e a comanda acende (issue #5458,
// sobra do #2566).
//
// Dois dispositivos. No PDV, a Caixa (Fran) abre a próxima comanda livre, lança um
// Cappuccino e toca em "Enviar à cozinha"; no quadro a comanda diz "Não pago". Num
// segundo dispositivo, a Cozinha: a Gerente (Joyce) entra, usa sem vincular e escolhe a
// estação dos cafés; o ticket chega com o número da comanda, ela toca em "Iniciar preparo"
// e em "Pronto". Passada a janela do Desfazer, o PDV acende a comanda ("Tudo pronto"),
// sem ninguém tocar nele (aviso de comanda, SSE). A Fran cobra a comanda em dinheiro e
// a venda fecha. O PDV no celular (375 px) e no balcão (1366 px); a Cozinha numa tela
// de 1366 px, a da parede. Como rodar: README.md desta pasta (filtro `j4-cafe`).
//
// A J4 do plano (`j4-grade-ouve-o-estoque`) segue manual: pede a última unidade do pão
// preparada à mão. Esta é a parte da Cozinha, que roda sem preparo.
import { capture, expect, managerSignsIn, newDevice, settled, stack, test } from "./support/operator";

const PRODUCT = process.env.PDV_LIVE_J4_PRODUCT || "Cappuccino";
const STATION = process.env.PDV_LIVE_J4_STATION || "Cafés";

test.describe.configure({ mode: "serial" });

for (const device of ["phone", "counter"] as const) {
  test.describe(`J4 Café na Cozinha · ${device === "phone" ? "375 px" : "1366 px"}`, () => {
    test.use({ device });

    test("a Caixa manda o café, a Cozinha marca Pronto, e a comanda acende no PDV", async (
      { cashierAtCounter: page, browser },
      testInfo,
    ) => {
      test.setTimeout(8 * 60_000);
      // Cada fechamento que SAI do navegador conta, com ou sem resposta.
      const closes: Array<{ status: number | null }> = [];
      page.on("request", (request) => {
        if (request.method() !== "POST" || !request.url().includes("/sale/close/")) return;
        const sent = { status: null as number | null };
        closes.push(sent);
        void request.response().then((response) => { sent.status = response?.status() ?? null; }, () => {});
      });

      // 1 · A Fran abre a próxima comanda livre e manda o café à cozinha.
      const next = page.getByRole("button", { name: /Próxima livre/ }).first();
      const tabNumber = ((await next.textContent()) || "").match(/#(\d+)/)?.[1] ?? "";
      expect(tabNumber, "o quadro diz o número da próxima comanda livre").not.toBe("");
      await next.click();
      await settled(page);
      const search = page.getByPlaceholder(/Buscar produto/).locator("visible=true").first();
      await search.click();
      await search.pressSequentially(PRODUCT);
      await page.locator("button[data-pos-product]").filter({ hasText: PRODUCT }).locator("visible=true").first().click({ timeout: 30_000 });
      // Sai para o quadro depois de a cozinha aceitar o envio (a saída no meio do envio
      // é o aceite da DEV-2026-1396, sem navegador).
      const fired = page.waitForResponse((response) => /\/pos\/tabs\/fire\//.test(response.url()) && response.request().method() === "POST", { timeout: 60_000 });
      await page.getByRole("button", { name: /Enviar à cozinha/ }).locator("visible=true").first().click({ timeout: 30_000 });
      expect((await fired).status(), "a cozinha aceitou o envio").toBe(200);
      // De volta ao quadro das comandas, como a Fran faz.
      await expect(async () => {
        const back = page.getByRole("button", { name: "Voltar para comandas" }).locator("visible=true").first();
        if (await back.isVisible().catch(() => false)) await back.click();
        await page.locator("[data-pos-tab-card]").locator("visible=true").first().waitFor({ timeout: 3000 });
      }).toPass({ timeout: 30_000 });
      const card = page.locator("[data-pos-tab-card]").and(page.getByRole("button", { name: new RegExp(`^Comanda #${tabNumber},`) })).locator("visible=true");
      await expect(card, "no quadro a comanda diz que está na cozinha sem pagar").toHaveAttribute("aria-label", /Não pago/, { timeout: 30_000 });
      await capture(page, testInfo, "comanda-nao-paga");

      // 2 · A Cozinha, noutro dispositivo: a Gerente entra e escolhe a estação dos cafés.
      const kitchenDevice = await newDevice(browser, "counter", stack.kitchen);
      const kitchen = await kitchenDevice.newPage();
      await kitchen.goto("/");
      await managerSignsIn(kitchen);
      await kitchen.getByRole("button", { name: "Usar sem vincular" }).click({ timeout: 30_000 });
      await kitchen.getByText(STATION, { exact: true }).locator("visible=true").first().click({ timeout: 30_000 });
      // O ticket da comanda leva o número dela como código ("Ver o detalhe do pedido 1015").
      const ticket = kitchen
        .locator("article[data-status]")
        .filter({ has: kitchen.getByRole("button", { name: `Ver o detalhe do pedido ${tabNumber}`, exact: true }) })
        .filter({ hasText: PRODUCT });
      // A fila em foco mostra o que cabe na tela; o resto fica em "Ver a fila inteira".
      await expect(async () => {
        const rest = kitchen.locator("[data-kds-rest]");
        if (await rest.isVisible().catch(() => false)) await rest.click();
        await expect(ticket).toHaveCount(1, { timeout: 3000 });
      }, "o ticket da comanda chega à Cozinha").toPass({ timeout: 60_000 });
      await capture(kitchen, testInfo, "ticket-na-cozinha");

      // 3 · Iniciar preparo, depois Pronto.
      const action = ticket.locator("[data-kds-action]");
      await expect(action).toContainText("Iniciar preparo");
      await action.click();
      await expect(action).toContainText("Pronto", { timeout: 30_000 });
      await action.click();
      await capture(kitchen, testInfo, "pronto-com-desfazer");

      // 4 · Sem ninguém tocar no PDV, a comanda acende: "Tudo pronto".
      await expect(card, "a comanda pronta acende no quadro do PDV").toHaveAttribute("aria-label", /Tudo pronto/, { timeout: 60_000 });
      await capture(page, testInfo, "comanda-pronta");
      await kitchenDevice.close();

      // 5 · A Fran cobra a comanda em dinheiro, e a venda fecha.
      await card.click();
      await settled(page);
      const sheet = page.getByRole("button", { name: "Ver a comanda" }).locator("visible=true").first();
      if (await sheet.isVisible().catch(() => false)) await sheet.click();
      await page.getByRole("button", { name: /^Pagamento|^Outras formas|^Cobrar/ }).locator("visible=true").first().click();
      await page.getByRole("button", { name: /^Dinheiro/ }).and(page.locator(":enabled")).locator("visible=true").first().click();
      await page.getByRole("button", { name: /^Validar/ }).and(page.locator(":enabled")).locator("visible=true").first().click({ timeout: 30_000 });
      await expect(page.getByRole("button", { name: /Nova venda/ }).locator("visible=true").first()).toBeVisible({ timeout: 60_000 });
      await expect.poll(() => closes.map((close) => close.status), { timeout: 30_000 }).toEqual([200]);
      await capture(page, testInfo, "comanda-cobrada");
    });
  });
}
