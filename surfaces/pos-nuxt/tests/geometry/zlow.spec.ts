// PROVA DESCARTÁVEL: os retângulos de tudo, em janela baixa, para comparar com o main.
import { writeFileSync, mkdirSync } from "node:fs";
import { expect, test } from "@playwright/test";
import { openTab } from "./support/openTab";
const DIR = process.env.PAYMENT_TOTAL_SHOTS || "test-results-total";
const WINDOWS = [[800, 360], [915, 412], [1023, 599], [1280, 560], [667, 375], [820, 599]] as const;
for (const notice of [true, false]) test(`janela baixa, aviso ${notice}`, async ({ page }) => {
  test.setTimeout(300_000); mkdirSync(DIR, { recursive: true });
  await page.route(/\/api\/v1\/backstage\/pos\/(\?.*)?$/, async (route) => {
    const response = await route.fetch(); const body = await response.json();
    body.pos.checkout.capabilities.supports_fiscal_document = true;
    body.pos.payment_methods = [["cash", "Dinheiro"], ["pix", "Pix"], ["credit", "Crédito"], ["debit", "Débito"]].map(([ref, label]) => ({ ref, label }));
    await route.fulfill({ response, json: body });
  });
  await page.route("**/api/v1/backstage/pos/sale/review/", async (route) => {
    const response = await route.fetch(); const body = await response.json();
    body.review.warnings = notice ? [{ code: "item_low_stock", field: "items", sku: "SKU", message: "Croque Monsieur: pausado no cardápio do balcão. A venda vale; confira o cadastro." }] : [];
    await route.fulfill({ response, json: body });
  });
  await page.setViewportSize({ width: 1366, height: 768 }); await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/"); await openTab(page, /#13/);
  await page.getByRole("button", { name: /Pagamento/ }).first().click();
  await expect(page.locator('[data-pos-total][data-pos-total-state="confirmed"]')).toBeVisible();
  const sweep = async (state: string) => { for (const [width, height] of WINDOWS) {
    await page.setViewportSize({ width, height }); await page.waitForTimeout(400);
    const out = await page.evaluate(() => {
      for (const el of document.querySelectorAll("*")) el.scrollTop = 0;
      const rects = [...document.body.querySelectorAll("*")].filter((el) => getComputedStyle(el).display !== "contents" && !["SCRIPT", "STYLE", "TEMPLATE"].includes(el.tagName) && !el.closest("[data-sonner-toaster],vite-error-overlay,nuxt-devtools-frame"))
        .map((el) => { const r = el.getBoundingClientRect(); return `${el.tagName} ${[r.left, r.top, r.width, r.height].map((n) => Math.round(n * 10) / 10).join(",")}`; });
      const seen = [...document.querySelectorAll("[data-pos-total] p, [data-payment-cta]")].map((el) => { const own = el.getBoundingClientRect(); let top = Math.max(own.top, 0), bottom = Math.min(own.bottom, innerHeight);
        for (let p = el.parentElement; p; p = p.parentElement) { if (getComputedStyle(p).overflow === "visible" && !p.matches("[data-pos-total]")) continue; const c = p.getBoundingClientRect(); top = Math.max(top, c.top); bottom = Math.min(bottom, c.bottom); }
        return `${Math.round(Math.max(0, bottom - top))}/${Math.round(own.height)}`; });
      return { rects, seen };
    });
    const name = `low-${width}x${height}-${notice ? "aviso" : "sem"}-${state}`;
    writeFileSync(`${DIR}/${name}.txt`, out.rects.join("\n")); console.log(`BAIXA ${name} ${out.rects.length} ${out.seen.join(" ")}`);
    await page.screenshot({ path: `${DIR}/${name}.png` });
  } await page.setViewportSize({ width: 1366, height: 768 }); };
  await sweep("aberto");
  await page.getByRole("switch", { name: "CPF na nota" }).click(); await sweep("cpf");
  await page.locator('[data-payment-method="cash"]').click(); for (const d of "300") await page.getByRole("button", { name: `Dígito ${d}` }).click();
  await expect(page.locator("[data-pos-total]")).toHaveAttribute("aria-label", "Troco"); await sweep("troco");
});
