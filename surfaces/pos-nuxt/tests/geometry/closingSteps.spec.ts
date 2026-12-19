import { expect, test } from "@playwright/test";

// PDV, Fim do dia, 375 px (#3352): a etapa atual está sempre à vista. A régua é o
// stepper do kit (DEV-2026-1446), o mesmo da Nova encomenda: no celular as três etapas
// cabem na faixa (só o número) e a atual se diz por extenso logo abaixo, sem rolar.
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
  await expect(steps.getByText("1. Fechar caixa.", { exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
});
