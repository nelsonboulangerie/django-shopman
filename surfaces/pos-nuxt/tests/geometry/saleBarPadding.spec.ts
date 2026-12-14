import { expect, test, type Page } from "@playwright/test";

// O CHIP CLIENTE GUARDA O PADDING NA BARRA DA VENDA A 1024 PX (#3350). A barra mora entre
// a barra lateral e a coluna da comanda (25rem) e, a 1024 px, tem 400 px. Com a comanda
// "#1009" renomeável (o lápis ao lado do número), o conteúdo passava da barra e o chip
// Cliente, o único que encolhia (`min-w-0 shrink`), encolhia abaixo do próprio rótulo:
// "Cliente" encostava na borda direita do botão (prévia do #3331: botão de 71 px, texto
// terminando no pixel da borda). Agora o rótulo não encolhe (quem encolhe é o nome, que
// corta com reticências e tem o nome no `title`), e o lápis, enfeite, some na barra
// estreita. A régua: em todo botão da barra, o que se vê fica dentro do padding, e a
// barra não rola (nada fica escondido além da borda).
//
// O mock não renomeia comanda e numera com dois dígitos: a trava liga o renomear e dá à
// comanda 14 (sem cliente) o número 1009, como na casa, só na resposta que este teste lê.
async function openTab(page: Page, tab: string, number: string) {
  await page.setViewportSize({ width: 1024, height: 768 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.route(/\/api\/v1\/backstage\/pos\/(\?.*)?$/, async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    body.pos.checkout.capabilities.tab_manipulation = { rename_action_ref: "rename_tab" };
    await route.fulfill({ response, json: body });
  });
  await page.route(new RegExp(`/api/v1/backstage/pos/tabs/${tab}/open/`), async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    await route.fulfill({ response, json: { ...body, tab_display: number, tab_number: number } });
  });
  await page.goto("/");
  await page.getByRole("button", { name: new RegExp(`#${tab}`) }).first().click();
  await expect(page.locator("[data-pos-sale-bar] [data-pos-tab-title]")).toContainText(`#${number}`);
  await expect(page.locator("[data-pos-sale-bar] [aria-label='Renomear comanda']")).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
}

/** Cada botão da barra cujo conteúdo visível passa da caixa de dentro (a borda menos o padding). */
async function paddingLeaks(page: Page) {
  return page.evaluate(() => {
    const leaks: string[] = [];
    for (const button of document.querySelectorAll<HTMLElement>("[data-pos-sale-bar] button")) {
      const box = button.getBoundingClientRect();
      if (box.width < 1 || getComputedStyle(button).display === "none") continue;
      const style = getComputedStyle(button);
      const inner = { left: box.left + parseFloat(style.paddingLeft), right: box.right - parseFloat(style.paddingRight) };
      for (const child of button.querySelectorAll<HTMLElement>("*")) {
        if (child.closest(".sr-only") || getComputedStyle(child).display === "none") continue;
        const rect = child.getBoundingClientRect();
        if (rect.width < 1) continue;
        if (rect.left < inner.left - 0.5 || rect.right > inner.right + 0.5) {
          const label = (button.getAttribute("aria-label") || button.textContent || "").trim().replace(/\s+/g, " ").slice(0, 40);
          leaks.push(`"${label}": conteúdo ${rect.left.toFixed(1)}..${rect.right.toFixed(1)}, caixa de dentro ${inner.left.toFixed(1)}..${inner.right.toFixed(1)}`);
          break;
        }
      }
    }
    return leaks;
  });
}

async function barOverflow(page: Page) {
  return page.locator("[data-pos-sale-bar]").evaluate((bar) => bar.scrollWidth - bar.clientWidth);
}

test("barra da venda 1024x768, comanda #1009 sem cliente: \"Cliente\" com o padding inteiro", async ({ page }) => {
  await openTab(page, "14", "1009");
  await expect(page.locator("[data-pos-sale-bar] [data-context-entry='customer']")).toContainText("Cliente");
  expect(await paddingLeaks(page)).toEqual([]);
  expect(await barOverflow(page)).toBeLessThanOrEqual(1);
});

test("barra da venda 1024x768, comanda #1013 com cliente: o nome corta dentro do padding", async ({ page }) => {
  // A comanda 13 tem o Roberto Albuquerque: o nome é quem encolhe, com reticências.
  await openTab(page, "13", "1013");
  await expect(page.locator("[data-pos-sale-bar] [data-context-entry='customer'] span[title='Roberto Albuquerque']")).toBeVisible();
  expect(await paddingLeaks(page)).toEqual([]);
  expect(await barOverflow(page)).toBeLessThanOrEqual(1);
});
