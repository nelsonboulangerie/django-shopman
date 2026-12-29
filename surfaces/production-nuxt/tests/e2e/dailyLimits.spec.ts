import { expect, test } from "@playwright/test";

// O número digitado vai inteiro, cada item grava por si e o cartão mostra a resposta do servidor.
test("digitar, gravar dois itens ao mesmo tempo e desfazer", async ({ context, page }, testInfo) => {
  test.skip(!["chromium-desktop", "chromium-mobile-manager"].includes(testInfo.project.name), "Os dois extremos de largura.");
  const cookies = { e2e_session: "authed", e2e_scenario: "populated" };
  await context.addCookies(Object.entries(cookies).map(([name, value]) => ({ name, value, domain: "127.0.0.1", path: "/" })));
  const sent: string[] = [];
  const held = Promise.withResolvers<void>();
  await page.route(/\/recipes\/limits\/[a-z]+\/$/, async (route) => {
    const ref = route.request().url().split("/").at(-2)!;
    const { limit, seen } = route.request().postDataJSON();
    const undo = route.request().method() === "DELETE";
    sent.push(`${route.request().method()} ${ref} ${undo ? "" : limit} visto ${seen}`);
    if (ref === "croissant" && !undo) await held.promise;
    const value = undo ? "72" : limit;
    await route.fulfill({ json: { item: {
      ref, name: ref, status: "decided", status_label: "Decidido", current: value, seen: value, suggested: null, headline: "Ainda sem sugestão",
      current_label: `Vale hoje: ${value} por dia`, basis: [], decided_display: `${undo ? "Desfeito" : "Decidido"} por Maysa`, on_sale: ref !== "croissant",
    } } });
  });

  await page.goto("/recipes/limits");
  await page.waitForLoadState("networkidle");
  const croissant = page.locator('[data-daily-limit="croissant"]');
  const pita = page.locator('[data-daily-limit="pita"]');
  await croissant.getByRole("button", { name: "Aprovar 85" }).click();

  await pita.getByRole("button", { name: "Outro número" }).click();
  const field = pita.getByRole("textbox");
  await field.fill("1.000");
  await expect(pita).toContainText("Digite um número maior que zero, sem ponto de milhar.");
  await expect(pita.getByRole("button", { name: "Aprovar este número" })).toBeDisabled();
  await field.fill("10000,5");
  held.resolve();
  await expect(croissant).toContainText("Este item saiu de venda");
  await expect(field).toHaveValue("10000,5");
  await pita.getByRole("button", { name: "Aprovar este número" }).click();
  await expect(pita).toContainText("Vale hoje: 10000,5 por dia");
  await testInfo.attach(`limites-${testInfo.project.name}`, { body: await page.screenshot({ fullPage: true }), contentType: "image/png" });

  await pita.getByRole("button", { name: "Desfazer" }).click();
  await expect(pita).toContainText("Desfeito por Maysa");
  await expect(pita.getByRole("button", { name: "Desfazer" })).toHaveCount(0);
  expect(sent).toEqual(["POST croissant 85 visto 144", "POST pita 10000,5 visto 72", "DELETE pita  visto 10000,5"]);
});
