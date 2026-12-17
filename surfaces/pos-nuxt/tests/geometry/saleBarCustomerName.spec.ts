import { expect, test, type Page } from "@playwright/test";

// O NOME DO CLIENTE CABE INTEIRO NA BARRA DA VENDA DO BALCÃO (#5486). A 1366 px a barra
// mora entre a barra lateral e a comanda (25rem) e tem uns 740 px. Na encomenda de
// entrega para amanhã com horário, como na J11, ela leva o modo (Balcão, Encomendas), o
// número "#1010" renomeável, o cliente, "Amanhã, a partir das 9h" e "Entrega · Centro".
// O chip Cliente é o único que encolhe, e "Maria Santos" saía "Maria S…" no Chromium do
// Linux (run 50141447010): o lápis do título e o traço depois dele, enfeites, ocupavam a
// folga do nome. Na barra sem teclas (abaixo de 50rem) os dois saem.
//
// A medida é a do balcão, que é Linux: o hinting da fonte fica LIGADO neste arquivo (a
// trava de geometria o desliga para calibrar pelo macOS, `playwright.geometry.config.ts`),
// porque é ele que arredonda cada glifo para cima e come a folga. Um nome comprido ainda
// corta, com reticências e o nome inteiro no `title` (regra da casa); um nome curto, não.
test.use({ launchOptions: { args: [] } });

async function openOrder(page: Page) {
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.route(/\/api\/v1\/backstage\/pos\/(\?.*)?$/, async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    body.pos.checkout.capabilities.tab_manipulation = { rename_action_ref: "rename_tab" };
    await route.fulfill({ response, json: body });
  });
  // A comanda 12 do mock abre como encomenda com entrega para amanhã (`MOCK_ADDRESS=1`);
  // aqui ela ganha o que a J11 mostra: a Maria, o número da casa, o horário e o bairro.
  await page.route(/\/api\/v1\/backstage\/pos\/tabs\/12\/open\//, async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    await route.fulfill({
      response,
      json: {
        ...body,
        tab_display: "1010",
        tab_number: "1010",
        customer_name: "Maria Santos",
        delivery_time_slot: "slot-09",
        delivery_address: "Rua Sergipe",
        delivery_address_structured: { route: "Rua Sergipe", street_number: "890", neighborhood: "Centro", city: "Londrina", state_code: "PR" },
      },
    });
  });
  await page.goto("/");
  await page.getByRole("button", { name: /#12/ }).first().click();
  const bar = page.locator("[data-pos-sale-bar]");
  await expect(bar.locator("[data-pos-tab-title]")).toContainText("#1010");
  await expect(bar.locator("[aria-label='Renomear comanda']")).toBeVisible();
  await expect(bar.locator("[data-context-entry='schedule']")).toContainText("Amanhã, a partir das 9h");
  await expect(bar.locator("[data-context-entry='fulfillment']")).toContainText("Entrega · Centro");
  await page.evaluate(() => document.fonts.ready);
  return bar;
}

test("barra da venda 1366x768, encomenda de entrega com horário: \"Maria Santos\" inteiro", async ({ page }) => {
  const bar = await openOrder(page);
  const name = bar.locator("[data-context-entry='customer'] span[title='Maria Santos']");
  await expect(name).toHaveText("Maria Santos");
  // A medida vai para o log da CI: quanto o nome pede, quanto tem e a folga que sobra
  // depois do último chip (o que um nome um pouco maior ainda tem para crescer).
  const fit = await name.evaluate((el) => {
    const header = el.closest("[data-pos-sale-bar]")!.firstElementChild!;
    const chips = Array.from(header.querySelectorAll("[data-context-entry]"));
    const last = chips[chips.length - 1]!.getBoundingClientRect().right;
    return { scroll: el.scrollWidth, client: el.clientWidth, spare: Math.round(header.getBoundingClientRect().right - last) };
  });
  console.log(`MEDIDA nome ${JSON.stringify(fit)}`);
  expect(fit.scroll, `"Maria Santos" cortado: precisa de ${fit.scroll} px e tem ${fit.client} px`).toBeLessThanOrEqual(fit.client);
  expect(await bar.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
});
