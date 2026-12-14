import { expect, test } from "@playwright/test";

// Os endereços da Central (#2473): a página é uma só (`/`). Endereço que não existe mostra a
// página de erro do kit, com a saída; `/support` e `/shortcuts/<app>` são rotas do servidor.
test.describe("Central — endereços", () => {
  test("endereço que não existe responde 404 e mostra a saída", async ({ page }) => {
    const response = await page.goto("/nao-existe");
    expect(response?.status()).toBe(404);
    await expect(page.getByRole("heading", { name: "Esta página não existe" })).toBeVisible();
    await expect(page.locator("[data-hub-app-link]")).toHaveCount(0);

    await page.getByRole("button", { name: "Voltar ao início" }).click();
    await expect(page.locator("[data-hub-app-link]").first()).toBeVisible();
  });

  test("/support e /shortcuts/<app> seguem sendo redirecionamentos do servidor", async ({ page }) => {
    const support = await page.request.get("/support", { maxRedirects: 0 });
    expect(support.status()).toBe(302);
    expect(support.headers().location).toBe("/?support=1");

    const shortcut = await page.request.get("/shortcuts/orders", { maxRedirects: 0 });
    expect(shortcut.status()).toBe(302);
  });
});
