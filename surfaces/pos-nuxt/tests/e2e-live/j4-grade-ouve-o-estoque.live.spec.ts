// JORNADA J4 — a grade ouve o estoque (EXCELENCIA-PDV WP-E4, P1-2).
//
// Dois dispositivos do mesmo balcão. A Fran vende a última unidade de um pão no
// dispositivo A; o dispositivo B, sem ninguém tocar nele, mostra o tile do pão
// "Esgotado" em até 5 s. Antes do WP-E4 o PDV não assinava o estoque: o selo só
// mudava quando o próprio balcão vendia ou salvava, e o cabeçalho dizia "Ao vivo".
// O mesmo B continua vendendo o que é feito na hora (o café): esgotar o pão não
// trava a grade.
//
// O estado se prepara pela tela, sem banco e sem preparo à mão (#5483): a Fran lê no
// tile do A quantas unidades restam ("Restam N", o saldo do seed na vitrine) e vende
// todas menos uma, em dinheiro. A Gerente inicia o B no mesmo posto e opera nele. O
// login é o da fixture (Gerente com senha, vínculo, trava, PIN), o de toda jornada.
// Esgota o pão: numa segunda passada no mesmo banco, rode com seed novo ou outro
// `PDV_LIVE_LAST_UNIT`. Como rodar: README.md desta pasta.
import type { Page } from "@playwright/test";

import {
  capture,
  cast,
  expect,
  lockDevice,
  managerBindsStation,
  managerSignsIn,
  newDevice,
  operatorUnlocksWithPin,
  seesTabs,
  test,
} from "./support/operator";

const LAST_UNIT = process.env.PDV_LIVE_LAST_UNIT || "Baguete Gergelim";
const MADE_TO_ORDER = process.env.PDV_LIVE_MADE_TO_ORDER || "Cappuccino";
// O roteiro do plano: "em até 5 s, sem toque".
const LIVE_BUDGET_MS = 5_000;

function exact(text: string) {
  return new RegExp(text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
}

async function openFreshTab(page: Page) {
  await expect(async () => {
    const back = page.getByRole("button", { name: "Voltar para comandas" });
    if (await back.isVisible().catch(() => false)) await back.click();
    const fresh = page.getByRole("button", { name: /Nova venda/ }).locator("visible=true").first();
    if (await fresh.isVisible().catch(() => false)) await fresh.click();
    await page.getByRole("button", { name: /Próxima livre/ }).click({ timeout: 3000 });
    await page.getByPlaceholder(/Buscar produto/).waitFor({ timeout: 3000 });
  }).toPass({ timeout: 30_000 });
}

/** O tile do produto na grade, com a busca filtrando só ele. */
async function tileOf(page: Page, name: string) {
  await page.getByPlaceholder(/Buscar produto/).fill(name);
  const tile = page.locator("button[data-pos-product]").filter({ hasText: exact(name) }).first();
  await tile.waitFor({ timeout: 15_000 });
  return tile;
}

/** Quantas unidades o tile diz que restam: o número aparece no hover ("Restam 12", "Resta 1"). */
async function unitsLeft(page: Page, name: string): Promise<number> {
  const tile = await tileOf(page, name);
  await expect(tile, `${name} precisa começar com saldo na vitrine do seed`).toBeEnabled();
  await tile.hover();
  const pill = tile.locator("[data-pos-product-units-left]");
  await expect(pill, `${name} precisa dizer quantas restam (pronto na vitrine)`).toBeVisible({ timeout: 15_000 });
  const left = Number(((await pill.innerText()).match(/\d+/) ?? ["0"])[0]);
  expect(left, `${name}: o saldo da vitrine`).toBeGreaterThan(0);
  return left;
}

/** Lança `qty` unidades do tile, uma por toque, conferindo o número no pedido. */
async function adds(page: Page, name: string, qty: number) {
  const tile = await tileOf(page, name);
  for (let n = 1; n <= qty; n += 1) {
    await tile.click();
    await expect(tile.locator(`[aria-label="${n} no pedido"]`)).toBeVisible({ timeout: 15_000 });
  }
}

/** Recebe em dinheiro e valida; devolve a hora do toque em Validar. */
async function paysInCash(page: Page): Promise<number> {
  await page.getByRole("button", { name: /^Pagamento|^Outras formas|^Cobrar/ }).locator("visible=true").first().click();
  await page.getByRole("button", { name: /^Dinheiro/ }).and(page.locator(":enabled")).locator("visible=true").first().click();
  await page.getByRole("button", { name: /^Validar/ }).and(page.locator(":enabled")).locator("visible=true").first().click({ timeout: 30_000 });
  return Date.now();
}

test.describe("J4 A grade ouve o estoque · 1366 px", () => {
  test.use({ device: "counter" });

  test("a última unidade vendida num dispositivo vira Esgotado no outro, sem toque", async (
    { browser, cashierAtCounter: a },
    testInfo,
  ) => {
    test.setTimeout(10 * 60_000);

    // O B: a Gerente inicia um segundo dispositivo no mesmo posto e opera nele.
    const context = await newDevice(browser, "counter");
    const b = await context.newPage();
    await managerSignsIn(b);
    await managerBindsStation(b);
    await lockDevice(b);
    await operatorUnlocksWithPin(b, cast.manager);
    await seesTabs(b);
    // O cabeçalho só diz "Ao vivo" com o push de pé: é a promessa que este WP cumpre.
    // O selo mostra só a hora da leitura; "Ao vivo" é o nome acessível dele.
    await expect(b.getByRole("status", { name: /^Ao vivo/ }).first()).toBeVisible({ timeout: 30_000 });

    // O preparo, pela tela: a Fran vende no A tudo menos a última unidade.
    await openFreshTab(a);
    const left = await unitsLeft(a, LAST_UNIT);
    if (left > 1) {
      await adds(a, LAST_UNIT, left - 1);
      await paysInCash(a);
      await expect(a.getByRole("button", { name: /Nova venda/ }).locator("visible=true").first()).toBeVisible({ timeout: 60_000 });
      await openFreshTab(a);
    }
    expect(await unitsLeft(a, LAST_UNIT), `${LAST_UNIT}: sobra uma`).toBe(1);
    await capture(a, testInfo, "a-resta-1");

    await openFreshTab(b);
    const tileB = await tileOf(b, LAST_UNIT);
    await expect(tileB).toBeEnabled();
    await capture(b, testInfo, "b-antes");

    // A Fran vende a última unidade no A, em dinheiro.
    await adds(a, LAST_UNIT, 1);
    const sold = await paysInCash(a);

    // O B não é tocado. O tile vira "Esgotado" sozinho.
    await expect(tileB).toBeDisabled({ timeout: LIVE_BUDGET_MS });
    await expect(tileB).toContainText("Esgotado", { timeout: 1000 });
    const ms = Date.now() - sold;
    console.log(`B mostrou "Esgotado" ${ms} ms depois da venda no A, sem toque`);
    await capture(b, testInfo, "b-depois");
    expect(ms).toBeLessThanOrEqual(LIVE_BUDGET_MS);

    // O feito na hora continua vendendo no B: esgotar o pão não trava a grade.
    const coffee = await tileOf(b, MADE_TO_ORDER);
    await expect(coffee).toBeEnabled();
    await coffee.click();
    await expect(b.getByText(exact(MADE_TO_ORDER)).first()).toBeVisible();
    await context.close();
  });
});
