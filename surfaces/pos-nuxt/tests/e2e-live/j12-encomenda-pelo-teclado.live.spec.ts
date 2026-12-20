// JORNADA J12: a encomenda nova pelo teclado, sem Tab perdido (#2824, #2825).
//
// A Caixa (Fran) abre uma encomenda nova pela seção Encomendas e responde o diálogo
// "Iniciar nova encomenda?" pelo teclado. O que a jornada prova, pela tela, no celular
// (375 px) e no balcão (1366 px):
//   1. aberta a encomenda, o foco do teclado está na busca de cliente, no próprio cartão
//      da etapa da vez (#2578: a busca do cabeçalho sem a moldura do diálogo): zero Tab,
//      sem F6. Antes do #2824, o "Iniciar encomenda" devolvia o foco à busca do quadro
//      de comandas, o quadro saía da tela e o foco morria no `body`;
//   2. o foco está à vista e com o anel, num alvo da altura dos controles da casa
//      (`--spacing-control`, 32 px, decisão do dono de 09/10/2026);
//   3. escolhido o cadastro pelo teclado (telefone, seta, Enter), o foco está no
//      "Continuar" do assistente, o gesto único de avanço: zero Tab (antes do #2825, 11 Tabs, o formulário inteiro do
//      cliente no caminho), a etapa não anda sozinha e nenhum diálogo abre;
//   4. o Enter conclui, e o assistente segue para "Para quando?" com o foco no dia;
//   5. a etapa Cliente cheia cabe na largura, nas duas: nada rola para o lado e nada
//      passa da borda direita do cartão (#2885; no diálogo, a 375 px, eram 90 px).
//
// Cada parada de foco é medida por script (o elemento ativo, o anel, a altura, os Tabs
// até o alvo) e sai no log como `FOCO ...`, para o corpo do PR.
// Como rodar: README.md desta pasta.
import { ringDrawn, solidRingPx, type FocusRingStyle } from "./support/focusRing";
import { capture, expect, settled, test, type Page } from "./support/operator";

const CUSTOMER = process.env.PDV_LIVE_ADDRESS_CUSTOMER || "Maria Santos";
const CUSTOMER_PHONE = process.env.PDV_LIVE_ADDRESS_PHONE || "43991111111";

/** Abre a encomenda nova pela seção Encomendas e responde "Iniciar encomenda" pelo
 *  teclado: o foco nasce em "Voltar sem iniciar" (ficar é o padrão seguro), um Tab
 *  leva ao ato e o Enter confirma. */
async function opensOrderByKeyboard(page: Page) {
  await page.getByRole("link", { name: /^Encomendas/ }).locator("visible=true").first().click();
  await settled(page);
  await page.getByRole("button", { name: /^Nova( encomenda)?$/ }).locator("visible=true").first().click({ timeout: 30_000 });
  const start = page.getByRole("dialog", { name: "Iniciar nova encomenda?" });
  await expect(start).toBeVisible({ timeout: 60_000 });
  const act = start.getByRole("button", { name: "Iniciar encomenda", exact: true });
  await expect(start.getByRole("button", { name: "Voltar sem iniciar", exact: true })).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(act).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(start).toBeHidden({ timeout: 30_000 });
  await expect(page.getByRole("heading", { name: /Nova encomenda|Preparar encomenda/ })).toBeVisible({ timeout: 60_000 });
}

/** O foco agora, medido como o operador o vê: quem é, se está à vista, se tem o anel e
 *  o tamanho do alvo. */
async function focusNow(page: Page) {
  const { ringStyle, ...seen } = await page.evaluate(() => {
    const el = document.activeElement as HTMLElement | null;
    const none: FocusRingStyle = { boxShadow: "none", outlineStyle: "none", outlineWidth: "0px" };
    if (!el || el === document.body) return { who: "body", visible: false, ringStyle: none, focusVisible: false, height: 0, width: 0 };
    const style = getComputedStyle(el);
    const box = el.getBoundingClientRect();
    const name = (el.getAttribute("aria-label") || el.textContent || "").trim().replace(/\s+/g, " ").slice(0, 60);
    return {
      who: `${el.getAttribute("role") || el.tagName.toLowerCase()} "${name}"`,
      // À vista é o alto e o pé do alvo na frente de tudo: nem fora da janela, nem sob a borda da rolagem ou a barra de baixo.
      visible: box.height > 0 && box.left >= 0 && box.right <= window.innerWidth && [box.top + 2, box.bottom - 2].every((y) => el.contains(document.elementFromPoint(box.left + box.width / 2, y))),
      ringStyle: { boxShadow: style.boxShadow, outlineStyle: style.outlineStyle, outlineWidth: style.outlineWidth },
      focusVisible: el.matches(":focus-visible"),
      height: Math.round(box.height),
      width: Math.round(box.width),
    };
  });
  // O anel se lê pelo número, não pelo primeiro dígito: no primeiro quadro da transição o
  // espalhamento vem como `6.98976e-05px` (`support/focusRing.ts`, #5548).
  return { ...seen, ring: ringDrawn(ringStyle), ringPx: Math.round(solidRingPx(ringStyle.boxShadow) * 100) / 100 };
}

/** Quantos Tabs, a partir do foco de agora, até o alvo (-1: não chegou em 60). */
async function tabsUntil(page: Page, target: ReturnType<Page["locator"]>, max = 60): Promise<number> {
  for (let presses = 0; presses <= max; presses += 1) {
    if (await target.evaluate((el) => el === document.activeElement).catch(() => false)) return presses;
    await page.keyboard.press("Tab");
  }
  return -1;
}

/** O transbordo lateral do cartão: ele rola para o lado, e quem passa da borda direita dele. */
async function sideOverflow(card: ReturnType<Page["locator"]>) {
  return card.evaluate((content) => {
    const body = content as HTMLElement;
    const right = content.getBoundingClientRect().right;
    const outside: string[] = [];
    for (const el of body?.querySelectorAll<HTMLElement>("*") ?? []) {
      const box = el.getBoundingClientRect();
      if (box.width < 2 || box.height < 2 || box.right <= right + 0.5) continue;
      const label = (el.getAttribute("aria-label") || el.getAttribute("placeholder") || el.textContent || "").trim().replace(/\s+/g, " ").slice(0, 50);
      outside.push(`${el.tagName.toLowerCase()} "${label}" right=${Math.round(box.right)} > ${Math.round(right)}`);
    }
    return { scrollWidth: body?.scrollWidth ?? 0, clientWidth: body?.clientWidth ?? 0, outside };
  });
}

test.describe.configure({ mode: "serial" });

for (const device of ["phone", "counter"] as const) {
  const width = device === "phone" ? "375 px" : "1366 px";
  test.describe(`J12 Encomenda pelo teclado · ${width}`, () => {
    test.use({ device });

    test("aberta a encomenda nova, o foco está na busca de cliente do cartão; escolhido o cadastro, no Continuar", async ({ cashierAtCounter: page }, testInfo) => {
      test.setTimeout(6 * 60_000);

      await opensOrderByKeyboard(page);
      const card = page.locator("[data-order-step='customer']");
      const search = card.getByRole("combobox", { name: "Buscar cliente" });
      await expect(search).toBeVisible();
      // O foco chega pelo `useNextFocus` da etapa da vez, sem o operador fazer nada.
      await expect(search).toBeFocused({ timeout: 10_000 });
      // O anel do campo entra por transição (`transition-[color,box-shadow]` do kit): espera-se ele.
      await expect.poll(async () => (await focusNow(page)).ring, { timeout: 5_000 }).toBe(true);
      const arrival = await focusNow(page);
      console.log(`FOCO ${width} aberta a encomenda: ${JSON.stringify(arrival)}`);
      expect(arrival.who).toBe('combobox "Buscar cliente"');
      expect(arrival.visible, "o alvo à vista").toBe(true);
      expect(arrival.focusVisible, "o foco se mostra (:focus-visible)").toBe(true);
      expect(arrival.ring, "o anel de foco desenhado").toBe(true);
      expect(arrival.height, "a altura dos controles da casa").toBeGreaterThanOrEqual(32);
      const tabs = await tabsUntil(page, search);
      console.log(`FOCO ${width} Tabs até a busca de cliente: ${tabs}`);
      expect(tabs).toBe(0);
      await capture(page, testInfo, "busca-de-cliente-em-foco");

      // O cadastro pelo teclado: o telefone, a seta e o Enter (#2825).
      await search.pressSequentially(CUSTOMER_PHONE);
      await expect(card.getByRole("option", { name: new RegExp(CUSTOMER) }).first()).toBeVisible({ timeout: 30_000 });
      await page.keyboard.press("ArrowDown");
      await page.keyboard.press("Enter");
      await expect(card.getByText(`Cadastro existente · ${CUSTOMER}`)).toBeVisible({ timeout: 30_000 });
      const conclude = page.locator("[data-order-continue]");
      // Chegado o cadastro, o foco está no gesto que segue; a etapa segue à vista, e
      // o Continuar do assistente é o único gesto de avanço (nada de Concluir no cartão).
      await expect(card.getByRole("button", { name: "Concluir", exact: true })).toHaveCount(0);
      await expect(conclude).toBeFocused({ timeout: 10_000 });
      await expect(card).toBeVisible();
      await expect(page.getByRole("dialog"), "nenhum diálogo por cima do assistente").toHaveCount(0);
      await expect.poll(async () => (await focusNow(page)).visible, { timeout: 5_000 }).toBe(true); // a rolagem do foco é animada
      const picked = await focusNow(page);
      console.log(`FOCO ${width} cadastro escolhido: ${JSON.stringify(picked)}`);
      expect(picked.who).toBe('button "Continuar"');
      expect(picked.visible, "o alvo à vista").toBe(true);
      expect(picked.focusVisible, "o foco se mostra (:focus-visible)").toBe(true);
      expect(picked.ring, "o anel de foco desenhado").toBe(true);
      expect(picked.height, "a altura dos controles da casa").toBeGreaterThanOrEqual(32);
      const toConclude = await tabsUntil(page, conclude);
      console.log(`FOCO ${width} Tabs até Continuar: ${toConclude}`);
      expect(toConclude).toBe(0);
      // A etapa cheia cabe na largura (#2885): no diálogo, no celular, o corpo transbordava
      // 90 px e a busca, o "Remover cliente", o selo de aniversário e os campos cortavam.
      const fit = await sideOverflow(card);
      console.log(`TRANSBORDO ${width} etapa Cliente: ${JSON.stringify(fit)}`);
      expect(fit.scrollWidth, "o cartão não rola para o lado").toBeLessThanOrEqual(fit.clientWidth);
      expect(fit.outside, "nada passa da borda direita do cartão").toEqual([]);
      await capture(page, testInfo, "cadastro-escolhido-continuar-em-foco");

      // O Enter conclui; o assistente segue para a data, com o foco no dia (#2778).
      await page.keyboard.press("Enter");
      await expect(card).toBeHidden({ timeout: 15_000 });
      await expect(page.locator("[data-order-steps] [aria-current='true'] [data-slot='title']")).toHaveText(/^2\. Data e horário/, { timeout: 30_000 });
      await expect(page.locator("[data-order-step='schedule'] [data-day-option][tabindex='0']")).toBeFocused({ timeout: 15_000 });
    });
  });
}
