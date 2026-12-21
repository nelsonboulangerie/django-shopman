import { expect, test, type BrowserContext, type Page } from "@playwright/test";

import { backToStackTime, controlDir, shopDate, shopDayLabel, shopInstant, travelTo } from "./support/clock";
import { lockDevice, managerReleasesDevice, operatorUnlocksWithPin } from "./support/operator";
import { capture, cast, device, settled, type Size } from "./support/stack";

// J-P6 (WP-F19, P1-09): a virada do dia. Quem produz deixa a Produção aberta no tablet da
// bancada e no celular às 23h57, com um lote de hoje em produção. À 0h01, sem ninguém
// tocar na tela, ela passa a "Hoje" do dia novo e mostra, numa linha só, "N lotes de ontem
// ainda em produção · Ver". O "Ver" leva ao dia de ontem, e confirmar um lote dali avisa
// "Este lote é de DD/MM." (só abre o painel: nada é confirmado).
//
// O relógio de teste da pilha (OPERATOR_CONTROL_DIR) vira o Django; o Playwright vira o
// relógio dos navegadores. Confirma um lote planejado de hoje do seed, então roda uma vez
// por lote a confirmar no seed.
test.skip(!controlDir, "pede o relógio de teste da pilha (OPERATOR_CONTROL_DIR; README)");
test.afterAll(() => backToStackTime());

const today = shopDate(0);
const tomorrow = shopDate(1);
const YESTERDAY_LINE = /\d+ lotes? de ontem ainda em produção/;
// O tique do dia é de 15 s, e a leitura do quadro do dia novo leva até 25 s na pilha local
// carregada (medido em 28/11): a jornada espera o aviso por 90 s.
const ROLLOVER_BUDGET = 90_000;

async function kitchenOn(size: Size, browser: Parameters<typeof device>[0], baseURL: string, at: string) {
  const context = await device(browser, size, baseURL);
  await context.clock.install({ time: new Date(at) });
  const page = await context.newPage();
  await managerReleasesDevice(page);
  await lockDevice(page);
  await operatorUnlocksWithPin(page, cast.production);
  return { context, page };
}

// O rótulo do dia por extenso ("Hoje, ter 24/11"); no celular ele mora escondido atrás
// do curto, então a jornada lê o texto, não a visibilidade.
function dayLabel(page: Page) {
  return page.locator("[data-period-label-full]").first();
}

function yesterdayAlert(page: Page) {
  return page.locator("[data-page-header-alerts]").filter({ hasText: YESTERDAY_LINE });
}

test("J-P6: à meia-noite a tela vira o dia e o lote de ontem aparece", async ({ browser, baseURL }, testInfo) => {
  const contexts: BrowserContext[] = [];
  backToStackTime();
  const lateNight = shopInstant(today, 23, 50);
  await travelTo(lateNight);

  // ── 23h50: a Produção entra no tablet e no celular, e confirma um lote de hoje ──────
  const tablet = await kitchenOn("tablet", browser, baseURL!, lateNight);
  const phone = await kitchenOn("phone", browser, baseURL!, lateNight);
  contexts.push(tablet.context, phone.context);

  await tablet.page.goto("/");
  await settled(tablet.page);
  const open = tablet.page.getByRole("button", { name: /^Confirmar \D/ }).first();
  await expect(open, "nenhum lote de hoje a confirmar: rode o seed de novo").toBeVisible();
  await open.click();
  const panel = tablet.page.getByRole("complementary", { name: "Confirmar o previsto" });
  await expect(panel).toBeVisible();
  await expect(panel.locator("[data-lot-day-notice]"), "o lote de hoje não avisa de dia").toHaveCount(0);
  await panel.getByRole("button", { name: /^Confirmar \d/ }).click();
  await expect(panel).toBeHidden();

  // ── 23h57: a tela diz hoje, sem aviso de ontem ─────────────────────────────────────
  await travelTo(shopInstant(today, 23, 57), contexts);
  await phone.page.goto("/");
  for (const page of [tablet.page, phone.page]) {
    await settled(page);
    await expect(dayLabel(page)).toHaveText(`Hoje, ${shopDayLabel(today)}`);
    await expect(yesterdayAlert(page)).toHaveCount(0);
  }
  await capture(tablet.page, testInfo, "2357-tablet-hoje");
  await capture(phone.page, testInfo, "2357-celular-hoje");

  // ── 0h01: ninguém toca; a tela vira o dia e o lote de ontem aparece ─────────────────
  await travelTo(shopInstant(tomorrow, 0, 1), contexts);
  for (const page of [tablet.page, phone.page]) {
    await expect(dayLabel(page)).toHaveText(`Hoje, ${shopDayLabel(tomorrow)}`, { timeout: ROLLOVER_BUDGET });
    await expect(yesterdayAlert(page)).toBeVisible({ timeout: ROLLOVER_BUDGET });
    await expect(yesterdayAlert(page)).not.toContainText(/abert|fechad/i);
  }
  await capture(tablet.page, testInfo, "0001-tablet-virou-o-dia");
  await capture(phone.page, testInfo, "0001-celular-virou-o-dia");

  // ── "Ver" leva a ontem; confirmar um lote de lá diz de que dia ele é ───────────────
  await yesterdayAlert(tablet.page).getByRole("button", { name: "Ver", exact: true }).click();
  await settled(tablet.page);
  await expect(dayLabel(tablet.page)).toHaveText(`Ontem, ${shopDayLabel(today)}`);
  const other = tablet.page.getByRole("button", { name: /^Confirmar \D/ }).first();
  if (await other.isVisible().catch(() => false)) {
    await other.click();
    const otherPanel = tablet.page.getByRole("complementary", { name: "Confirmar o previsto" });
    const [, month, day] = today.split("-");
    await expect(otherPanel.locator("[data-lot-day-notice]")).toHaveText(`Este lote é de ${day}/${month}.`);
    await capture(tablet.page, testInfo, "0001-tablet-lote-de-ontem");
    await otherPanel.getByRole("button", { name: "Fechar", exact: true }).first().click();
    await expect(otherPanel).toBeHidden();
  } else {
    testInfo.annotations.push({ type: "fora", description: "nenhum lote de ontem a confirmar: o aviso do lote não foi visto" });
  }

  for (const context of contexts) await context.close();
});
