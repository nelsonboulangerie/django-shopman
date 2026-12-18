// SONDA DE TEXTO CORTADO: o PDV inteiro, em três larguras de balcão.
//
// Queixa do dono (28/09/2026): "tem copy estourando o espaço disponível… muito
// deselegante" ("Dividir co…" no pagamento, o aviso do CPF da nota de entrega).
// Em vez de caçar caso a caso, esta sonda percorre as telas principais e MEDE
// todo elemento com texto que não cabe na própria caixa (`findClippedText`).
//
// O critério é o da casa (`violatesHouseRule`): texto de AÇÃO e de AVISO nunca
// se corta; DADO do usuário (nome de produto, endereço) pode ser truncado se o
// texto inteiro estiver no `title`. Qualquer violação reprova, com a lista.
//
// Roda na pilha do harness (`scripts/run_pos_e2e_live.sh copy-overflow`): Django
// semeado + PDV compilado, entrando pela tela como as jornadas (a Gerente inicia o
// dispositivo, a Caixa entra com PIN). As telas que estouram são as CHEIAS, e o
// balcão é Linux: o Chromium de lá arredonda a largura das letras para cima (#5487),
// então a medida que vale é a da CI. Como rodar: tests/e2e-live/README.md.
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";
import type { Page } from "@playwright/test";

// @ts-expect-error: módulo JS puro, serializado e injetado na página como está.
import { findClippedText, violatesHouseRule } from "../../../operator-kit/tests/support/clippedText.js";
import {
  cast,
  devices,
  expect,
  lockDevice,
  managerBindsStation,
  managerSignsIn,
  operatorUnlocksWithPin,
  requireStack,
  seesTabs,
  settled,
  stack,
  test,
} from "./support/operator";
import { exact, tileOf } from "./support/order";
import { picksNextOpenDay } from "./support/schedule";

type Finding = {
  kind: string; role: string; titled: boolean; text: string; width: number; needed: number;
  height: number; neededHeight: number; selector: string;
};
type Measured = Finding & { screen: string; viewport: string };

const VIEWPORTS = [
  { width: 1366, height: 768 },
  { width: 1280, height: 800 },
  { width: 1024, height: 768 },
];
// A barra lateral do operador tem três estados (`SUITE_RAIL_NEXT`); ESTENDIDA é a
// que mais rouba largura: é onde o "Dividir conta" virou "Dividir co…".
const RAILS = (process.env.PDV_LIVE_RAILS || "compact,extended").split(",") as Array<"compact" | "extended">;
// Balcão: busca pelo nome no F6. Encomenda: a Maria Santos do seed, com três endereços
// no cadastro (o padrão, o do trabalho e um sem etiqueta), achada pelo telefone.
const CUSTOMER = process.env.PDV_LIVE_CUSTOMER || "Ana Ferreira";
const ORDER_CUSTOMER = { name: "Maria Santos", phone: "43991111111" };
const PRODUCTS = (process.env.PDV_LIVE_PRODUCTS || "Baguete Gergelim Pequena|Baguette Campagne|Croissant|Pain au Chocolat").split("|");
// A encomenda e a venda fechada pedem um item que entra sempre: o pão das jornadas de
// encomenda (planejado para os dias seguintes) e o café, feito na hora.
const ORDER_PRODUCT = process.env.PDV_LIVE_ORDER_PRODUCT || "Baguette de Tradition";
const SALE_PRODUCT = process.env.PDV_LIVE_SALE_PRODUCT || "Cappuccino";

const findings: Measured[] = [];
const skipped: string[] = [];
let currentRail: "compact" | "extended" = "compact";

async function measure(page: Page, screen: string) {
  // Transições de diálogo e o debounce da review assentam antes da medida.
  await page.waitForTimeout(600);
  const size = page.viewportSize();
  const viewport = `${size?.width}x${size?.height}${currentRail === "extended" ? "+barra" : ""}`;
  const found = (await page.evaluate(findClippedText, {})) as Finding[];
  for (const f of found) findings.push({ ...f, screen, viewport });
  if (stack.shots) {
    mkdirSync(stack.shots, { recursive: true });
    await page.screenshot({ path: `${stack.shots}/${viewport}-${screen.replace(/[^a-z0-9]+/gi, "_")}.png` });
  }
}

/** Um passo de tela que pode faltar (botão desabilitado, gesto do perfil) não derruba a varredura:
 *  fica anotado no relatório. O caminho que a sonda promete (a encomenda pelo assistente, F7, F8, o
 *  pagamento dela, a venda fechada) não passa por aqui: falhou, a sonda reprova. */
async function step(page: Page, screen: string, run: () => Promise<unknown>) {
  try {
    await run();
    await measure(page, screen);
  } catch (error) {
    skipped.push(`${page.viewportSize()?.width}${currentRail === "extended" ? "+barra" : ""}: ${screen}: ${String(error).split("\n")[0]}`);
  }
}

async function closeDialog(page: Page) {
  await page.keyboard.press("Escape");
  await page.getByRole("dialog").waitFor({ state: "hidden", timeout: 5000 }).catch(() => {});
}

/** Aviso passageiro (o parabéns do aniversariante): a Caixa lê e fecha. */
async function dismissesNotices(page: Page) {
  const close = page.locator("[data-sonner-toast] [data-close-button]");
  for (let left = await close.count(); left > 0; left -= 1) {
    await close.first().click({ timeout: 5000 }).catch(() => undefined);
  }
}

/** O dispositivo é iniciado pela Gerente e operado pela Caixa, medindo cada tela de entrada. */
async function entersAsCashier(page: Page) {
  await page.goto("/");
  await settled(page);
  await step(page, "login", () => page.getByRole("textbox", { name: "Usuário" }).waitFor({ timeout: 60_000 }));
  await managerSignsIn(page);
  await step(page, "vincular-dispositivo", () => page.getByRole("dialog", { name: /Vincular este dispositivo/ }).waitFor({ timeout: 60_000 }));
  await managerBindsStation(page);
  await lockDevice(page);
  await measure(page, "bloqueio");
  await operatorUnlocksWithPin(page, cast.cashier);
  await seesTabs(page);
}

async function openPayment(page: Page) {
  await page.getByRole("button", { name: /^Pagamento|^Outras formas|^Cobrar/ }).locator("visible=true").first().click();
  await page.getByRole("button", { name: /^Validar|^Autorizar/ }).first().waitFor();
}

async function openFreshTab(page: Page) {
  await page.goto("/");
  await settled(page);
  // Clique antes da hidratação não abre a comanda: repete até a venda aparecer.
  // O PDV reabre a última comanda ativa; volta ao quadro antes de pedir outra.
  await expect(async () => {
    const back = page.getByRole("button", { name: "Voltar para comandas" });
    if (await back.isVisible().catch(() => false)) await back.click();
    await page.getByRole("button", { name: /Próxima livre/ }).first().click({ timeout: 3000 });
    await page.getByPlaceholder(/Buscar produto/).locator("visible=true").first().waitFor({ timeout: 3000 });
  }).toPass({ timeout: 30_000 });
}

async function addProducts(page: Page, names = PRODUCTS, required = false) {
  for (const name of names) {
    const search = page.getByPlaceholder(/Buscar produto/).locator("visible=true").first();
    await search.fill(name);
    const tile = tileOf(page, name).and(page.locator(":enabled"));
    // Esgotado não entra (o tile fica desabilitado): segue com os outros, salvo o item que o passo pede.
    if (required) await tile.waitFor({ timeout: 30_000 });
    if (await tile.isVisible({ timeout: 5000 }).catch(() => false)) {
      await tile.click();
      // Encomenda: o produto que fica pronto mais tarde oferece o turno dele, e a Caixa aceita.
      const later = page.getByRole("button", { name: /^Mudar para/ }).locator("visible=true").first();
      if (await later.waitFor({ timeout: 2000 }).then(() => true, () => false)) {
        await measure(page, "encomenda-produto-mais-tarde");
        await later.click();
      }
    }
    await search.fill("");
  }
}

/** F6 no balcão: o diálogo do cliente vazio e com a busca pelo nome. */
async function identifyCustomer(page: Page) {
  await page.keyboard.press("F6");
  const dialog = page.getByRole("dialog");
  await dialog.waitFor();
  await measure(page, "dialogo-cliente-vazio");
  await dialog.getByRole("combobox", { name: "Buscar cliente" }).pressSequentially(CUSTOMER.split(" ")[0]!);
  await dialog.getByRole("option", { name: exact(CUSTOMER) }).first().waitFor({ timeout: 30_000 });
  await measure(page, "dialogo-cliente-resultado");
  await dialog.getByRole("option", { name: exact(CUSTOMER) }).first().click();
  await page.waitForTimeout(800);
}

async function removeTenders(page: Page) {
  const remove = page.getByRole("button", { name: /^Remover .* de / });
  while (await remove.first().isVisible().catch(() => false)) await remove.first().click();
}

/**
 * A encomenda de entrega para o próximo dia aberto, pelo assistente da encomenda nova
 * (`PosOrderEntry`): cliente → data e horário → recebimento → endereço, e "Montar
 * encomenda". Cada etapa é medida no caminho.
 */
async function assemblesDeliveryOrder(page: Page) {
  await page.getByRole("link", { name: /^Encomendas/ }).locator("visible=true").first().click();
  await settled(page);
  await measure(page, "encomendas-semana");
  await page.getByRole("button", { name: /^Nova( encomenda)?$/ }).locator("visible=true").first().click({ timeout: 30_000 });
  const start = page.getByRole("dialog", { name: "Iniciar nova encomenda?" });
  const heading = page.getByRole("heading", { name: /Nova encomenda|Preparar encomenda/ });
  await expect(async () => {
    if (await start.isVisible().catch(() => false)) {
      await measure(page, "dialogo-iniciar-encomenda");
      await start.getByRole("button", { name: "Iniciar encomenda", exact: true }).click({ timeout: 2000 });
    }
    await expect(heading).toBeVisible({ timeout: 2000 });
  }).toPass({ timeout: 60_000 });
  await measure(page, "assistente-cliente");

  // 1 · Cliente.
  await page.getByRole("button", { name: "Identificar cliente" }).locator("visible=true").first().click();
  const dialog = page.getByRole("dialog").filter({ has: page.getByRole("combobox", { name: "Buscar cliente" }) });
  const search = dialog.getByRole("combobox", { name: "Buscar cliente" });
  await search.click();
  await search.pressSequentially(ORDER_CUSTOMER.phone);
  await dialog.getByRole("option", { name: exact(ORDER_CUSTOMER.name) }).first().waitFor({ timeout: 30_000 });
  await measure(page, "assistente-dialogo-cliente");
  await dialog.getByRole("option", { name: exact(ORDER_CUSTOMER.name) }).first().click();
  const done = dialog.getByRole("button", { name: "Concluir", exact: true });
  await expect(async () => {
    if (await done.isVisible().catch(() => false)) await done.click({ timeout: 2000 });
    await expect(dialog).toBeHidden({ timeout: 2000 });
  }).toPass({ timeout: 30_000 });
  await dismissesNotices(page);

  // 2 · Data e horário.
  await expect(page.getByRole("heading", { name: "Para quando?" })).toBeVisible({ timeout: 30_000 });
  await measure(page, "assistente-data");
  await picksNextOpenDay(page);
  const slot = page.locator('[data-order-step="schedule"]').getByRole("button")
    .filter({ hasText: /\d{1,2}h|\d{2}:\d{2}/ }).and(page.locator(":enabled")).first();
  await slot.waitFor({ timeout: 30_000 });
  await measure(page, "assistente-horario");
  await slot.click();
  await page.getByRole("button", { name: "Continuar", exact: true }).click();

  // 3 · Recebimento.
  await expect(page.getByRole("heading", { name: "Entrega ou retirada?" })).toBeVisible({ timeout: 30_000 });
  await measure(page, "assistente-recebimento");
  await page.locator("[data-order-fulfillment-options]").getByRole("radio", { name: /^Entrega/ }).click();

  // 4 · Endereço: o padrão do cadastro já vem marcado, na lista de linha inteira.
  await page.locator('[data-order-step="address"] [data-pos-saved-addresses]').waitFor({ timeout: 30_000 });
  await measure(page, "assistente-endereco");
  await page.getByRole("button", { name: /Montar encomenda/ }).click();
  await page.getByPlaceholder(/Buscar produto/).locator("visible=true").first().waitFor({ timeout: 30_000 });
}

for (const rail of RAILS) for (const viewport of VIEWPORTS) {
  test(`PDV sem texto cortado em ${viewport.width}x${viewport.height}, barra ${rail}`, async ({ browser }) => {
    test.setTimeout(20 * 60_000);
    requireStack();
    currentRail = rail;
    const context = await browser.newContext({
      ...devices.counter, viewport, baseURL: stack.pos, locale: "pt-BR", timezoneId: "America/Sao_Paulo",
    });
    const page = await context.newPage();
    await entersAsCashier(page);
    // A barra da suíte abre aberta (estendida); o botão diz o próximo estado (`SUITE_RAIL_NEXT`).
    if (rail === "compact") await page.getByRole("button", { name: "Compactar a barra lateral" }).click();
    await measure(page, "comandas");
    await step(page, "ultimas-vendas", async () => {
      // No balcão estreito as Últimas vendas moram no "Mais ações".
      const direct = page.getByRole("button", { name: /Últimas vendas/ }).locator("visible=true").first();
      if (await direct.isVisible().catch(() => false)) {
        await direct.click();
      } else {
        await page.getByRole("button", { name: /Mais ações/ }).locator("visible=true").first().click();
        await page.getByRole("menuitem", { name: /Últimas vendas/ }).first().click();
      }
      await page.getByRole("dialog", { name: "Últimas vendas" }).waitFor();
    });
    await closeDialog(page);
    await step(page, "atalhos", async () => {
      await page.getByRole("button", { name: /Atalhos/ }).first().click();
      await page.getByRole("dialog").waitFor();
    });
    await closeDialog(page);

    // ── BALCÃO ──
    await openFreshTab(page);
    await measure(page, "venda-balcao-vazia");
    await addProducts(page);
    await measure(page, "venda-balcao-itens");
    await step(page, "dialogo-cliente-escolhido", () => identifyCustomer(page));
    await closeDialog(page);

    await openPayment(page);
    await measure(page, "pagamento-balcao");
    // As formas do balcão são as que a tela desenha, nunca uma lista daqui. O link de pagamento
    // é só da encomenda (#1306, `link_requires_order_mode`): no balcão o botão não existe, e a
    // lista antiga pedia esse clique, esperava 15 s e o passo sumia como pulado (DEV-2026-1421).
    // A ausência é promessa: se o link aparecer no balcão, a sonda reprova.
    await expect(page.locator('[data-payment-method="link"]')).toHaveCount(0);
    const counterMethods = page.locator("[data-payment-method]").locator("visible=true");
    await expect(counterMethods.first()).toBeVisible();
    const counterRefs = await counterMethods.evaluateAll((buttons) => buttons.map((b) => b.getAttribute("data-payment-method") || ""));
    for (const ref of counterRefs) {
      await step(page, `pagamento-balcao-${ref}`, async () => {
        await removeTenders(page);
        await page.locator(`[data-payment-method="${ref}"]:enabled`).locator("visible=true").first().click();
      });
    }
    await removeTenders(page);
    await step(page, "dialogo-desconto", async () => { await page.keyboard.press("F9"); await page.getByRole("dialog").waitFor(); });
    await closeDialog(page);
    await step(page, "dialogo-dividir-conta", async () => { await page.keyboard.press("F10"); await page.getByRole("dialog").waitFor(); });
    await closeDialog(page);

    // ── ENCOMENDA DE ENTREGA, PELO ASSISTENTE ──
    await assemblesDeliveryOrder(page);
    // A grade do dia se refaz com o item (`/pos/schedule/?skus=`): só então ela sabe a fornada.
    const graded = page.waitForResponse((r) => r.url().includes("/pos/schedule/") && r.url().includes("skus="), { timeout: 30_000 });
    await addProducts(page, [ORDER_PRODUCT], true);
    await graded;
    await measure(page, "venda-encomenda-entrega-cabecalho");
    // Montada, a barra da venda reabre cada escolha: F7 é o Quando, F8 o Recebimento.
    await page.keyboard.press("F7");
    const when = page.getByRole("dialog", { name: "Quando" });
    await when.waitFor();
    await measure(page, "dialogo-quando");
    // O horário do assistente foi o primeiro do dia, escolhido sem item. Com a baguete ele pode
    // não caber (de madrugada, o caixa de ontem aberto empurra o "Mudar para" para "e mais 1
    // aviso", #5509): a sonda fica com o primeiro horário que a tela oferece habilitado.
    await expect(async () => {
      if (await when.locator("[data-schedule-conflict]").isVisible()) {
        await when.locator("[data-schedule-slot]:enabled").first().click({ timeout: 2000 });
      }
      await expect(when.locator("[data-schedule-conflict]")).toBeHidden({ timeout: 2000 });
    }).toPass({ timeout: 30_000 });
    await closeDialog(page);
    await page.keyboard.press("F8");
    await page.getByRole("dialog").waitFor();
    await measure(page, "dialogo-recebimento");
    await closeDialog(page);
    await openPayment(page);
    await measure(page, "pagamento-encomenda-entrega");
    // O par do balcão: na encomenda o link existe. Depende do adapter do link de pé (o simulador,
    // no DEBUG da pilha do harness); sem ele a projeção esconde o botão e a sonda reprova aqui.
    await expect(page.locator('[data-payment-method="link"]').locator("visible=true")).toHaveCount(1);
    // Cada cobrança muda os bloqueios: a nota da entrega (endereço), o link, o Pix.
    for (const [collection, method] of [
      ["No balcão", "Dinheiro"], ["No balcão", "Pix"], ["No balcão", "Crédito"], ["No balcão", "Link de pagamento"],
      ["Na entrega", "Dinheiro"], ["Na entrega", "Crédito"],
    ] as const) {
      await step(page, `pagamento-encomenda-entrega-${collection}-${method}`, async () => {
        await removeTenders(page);
        await page.getByRole("button", { name: new RegExp(`^${collection}`) }).first().click().catch(() => {});
        await page.getByRole("button", { name: new RegExp(`^${method}`) }).and(page.locator(":enabled")).first().click();
      });
    }
    await removeTenders(page);
    await step(page, "pagamento-encomenda-dividir-conta", async () => { await page.keyboard.press("F10"); await page.getByRole("dialog").waitFor(); });
    await closeDialog(page);

    // ── VENDA FECHADA: o resultado ──
    await openFreshTab(page);
    await addProducts(page, [SALE_PRODUCT], true);
    await openPayment(page);
    await page.getByRole("button", { name: /^Dinheiro/ }).and(page.locator(":enabled")).first().click();
    await page.getByRole("button", { name: /^Validar/ }).and(page.locator(":enabled")).first().click({ timeout: 30_000 });
    await page.getByRole("button", { name: /^Nova venda/ }).locator("visible=true").first().waitFor({ timeout: 60_000 });
    await measure(page, "resultado-da-venda");

    // ── ENCOMENDAS ──
    // Uma tela só: os modos e o filtro de impressão são estados da URL.
    for (const [screen, path] of [
      ["encomendas-dia", "/preorders?mode=day"],
      ["encomendas-falta-imprimir", "/preorders?mode=week&print=pending"],
      ["encomendas-busca", "/preorders?q=an&completed=1"],
    ] as const) {
      await step(page, screen, async () => {
        await page.goto(path);
        await settled(page);
      });
    }
    await step(page, "encomenda-detalhe", async () => {
      await page.goto("/preorders");
      await settled(page);
      await page.locator("a[data-preorder]").first().click();
      await settled(page);
    });

    // ── CAIXA ──
    await step(page, "caixa-sessao", async () => { await page.goto("/session"); await settled(page); });
    for (const [label, screen] of [
      [/^Saída de caixa/, "dialogo-saida-de-caixa"],
      [/^Entrada de caixa/, "dialogo-entrada-de-caixa"],
      [/^Pedir troco/, "dialogo-pedir-troco"],
    ] as const) {
      await step(page, screen, async () => {
        await page.getByRole("button", { name: label }).first().click();
        await page.getByRole("dialog").waitFor();
      });
      await closeDialog(page);
    }
    // O fechamento da gaveta abre pela URL, como na J10 (o tile pede a Gerente no balcão).
    await step(page, "dialogo-fechar-caixa", async () => {
      await page.goto("/session?close=1");
      await settled(page);
      await page.getByRole("dialog", { name: "Fechar caixa" }).waitFor({ timeout: 30_000 });
    });
    await closeDialog(page);
    await step(page, "caixa-fechamento-do-dia", async () => { await page.goto("/session/closing"); await settled(page); });
    await step(page, "caixa-relatorio", async () => { await page.goto("/session/report"); await settled(page); });

    await context.close();
  });
}

test.afterAll(() => {
  const out = process.env.PDV_LIVE_REPORT || "test-results/copy-overflow.json";
  mkdirSync(dirname(out), { recursive: true });
  writeFileSync(out, JSON.stringify({ findings, skipped }, null, 2));
  // O relatório também vai ao log: a rodada da CI se lê sem baixar o artefato.
  console.log(`SONDA texto cortado: ${findings.length} achados, ${skipped.length} passos que não acharam a tela`);
  for (const line of skipped) console.log(`SONDA pulou ${line}`);
  const violations = findings.filter(violatesHouseRule);
  for (const v of violations) console.log(`SONDA violação ${JSON.stringify(v)}`);
  expect(violations, JSON.stringify(violations, null, 2)).toEqual([]);
});
