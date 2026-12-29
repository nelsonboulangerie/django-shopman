import { expect, test } from "@playwright/test";

import { expectNoOperatorOverlap } from "../../../operator-kit/visual/playwright";

// O botão de expandir do cartão, na geometria de verdade (dono, 29/12/2026: "mantém os
// cards uniformes e não exige abrir outra tela"). A regra do botão é do
// `tests/components/cartaoExpandeOTextoCortado.test.ts`; aqui se mede o que só o
// navegador sabe: a altura do cartão, o alvo do toque e a sobreposição.
for (const viewport of [{ width: 375, height: 812 }, { width: 1366, height: 900 }]) {
  test(`o cartão cortado expande no lugar a ${viewport.width} px`, async ({ context, page, baseURL }) => {
    await context.addCookies([{ name: "e2e_cut", value: "on", url: baseURL! }]);
    await page.setViewportSize(viewport);
    await page.goto("/?view=board&columns=all");
    const ana = page.locator("article").filter({ hasText: "A47" });
    const caio = page.locator("article").filter({ hasText: "C03" });
    const expand = ana.getByRole("button", { name: "Ver endereço e troco inteiros", exact: true });
    await expect(expand).toBeVisible();
    await expect(caio.locator("[data-card-expand]")).toHaveCount(0);
    const height = async (card: typeof ana) => (await card.boundingBox())!.height;
    const cut = () =>
      ana.locator("[data-expand-text]").evaluateAll((lines) => lines.map((line) => line.scrollWidth > line.clientWidth + 1));

    // Fechado, o cartão com o botão tem a altura do que não precisa dele.
    const neighbour = await height(caio);
    expect(Math.abs((await height(ana)) - neighbour)).toBeLessThanOrEqual(1);
    expect(await cut()).toContain(true);
    const target = (await expand.boundingBox())!;
    expect(Math.min(target.width, target.height)).toBeGreaterThanOrEqual(44);
    await expectNoOperatorOverlap(page, `cartão fechado a ${viewport.width} px`);

    await expand.click();
    await expect(expand).toHaveAttribute("aria-expanded", "true");
    expect(await cut()).not.toContain(true);
    expect(await height(ana)).toBeGreaterThan(neighbour + 10);
    expect(Math.abs((await height(caio)) - neighbour), "só o cartão tocado cresce").toBeLessThanOrEqual(1);
    expect(new URL(page.url()).pathname, "não abre o pedido").toBe("/");
    await expectNoOperatorOverlap(page, `cartão aberto a ${viewport.width} px`);

    await expand.click();
    await expect(expand).toHaveAttribute("aria-expanded", "false");
    expect(Math.abs((await height(ana)) - neighbour)).toBeLessThanOrEqual(1);
  });
}
