// JORNADAS J10 e J1 (WP-E11): a Gerente fecha o caixa, a Caixa abre o seguinte.
//
// J10: a Fran manda um espresso à cozinha numa comanda e não cobra. A Joyce (Gerente)
// fecha o caixa: o diálogo nomeia a comanda que foi à cozinha e não foi paga, ela
// conta e fecha. O fechamento do dia lê o turno com as causas prováveis, e a
// diferença NÃO vem para ela (só para quem audita). J1: a Fran abre o caixa seguinte
// com o fundo de troco, e a comanda continua no quadro, para ser cobrada.
//
// Uma jornada só, no balcão (1366 px): fechar e abrir é o mesmo caixa do seed, e as
// outras jornadas precisam dele aberto. Como rodar: README.md desta pasta.
import {
  capture,
  cast,
  expect,
  lockDevice,
  operatorUnlocksWithPin,
  seesTabs,
  settled,
  stack,
  test,
  type Page,
} from "./support/operator";

async function firesEspressoAndLeaves(page: Page): Promise<void> {
  await expect(async () => {
    await page.getByRole("button", { name: /Próxima livre/ }).first().click({ timeout: 3000 });
    await page.getByPlaceholder(/Buscar produto/).locator("visible=true").first().waitFor({ timeout: 3000 });
  }).toPass({ timeout: 30_000 });
  await page.getByPlaceholder(/Buscar produto/).locator("visible=true").first().fill("Espresso");
  await page.locator("button[data-pos-product]").filter({ hasText: /^.*Espresso/ }).first().click({ timeout: 15_000 });
  await page.getByRole("button", { name: /Enviar à cozinha/ }).locator("visible=true").first().click({ timeout: 15_000 });
  // O selo da linha muda quando a cozinha recebe.
  await expect(page.getByText(/cozinha/i).locator("visible=true").first()).toBeVisible({ timeout: 30_000 });
}

test.describe("J10 Fechar o caixa e J1 Abrir o caixa · 1366 px", () => {
  test.use({ device: "counter" });

  test("a comanda na cozinha aparece pelo nome, a gerência fecha, a Caixa abre", async ({ cashierAtCounter: page }, testInfo) => {
    await firesEspressoAndLeaves(page);
    await capture(page, testInfo, "comanda-na-cozinha");

    // A Gerente assume o dispositivo e abre o fechamento da gaveta.
    await lockDevice(page);
    await operatorUnlocksWithPin(page, cast.manager);
    await page.goto("/session?close=1");
    await settled(page);
    const dialog = page.getByRole("dialog", { name: "Fechar caixa" });
    await expect(dialog).toBeVisible({ timeout: 30_000 });
    const pendencies = dialog.locator("[data-close-shift-pendencies]");
    await expect(pendencies).toBeVisible({ timeout: 30_000 });
    await expect(pendencies.locator('[data-close-shift-pendency="kitchen_tab"]').first()).toContainText(/Comanda .+: Foi à cozinha e não foi paga/);
    await capture(page, testInfo, "pendencia-pelo-nome");

    // Conta e fecha. A contagem segue cega: nenhum esperado no diálogo.
    await expect(dialog).not.toContainText(/esperado: R\$/i);
    await dialog.getByLabel("Valor contado").fill("100,00");
    await dialog.getByRole("button", { name: "Conferir e fechar" }).click();
    await dialog.getByRole("button", { name: "Fechar o caixa" }).click();
    await expect(dialog).toBeHidden({ timeout: 60_000 });
    await capture(page, testInfo, "caixa-fechado");

    // O fechamento do dia lê o turno: quem fechou e as causas; a diferença não vem
    // para a gerência (só para quem audita).
    const response = await page.request.get(`${stack.pos}/api/v1/backstage/closing/`);
    expect(response.ok()).toBeTruthy();
    const review = ((await response.json()).closing?.cash_review ?? []) as Array<{ closed_display: string; difference_display?: string }>;
    expect(review.length).toBeGreaterThan(0);
    const last = review[review.length - 1]!;
    expect(last.closed_display).toMatch(/^Fechado às /);
    expect(last.difference_display ?? "").toBe("");

    // J1: a Caixa abre o caixa seguinte com o fundo de troco.
    await lockDevice(page);
    await operatorUnlocksWithPin(page, cast.cashier);
    await page.goto("/session?open=1");
    await settled(page);
    const opening = page.getByRole("dialog", { name: "Abrir caixa" });
    await expect(opening).toBeVisible({ timeout: 30_000 });
    await opening.getByLabel("Fundo de troco").fill("100,00");
    await opening.getByRole("button", { name: "Abrir caixa e vender" }).click();
    await seesTabs(page);
    await capture(page, testInfo, "caixa-aberto");
  });
});
