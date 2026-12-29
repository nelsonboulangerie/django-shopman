// PROVA DESCARTÁVEL, no main: reabrir a comanda e tocar em Pagamento, com o envio automático ligado.
import { expect, test, type Locator } from "@playwright/test";
import { cashierAtPos, opensFreeTab, showsTheTab, tileOf } from "./support/pos";
import { capture, settled } from "./support/stack";
const seen = (l: Locator) => l.filter({ visible: true }).first();
for (const [size, width, height] of [["375", 375, 812], ["1024", 1024, 1180], ["1366", 1366, 768]] as const) {
  test(`pagamento fica aberto ${size}`, async ({ browser }, testInfo) => {
    test.setTimeout(200_000);
    const { context, page } = await cashierAtPos(browser, width < 768);
    await page.setViewportSize({ width, height });
    const calls: string[] = [];
    let ref = "";
    page.on("request", (r) => {
      if (r.method() !== "POST" || !r.url().includes("/backstage/pos/")) return;
      calls.push(r.url().split("/pos/")[1]!);
      if (r.url().includes("/tabs/save/")) ref = String(r.postDataJSON()?.tab_ref || ref).replace(/^0+/, "");
    });
    await opensFreeTab(page);
    await tileOf(page, "Cappuccino").click();
    await expect.poll(() => ref, { timeout: 30_000 }).not.toBe("");
    await settled(page);
    await seen(page.getByRole("button", { name: /^Voltar para comandas/ })).click();
    await settled(page);
    calls.push("| quadro");
    await seen(page.locator("[data-pos-tab-card]").filter({ has: page.locator("span[title]", { hasText: new RegExp(`^\\D*0*${ref}$`) }) })).click();
    await showsTheTab(page);
    await seen(page.getByRole("button", { name: /^Pagamento|^Outras formas|^Cobrar/ })).click();
    calls.push("| tocou em Pagamento");
    await page.waitForTimeout(8000);
    await capture(page, testInfo, `fecha-${size}`);
    console.log(`CHAMADAS ${size}: ${calls.join(" ")}`);
    await expect(seen(page.locator("[data-pos-total]")), "o Pagamento continua aberto").toBeVisible();
    await context.close();
  });
}
