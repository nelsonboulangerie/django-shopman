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

test.describe("Nelson · Shopman: a tela inicial e o PDV numa origem", () => {
  test("a raiz é a tela inicial, sem redirecionamento; /pdv sem barra chega ao PDV", async ({ page }) => {
    await page.goto("/");
    await expect(page).toHaveURL(`http://sistema.localhost:${port}/`);
    await expect(page.getByText("PDV", { exact: true }).first()).toBeVisible();
    await page.goto("/pdv");
    await expect(page).toHaveURL(/\/pdv\/$/);
  });

  test("um manifesto só: a tela inicial e o PDV servem o mesmo app instalado, com o ✦", async ({ page }) => {
    await page.goto("/");
    const hub = await manifestOf(page, "/manifest.webmanifest");
    const pos = await manifestOf(page, "/pdv/manifest.webmanifest");
    for (const manifest of [hub, pos]) {
      expect(manifest).toMatchObject({ id: "/", scope: "/", start_url: "/?source=pwa", theme_color: "#34373B" });
      expect(String(manifest.name)).toMatch(/Shopman$/);
      expect(manifest.short_name).toBe(manifest.name);
    }
    // Os atalhos são só da tela inicial: é o manifesto dela que o navegador relê.
    expect({ ...pos, shortcuts: undefined }).toEqual({ ...hub, shortcuts: undefined });
    expect(pos.shortcuts).toEqual([]);
    // Ícones relativos ao manifesto: cada app serve a cópia sob o próprio caminho.
    for (const [base, manifest] of [["/", hub], ["/pdv/", pos]] as const) {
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
    await page.goto("/");
    const home = await page.locator('link[rel="icon"][type="image/svg+xml"]').getAttribute("href");
    expect(home).toBe("/favicon.svg?v=2");
    expect((await inPage(page, home!)).text).toContain("#34373B");
  });

  test("service workers: um por app, no escopo do próprio caminho; o da tela inicial na raiz", async ({ page }) => {
    await page.goto("/");
    await expect.poll(() => page.evaluate(async () => (await navigator.serviceWorker.getRegistrations()).length), { timeout: 15_000 }).toBeGreaterThanOrEqual(1);
    await page.goto("/pdv/");
    await expect.poll(() => page.evaluate(async () => (await navigator.serviceWorker.getRegistrations()).length), { timeout: 15_000 }).toBeGreaterThanOrEqual(2);
    const scopes = await page.evaluate(async () =>
      (await navigator.serviceWorker.getRegistrations()).map((registration) => new URL(registration.scope).pathname).sort());
    // O escopo mais longo vence: no /pdv/ quem responde é o service worker do PDV.
    expect(scopes).toEqual(["/", "/pdv/"]);
  });

  test("a tela inicial, ao ativar, não apaga o precache do PDV (escopo da raiz contém o /pdv/)", async ({ page }) => {
    // Ordem do ar: o PDV já guardou a tela sem conexão, e a tela inicial (escopo `/`)
    // instala ou atualiza depois. A limpeza do workbox apagaria o precache de `…/pdv/`.
    const pdvCache = `workbox-precache-v2-http://sistema.localhost:${port}/pdv/`;
    // `active` aparece já em "activating"; a limpeza roda no `activate` e acaba antes de
    // "activated". (Poll pelo `evaluate`: o `waitForFunction` com função async recebe uma
    // Promise, que é verdadeira, e não espera nada.)
    const activated = (path: string) => expect.poll(() => page.evaluate(async (scopePath) => {
      const registration = (await navigator.serviceWorker.getRegistrations()).find((r) => new URL(r.scope).pathname === scopePath);
      return registration?.active?.state || null;
    }, path), { timeout: 15_000 }).toBe("activated");
    await page.goto("/pdv/");
    await activated("/pdv/");
    await expect.poll(() => page.evaluate(() => caches.keys()), { timeout: 10_000 }).toContain(pdvCache);
    await page.goto("/");
    await activated("/");
    expect(await page.evaluate(() => caches.keys())).toContain(pdvCache);
  });

  test("a tela inicial lança o PDV na mesma janela e a mesma origem guarda os cookies", async ({ page, context }) => {
    await page.goto("/");
    // O Django diz o caminho do PDV no MESMO hostname (o spec da virada). Antes, com os
    // subdomínios, o dono saía da suíte por aqui (01/12/2026).
    const tile = page.locator("a[data-hub-app-link]").first();
    await expect(tile).toHaveAttribute("href", `http://sistema.localhost:${port}/pdv/`);
    await expect(tile).toBeVisible();
    const pages = context.pages().length;
    await tile.click();
    await expect(page).toHaveURL(`http://sistema.localhost:${port}/pdv/`);
    expect(context.pages().length).toBe(pages);
    // O cookie do operador gravado na tela inicial (caminho `/`) é o mesmo que o PDV recebe.
    const cookies = await context.cookies(`http://sistema.localhost:${port}/pdv/`);
    expect(cookies.filter((cookie) => cookie.name.startsWith("shopman_operator_") && cookie.path === "/").length).toBeGreaterThan(0);
  });

  test("voltar à tela inicial pelo PDV fica na suíte", async ({ page, context }) => {
    // O caminho do dono no ar: no PDV, o selo abre o trocador, e dali o Shopman (a tela
    // inicial). Antes, com os subdomínios, esse link era `central.`.
    await context.addCookies([{ name: "pos_e2e", value: "offline-sale", url: `http://sistema.localhost:${port}/` }]);
    await page.goto("/pdv/");
    // Computador: o selo do rail; telefone: o selo compacto do topo. Os dois abrem o trocador.
    await page.locator('[aria-haspopup="dialog"][aria-label*="trocar de seção ou de app"], [data-compact-seal]').filter({ visible: true }).first().click();
    // A tela inicial não é um app entre os outros: não está em "Outros apps".
    await expect(page.locator('[data-switcher-app="hub"]')).toHaveCount(0);
    const back = page.locator("[data-switcher-home]");
    await expect(back).toHaveAttribute("href", `http://sistema.localhost:${port}/`);
    await back.click();
    await expect(page).toHaveURL(`http://sistema.localhost:${port}/`);
    await expect(page.locator('link[rel="manifest"]')).toHaveAttribute("href", "/manifest.webmanifest");
    expect((await manifestOf(page, "/manifest.webmanifest")).id).toBe("/");
  });

  test("venda com a tela inicial no meio e a rede caindo: fecha guardada e envia uma vez na volta", async ({ page, context }, info) => {
    // O roteiro de toques da venda é o do balcão (desktop), o mesmo do `offline-sale.spec`;
    // no telefone o pagamento abre por outro caminho e o ensaio físico cobre (#3797).
    test.skip(info.project.name !== "chromium-desktop", "roteiro de toques do balcão");
    const before = (await closesSeen()).length;
    await context.addCookies([{ name: "pos_e2e", value: "offline-sale", url: `http://sistema.localhost:${port}/` }]);
    await page.goto("/pdv/");
    await page.getByText("#15", { exact: true }).last().click();
    await page.getByRole("button", { name: /Croissant R\$ 11,50/ }).first().click();
    await expect(page.getByRole("button", { name: /Pagamento/ })).toBeEnabled();

    // Visita a tela inicial e volta ao PDV, como o operador faria pelo seletor de apps.
    await page.goto("/");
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
    await page.goto("/");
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
