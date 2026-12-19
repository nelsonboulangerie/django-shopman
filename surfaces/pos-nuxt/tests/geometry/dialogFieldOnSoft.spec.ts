import { expect, test, type Locator, type Page } from "@playwright/test";

// NO DIÁLOGO, O BLOCO DE CAMPOS É CARTÃO `soft`, SEM BORDA, E O CAMPO DESTACA DELE (seguimento
// do DEV-2026-1442): a superfície do diálogo faz o papel do cartão de fora (D1). No diálogo
// Cliente, o bloco era um `div` com borda e `bg-muted/30` (#fdfaf8), e o campo no tom da página
// (#fcf6f1) quase sumia nele. CSS de verdade, composto num canvas de 1 px, claro e escuro.
// Retrato opcional para auditar à mão: `POS_CAPTURE_DIR=<pasta> npx playwright test ...`.

async function openCustomerDialog(page: Page, scheme: "light" | "dark") {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.emulateMedia({ reducedMotion: "reduce", colorScheme: scheme });
  await page.addInitScript((mode) => window.localStorage.setItem("pos-nuxt-color-mode", mode), scheme);
  await page.goto("/");
  // No primeiro teste o `nuxt dev` ainda recarrega a página ao otimizar as dependências.
  await expect(async () => {
    await page.getByRole("button", { name: /#13/ }).first().click({ timeout: 3_000 });
    await page.getByPlaceholder(/Buscar produto/).first().waitFor({ timeout: 3_000 });
  }).toPass({ timeout: 110_000 });
  // F6 é o atalho do Cliente na venda.
  await page.keyboard.press("F6");
  const dialog = page.getByRole("dialog").filter({ has: page.getByRole("combobox", { name: "Buscar cliente" }) }).first();
  await expect(dialog.getByRole("combobox", { name: "Buscar cliente" })).toBeVisible();
  return dialog;
}

/** O bloco: a borda dele; cada campo visível: o fundo dele e o que está atrás, compostos; e os tons do tema. */
async function tones(block: Locator) {
  return block.evaluate((root) => {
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
    const style = getComputedStyle(root);
    const fields = [...root.querySelectorAll<HTMLElement>("input:not([type=checkbox]):not([type=hidden]), textarea")];
    return {
      border: ["Top", "Right", "Bottom", "Left"].reduce((sum, side) => sum + Number.parseFloat(style.getPropertyValue(`border-${side.toLowerCase()}-width`)), 0),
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

async function expectSoftBlock(block: Locator, scheme: "light" | "dark", minimum: number) {
  const measured = await tones(block);
  expect(measured.fields.length, "campos no bloco do diálogo").toBeGreaterThanOrEqual(minimum);
  for (const { name, field, surface } of measured.fields) {
    if (scheme === "light") expect(field, `${name}: campo dentro do bloco do diálogo não é branco`).toBe(measured.card);
    else expect(field, `${name}: no escuro o campo segue o tom da página`).toBe(measured.page);
    expect(field, `${name}: o campo destaca do bloco`).not.toBe(surface);
  }
  expect(measured.border, "o bloco do diálogo tem borda").toBe(0);
}

for (const scheme of ["light", "dark"] as const) {
  test(`diálogo Cliente (${scheme}): o bloco é soft sem borda e o campo destaca dele`, async ({ page }) => {
    const dialog = await openCustomerDialog(page, scheme);
    const block = dialog.locator("[data-customer-state]");
    const suffix = scheme === "dark" ? "-escuro" : "";
    // A comanda do mock já tem um cliente do cadastro: os campos do cadastro e, nos Padrões, Restrições e Observações.
    await expect(block.locator("[data-customer-defaults] textarea")).toBeVisible();
    if (process.env.POS_CAPTURE_DIR) await page.screenshot({ path: `${process.env.POS_CAPTURE_DIR}/dialogo-cliente-cadastro-1280x800${suffix}.png` });
    await expectSoftBlock(block, scheme, 6);
    expect((await tones(block.locator("[data-customer-defaults-list]"))).border, "a lista dos Padrões tem borda").toBe(0);
    // Cliente novo: Nome, WhatsApp, CPF/CNPJ e E-mail.
    await dialog.getByRole("button", { name: "Remover cliente" }).click();
    await expect(block.getByText("Preencha o que souber; só o nome já basta.")).toBeVisible();
    if (process.env.POS_CAPTURE_DIR) await page.screenshot({ path: `${process.env.POS_CAPTURE_DIR}/dialogo-cliente-novo-1280x800${suffix}.png` });
    await expectSoftBlock(block, scheme, 4);
  });
}
