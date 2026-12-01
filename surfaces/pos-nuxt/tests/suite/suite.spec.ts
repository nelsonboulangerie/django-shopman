import { expect, test, type Page } from "@playwright/test";

// Protótipo da instalação única (ADR-052, DEV-2026-110), por emulação. Cada teste é um
// ensaio da seção 5 do relatório de 30/11/2026, até onde a bancada alcança. O que só o
// dispositivo físico prova (instalar pelo ícone, Safari do iPhone, troca real de
// operador contra o Django) está no roteiro do ensaio físico (#3797).
const port = Number(process.env.SUITE_PORT || 3310);
const saleMockPort = Number(process.env.SUITE_MOCK_PORT || 8810) + 2;

async function closesSeen(): Promise<Array<Record<string, unknown>>> {
  const answer = await fetch(`http://127.0.0.1:${saleMockPort}/__mock/closes`);
  return ((await answer.json()) as { closes: Array<Record<string, unknown>> }).closes;
}

// Pelo navegador, não pelo Node: só o Chromium resolve `*.localhost` sozinho.
async function inPage(page: Page, url: string) {
  return page.evaluate(async (target) => {
    const answer = await fetch(target, { credentials: "same-origin" });
    return { ok: answer.ok, status: answer.status, type: answer.headers.get("content-type") || "", text: await answer.text() };
  }, url);
}

async function manifestOf(page: Page, path: string) {
  const answer = await inPage(page, path);
  expect(answer.ok, `${path} responde`).toBe(true);
  return JSON.parse(answer.text) as Record<string, unknown> & { icons: Array<{ src: string; sizes: string; purpose: string }> };
}

test.describe("Nelson · Shopman: Central e PDV numa origem", () => {
  test("a raiz abre a Central; /pdv sem barra chega ao PDV", async ({ page }) => {
    await page.goto("/");
    await expect(page).toHaveURL(/\/central\/$/);
    await expect(page.getByText("PDV", { exact: true }).first()).toBeVisible();
    await page.goto("/pdv");
    await expect(page).toHaveURL(/\/pdv\/$/);
  });

  test("um manifesto só: Central e PDV servem o mesmo app instalado, com o ✦", async ({ page }) => {
    await page.goto("/central/");
    const hub = await manifestOf(page, "/central/manifest.webmanifest");
    const pos = await manifestOf(page, "/pdv/manifest.webmanifest");
    for (const manifest of [hub, pos]) {
      expect(manifest).toMatchObject({ id: "/", scope: "/", start_url: "/?source=pwa", theme_color: "#34373B" });
      expect(String(manifest.name)).toMatch(/Shopman$/);
      expect(manifest.short_name).toBe(manifest.name);
    }
    expect(pos).toEqual(hub);
    // Ícones relativos ao manifesto: cada app serve a cópia sob o próprio caminho.
    for (const [base, manifest] of [["/central/", hub], ["/pdv/", pos]] as const) {
      for (const icon of manifest.icons) {
        const answer = await inPage(page, new URL(icon.src, `http://sistema.localhost:${port}${base}`).toString());
        expect(answer.ok, `${base}${icon.src}`).toBe(true);
        expect(answer.type).toContain("image/png");
      }
    }
  });

  test("cada app resolve os próprios recursos: favicon do PDV, ícone do iPhone da suíte", async ({ page }) => {
    await page.goto("/pdv/");
    const favicon = await page.locator('link[rel="icon"][type="image/svg+xml"]').getAttribute("href");
    expect(favicon).toMatch(/^\/pdv\/favicon\.svg\?v=2$/);
    expect((await inPage(page, favicon!)).text).toContain("#A95032");
    await expect(page.locator('link[rel="manifest"]')).toHaveAttribute("href", "/pdv/manifest.webmanifest");
    await expect(page.locator('link[rel="apple-touch-icon"]')).toHaveAttribute("href", "/pdv/suite/apple-touch-icon-180x180.png?v=1");
    await page.goto("/central/");
    expect(await page.locator('link[rel="icon"][type="image/svg+xml"]').getAttribute("href")).toBe("/central/favicon.svg?v=2");
  });

  test("service workers: um por app, no escopo do próprio caminho, nenhum na raiz", async ({ page }) => {
    await page.goto("/central/");
    await page.waitForFunction(async () => (await navigator.serviceWorker.getRegistrations()).length >= 1, null, { timeout: 15_000 });
    await page.goto("/pdv/");
    await page.waitForFunction(async () => (await navigator.serviceWorker.getRegistrations()).length >= 2, null, { timeout: 15_000 });
    const scopes = await page.evaluate(async () =>
      (await navigator.serviceWorker.getRegistrations()).map((registration) => new URL(registration.scope).pathname).sort());
    expect(scopes).toEqual(["/central/", "/pdv/"]);
  });

  test("a Central lança o PDV na mesma janela e a mesma origem guarda os cookies", async ({ page, context }) => {
    await page.goto("/central/");
    // O Django diz o subdomínio (`http://pdv.localhost`); dentro da suíte o tile leva ao
    // caminho do PDV no MESMO hostname. Antes, o dono saía da suíte por aqui (01/12/2026).
    const tile = page.locator("a[data-hub-app-link]").first();
    await expect(tile).toHaveAttribute("href", `//sistema.localhost:${port}/pdv/`);
    await expect(tile).toBeVisible();
    const pages = context.pages().length;
    await tile.click();
    await expect(page).toHaveURL(`http://sistema.localhost:${port}/pdv/`);
    expect(context.pages().length).toBe(pages);
    // O cookie do operador gravado na Central (caminho `/`) é o mesmo que o PDV recebe.
    const cookies = await context.cookies(`http://sistema.localhost:${port}/pdv/`);
    expect(cookies.filter((cookie) => cookie.name.startsWith("shopman_operator_") && cookie.path === "/").length).toBeGreaterThan(0);
  });

  test("voltar à Central pelo PDV fica na suíte: nenhum link para o subdomínio da Central", async ({ page, context }) => {
    // O caminho do dono no ar: no PDV, o selo abre o trocador, e dali a Central. Antes,
    // esse link era `central.boulangerie.com.br`, e o telefone propunha "Nelson · Central".
    await context.addCookies([{ name: "pos_e2e", value: "offline-sale", url: `http://sistema.localhost:${port}/` }]);
    await page.goto("/pdv/");
    // Computador: o selo do rail; telefone: o selo compacto do topo. Os dois abrem o trocador.
    await page.locator('[aria-haspopup="dialog"][aria-label*="trocar de seção ou de app"], [data-compact-seal]').filter({ visible: true }).first().click();
    const back = page.locator('[data-switcher-app="hub"]');
    await expect(back).toHaveAttribute("href", `//sistema.localhost:${port}/central/`);
    await expect(page.locator('a[href*="central.localhost"]')).toHaveCount(0);
    await back.click();
    await expect(page).toHaveURL(`http://sistema.localhost:${port}/central/`);
    await expect(page.locator('link[rel="manifest"]')).toHaveAttribute("href", "/central/manifest.webmanifest");
    expect((await manifestOf(page, "/central/manifest.webmanifest")).id).toBe("/");
  });

  test("subdomínio antigo segue igual: o PDV de hoje, na raiz, com o manifesto e os links dele", async ({ page }) => {
    await page.goto(`http://pdv.localhost:${port}/`);
    await expect(page.locator('link[rel="manifest"]')).toHaveAttribute("href", "/manifest.webmanifest");
    const manifest = await manifestOf(page, `http://pdv.localhost:${port}/manifest.webmanifest`);
    expect(String(manifest.name)).toMatch(/PDV$/);
    const favicon = await inPage(page, `http://pdv.localhost:${port}/favicon.svg?v=2`);
    expect(favicon.ok).toBe(true);
    expect(favicon.text).toContain("#A95032");
    // Fora da suíte, a volta à Central é o subdomínio de sempre.
    await expect(page.locator(`a[href="//sistema.localhost:${port}/central/"]`)).toHaveCount(0);
  });

  test("venda com a Central no meio e a rede caindo: fecha guardada e envia uma vez na volta", async ({ page, context }, info) => {
    // O roteiro de toques da venda é o do balcão (desktop), o mesmo do `offline-sale.spec`;
    // no telefone o pagamento abre por outro caminho e o ensaio físico cobre (#3797).
    test.skip(info.project.name !== "chromium-desktop", "roteiro de toques do balcão");
    const before = (await closesSeen()).length;
    await context.addCookies([{ name: "pos_e2e", value: "offline-sale", url: `http://sistema.localhost:${port}/` }]);
    await page.goto("/pdv/");
    await page.getByText("#15", { exact: true }).last().click();
    await page.getByRole("button", { name: /Croissant R\$ 11,50/ }).first().click();
    await expect(page.getByRole("button", { name: /Pagamento/ })).toBeEnabled();

    // Visita a Central e volta ao PDV, como o operador faria pelo seletor de apps.
    await page.goto("/central/");
    await page.goBack();
    await expect(page).toHaveURL(/\/pdv\//);
    await page.getByText("#15", { exact: true }).last().click();
    await expect(page.getByRole("button", { name: /Pagamento/ })).toBeEnabled();

    await context.setOffline(true);
    await expect(page.getByText("O balcão continua vendendo.", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: /Pagamento/ }).click();
    await page.locator('[data-payment-method="cash"]').click();
    await page.getByRole("button", { name: "Validar" }).click();
    await expect(page.locator("[data-sale-result-offline]")).toBeVisible();
    await page.locator("[data-sale-result-offline]").click();
    await expect(page.getByText("1 venda esperando envio.", { exact: true })).toBeVisible();
    expect((await closesSeen()).length).toBe(before);

    await context.setOffline(false);
    await expect(page.getByText(/Venda guardada enviada: pedido NB-\d+\./)).toBeVisible({ timeout: 20_000 });
    const closes = await closesSeen();
    expect(closes.length).toBe(before + 1);
    expect(String(closes.at(-1)!.client_request_id)).toMatch(/^pos:/);
  });

  test("inventário do armazenamento compartilhado (informativo, para o ADR-052 §3)", async ({ page }, info) => {
    await page.goto("/central/");
    await page.goto("/pdv/");
    const storage = await page.evaluate(async () => ({
      local: Object.keys(localStorage).sort(),
      session: Object.keys(sessionStorage).sort(),
      idb: "databases" in indexedDB ? (await indexedDB.databases()).map((db) => db.name).sort() : [],
      caches: (await caches.keys()).sort(),
    }));
    await info.attach("armazenamento.json", { body: JSON.stringify(storage, null, 2), contentType: "application/json" });
    console.log(`[suite-storage:${info.project.name}] ${JSON.stringify(storage)}`);
  });
});
