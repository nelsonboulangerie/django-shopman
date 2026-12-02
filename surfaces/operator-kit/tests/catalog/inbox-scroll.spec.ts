import { expect, test, type Page } from "@playwright/test";

// Trava da rolagem da caixa de Avisos (relato do dono, 01/12/2026, repetido: "ao ler os
// avisos, a tela fica travada, não rola"). A bancada (`catalog/OperatorKitInboxPage.vue`)
// tem 16 avisos, mais do que cabem num celular de 375×812. No celular os Avisos são uma
// gaveta (`NuxtDrawer`, como o painel de filtros); a trava mede no navegador:
//   - a gaveta cabe na tela e o corpo dela passa da altura visível (a bancada transborda);
//   - a roda do mouse e o gesto de toque rolam o corpo da gaveta;
//   - rolar leva ao ÚLTIMO aviso, inteiro à vista dentro da tela;
//   - a página de trás não rola junto.

const ROUTE = "/__operator_kit_catalog/inbox";

test.use({ viewport: { width: 375, height: 812 }, hasTouch: true, isMobile: true });

/** O elemento que de fato rola, a partir do painel de Avisos. */
async function scroller(page: Page) {
  const handle = await page.evaluateHandle(() => {
    let node: HTMLElement | null = document.querySelector("[data-operator-inbox-panel]");
    while (node && node.scrollHeight <= node.clientHeight + 1) node = node.parentElement;
    return node;
  });
  return handle.asElement();
}

test("a lista de Avisos rola até o último no celular (roda e toque)", async ({ page }) => {
  await page.goto(ROUTE);
  await page.locator("[data-operator-inbox-trigger]:visible").first().click();
  await expect(page.locator("[data-operator-inbox-panel]")).toBeVisible();
  const alerts = page.locator("[data-operator-inbox-alert]");
  await expect(alerts).toHaveCount(16);

  const area = (await scroller(page))!;
  expect(area, "algum ancestral do painel precisa rolar").not.toBeNull();
  const metrics = () => area.evaluate((el) => ({ top: el.scrollTop, max: el.scrollHeight - el.clientHeight }));
  const pageTop = () => page.evaluate(() => document.scrollingElement!.scrollTop);
  expect((await metrics()).max).toBeGreaterThan(250);

  // A gaveta sobe animada: mede com ela assentada.
  await expect
    .poll(async () => {
      const moving = (await area.boundingBox())!;
      return moving.y + moving.height;
    })
    .toBeLessThanOrEqual(812 + 0.5);
  const box = (await area.boundingBox())!;
  expect(box.x + box.width).toBeLessThanOrEqual(375 + 0.5);
  const x = box.x + box.width / 2;
  const y = box.y + box.height / 2;

  // Roda do mouse (um pouco só: sobra caminho para o toque provar o dele).
  await page.mouse.move(x, y);
  await page.mouse.wheel(0, 120);
  await expect.poll(async () => (await metrics()).top).toBeGreaterThan(50);

  // Toque: o gesto sintético do CDP não anda no Chromium headless do Linux (a CI), então
  // a prova é o alvo do dedo: o que está sob ele é o conteúdo da lista, dentro de um
  // contêiner que rola na vertical e não proíbe o gesto (`touch-action`).
  const touch = await area.evaluate((el, point) => {
    const target = document.elementFromPoint(point.x, point.y);
    const cs = getComputedStyle(el);
    return { inside: el.contains(target), overflowY: cs.overflowY, touchAction: cs.touchAction };
  }, { x, y });
  expect(touch.inside, "o dedo cai no conteúdo da lista, e não numa camada por cima").toBe(true);
  expect(touch.overflowY).toMatch(/auto|scroll/);
  expect(touch.touchAction).not.toBe("none");

  // Até o fim: o último aviso inteiro à vista, e a página de trás parada.
  for (let i = 0; i < 20; i += 1) await page.mouse.wheel(0, 600);
  await expect.poll(async () => (await metrics()).max - (await metrics()).top).toBeLessThan(2);
  const last = alerts.last();
  await expect(last).toBeInViewport({ ratio: 0.99 });
  const lastBox = (await last.boundingBox())!;
  expect(lastBox.y + lastBox.height).toBeLessThanOrEqual(812 + 0.5);
  expect(await pageTop()).toBe(0);
});
