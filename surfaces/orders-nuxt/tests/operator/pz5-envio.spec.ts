// PROVA DESCARTÁVEL: a resposta do envio com o Pagamento aberto (A), e o botão da barra do celular (B).
import { expect, test, type Locator } from "@playwright/test";
import { cashierAtPos, opensFreeTab, showsTheTab, tileOf } from "./support/pos";
import { capture, settled } from "./support/stack";
const seen = (l: Locator) => l.filter({ visible: true }).first();
const item = async (page: Parameters<typeof opensFreeTab>[0]) => {
  let ref = "";
  page.on("request", (r) => { if (r.method() === "POST" && r.url().includes("/tabs/save/")) ref = String(r.postDataJSON()?.tab_ref || ref).replace(/^0+/, ""); });
  await opensFreeTab(page);
  await tileOf(page, "Cappuccino").click();
  await expect.poll(() => ref, { timeout: 30_000 }).not.toBe("");
  await settled(page);
  return ref;
};
for (const [size, width, height] of [["375", 375, 812], ["1366", 1366, 768]] as const) test(`A envio lento, Pagamento aberto ${size}`, async ({ browser }, testInfo) => {
  test.setTimeout(200_000);
  const { context, page } = await cashierAtPos(browser, width < 768);
  await page.setViewportSize({ width, height });
  await item(page);
  let answered = false;
  await page.route("**/tabs/fire/**", async (route) => { const response = await route.fetch(); await page.waitForTimeout(6000); await route.fulfill({ response }); answered = true; });
  await seen(page.getByRole("button", { name: /^Enviar à cozinha/ })).click();
  if (width < 768) await page.locator("[data-operator-action-bar-secondary]").click();
  await seen(page.locator("[data-pos-primary]")).click();
  await seen(page.locator('[data-payment-method="cash"]')).click();
  const line = page.locator('button[aria-label^="Editar "]').filter({ hasText: "Dinheiro" });
  await expect(line).toHaveCount(1);
  expect(answered, "a forma foi lançada antes da resposta").toBe(false);
  await expect.poll(() => answered, { timeout: 20_000 }).toBe(true);
  await page.waitForTimeout(2500);
  await capture(page, testInfo, `envio-${size}`);
  console.log(`ENVIO ${size}: pagamento ${await page.locator("[data-pos-total]").count()} formas ${await line.count()}`);
  await expect(seen(page.locator("[data-pos-total]")), "o Pagamento fechou sozinho").toBeVisible();
  await expect(line, "a forma lançada sumiu").toHaveCount(1);
  await context.close();
});
test("B o botão da barra não muda de papel ao abrir a comanda", async ({ browser }, testInfo) => {
  test.setTimeout(200_000);
  const { context, page } = await cashierAtPos(browser, true);
  await page.setViewportSize({ width: 375, height: 812 });
  const ref = await item(page);
  await seen(page.getByRole("button", { name: /^Voltar para comandas/ })).click();
  await settled(page);
  const sent: string[] = [];
  page.on("request", (r) => { if (r.url().includes("/tabs/fire/")) sent.push(r.url()); });
  await page.evaluate(() => {
    const log: string[] = []; (window as never as { barLog: string[] }).barLog = log;
    const look = () => { const el = document.querySelector<HTMLButtonElement>("[data-operator-action-bar-action]");
      if (el) { const box = el.getBoundingClientRect(); const now = `${el.innerText.trim() || el.title} | ${Math.round(box.left)},${Math.round(box.top)},${Math.round(box.width)}x${Math.round(box.height)} | ${el.disabled ? "parado" : "age"}`; if (log.at(-1) !== now) log.push(now); if (el.disabled) el.click(); }
      requestAnimationFrame(look); };
    look();
  });
  await seen(page.locator("[data-pos-tab-card]").filter({ has: page.locator("span[title]", { hasText: new RegExp(`^\\D*0*${ref}$`) }) })).click();
  await showsTheTab(page); await settled(page); await page.waitForTimeout(3000);
  const log = await page.evaluate(() => (window as never as { barLog: string[] }).barLog);
  console.log(`BARRA:\n${log.join("\n")}\nENVIOS ${sent.length}`);
  await capture(page, testInfo, "barra-375");
  expect(sent).toEqual([]);
  expect(log.filter((entry) => entry.startsWith("Pagamento"))).toEqual([]);
  expect(new Set(log.map((entry) => entry.split(" | ")[1])).size).toBe(1);
  await context.close();
});
