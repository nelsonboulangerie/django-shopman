import { test, expect, devices } from "@playwright/test";

// O Gestor no iPhone (dono, 01/12/2026: "a tela fica travada, não rola"): no navegador do
// iPhone o convite de instalar (três passos) sobe fixo sobre o meio da lista e, com a caixa
// a pegar o toque, o dedo ali não rolava nada. O aviso não bloqueia: o texto deixa o gesto
// passar, e só o botão o recebe.
test.use({ viewport: { width: 375, height: 812 }, hasTouch: true, isMobile: true, userAgent: devices["iPhone 13"].userAgent });

test("celular: com o convite de instalar na tela, o toque no texto passa para a lista e o botão responde", async ({ page }) => {
  await page.goto("/");
  const invite = page.locator("[data-operator-pwa-install]");
  await expect(invite).toBeVisible();

  // A lista do Painel: o único ancestral que rola e tem mais para baixo.
  const scroller = await page.evaluateHandle(
    () => Array.from(document.querySelectorAll<HTMLElement>("main *, section")).find(
      (el) => /(auto|scroll)/.test(getComputedStyle(el).overflowY) && el.scrollHeight > el.clientHeight + 4 && !el.closest("[data-operator-pwa-notices]"),
    )!,
  );
  expect(await scroller.evaluate((el: HTMLElement) => el.scrollHeight - el.clientHeight)).toBeGreaterThan(200);

  // Onde o dedo cai: o gesto de toque rola o que está sob ele. O gesto sintético do CDP
  // não anda no Chromium headless do Linux (a CI), então a prova é o alvo do toque, que
  // é o que o dono sentia: dentro do convite, no texto dele, o alvo precisa ser a lista.
  const over = (await invite.boundingBox())!;
  const area = (await scroller.evaluate((el: HTMLElement) => el.getBoundingClientRect().toJSON())) as { y: number; height: number };
  const from = Math.max(over.y, area.y);
  const to = Math.min(over.y + over.height, area.y + area.height);
  const hit = await page.evaluate(
    ({ x, y }) => {
      const target = document.elementFromPoint(x, y);
      return { inInvite: Boolean(target?.closest("[data-operator-pwa-notices]")), inList: Boolean(target?.closest("main")) };
    },
    { x: over.x + over.width / 2, y: (from + to) / 2 },
  );
  expect(hit.inInvite, "o toque no texto do convite não pode parar nele").toBe(false);
  expect(hit.inList, "o toque cai na lista de trás").toBe(true);

  // O botão do convite segue recebendo o toque.
  await invite.getByRole("button", { name: "Agora não" }).click();
  await expect(invite).toHaveCount(0);
});
