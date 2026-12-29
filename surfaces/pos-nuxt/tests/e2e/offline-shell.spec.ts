import { expect, test, type Page } from "@playwright/test";

// A VENDA ABRE SEM CONEXÃO (WP-PDV-SEM-CONEXAO §8). Antes, recarregar o PDV com a rede
// caída abria o `offline.html` e a venda parava, embora a fila em IndexedDB estivesse
// de pé. Agora a navegação da venda (`/`) vai à rede primeiro e, sem rede, abre o
// último HTML que a rede devolveu a este dispositivo (`offlineShellPaths` do kit).
// Ponta a ponta contra o build de produção (o service worker só existe nele) e o mock
// do balcão (cookie `pos_e2e=offline-sale`, ver `mockBackend.mjs`).
const saleMockPort = Number(process.env.POS_E2E_MOCK_PORT || 8798) + 1;
const SHOTS = process.env.POS_OFFLINE_SHOTS || "";

async function closesSeen(): Promise<Array<Record<string, unknown>>> {
  const answer = await fetch(`http://127.0.0.1:${saleMockPort}/__mock/closes`);
  return ((await answer.json()) as { closes: Array<Record<string, unknown>> }).closes;
}

/** O que o casco guardou: os caminhos no cache de runtime do PDV. */
async function shellPaths(page: Page): Promise<string[]> {
  return page.evaluate(async () => {
    const cache = await caches.open("pos-shell");
    return (await cache.keys()).map((request) => new URL(request.url).pathname);
  });
}

/**
 * A fila de vendas sem conexão como está no IndexedDB do dispositivo
 * (`utils/offlineSaleStore`). Só lê: abrir sem versão um banco que ainda não
 * existe o criaria vazio, sem a tabela, e o app não a criaria mais.
 */
async function queuedSales(page: Page): Promise<Array<{ id: string; totalQ: number }>> {
  return page.evaluate(async () => {
    const known = await indexedDB.databases();
    if (!known.some((db) => db.name === "shopman-pos-offline")) return [];
    const db = await new Promise<IDBDatabase>((resolve, reject) => {
      const open = indexedDB.open("shopman-pos-offline");
      open.onsuccess = () => resolve(open.result);
      open.onerror = () => reject(open.error);
    });
    try {
      if (!db.objectStoreNames.contains("sales")) return [];
      const rows = await new Promise<Array<{ id: string; totalQ: number }>>((resolve, reject) => {
        const read = db.transaction("sales", "readonly").objectStore("sales").getAll();
        read.onsuccess = () => resolve(read.result);
        read.onerror = () => reject(read.error);
      });
      return rows.map((row) => ({ id: row.id, totalQ: row.totalQ }));
    } finally {
      db.close();
    }
  });
}

/** O rascunho da comanda local no dispositivo (`utils/tabDraft`): SKU e quantidade por linha. */
async function draftLines(page: Page): Promise<Array<[string, number]> | null> {
  return page.evaluate(() => {
    // Um rascunho por pessoa: a chave termina no operador.
    const slot = Object.keys(localStorage).find((name) => name.startsWith("shopman:pos:unsaved-tab:"));
    const raw = slot && localStorage.getItem(slot);
    if (!raw) return null;
    const draft = JSON.parse(raw) as { fields: { items: Array<{ sku: string; qty: number }> } };
    return draft.fields.items.map((item) => [item.sku, Number(item.qty)] as [string, number]);
  });
}

/** Instala o service worker e deixa a venda guardada no casco, com a rede de pé. */
async function primeShell(page: Page) {
  await page.goto("/");
  await page.evaluate(async () => { await navigator.serviceWorker.ready; });
  // O worker não toma a aba que o instalou (`clientsClaim: false`): a navegação
  // seguinte já passa por ele, e é ela que guarda o casco.
  await page.reload();
  await expect.poll(() => page.evaluate(() => Boolean(navigator.serviceWorker.controller))).toBe(true);
  await expect.poll(() => shellPaths(page)).toEqual(["/"]);
}

test.describe("PDV — a venda abre sem conexão", () => {
  test.beforeEach(async ({ context, baseURL }) => {
    await context.addCookies([{ name: "pos_e2e", value: "offline-sale", url: baseURL! }]);
  });

  test("recarregar com a rede caída abre a venda do dispositivo, e a venda guardada sobe na volta", async ({ page, context }) => {
    const before = (await closesSeen()).length;
    await primeShell(page);

    await context.setOffline(true);
    await page.reload();

    // A tela de venda, não o aviso de queda.
    await expect(page.locator("[data-pos-sale-screen]")).toBeVisible();
    await expect(page.getByText("O caixa ficou sem conexão")).toHaveCount(0);
    await expect(page.locator("[data-operator-offline-band]")).toContainText("Sem conexão");
    await expect(page.getByText("O balcão continua vendendo.", { exact: true })).toBeVisible();
    if (SHOTS) await page.screenshot({ path: `${SHOTS}/pdvoff-reload-${page.viewportSize()?.width}.png` });

    // A comanda livre abre só na tela (§3.4) e a venda em dinheiro vai para a fila.
    await page.getByText("#15", { exact: true }).last().click();
    await page.getByRole("button", { name: /Croissant R\$ 11,50/ }).first().click();
    await page.getByRole("button", { name: /Pagamento/ }).click();
    await expect(page.getByText(/^Total pelos preços das \d{1,2}h(\d\d)?/)).toBeVisible();
    await page.locator('[data-payment-method="cash"]').click();
    await page.getByRole("button", { name: "Validar" }).click();
    await expect(page.locator("[data-sale-result-offline]")).toBeVisible();
    await expect(page.getByText("1 venda esperando envio.", { exact: true })).toBeVisible();
    expect((await closesSeen()).length).toBe(before);

    await context.setOffline(false);
    await expect(page.getByText(/Venda guardada enviada: pedido NB-\d+\./)).toBeVisible({ timeout: 15_000 });
    const closes = await closesSeen();
    expect(closes.length).toBe(before + 1);
    expect(closes.at(-1)!.offline_captured_at).toBeTruthy();
    expect(closes.at(-1)!.expected_total_q).toBe(1150);
  });

  test("a venda guardada antes do reload continua na fila depois de abrir sem rede", async ({ page, context }) => {
    const before = (await closesSeen()).length;
    await primeShell(page);

    await context.setOffline(true);
    await page.getByText("#16", { exact: true }).last().click();
    await page.getByRole("button", { name: /Croissant R\$ 11,50/ }).first().click();
    await page.getByRole("button", { name: /Pagamento/ }).click();
    await page.locator('[data-payment-method="cash"]').click();
    await page.getByRole("button", { name: "Validar" }).click();
    await expect(page.locator("[data-sale-result-offline]")).toBeVisible();

    // Recarrega AINDA sem rede: a tela volta e a fila também.
    await page.reload();
    await expect(page.locator("[data-pos-sale-screen]")).toBeVisible();
    await expect(page.getByText("1 venda esperando envio.", { exact: true })).toBeVisible();

    await context.setOffline(false);
    await expect(page.getByText(/Venda guardada enviada: pedido NB-\d+\./)).toBeVisible({ timeout: 15_000 });
    expect((await closesSeen()).length).toBe(before + 1);
  });

  // #5061 (sobra da #3319): a comanda local EM MONTAGEM, ainda sem pagamento, é a
  // única cópia dos itens. Recarregar sem rede devolve a mesma comanda, e o que
  // sai na volta é uma venda só: o rascunho não vira venda sozinho, e a venda
  // validada não volta como rascunho para ser cobrada de novo.
  test("a comanda local em montagem volta ao recarregar sem rede, sem duplicar a fila", async ({ page, context }) => {
    const before = (await closesSeen()).length;
    await primeShell(page);
    expect(await queuedSales(page)).toEqual([]);

    await context.setOffline(true);
    await page.getByText("#17", { exact: true }).last().click();
    await page.getByRole("button", { name: /Croissant R\$ 11,50/ }).first().click();
    await page.getByRole("button", { name: /Croissant R\$ 11,50/ }).first().click();
    await page.getByRole("button", { name: /Pain au chocolat R\$ 12,90/ }).first().click();
    await expect.poll(() => draftLines(page)).toEqual([["CROISSANT", 2], ["PAIN-CHOC", 1]]);

    // Recarrega AINDA sem rede, com a comanda pela metade.
    await page.reload();
    await expect(page.locator("[data-pos-sale-screen]")).toBeVisible();
    await expect(page.getByText("A comanda sem conexão voltou como você deixou.")).toBeVisible();
    await expect(page.getByText("Pain au chocolat", { exact: true }).first()).toBeVisible();
    // Montar comanda não é vender: nada entrou na fila.
    expect(await queuedSales(page)).toEqual([]);

    await page.getByRole("button", { name: /Pagamento/ }).click();
    await page.locator('[data-payment-method="cash"]').click();
    await page.getByRole("button", { name: "Validar" }).click();
    await expect(page.locator("[data-sale-result-offline]")).toBeVisible();
    await expect.poll(() => queuedSales(page)).toHaveLength(1);
    const [queued] = await queuedSales(page);
    expect(queued.totalQ).toBe(3590);

    // Recarrega de novo sem rede: a venda guardada segue uma só, e a comanda já
    // validada não volta para a tela.
    await page.reload();
    await expect(page.locator("[data-pos-sale-screen]")).toBeVisible();
    await expect(page.getByText("1 venda esperando envio.", { exact: true })).toBeVisible();
    await expect(page.getByText("A comanda sem conexão voltou como você deixou.")).toHaveCount(0);
    expect(await draftLines(page)).toBeNull();
    expect(await queuedSales(page)).toEqual([queued]);
    expect((await closesSeen()).length).toBe(before);

    await context.setOffline(false);
    await expect(page.getByText(/Venda guardada enviada: pedido NB-\d+\./)).toBeVisible({ timeout: 15_000 });
    await expect.poll(() => queuedSales(page)).toEqual([]);
    const closes = await closesSeen();
    expect(closes.length).toBe(before + 1);
    const sent = closes.at(-1)!;
    expect(sent.client_request_id).toBe(queued.id);
    expect(sent.expected_total_q).toBe(3590);
  });

  test("fora da venda, sem rede, segue o aviso de queda", async ({ page, context }) => {
    await primeShell(page);
    await context.setOffline(true);
    await page.goto("/session").catch(() => {});
    await expect(page.getByText("O caixa ficou sem conexão")).toBeVisible();
  });
});
