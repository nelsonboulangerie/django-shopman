import { expect, test, type Locator } from "@playwright/test";

import { expectNoOperatorOverlap } from "../../../operator-kit/visual/playwright";

// O botão de expandir do cartão, na geometria de verdade (dono, 29/12/2026: "mantém os
// cards uniformes e não exige abrir outra tela"). A regra do botão é do
// `tests/components/cartaoExpandeOTextoCortado.test.ts`; aqui se mede o que só o navegador
// sabe: o corte, a altura do cartão, o alvo do toque e a sobreposição.
const SHAPES = [
  // O resumo dos itens já quebra a linha no celular, e a mesa não mostra o endereço.
  { width: 375, height: 812, fields: { D01: "cliente", D03: "endereço", D04: "maquininha", D05: "troco" }, uncut: "D02" },
  { width: 1366, height: 900, fields: { D01: "cliente", D02: "itens", D04: "maquininha", D05: "troco" }, uncut: "D03" },
] as const;

/** Os textos do cartão com reticências à vista, sem lista de campos. */
const cutTexts = (card: Locator) =>
  card.evaluate((root) =>
    [...root.querySelectorAll<HTMLElement>("*")]
      .filter((el) => {
        const style = getComputedStyle(el);
        return style.overflowX !== "visible" && el.clientWidth > 1 && el.scrollWidth > el.clientWidth + 1;
      })
      .map((el) => el.textContent?.trim().slice(0, 40)),
  );
/** Os lados do alvo de 44 px que não respondem ao toque (o alvo é maior que o desenho). */
const missedSides = (button: Locator) =>
  button.evaluate((el) => {
    el.scrollIntoView({ block: "center" });
    const box = el.getBoundingClientRect();
    const [x, y] = [box.left + box.width / 2, box.top + box.height / 2];
    return [[0, -21], [0, 21], [-21, 0], [21, 0]].filter(([dx, dy]) => !el.contains(document.elementFromPoint(x + dx!, y + dy!)));
  });
const height = async (card: Locator) => (await card.boundingBox())!.height;

for (const { width, height: tall, fields, uncut } of SHAPES) {
  test(`o cartão cortado expande no lugar a ${width} px`, async ({ context, page, baseURL }, testInfo) => {
    await context.addCookies([{ name: "e2e_cut", value: "on", url: baseURL! }]);
    await page.setViewportSize({ width, height: tall });
    await page.goto("/?view=board&columns=all");
    const card = (code: string) => page.locator("article").filter({ has: page.getByRole("link", { name: `Abrir pedido WEB-20261116-0${code}`, exact: true }) });
    const more = (code: string) => card(code).getByRole("button", { name: "Ver tudo", exact: true });
    const less = (code: string) => card(code).getByRole("button", { name: "Ver menos", exact: true });

    await expect(more("A47")).toBeVisible();
    await expect(card("C03").locator("[data-card-expand]")).toHaveCount(0);
    await expect(card(uncut).locator("[data-card-expand]")).toHaveCount(0);
    expect(await cutTexts(card(uncut))).toEqual([]);
    const plain = await height(card("C03"));
    await expectNoOperatorOverlap(page, `cartões fechados a ${width} px`);
    await page.screenshot({ path: testInfo.outputPath(`fechado-${width}.png`) });

    // Cada campo cortado sozinho, e o de Ana com todos: fechado, a altura é a de quem não
    // precisa do botão; aberto, nada fica cortado e só ele cresce.
    for (const [code, field] of [...Object.entries(fields), ["A47", "todos"] as const]) {
      expect((await cutTexts(card(code))).length, `${field}: cortado`).toBeGreaterThan(0);
      if (field !== "todos" || width > 768) expect(Math.abs((await height(card(code))) - plain), `${field}: altura fechado`).toBeLessThanOrEqual(1);
      expect(await missedSides(more(code)), `${field}: alvo de 44 px`).toEqual([]);
      await more(code).click();
      await expect(less(code)).toBeFocused();
      expect(await cutTexts(card(code)), `${field}: aberto, nada cortado`).toEqual([]);
      expect(await height(card(code)), `${field}: cresce`).toBeGreaterThan(plain + 10);
      expect(Math.abs((await height(card("C03"))) - plain), "o vizinho não muda").toBeLessThanOrEqual(1);
      expect(new URL(page.url()).pathname, "não abre o pedido").toBe("/");
      if (field === "todos") continue;
      await less(code).click();
      await expect(more(code)).toBeFocused();
      expect(Math.abs((await height(card(code))) - plain), `${field}: recolhe`).toBeLessThanOrEqual(1);
    }
    await page.locator("[data-zone-cards]").evaluateAll((lists) => lists.forEach((list) => { list.scrollTop = 0; }));
    await expectNoOperatorOverlap(page, `cartão aberto a ${width} px`);
    await page.screenshot({ path: testInfo.outputPath(`aberto-${width}.png`) });
  });
}
