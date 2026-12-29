import { expect, test } from "@playwright/test";

const cash_review = [{ shift_id: 4, terminal_label: "PDV", closed_display: "", counted_display: "R$ 80,00", causes: [] }];
for (const width of [375, 1280]) {
  test(`dia fechado a ${width} px: a conferência do dono acima da produção e da contagem`, async ({ page }) => {
    await page.route("**/api/v1/backstage/closing/**", async (route) => {
      const { closing } = await (await route.fetch()).json();
      await route.fulfill({ json: { closing: { ...closing, already_closed: true, cash_review } } });
    });
    await page.setViewportSize({ width, height: 800 });
    await page.goto("/session/closing");
    const review = page.locator("[data-closing-cash-review]");
    await expect(review).toBeInViewport({ timeout: 90_000 });
    const top = (await review.boundingBox())!.y;
    for (const below of ["#pending-production-title", "#day-production-title", "[data-closing-count]"]) {
      expect((await page.locator(below).boundingBox())!.y, below).toBeGreaterThan(top);
    }
  });
}
