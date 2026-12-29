import { expect, test, type Locator, type Page } from "@playwright/test";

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

/** O retrato de cada cartão. O corte NÃO usa a conta do app: cada texto com reticências é
 *  copiado, a cópia fica solta (sem caixa que a aperte) e a largura dela é a natural. */
function readCards() {
  return [...document.querySelectorAll<HTMLElement>("article")].map((card) => {
    const cut: string[] = [];
    // A primeira linha: o código, o relógio e o valor.
    const line = card.querySelector("a")!.parentElement!;
    const decides: string[] = [];
    let closest = -Infinity;
    for (const text of card.querySelectorAll<HTMLElement>("*")) {
      const style = getComputedStyle(text);
      if (style.textOverflow !== "ellipsis" || style.overflowX === "visible") continue;
      const loose = text.cloneNode(true) as HTMLElement;
      loose.style.cssText = "position:absolute;visibility:hidden;width:max-content;max-width:none;min-width:0;flex:none";
      text.after(loose);
      const over = loose.getBoundingClientRect().width - text.getBoundingClientRect().width;
      loose.remove();
      closest = Math.max(closest, over);
      // O navegador posiciona em 1/64 de pixel: corte é passar disso.
      if (over >= 1 / 64) (line.contains(text) ? decides : cut).push(`${text.textContent?.trim().slice(0, 30)} (${over.toFixed(3)} px)`);
    }
    const button = card.querySelector<HTMLElement>("[data-card-expand]");
    const fixed = () =>
      ["[data-card-clock]", "[data-card-seal]", "[data-card-fulfillment]", ".tnum"].map((what) => {
        const box = card.querySelector(what)?.getBoundingClientRect();
        return box ? [what, box.width, box.height] : [what];
      });
    const withButton = fixed();
    if (button) button.style.display = "none";
    const without = fixed();
    if (button) button.style.display = "";
    const edge = card.getBoundingClientRect().right;
    const room = line.getBoundingClientRect();
    for (const box of line.querySelectorAll("[data-card-clock], [data-card-seal], .tnum, a")) {
      const { left, right, width, height } = box.getBoundingClientRect();
      const what = box.textContent?.trim();
      if (left < room.left - 1 / 64 || right > room.right + 1 / 64) decides.push(`${what}: fora da linha`);
      if (box.scrollWidth > box.clientWidth) decides.push(`${what}: o texto passa da caixa`);
      if (height > 30 && box.matches("[data-card-clock]") && width < room.width - 1) decides.push(`${what}: espremido (${width} de ${room.width} px)`);
    }
    return {
      code: card.querySelector("a")?.getAttribute("aria-label")?.slice(-3) ?? "",
      cut, decides, closest, button: button?.getAttribute("aria-label") ?? "", withButton, without,
      height: card.getBoundingClientRect().height,
      spill: [...card.querySelectorAll("span, p")].filter((el) => el.getBoundingClientRect().right > edge).map((el) => el.textContent?.trim()),
    };
  });
}
/** O navegador já desenhou e os observadores do cartão já mediram. */
const settle = (page: Page) => page.evaluate(() => new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => done()))));
const pressAll = (page: Page, name: string) =>
  page.evaluate((label) => document.querySelectorAll<HTMLElement>(`[data-card-expand][aria-label="${label}"]`).forEach((el) => el.click()), name);

async function openBoard(page: Page, baseURL: string, size: { width: number; height: number }) {
  await page.context().addCookies([{ name: "e2e_cut", value: "on", url: baseURL }]);
  await page.setViewportSize(size);
  await page.goto("/?view=board&columns=all");
  await expect(page.getByRole("button", { name: "Ver tudo", exact: true }).first()).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
}

/** Os lados do alvo de 44 px que não respondem ao toque (o alvo é maior que o desenho). */
const missedSides = (button: Locator) =>
  button.evaluate((el) => {
    el.scrollIntoView({ block: "center" });
    const box = el.getBoundingClientRect();
    const [x, y] = [box.left + box.width / 2, box.top + box.height / 2];
    return [[0, -21], [0, 21], [-21, 0], [21, 0]].flatMap(([dx, dy]) => {
      const hit = document.elementFromPoint(x + dx!, y + dy!);
      return el.contains(hit) ? [] : [`${dx},${dy} de ${x},${y}: ${hit?.outerHTML.slice(0, 120)}`];
    });
  });
const height = async (card: Locator) => (await card.boundingBox())!.height;

for (const { width, height: tall, fields, uncut } of SHAPES) {
  test(`o cartão cortado expande no lugar a ${width} px`, async ({ page, baseURL }, testInfo) => {
    await openBoard(page, baseURL!, { width, height: tall });
    const card = (code: string) => page.locator("article").filter({ has: page.getByRole("link", { name: `Abrir pedido WEB-20261116-0${code}`, exact: true }) });
    const more = (code: string) => card(code).getByRole("button", { name: "Ver tudo", exact: true });
    const less = (code: string) => card(code).getByRole("button", { name: "Ver menos", exact: true });

    await expect(card("C03").locator("[data-card-expand]")).toHaveCount(0);
    await expect(card(uncut).locator("[data-card-expand]")).toHaveCount(0);
    const plain = await height(card("C03"));
    await expectNoOperatorOverlap(page, `cartões fechados a ${width} px`);
    await page.screenshot({ path: testInfo.outputPath(`fechado-${width}.png`) });

    // Cada campo cortado sozinho, e o de Ana com todos: fechado, a altura é a de quem não
    // precisa do botão; aberto, só ele cresce.
    for (const [code, field] of [...Object.entries(fields), ["A47", "todos"] as const]) {
      await expect(more(code), `${field}: o botão aparece`).toHaveCount(1);
      if (field !== "todos" || width > 768) expect(Math.abs((await height(card(code))) - plain), `${field}: altura fechado`).toBeLessThanOrEqual(1);
      expect(await missedSides(more(code)), `${field}: alvo de 44 px`).toEqual([]);
      await more(code).click();
      await expect(less(code)).toBeFocused();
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

// A largura do cartão muda a cada pixel da janela, e o corte nasce em fração de pixel: a
// régua varre as larguras, com e sem a seleção em lote, com valor curto e comprido.
// 1160, 1200 e 1673 são as larguras em que o revisor achou o corte do relógio, o aperto e
// o corte de fração.
const STEP = Number(process.env.CARD_SWEEP_STEP || 29);
const WIDTHS = [...Array.from({ length: Math.floor(1380 / STEP) + 1 }, (_, i) => 320 + i * STEP), 1160, 1200, 1673];
for (const selecting of [false, true]) {
  test(`de 320 a 1700 px, ${selecting ? "com" : "sem"} a seleção em lote: todo corte tem botão, e o botão não aperta ninguém`, async ({ page, baseURL }) => {
    test.setTimeout(60_000 + WIDTHS.length * 2_000);
    await openBoard(page, baseURL!, { width: 1366, height: 900 });
    if (selecting) {
      await page.locator("article [data-card-who]").first().dispatchEvent("pointerdown", { button: 0 });
      await expect(page.locator("[data-card-select]").first()).toBeVisible();
    }
    const wrong: string[] = [];
    let read = 0;
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: 900 });
      await settle(page);
      for (const open of [false, true]) {
        if (open) {
          await pressAll(page, "Ver tudo");
          await settle(page);
        }
        const cards = await page.evaluate(readCards);
        read += cards.length;
        for (const card of cards) {
          const at = `${width} px ${card.code} ${open ? "aberto" : "fechado"}`;
          if (!open && card.cut.length && card.button !== "Ver tudo") wrong.push(`${at}: cortado sem botão: ${card.cut.join("; ")}`);
          if (!open && card.closest <= 0 && card.button) wrong.push(`${at}: botão sem corte`);
          if (open && card.cut.length) wrong.push(`${at}: aberto e cortado: ${card.cut.join("; ")}`);
          if (JSON.stringify(card.withButton) !== JSON.stringify(card.without)) wrong.push(`${at}: o botão apertou ${JSON.stringify(card.withButton)}, sem ele ${JSON.stringify(card.without)}`);
          if (card.decides.length) wrong.push(`${at}: código, relógio ou valor cortado: ${card.decides.join("; ")}`);
          if (open && card.spill.length) wrong.push(`${at}: fora do cartão: ${card.spill.join("; ")}`);
        }
      }
      await pressAll(page, "Ver menos");
    }
    expect(read, "os cartões foram lidos").toBeGreaterThan(300);
    expect(wrong).toEqual([]);
  });
}
