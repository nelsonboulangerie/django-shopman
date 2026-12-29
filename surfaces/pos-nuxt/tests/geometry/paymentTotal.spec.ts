import { expect, test, type Page } from "@playwright/test";

import { openTab } from "./support/openTab";

// O VALOR A COBRAR E O VALIDAR ESTÃO SEMPRE INTEIROS E À VISTA (ensaio de 29/12/2026: num tablet em pé o
// Pagamento abria sem o total). De 768 a 1440 px, de 8 em 8, de tela baixa a tela alta, sem rolar nada: cada
// linha do valor (com troco são três: rótulo, troco e total cobrado) e o botão. É geometria: não há retrato.
const WIDTHS = Array.from({ length: 85 }, (_, step) => 768 + step * 8);
const HEIGHTS = [600, 700, 768, 820, 1024, 1180];
const SHOTS = process.env.PAYMENT_TOTAL_SHOTS || "";

/** Quanto de cada elemento se vê (0 a 1), descontado o que os contêineres com corte escondem, e onde está. */
async function measure(page: Page) {
  return page.evaluate(async () => {
    await new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => done())));
    const seen = (el: Element) => {
      const own = el.getBoundingClientRect();
      const box = { top: Math.max(own.top, 0), bottom: Math.min(own.bottom, window.innerHeight), left: Math.max(own.left, 0), right: Math.min(own.right, window.innerWidth) };
      for (let parent = el.parentElement; parent; parent = parent.parentElement) {
        parent.scrollTop = 0;
        // Linha que vaza da seção do valor está por cima do vizinho: conta como cortada.
        if (getComputedStyle(parent).overflow === "visible" && !parent.matches("[data-pos-total]")) continue;
        const clip = parent.getBoundingClientRect();
        box.top = Math.max(box.top, clip.top);
        box.bottom = Math.min(box.bottom, clip.bottom);
        box.left = Math.max(box.left, clip.left);
        box.right = Math.min(box.right, clip.right);
      }
      const share = (Math.max(0, box.right - box.left) * Math.max(0, box.bottom - box.top)) / (own.width * own.height);
      return { share: Math.round(share * 100) / 100, at: [own.left, own.top, own.width, own.height].map(Math.round).join(",") };
    };
    return [...document.querySelectorAll("[data-pos-total] p, [data-payment-cta]")].map(seen);
  });
}

async function sweep(page: Page, state: string, lines: number) {
  const cut: string[] = [];
  for (const height of HEIGHTS) for (const width of WIDTHS) {
    await page.setViewportSize({ width, height });
    const parts = await measure(page);
    const line = `${state} ${width}x${height} ${parts.map((part) => `${part.share}@${part.at}`).join(" ")}`;
    if (SHOTS) console.log(`TOTAL ${line}`);
    if (parts.length !== lines + 1 || parts.some((part) => part.share < 0.99)) cut.push(line);
    if (SHOTS && [768, 912, 1024, 1368].includes(width) && [600, 768, 1180].includes(height)) await page.screenshot({ path: `${SHOTS}/total-${state}-${width}x${height}.png` });
  }
  await page.setViewportSize({ width: 1366, height: 768 });
  expect.soft(cut).toEqual([]);
}

/** O Pagamento como a casa o tem: nota fiscal, crédito e débito separados, e uma ressalva da review. */
async function openPayment(page: Page) {
  await page.route(/\/api\/v1\/backstage\/pos\/(\?.*)?$/, async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    body.pos.checkout.capabilities.supports_fiscal_document = true;
    body.pos.payment_methods = [["cash", "Dinheiro"], ["pix", "Pix"], ["credit", "Crédito"], ["debit", "Débito"]].map(([ref, label]) => ({ ref, label }));
    await route.fulfill({ response, json: body });
  });
  await page.route("**/api/v1/backstage/pos/sale/review/", async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    body.review.warnings = [{ code: "item_low_stock", field: "items", sku: "SKU", message: "Croque Monsieur: pausado no cardápio do balcão. A venda vale; confira o cadastro." }];
    await route.fulfill({ response, json: body });
  });
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/");
  await openTab(page, /#13/);
  await page.getByRole("button", { name: /Pagamento/ }).first().click();
  await expect(page.locator('[data-pos-total][data-pos-total-state="confirmed"]')).toBeVisible();
}

async function pay(page: Page, method: string, reais = "") {
  await page.locator(`[data-payment-method="${method}"]`).click();
  for (const digit of reais) await page.getByRole("button", { name: `Dígito ${digit}` }).click();
}

test("o valor e o Validar inteiros: ao abrir, com CPF na nota e com troco", async ({ page }) => {
  test.setTimeout(300_000);
  await openPayment(page);
  await sweep(page, "aberto", 2);
  await page.getByRole("switch", { name: "CPF na nota" }).click();
  await sweep(page, "cpf", 2);
  await pay(page, "cash", "300");
  await expect(page.locator("[data-pos-total]")).toHaveAttribute("aria-label", "Troco");
  await sweep(page, "cpf-troco", 3);
});

test("e com a conta dividida, três formas lançadas e CPF na nota", async ({ page }) => {
  test.setTimeout(300_000);
  await openPayment(page);
  await page.getByRole("button", { name: /^Dividir conta/ }).click();
  await page.getByRole("button", { name: /^Dividir em 4 pessoas/ }).click();
  await page.getByRole("switch", { name: "CPF na nota" }).click();
  for (const method of ["credit", "debit", "cash"]) await pay(page, method);
  await sweep(page, "dividida", 2);
  await pay(page, "cash", "300");
  await sweep(page, "dividida-troco", 3);
});
