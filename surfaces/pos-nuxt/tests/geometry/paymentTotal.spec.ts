import { expect, test, type Page } from "@playwright/test";

import { openTab } from "./support/openTab";

// O TOTAL A COBRAR NÃO SE CORTA (ensaio de 29/12/2026: num tablet em pé, de 768 a 1023 px, o
// Pagamento abria sem o total em lugar nenhum). De 375 a 1366 px, de 40 em 40, na altura de um tablet
// em pé e na de um deitado, o rótulo e o número aparecem inteiros, sem rolar: ao abrir, com troco na
// mesa e com três formas lançadas. De `md` para cima, o Validar também. É geometria: não há retrato.
const WIDTHS = Array.from({ length: 25 }, (_, step) => 375 + step * 40).concat(768, 820, 1024, 1366);
const HEIGHTS = [1180, 768] as const;
const SHOTS = process.env.PAYMENT_TOTAL_SHOTS || "";

/** Quanto de cada elemento se vê (0 a 1), descontado o que os contêineres com corte escondem. */
async function visibleShare(page: Page) {
  return page.evaluate(() => {
    const share = (el: Element | null) => {
      if (!el) return -1;
      const own = el.getBoundingClientRect();
      const box = { top: Math.max(own.top, 0), bottom: Math.min(own.bottom, window.innerHeight), left: Math.max(own.left, 0), right: Math.min(own.right, window.innerWidth) };
      for (let parent = el.parentElement; parent; parent = parent.parentElement) {
        if (getComputedStyle(parent).overflow === "visible") continue;
        const clip = parent.getBoundingClientRect();
        box.top = Math.max(box.top, clip.top);
        box.bottom = Math.min(box.bottom, clip.bottom);
        box.left = Math.max(box.left, clip.left);
        box.right = Math.min(box.right, clip.right);
      }
      const seen = Math.max(0, box.right - box.left) * Math.max(0, box.bottom - box.top);
      return Math.round((seen / (own.width * own.height)) * 100) / 100;
    };
    const total = document.querySelector("[data-pos-total]")!;
    return {
      number: share(total.querySelector("p.font-bold")),
      label: share(total.querySelector("p")),
      confirm: share(document.querySelector("[data-payment-cta]")),
    };
  });
}

async function sweep(page: Page, state: string) {
  const cut: string[] = [];
  for (const height of HEIGHTS) {
    for (const width of [...new Set(WIDTHS)].sort((a, b) => a - b)) {
      await page.setViewportSize({ width, height });
      await page.evaluate(() => new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => done()))));
      const seen = await visibleShare(page);
      const line = `${state} ${width}x${height} numero=${seen.number} rotulo=${seen.label} validar=${seen.confirm}`;
      if (SHOTS) console.log(`TOTAL ${line}`);
      if (seen.number < 0.99 || seen.label < 0.99 || (width >= 768 && seen.confirm < 0.99)) cut.push(line);
      if (SHOTS && [375, 768, 820, 1024, 1366].includes(width)) await page.screenshot({ path: `${SHOTS}/total-${state}-${width}x${height}.png` });
    }
  }
  return cut;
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
  await expect(page.getByRole("region", { name: "Nota fiscal" })).toBeVisible();
}

async function pay(page: Page, method: string, reais = "") {
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.locator(`[data-payment-method="${method}"]`).click();
  for (const digit of reais) await page.getByRole("button", { name: `Dígito ${digit}` }).click();
}

test.describe("o total a cobrar aparece inteiro em toda largura", () => {
  test("ao abrir o Pagamento, e com troco na mesa", async ({ page }) => {
    await openPayment(page);
    expect.soft(await sweep(page, "aberto")).toEqual([]);
    await pay(page, "cash", "300");
    await expect(page.locator("[data-pos-total]")).toHaveAttribute("aria-label", "Troco");
    expect(await sweep(page, "troco")).toEqual([]);
  });

  test("com três formas de pagamento lançadas", async ({ page }) => {
    await openPayment(page);
    await pay(page, "cash", "50");
    await pay(page, "pix", "30");
    await pay(page, "debit");
    await expect(page.getByRole("button", { name: /^Editar / })).toHaveCount(3);
    expect(await sweep(page, "tres-formas")).toEqual([]);
  });
});
