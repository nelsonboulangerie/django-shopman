// JORNADA J3 — desconto com gerente (EXCELENCIA-PDV WP-E1, #2577; issue #2642).
//
// A assinatura do gerente vale para o que ele viu. A Caixa (Fran) monta uma venda
// acima de R$ 30, escolhe Crédito e dá R$ 6 de desconto (Desconto, Valor fixo,
// digitado tecla a tecla). "Pedir autorização": o diálogo diz R$ 6,00 e a Gerente
// (Joyce), escolhida da lista "Quem autoriza?", assina com o próprio PIN. A tela da
// maquininha abre. A Fran toca em "Voltar", reabre o Desconto e troca para R$ 30. A
// assinatura dos R$ 6 NÃO vale para os R$ 30: a tela volta a dizer "Esta venda
// precisa de um gerente", o diálogo mostra R$ 30,00, e fechá-lo sem assinar não manda
// nenhum fechamento ao servidor. A Joyce assina de novo, a maquininha confirma e a
// venda fecha. Em nenhum passo o PIN ou o carimbo do gerente ficam no dispositivo
// (localStorage e o IndexedDB `shopman-pos-offline`). No celular (375 px) e no balcão
// (1366 px). Como rodar: README.md desta pasta (filtro `j3`).
import { capture, cast, expect, settled, test, type Page } from "./support/operator";

const SIGNED_LOW = "6";
const SIGNED_HIGH = "30";

/** O que o dispositivo guarda, em texto: localStorage e o IndexedDB da fila sem conexão.
 *  Ler o banco e falhar reprova: um erro nunca vira "nada guardado". */
async function deviceStorage(page: Page): Promise<string> {
  return page.evaluate(async () => {
    const local = JSON.stringify(Object.fromEntries(Object.entries(localStorage)));
    const known = await indexedDB.databases();
    if (!known.some((db) => db.name === "shopman-pos-offline")) return `${local}\n`;
    const idb = await new Promise<string>((resolve, reject) => {
      const open = indexedDB.open("shopman-pos-offline");
      open.onerror = () => reject(new Error(`IndexedDB shopman-pos-offline não abriu: ${open.error}`));
      open.onsuccess = () => {
        const db = open.result;
        const names = Array.from(db.objectStoreNames);
        if (!names.length) {
          db.close();
          resolve("");
          return;
        }
        const tx = db.transaction(names, "readonly");
        const rows: unknown[] = [];
        for (const name of names) {
          const request = tx.objectStore(name).getAll();
          request.onsuccess = () => rows.push(...(request.result as unknown[]));
        }
        tx.oncomplete = () => {
          db.close();
          resolve(JSON.stringify(rows));
        };
        tx.onerror = () => {
          db.close();
          reject(new Error(`IndexedDB shopman-pos-offline não leu: ${tx.error}`));
        };
      };
    });
    return `${local}\n${idb}`;
  });
}

async function nothingSignedOnDevice(page: Page, step: string) {
  const stored = await deviceStorage(page);
  expect(stored, `${step}: o carimbo do gerente ficou no dispositivo`).not.toContain("manager_approval");
  expect(stored, `${step}: um PIN ficou no dispositivo`).not.toContain('"pin"');
  // O valor do PIN, sob qualquer chave: o texto "1234" entre aspas.
  expect(stored, `${step}: o PIN da Gerente ficou no dispositivo`).not.toContain(JSON.stringify(cast.manager.pin));
}

/** O que se vende: feito na hora, sem saldo a esgotar. A jornada roda de novo no mesmo
 *  banco, e as que vêm depois dela (J7, crachá) tocam no primeiro tile que vende. */
const PRODUCT = process.env.PDV_LIVE_J3_PRODUCT || "Cappuccino";

/** Quatro cappuccinos (R$ 48 no seed), acima de R$ 30, e o Pagamento aberto. */
async function saleAboveThirty(page: Page) {
  await page.getByRole("button", { name: /Próxima livre/ }).first().click();
  await settled(page);
  const search = page.getByPlaceholder(/Buscar produto/).locator("visible=true").first();
  await search.click();
  await search.pressSequentially(PRODUCT);
  const tile = page.locator("button[data-pos-product]").filter({ hasText: PRODUCT }).locator("visible=true").first();
  for (let round = 0; round < 4; round += 1) await tile.click({ timeout: 30_000 });
  const sheet = page.getByRole("button", { name: "Ver a comanda" }).locator("visible=true").first();
  if (await sheet.isVisible().catch(() => false)) await sheet.click();
  await page.getByRole("button", { name: /^Pagamento|^Outras formas|^Cobrar/ }).locator("visible=true").first().click();
}

async function setsFixedDiscount(page: Page, reais: string) {
  await page.getByRole("button", { name: /^Desconto/ }).locator("visible=true").first().click();
  const discount = page.getByRole("dialog", { name: "Desconto" });
  await expect(discount).toBeVisible({ timeout: 30_000 });
  await discount.getByRole("button", { name: "Valor fixo", exact: true }).click();
  const value = discount.getByPlaceholder("0");
  await value.click();
  await value.press("ControlOrMeta+a");
  await value.press("Backspace");
  await value.pressSequentially(reais);
  const reason = discount.getByRole("button", { name: "Cortesia", exact: true });
  if (await reason.isVisible().catch(() => false)) await reason.click();
  await discount.getByRole("button", { name: "Voltar ao pagamento" }).click();
  await expect(discount).toBeHidden({ timeout: 30_000 });
}

/** A Gerente escolhida da lista "Quem autoriza?" assina com o próprio PIN. */
async function managerSigns(page: Page) {
  const dialog = page.getByRole("dialog", { name: "Autorizar a venda" });
  await expect(dialog.getByText("Quem autoriza?")).toBeVisible({ timeout: 30_000 });
  await dialog.getByRole("button", { name: new RegExp(cast.manager.name) }).first().click();
  for (const digit of cast.manager.pin) {
    await dialog.getByRole("button", { name: digit, exact: true }).click();
  }
  const confirm = dialog.getByRole("button", { name: /^Confirmar|^Autorizar/ }).first();
  if (await confirm.isVisible({ timeout: 2000 }).catch(() => false)) await confirm.click();
}

test.describe.configure({ mode: "serial" });

for (const device of ["phone", "counter"] as const) {
  test.describe(`J3 Desconto com gerente · ${device === "phone" ? "375 px" : "1366 px"}`, () => {
    test.use({ device });

    test("R$ 6 assinado não vale para R$ 30: o gerente assina de novo e a venda fecha", async (
      { cashierAtCounter: page },
      testInfo,
    ) => {
      test.setTimeout(10 * 60_000);
      // Cada fechamento que SAI do navegador conta, com ou sem resposta; a resposta, quando
      // chega, fica junto dele.
      const closes: Array<{ status: number | null }> = [];
      page.on("request", (request) => {
        if (request.method() !== "POST" || !request.url().includes("/sale/close/")) return;
        const sent = { status: null as number | null };
        closes.push(sent);
        void request.response().then((response) => { sent.status = response?.status() ?? null; }, () => {});
      });
      const ask = page.getByRole("button", { name: /^Pedir autorização/ }).and(page.locator(":enabled")).locator("visible=true").first();
      const needsManager = page.getByText("Esta venda precisa de um gerente.").locator("visible=true").first();
      const dialog = page.getByRole("dialog", { name: "Autorizar a venda" });
      const machine = page.getByRole("dialog", { name: "Cobre na maquininha" });

      // 1 · Venda acima de R$ 30, Crédito, R$ 6 de desconto.
      await saleAboveThirty(page);
      await page.locator("[data-payment-method]").filter({ hasText: /Crédito/ }).and(page.locator(":enabled")).locator("visible=true").first().click();
      await setsFixedDiscount(page, SIGNED_LOW);
      await expect(ask).toBeVisible({ timeout: 60_000 });
      await expect(needsManager).toBeVisible();
      await capture(page, testInfo, "pede-gerente-6");
      await nothingSignedOnDevice(page, "antes da assinatura");

      // 2 · O diálogo diz R$ 6,00; a Joyce assina; a maquininha abre.
      await ask.click();
      await expect(dialog).toBeVisible({ timeout: 30_000 });
      await expect(dialog).toContainText("R$ 6,00");
      await capture(page, testInfo, "dialogo-6");
      await managerSigns(page);
      await expect(dialog).toBeHidden({ timeout: 60_000 });
      await expect(machine).toBeVisible({ timeout: 30_000 });
      await capture(page, testInfo, "maquininha-6");
      await nothingSignedOnDevice(page, "assinado R$ 6");

      // 3 · Voltar, e o desconto vira R$ 30.
      await machine.getByRole("button", { name: "Voltar", exact: true }).click();
      await expect(machine).toBeHidden({ timeout: 30_000 });
      await setsFixedDiscount(page, SIGNED_HIGH);

      // 4 · A assinatura dos R$ 6 não cobre os R$ 30.
      await expect(needsManager).toBeVisible({ timeout: 60_000 });
      await expect(ask).toBeVisible({ timeout: 60_000 });
      await capture(page, testInfo, "pede-gerente-30");
      await ask.click();
      await expect(dialog).toBeVisible({ timeout: 30_000 });
      await expect(dialog).toContainText("R$ 30,00");
      await capture(page, testInfo, "dialogo-30");

      // 5 · Fechar o diálogo sem assinar não fecha a venda.
      await page.keyboard.press("Escape");
      await expect(dialog).toBeHidden({ timeout: 30_000 });
      await expect(machine).toBeHidden();
      await page.waitForTimeout(1500);
      expect(closes, "fechar o diálogo sem assinar mandou a venda").toHaveLength(0);
      await nothingSignedOnDevice(page, "R$ 30 sem assinatura");

      // 6 · A Joyce assina os R$ 30, a maquininha confirma, a venda fecha.
      await ask.click();
      await expect(dialog).toBeVisible({ timeout: 30_000 });
      await expect(dialog).toContainText("R$ 30,00");
      await managerSigns(page);
      await expect(dialog).toBeHidden({ timeout: 60_000 });
      await expect(machine).toBeVisible({ timeout: 30_000 });
      await machine.getByRole("button", { name: "OK, cobrei na maquininha" }).click();
      await expect(page.getByRole("button", { name: /Nova venda/ }).locator("visible=true").first()).toBeVisible({ timeout: 60_000 });
      await capture(page, testInfo, "venda-fechada");
      // Um fechamento só saiu, e o servidor o aceitou.
      await expect.poll(() => closes.map((close) => close.status), { timeout: 30_000 }).toEqual([200]);
      await nothingSignedOnDevice(page, "venda fechada");
    });
  });
}
