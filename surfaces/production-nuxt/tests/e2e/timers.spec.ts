// #2391 e WP-F21: a página de Timers da bancada. Disparar uma etiqueta põe o timer
// correndo na lista; no celular, com mais etiquetas do que cabe na tela, o "Tem mais
// abaixo" do kit avisa e leva ao fim, onde ficam os timers correndo.
import { expect, test } from "@playwright/test";

const cookie = (name: string, value: string) => ({ name, value, domain: "127.0.0.1", path: "/" });

test.beforeEach(async ({ context, page }) => {
  await context.addCookies([cookie("e2e_session", "authed"), cookie("e2e_scenario", "populated")]);
  await page.emulateMedia({ reducedMotion: "reduce" });
});

test("disparar uma etiqueta põe o timer correndo", async ({ page }) => {
  await page.goto("/timers");
  await expect(page.getByText("Nenhum timer correndo.", { exact: false })).toBeVisible();

  await page.getByRole("button", { name: /^Disparar Croissant, 18/ }).click();

  await expect(page.getByText("Nenhum timer correndo.", { exact: false })).toHaveCount(0);
  await expect(page.locator("main").getByText("Croissant", { exact: true }).last()).toBeVisible();
});

test("no celular, o Tem mais abaixo avisa e leva ao fim", async ({ page }, testInfo) => {
  test.skip(testInfo.project.name !== "chromium-mobile-manager", "a dobra que importa é a do celular");
  await page.goto("/timers");
  const hint = page.locator("[data-more-below]");
  await expect(hint).toBeVisible();
  // A dica entra com transição: a foto espera o chevron, que é o que se toca.
  await expect(page.locator("[data-more-below-jump]")).toBeVisible();
  await page.waitForTimeout(400);
  await page.screenshot({ path: testInfo.outputPath("timers-375-tem-mais-abaixo.png") });

  await page.locator("[data-more-below-jump]").click();

  await expect(page.getByText("Nenhum timer correndo.", { exact: false })).toBeInViewport();
  await expect(hint).toHaveCount(0);
});
