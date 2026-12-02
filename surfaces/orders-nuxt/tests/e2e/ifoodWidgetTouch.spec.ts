import { test, expect, devices } from "@playwright/test";

// O Gestor no iPhone "trava no todo" (dono, 02/12/2026), e só o Gestor carrega o widget do
// iFood. O `widget.js` (lido em 02/12) põe uma camada fixa de tela cheia com um iframe de
// tela cheia por baixo; só as regiões `.click-rect` pegam o toque, e a de `mouseenter`
// liga `pointer-events: all` no iframe, que só desliga no `mouseleave`. No toque o
// `mouseleave` não vem: o iframe fica por cima da lista. Aqui o script é uma cópia fiel
// dessa fiação (o real exige o Portal do Parceiro), e a trava mede o alvo do dedo.
// Chromium emulando o celular: a CI não instala o WebKit. O que se mede é o alvo do dedo.
test.use({ viewport: { width: 375, height: 812 }, hasTouch: true, isMobile: true, userAgent: devices["iPhone 13"].userAgent });

const WIDGET_STUB = `
window.iFoodWidget = {
  ready: Promise.resolve(),
  show() {}, hide() {},
  async init() {
    const style = document.createElement("style");
    style.textContent = ".click-rect{position:fixed;pointer-events:all}"
      + ".embeddables-focus-wrapper{position:fixed;top:0;left:0;width:100vw;height:100vh;pointer-events:none;z-index:2147483641}"
      + ".embeddables-focus-wrapper iframe{position:fixed;top:0;left:0;width:100%;height:100vh;pointer-events:none}"
      + ".embeddables-focus-wrapper.with-fallback{pointer-events:initial}"
      + ".embeddables-focus-wrapper.with-fallback iframe{position:initial;width:100%;height:100%;pointer-events:initial}";
    document.head.appendChild(style);
    const wrapper = document.createElement("div");
    wrapper.className = "embeddables-focus-wrapper";
    const frame = document.createElement("iframe");
    frame.className = "embeddables-iframe";
    wrapper.appendChild(frame);
    const rect = document.createElement("div");
    rect.className = "click-rect";
    rect.style.cssText = "width:56px;height:56px;top:300px;left:300px";
    rect.addEventListener("mouseenter", () => { wrapper.classList.add("focused"); frame.style.pointerEvents = "all"; });
    wrapper.appendChild(rect);
    document.body.appendChild(wrapper);
  },
};`;

async function stubWidget(page: import("@playwright/test").Page) {
  await page.route("**/api/v1/backstage/ifood/widget/**", (route) =>
    route.fulfill({ json: { widget_id: "w-test", merchant_ids: ["m-1"], has_order_in_progress: true } }),
  );
  await page.route("https://widgets.ifood.com.br/widget.js", (route) =>
    route.fulfill({ contentType: "application/javascript", body: WIDGET_STUB }),
  );
}

test("celular: o modo with-fallback do widget (iframe sempre interativo) não cobre a lista", async ({ page }) => {
  await stubWidget(page);
  await page.goto("/");
  const layer = page.locator(".embeddables-focus-wrapper");
  await expect(layer).toHaveCount(1, { timeout: 15_000 });
  // O que o `widget.js` faz quando o iframe não responde "v2": `setFallbackEnabled(true)`.
  await layer.evaluate((el) => el.classList.add("with-fallback"));
  const coverer = () => page.evaluate(() => document.elementFromPoint(120, 400)?.tagName ?? "");
  expect(await coverer(), "no modo fallback o iframe pega o toque").toBe("IFRAME");
  await expect.poll(coverer, { timeout: 8_000 }).not.toBe("IFRAME");
  await expect(layer).not.toHaveClass(/with-fallback/);
});

test("celular: o toque no botão do iFood não deixa o iframe de tela cheia por cima da lista", async ({ page }) => {
  await page.route("**/api/v1/backstage/ifood/widget/**", (route) =>
    route.fulfill({ json: { widget_id: "w-test", merchant_ids: ["m-1"], has_order_in_progress: true } }),
  );
  await page.route("https://widgets.ifood.com.br/widget.js", (route) =>
    route.fulfill({ contentType: "application/javascript", body: WIDGET_STUB }),
  );
  await page.goto("/");
  const layer = page.locator(".embeddables-focus-wrapper");
  await expect(layer).toHaveCount(1, { timeout: 15_000 });

  // O que o iOS faz num toque no botão: dispara o `mouseenter` da região, e só ele.
  await page.locator(".click-rect").dispatchEvent("mouseenter");
  await expect(layer).toHaveClass(/focused/);
  const coverer = () =>
    page.evaluate(() => document.elementFromPoint(120, 400)?.tagName ?? "");
  expect(await coverer(), "recém-tocado: o iframe pega o toque").toBe("IFRAME");

  // Sem conversa aberta, o Gestor solta o foco e a lista volta a receber o dedo.
  await expect.poll(coverer, { timeout: 8_000 }).not.toBe("IFRAME");
  await expect(layer).not.toHaveClass(/focused/);
});
