import { test, expect, devices } from "@playwright/test";

// O Gestor no iPhone (dono, 01/12/2026: "a tela fica travada, não rola"): no navegador do
// iPhone o convite de instalar (três passos) sobe fixo sobre o meio da lista e, com a caixa
// a pegar o toque, o dedo ali não rolava nada. O aviso não bloqueia: o texto deixa o gesto
// passar, e só o botão o recebe.
test.use({ viewport: { width: 375, height: 812 }, hasTouch: true, isMobile: true, userAgent: devices["iPhone 13"].userAgent });

test("celular: com o convite de instalar na tela, a lista rola sob o dedo e o botão responde", async ({ page }) => {
  await page.goto("/");
  const invite = page.locator("[data-operator-pwa-install]");
  await expect(invite).toBeVisible();

  // A lista do Painel: o único ancestral que rola e tem mais para baixo.
  const scroller = await page.evaluateHandle(
    () => Array.from(document.querySelectorAll<HTMLElement>("main *, section")).find(
      (el) => /(auto|scroll)/.test(getComputedStyle(el).overflowY) && el.scrollHeight > el.clientHeight + 4 && !el.closest("[data-operator-pwa-notices]"),
    )!,
  );
  const top = () => scroller.evaluate((el: HTMLElement) => el.scrollTop);
  expect(await scroller.evaluate((el: HTMLElement) => el.scrollHeight - el.clientHeight)).toBeGreaterThan(200);

  // O dedo cai dentro do convite, no trecho em que ele cobre a lista. O convite sobe
  // animado: o gesto se repete até a lista andar, para não depender do instante.
  const client = await page.context().newCDPSession(page);
  await expect
    .poll(async () => {
      const over = (await invite.boundingBox())!;
      const area = (await scroller.evaluate((el: HTMLElement) => el.getBoundingClientRect().toJSON())) as { y: number; height: number };
      const from = Math.max(over.y, area.y);
      const to = Math.min(over.y + over.height, area.y + area.height);
      await client.send("Input.synthesizeScrollGesture", {
        x: over.x + over.width / 2,
        y: (from + to) / 2,
        yDistance: -250,
        gestureSourceType: "touch",
      });
      return top();
    }, { timeout: 15_000 })
    .toBeGreaterThan(50);

  // O botão do convite segue recebendo o toque.
  await invite.getByRole("button", { name: "Agora não" }).click();
  await expect(invite).toHaveCount(0);
});
