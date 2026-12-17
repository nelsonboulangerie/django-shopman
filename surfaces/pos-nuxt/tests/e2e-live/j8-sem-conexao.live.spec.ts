// JORNADA J8 — sem conexão (EXCELENCIA-PDV; issue #2566).
//
// A venda sem conexão nasce DESLIGADA na loja (dono, 03/11/2026) até existir NFC-e em
// contingência; o seed a deixa assim, como o alpha. Sem rede, o balcão não cobra nem
// guarda venda: a Caixa (Fran) monta a comanda, a rede cai, o cabeçalho diz que a
// venda espera a rede, o Pagamento fica apagado com a razão escrita, o F4 não o abre
// e nada vai para a fila do dispositivo. A rede volta e a MESMA comanda fecha em
// dinheiro, uma vez só no servidor. Os specs do mock (tests/e2e/offline-sale-off)
// provam a tela; esta prova a pilha de verdade: a chave lida da loja semeada, o
// cabeçalho do kit e o fechamento no Django. No celular (375 px) e no balcão
// (1366 px). Como rodar: README.md desta pasta (filtro `j8`).
import { capture, expect, settled, test, type Page } from "./support/operator";

const PRODUCT = process.env.PDV_LIVE_J8_PRODUCT || "Cappuccino";

/** As vendas na fila do dispositivo (IndexedDB `shopman-pos-offline`, tabela `sales`, onde
 *  `utils/offlineSaleStore.ts` grava). Sem o banco, nenhuma; ler e falhar reprova. */
async function queuedSales(page: Page): Promise<number> {
  return page.evaluate(async () => {
    const known = await indexedDB.databases();
    if (!known.some((db) => db.name === "shopman-pos-offline")) return 0;
    return new Promise<number>((resolve, reject) => {
      const open = indexedDB.open("shopman-pos-offline");
      open.onerror = () => reject(new Error(`IndexedDB shopman-pos-offline não abriu: ${open.error}`));
      open.onsuccess = () => {
        const db = open.result;
        if (!db.objectStoreNames.contains("sales")) {
          db.close();
          resolve(0);
          return;
        }
        const request = db.transaction("sales", "readonly").objectStore("sales").count();
        request.onsuccess = () => {
          db.close();
          resolve(request.result);
        };
        request.onerror = () => {
          db.close();
          reject(new Error(`IndexedDB shopman-pos-offline não leu: ${request.error}`));
        };
      };
    });
  });
}

test.describe.configure({ mode: "serial" });

for (const device of ["phone", "counter"] as const) {
  test.describe(`J8 Sem conexão · ${device === "phone" ? "375 px" : "1366 px"}`, () => {
    test.use({ device });

    test("a rede cai: o Pagamento espera com a razão, nada se guarda; a rede volta e a venda fecha", async (
      { cashierAtCounter: page },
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

      // 1 · A comanda com um item, ainda com rede.
      await page.getByRole("button", { name: /Próxima livre/ }).first().click();
      await settled(page);
      // Feito na hora, sem saldo a esgotar: as jornadas seguintes tocam no primeiro tile que vende.
      const search = page.getByPlaceholder(/Buscar produto/).locator("visible=true").first();
      await search.click();
      await search.pressSequentially(PRODUCT);
      await page.locator("button[data-pos-product]").filter({ hasText: PRODUCT }).locator("visible=true").first().click({ timeout: 30_000 });
      const sheet = page.getByRole("button", { name: "Ver a comanda" }).locator("visible=true").first();
      if (await sheet.isVisible().catch(() => false)) await sheet.click();
      const pay = page.getByRole("button", { name: /^Pagamento|^Outras formas|^Cobrar/ }).locator("visible=true").first();
      await expect(pay).toBeEnabled({ timeout: 30_000 });

      // 2 · A rede cai.
      await page.context().setOffline(true);
      await expect(page.getByText("Sem conexão: a venda espera a rede voltar.", { exact: true }).locator("visible=true").first()).toBeVisible({ timeout: 30_000 });
      await expect(page.getByText("O balcão continua vendendo.", { exact: true })).toHaveCount(0);
      await expect(pay).toBeDisabled({ timeout: 30_000 });
      await expect(page.locator("[data-pos-sale-blocked-reason]").locator("visible=true").first()).toHaveText("Sem conexão. A venda espera a rede voltar.");
      await capture(page, testInfo, "sem-conexao");

      // O F4 também não abre o Pagamento.
      await page.keyboard.press("F4");
      await expect(page.locator('[data-payment-method="cash"]').locator("visible=true")).toHaveCount(0);
      await expect(page.getByText(/venda esperando envio/)).toHaveCount(0);
      expect(await queuedSales(page), "sem rede, nada vai para a fila do dispositivo").toBe(0);
      expect(closes, "sem rede, nenhum fechamento sai").toHaveLength(0);

      // 3 · A rede volta: a mesma comanda fecha em dinheiro, uma vez.
      await page.context().setOffline(false);
      await expect(pay).toBeEnabled({ timeout: 60_000 });
      await expect(page.locator("[data-pos-sale-blocked-reason]").locator("visible=true")).toHaveCount(0);
      await capture(page, testInfo, "rede-voltou");
      await pay.click();
      await page.getByRole("button", { name: /^Dinheiro/ }).and(page.locator(":enabled")).locator("visible=true").first().click();
      await page.getByRole("button", { name: /^Validar/ }).and(page.locator(":enabled")).locator("visible=true").first().click({ timeout: 30_000 });
      await expect(page.getByRole("button", { name: /Nova venda/ }).locator("visible=true").first()).toBeVisible({ timeout: 60_000 });
      await expect(page.locator("[data-sale-result-offline]")).toHaveCount(0);
      await capture(page, testInfo, "venda-fechada");
      // Um fechamento só saiu, aceito, e a fila do dispositivo segue vazia.
      await expect.poll(() => closes.map((close) => close.status), { timeout: 30_000 }).toEqual([200]);
      expect(await queuedSales(page)).toBe(0);
    });
  });
}
