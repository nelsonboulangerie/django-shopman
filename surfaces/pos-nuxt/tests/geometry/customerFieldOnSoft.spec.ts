import { expect, test, type Locator, type Page } from "@playwright/test";

// O CAMPO DENTRO DO CARTÃO SOFT DESTACA DELE (dono, 19/12/2026): no cartão Cliente da encomenda,
// o bloco do cliente e os Padrões são `soft` (D1); o campo é branco no claro e o tom da página no
// escuro; a busca, no cartão de fora, não muda. CSS de verdade, composto num canvas de 1 px.

async function openCustomerStep(page: Page, scheme: "light" | "dark") {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.emulateMedia({ reducedMotion: "reduce", colorScheme: scheme });
  await page.addInitScript((mode) => window.localStorage.setItem("pos-nuxt-color-mode", mode), scheme);
  await page.goto("/");
  // No primeiro teste o `nuxt dev` ainda recarrega a página ao otimizar as dependências.
  await expect(async () => {
    await page.getByRole("button", { name: /Comanda #15/ }).click({ timeout: 3_000 });
    await page.getByPlaceholder(/Buscar produto/).first().waitFor({ timeout: 3_000 });
  }).toPass({ timeout: 110_000 });
  await page.getByRole("group", { name: "Modo de atendimento" }).getByRole("button", { name: "Encomendas" }).click();
  const step = page.locator("[data-order-step='customer']");
  return step;
}

/** Cada campo visível do escopo: o fundo dele e o que está atrás, compostos; e os tons do tema. */
async function tones(scope: Locator) {
  return scope.evaluate((root) => {
    const ctx = document.createElement("canvas").getContext("2d", { willReadFrequently: true })!;
    const paint = (layers: string[]) => {
      ctx.clearRect(0, 0, 1, 1);
      for (const color of layers) { ctx.fillStyle = color; ctx.fillRect(0, 0, 1, 1); }
      return [...ctx.getImageData(0, 0, 1, 1).data].join(",");
    };
    const behind = (el: Element | null, layers: string[] = []): string[] => {
      if (!el) return layers;
      const color = getComputedStyle(el).backgroundColor;
      return paint([color]).endsWith(",255") ? [color, ...layers] : behind(el.parentElement, [color, ...layers]);
    };
    const theme = getComputedStyle(document.documentElement);
    const fields = [...root.querySelectorAll<HTMLElement>("input:not([type=checkbox]):not([type=hidden]), textarea")];
    return {
      page: paint([theme.getPropertyValue("--ui-bg")]),
      card: paint([theme.getPropertyValue("--card")]),
      fields: fields.filter((f) => f.getBoundingClientRect().width > 0).map((f) => ({
        name: f.getAttribute("aria-label") || f.getAttribute("placeholder") || f.tagName,
        field: paint([...behind(f.parentElement), getComputedStyle(f).backgroundColor]),
        surface: paint(behind(f.parentElement)),
      })),
    };
  });
}

async function expectFieldsOnSoft(block: Locator, scheme: "light" | "dark", minimum: number) {
  const measured = await tones(block);
  expect(measured.fields.length, "campos no bloco soft").toBeGreaterThanOrEqual(minimum);
  for (const { name, field, surface } of measured.fields) {
    if (scheme === "light") expect(field, `${name}: campo dentro de soft aninhado não é branco`).toBe(measured.card);
    else expect(field, `${name}: no escuro o campo segue o tom da página`).toBe(measured.page);
    expect(field, `${name}: o campo destaca do soft`).not.toBe(surface);
  }
}

for (const scheme of ["light", "dark"] as const) {
  test(`cartão Cliente da encomenda (${scheme}): o campo dentro do soft destaca dele; a busca no cartão não muda`, async ({ page }) => {
    const step = await openCustomerStep(page, scheme);
    const block = step.locator("[data-customer-state]");
    // Cliente novo: Nome, WhatsApp, CPF/CNPJ e E-mail no bloco soft.
    await expectFieldsOnSoft(block, scheme, 4);
    const outer = await tones(step);
    const busca = outer.fields.find((f) => f.name === "Buscar cliente")!;
    expect(busca.field, "a busca pinta o tom da página").toBe(outer.page);
    expect(busca.surface, "atrás da busca está o cartão").toBe(outer.card);
    // Do cadastro: os mesmos campos e, nos Padrões, Restrições e Observações.
    await step.getByRole("combobox", { name: "Buscar cliente" }).fill("Maria");
    await step.getByRole("option", { name: /Maria Santos/ }).first().click();
    await expect(block.locator("[data-customer-defaults] textarea")).toBeVisible();
    await expectFieldsOnSoft(block, scheme, 6);
    await expectFieldsOnSoft(block.locator("[data-customer-defaults]"), scheme, 2);
  });
}
