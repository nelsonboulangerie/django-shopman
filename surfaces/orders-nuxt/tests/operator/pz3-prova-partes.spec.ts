// PROVA DESCARTÁVEL: a conta dividida na estação: nota maior e menor, sair e voltar, item a mais, trocar de comanda, validar.
import { expect, test, type Page } from "@playwright/test";
import { cashierAtPos, opensFreeTab, opensPayment, showsTheTab, tileOf } from "./support/pos";
import { capture, settled } from "./support/stack";

const seen = (page: Page, selector: string) => page.locator(selector).filter({ visible: true }).first();
const button = (page: Page, name: string | RegExp) => page.getByRole("button", { name }).filter({ visible: true }).first();
const says = (page: Page, text: string) => expect(page.locator('[role="group"][aria-label="Avisos"]').filter({ visible: true }).first()).toContainText(text.replace(/R\$ /g, "R$\u00a0"));
const change = (page: Page, value: string) => expect(seen(page, "[data-pos-total]")).toContainText(value);

for (const [size, width, height] of [["375", 375, 812], ["820", 820, 1180], ["1366", 1366, 768]] as const) {
  test(`partes na estação ${size}`, async ({ browser }, testInfo) => {
    test.setTimeout(900_000);
    const phone = width < 768;
    const { context, page } = await cashierAtPos(browser, phone);
    await page.setViewportSize({ width, height });
    let ref = "";
    page.on("request", (r) => { if (r.method() === "POST" && r.url().includes("/tabs/save/")) ref = String(r.postDataJSON()?.tab_ref || ref).replace(/^0+/, ""); });
    const pays = async (method: string) => seen(page, `[data-payment-method="${method}"]`).click();
    const note = async (value: number) => button(page, new RegExp(`^Recebi nota de R\\$\\s${value},00`)).click();
    const backToItems = async () => { await button(page, /^Voltar à comanda/).click(); if (phone) await page.keyboard.press("Escape"); };
    await opensFreeTab(page);
    for (let n = 0; n < 3; n += 1) await tileOf(page, "Cappuccino").click();
    await showsTheTab(page);
    await opensPayment(page);
    await button(page, /^Dividir conta/).click();
    await button(page, /^Dividir em 3 pessoas/).click();
    await pays("cash");
    await note(20);
    await change(page, "8,00");
    await says(page, "Peça R$ 12,00 · pessoa 2 de 3");
    await capture(page, testInfo, `estacao-${size}-troco-da-primeira`);
    await pays("cash");
    await note(10);
    await says(page, "Peça mais R$ 2,00 · pessoa 2 de 3");
    await expect(seen(page, "[data-pos-total]")).not.toContainText("Troco");
    await capture(page, testInfo, `estacao-${size}-nota-menor`);
    await pays("debit");
    await says(page, "Peça R$ 12,00 · pessoa 3 de 3");

    // Aos itens, mais um, e de volta: só quem não pagou muda.
    await backToItems();
    await tileOf(page, "Cappuccino").click();
    await showsTheTab(page);
    await opensPayment(page);
    await says(page, "Peça R$ 24,00 · pessoa 3 de 3");
    console.log(`LISTA ${size}: ${(await page.locator("[data-pos-line-owner], [data-pos-part-missing]").filter({ visible: true }).allInnerTexts()).join(" | ")}`);
    await capture(page, testInfo, `estacao-${size}-item-a-mais`);

    // Outra comanda: pergunta, com nome e valor; ficar volta à mesma conta.
    await backToItems();
    await button(page, /^Voltar para comandas/).click();
    await button(page, /Próxima livre/).click();
    const ask = page.getByRole("dialog");
    await expect(ask).toContainText(/Pessoa 1 pagou R\$\s12,00\. Pessoa 2 pagou R\$\s12,00/);
    await page.waitForTimeout(1500); // a animação do diálogo termina
    await capture(page, testInfo, `estacao-${size}-pergunta`);
    await ask.getByRole("button", { name: "Continuar cobrando" }).click();
    console.log(`COMANDA ${size}: ${ref}`);
    await page.locator("[data-pos-tab-card]").filter({ has: page.locator("span[title]", { hasText: new RegExp(`^\\D*0*${ref}$`) }) }).filter({ visible: true }).first().click();
    await settled(page);
    await page.waitForTimeout(3000); // o envio automático à cozinha recarrega a comanda e fecha o Pagamento (main)
    await showsTheTab(page);
    await button(page, /^Pagamento|^Outras formas|^Cobrar/).click();
    await page.waitForTimeout(5000);
    if (!(await page.locator("[data-pos-total]").first().isVisible())) { console.log(`FECHOU ${size}`); await opensPayment(page); }
    await says(page, "Peça R$ 24,00 · pessoa 3 de 3");

    // A última dá R$ 50: o troco da conta é a soma (8 + 26), e a venda fecha.
    await pays("cash");
    await note(50);
    await change(page, "26,00");
    await change(page, "Pessoa 1 já levou");
    await capture(page, testInfo, `estacao-${size}-soma`);
    await button(page, /^Validar/).click();
    await button(page, /^OK, cobrei na maquininha/).click();
    await expect(page.locator("body")).toContainText("Venda concluída", { timeout: 60_000 });
    await expect(page.locator("body")).toContainText(/26,00/);
    const hero = await page.locator('[role="status"]').filter({ hasText: "Confira o troco" }).first().innerText(); // o recibo impresso segue com o total
    expect(hero.replace(/\s+/g, " ")).toMatch(/pessoa 3 de 3.*26,00/i);
    expect(hero).not.toContain("34,00");
    await capture(page, testInfo, `estacao-${size}-resultado`);
    console.log(`RESULTADO ${size}: ${(await page.locator("body").innerText()).replace(/\s+/g, " ").slice(0, 700)}`);
    await context.close();
  });
}
