import { expect, test, type Page } from "@playwright/test";

// @ts-expect-error módulo JS puro, serializado e injetado na página como está.
import { findClippedText, violatesHouseRule } from "../../../operator-kit/tests/support/clippedText.js";

// OS ENDEREÇOS CADASTRADOS DO CLIENTE NÃO CORTAM NO BALCÃO (#2776). A lista nasceu no
// funil novo da encomenda (#2774): no assistente, na etapa "Onde entregar?", e no
// diálogo de Recebimento (F8). A sonda de texto cortado (`e2e-live/copy-overflow`)
// nunca a mediu. Esta trava mede as duas telas com o mesmo critério da sonda
// (`findClippedText` e `violatesHouseRule`: ação e aviso nunca cortam; dado do usuário
// só corta com o texto inteiro no `title`), nas três larguras de balcão e com a barra
// lateral aberta (o padrão) e compacta.
//
// A medida é a do balcão, que é Linux: o hinting da fonte fica LIGADO neste arquivo (a
// trava de geometria o desliga para calibrar pelo macOS, `playwright.geometry.config.ts`),
// porque é ele que arredonda cada glifo para cima e come a folga (#5486).
test.use({ launchOptions: { args: [] } });

const VIEWPORTS = [
  { width: 1366, height: 768 },
  { width: 1280, height: 800 },
  { width: 1024, height: 768 },
] as const;

// O botão da barra diz o PRÓXIMO estado (`SUITE_RAIL_NEXT` do kit): com a barra aberta
// ele oferece compactar; com ela compacta, ocultar.
const RAILS = [
  { name: "aberta", toggle: "Compactar a barra lateral" },
  { name: "compacta", toggle: "Ocultar a barra lateral" },
] as const;

// A Maria Santos do seed (`_seed_addresses`): Casa, o salvo de pedido de entrega (sem
// etiqueta) e Trabalho. O quarto é o comprido, de etiqueta própria, como o de um
// cliente vindo do iFood: rua longa, complemento longo e bairro de duas palavras.
const PLACE = { city: "Londrina", state: "Paraná", state_code: "PR", country: "Brasil", country_code: "BR", delivery_instructions: "", place_id: "", latitude: null, longitude: null };
const ADDRESSES = [
  { ...PLACE, id: 1, label: "Casa", label_key: "home", label_custom: "", is_default: true, formatted_address: "Rua Belo Horizonte, 540, Apto 12 - Centro, Londrina - PR, 86020-060", route: "Rua Belo Horizonte", street_number: "540", complement: "Apto 12", neighborhood: "Centro", postal_code: "86020-060" },
  { ...PLACE, id: 2, label: "", label_key: "other", label_custom: "", is_default: false, formatted_address: "Rua Sergipe, 890 - Centro, Londrina - PR, 86010-360", route: "Rua Sergipe", street_number: "890", complement: "", neighborhood: "Centro", postal_code: "86010-360" },
  { ...PLACE, id: 3, label: "Trabalho", label_key: "work", label_custom: "", is_default: false, formatted_address: "Av. Higienópolis, 350, Sala 201 - Higienópolis, Londrina - PR, 86020-080", route: "Av. Higienópolis", street_number: "350", complement: "Sala 201", neighborhood: "Higienópolis", postal_code: "86020-080" },
  { ...PLACE, id: 4, label: "Casa da mãe", label_key: "other", label_custom: "Casa da mãe", is_default: false, formatted_address: "Avenida Juscelino Kubitschek, 1234, Bloco B Apartamento 1203 Fundos - Jardim Higienópolis, Londrina - PR, 86020-000", route: "Avenida Juscelino Kubitschek", street_number: "1234", complement: "Bloco B Apartamento 1203 Fundos", neighborhood: "Jardim Higienópolis", postal_code: "86020-000" },
];

type Finding = { kind: string; role: string; titled: boolean; text: string; width: number; needed: number; selector: string; mark: number };

/** O que corta DENTRO de `scope` (a sonda varre a página; aqui vale a tela da issue). */
async function clippedIn(page: Page, scope: string) {
  await page.evaluate(() => document.fonts.ready);
  const found = (await page.evaluate(findClippedText, { mark: true })) as Finding[];
  const inside = await page.evaluate((selector) => Array.from(document.querySelectorAll(`${selector} [data-clipped-text]`))
    .map((el) => Number(el.getAttribute("data-clipped-text"))), scope);
  await page.evaluate(() => document.querySelectorAll("[data-clipped-text]").forEach((el) => el.removeAttribute("data-clipped-text")));
  return found.filter((f) => inside.includes(f.mark)).filter(violatesHouseRule);
}

/** Cada endereço da lista: a largura da linha e em quantas linhas o texto quebra (vai para o log). */
async function rows(page: Page, scope: string) {
  return page.evaluate((selector) => Array.from(document.querySelectorAll<HTMLElement>(`${selector} [data-pos-saved-address-line]`))
    .filter((line) => line.offsetParent !== null)
    .map((line) => {
      const box = line.getBoundingClientRect();
      return { text: line.textContent ?? "", width: Math.round(box.width), lines: Math.round(box.height / parseFloat(getComputedStyle(line).lineHeight)) };
    }), scope);
}

async function setRail(page: Page, toggle: string) {
  const button = page.getByRole("button", { name: /a barra lateral$/ }).first();
  await expect(async () => {
    if ((await button.getAttribute("aria-label")) !== toggle) await button.click();
    await expect(button).toHaveAttribute("aria-label", toggle, { timeout: 1000 });
  }).toPass({ timeout: 10_000 });
}

/** Encomenda nova da Maria, para amanhã, com entrega: o assistente para no "Onde entregar?". */
async function openAddressStep(page: Page) {
  await page.route(/\/api\/v1\/backstage\/pos\/customer\/lookup\//, async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    body.customer.saved_addresses = ADDRESSES;
    body.customer.is_birthday_today = false;
    await route.fulfill({ response, json: body });
  });
  await page.goto("/");
  // Clique antes da hidratação não abre a comanda (o primeiro teste paga o `nuxt dev` a frio).
  await expect(async () => {
    await page.getByRole("button", { name: /Comanda #15/ }).click({ timeout: 3000 });
    await page.getByPlaceholder(/Buscar produto/).first().waitFor({ timeout: 3000 });
  }).toPass({ timeout: 110_000 });
  await page.getByRole("group", { name: "Modo de atendimento" }).getByRole("button", { name: "Encomendas" }).click();
  await page.getByRole("button", { name: "Identificar cliente" }).first().click();
  const dialog = page.getByRole("dialog").filter({ has: page.getByRole("combobox", { name: "Buscar cliente" }) }).first();
  await dialog.getByRole("combobox", { name: "Buscar cliente" }).fill("Maria");
  await dialog.getByRole("option", { name: /Maria Santos/ }).first().click();
  await dialog.getByRole("button", { name: "Concluir", exact: true }).click();
  await expect(dialog).toBeHidden();
  await page.locator("[data-order-step='schedule']").getByRole("radio", { name: /^Amanhã/ }).click();
  await page.getByRole("button", { name: "Continuar" }).click();
  await page.locator("[data-order-step='fulfillment']").getByRole("radio", { name: /^Entrega/ }).click();
  await expect(page.locator("[data-order-step='address'] [data-pos-saved-addresses] [role='radio']")).toHaveCount(ADDRESSES.length);
}

for (const rail of RAILS) for (const viewport of VIEWPORTS) {
  test(`endereços do cliente sem texto cortado em ${viewport.width}x${viewport.height}, barra ${rail.name}`, async ({ page }) => {
    await page.setViewportSize(viewport);
    await page.emulateMedia({ reducedMotion: "reduce" });
    await openAddressStep(page);
    await setRail(page, rail.toggle);
    const where = `${viewport.width}x${viewport.height} barra ${rail.name}`;

    // 1. O assistente, sem endereço marcado e com o comprido marcado.
    const wizard = "section[aria-label='Preparar encomenda']";
    expect(await clippedIn(page, wizard), `assistente, ${where}`).toEqual([]);
    await page.locator(wizard).getByRole("radio", { name: /Avenida Juscelino Kubitschek/ }).click();
    expect(await clippedIn(page, wizard), `assistente com o endereço marcado, ${where}`).toEqual([]);
    console.log(`MEDIDA ${where} assistente ${JSON.stringify(await rows(page, wizard))}`);

    // 2. O Recebimento (F8), com a mesma lista e o endereço marcado.
    await page.keyboard.press("F8");
    const modal = "[role='dialog']";
    await expect(page.locator(`${modal} [data-pos-saved-addresses] [role='radio']`)).toHaveCount(ADDRESSES.length);
    expect(await clippedIn(page, modal), `Recebimento, ${where}`).toEqual([]);
    console.log(`MEDIDA ${where} recebimento ${JSON.stringify(await rows(page, modal))}`);
  });
}
