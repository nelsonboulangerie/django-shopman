import { expect, test } from "@playwright/test";

// PDV, Fim do dia, 375 px (#3352): a etapa atual está sempre à vista. A régua é o
// stepper do kit (DEV-2026-1446), o mesmo da Nova encomenda: no celular as três etapas
// cabem na faixa (só o número) e a atual se diz por extenso logo abaixo, sem rolar. Na
// mesa, o `compact` do kit: o rótulo AO LADO do círculo, numa faixa baixa (o desenho do
// Fim do dia que o dono preferiu, 19/12). A trava pega a anatomia do Nuxt UI mudando
// num upgrade e o rótulo voltando para baixo do círculo.
test("fim do dia a 375 px: as três etapas cabem e a atual se diz abaixo", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto("/session/closing");
  const steps = page.locator("[data-closing-steps]");
  await expect(steps).toBeVisible({ timeout: 90_000 });
  const triggers = steps.locator("[data-slot='trigger']");
  await expect(triggers).toHaveCount(3);
  for (const trigger of await triggers.all()) {
    const box = await trigger.boundingBox();
    expect(box).not.toBeNull();
    expect(box!.x).toBeGreaterThanOrEqual(0);
    expect(box!.x + box!.width).toBeLessThanOrEqual(375);
  }
  await expect(steps.locator("[data-slot='stepper-shell'] > p")).toHaveText("1. Fechar caixa · contagem cega");
  await expect(steps.locator("[data-slot='stepper-shell'] > p")).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
});

test("fim do dia a 1280 px: cada rótulo ao lado do seu círculo, numa faixa baixa", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("/session/closing");
  const steps = page.locator("[data-closing-steps]");
  await expect(steps).toBeVisible({ timeout: 90_000 });
  const items = await steps.locator("[data-slot='item']").all();
  expect(items).toHaveLength(3);
  for (const item of items) {
    const circle = (await item.locator("[data-slot='trigger']").boundingBox())!;
    const title = (await item.locator("[data-slot='title']").boundingBox())!;
    expect(title.x, "o rótulo começa depois do círculo").toBeGreaterThanOrEqual(circle.x + circle.width);
    expect(title.y, "o rótulo na altura do círculo, não abaixo").toBeLessThan(circle.y + circle.height);
  }
  const bar = (await steps.boundingBox())!;
  expect(bar.height, "a faixa das etapas não passa da antiga (64 px)").toBeLessThanOrEqual(64);
});
