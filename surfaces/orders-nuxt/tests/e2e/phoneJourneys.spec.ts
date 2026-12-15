import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";

import { devices, expect, test, type Locator, type Page } from "@playwright/test";

import { J2_REF, J7_REF, P1_REF, W1_REF } from "./mockJourneys.mjs";

// As jornadas do Gestor no celular (#3825). A verificação de 01/12/2026 (laudo
// `docs/research/2026-12-01-verificacao-excelencia-gestor.md`) repetiu à mão, em 375 px,
// o que os roteiros da mesa fazem: o roteiro canônico esperava o título "Postos" da mesa,
// a busca e a recusa da mesa. Aqui o celular faz o mesmo pelos controles dele: o menu do
// operador, o formulário visível, a lupa, o detalhe e a barra de baixo, tudo pelo toque.
//
// Cinco jornadas, no mock do e2e (`mockJourneys.mjs`, cookie `e2e_journey=on`):
//   - W1: a fila do lote de hoje até a vaga paga, etapa por etapa;
//   - J2: recusar com motivo, lendo o destino do dinheiro antes de confirmar;
//   - N7: a lupa acha o pedido recolhido em "Aguardando pagamento";
//   - J7: achar no Histórico o pedido de ontem, ampliando o período;
//   - Postos: chegar pelo menu do operador e criar o posto pelo formulário.
//
// Cada passo é medido. O que quebra hoje fica em KNOWN, com a issue que o conserta e a
// prova de que a quebra é a declarada (`reproduces`): passo quebrado sem entrada reprova,
// entrada cuja quebra não se vê reprova, e entrada que deixou de quebrar também, até
// sair da lista. Quando o cenário sabe responder como o conserto responderia
// (`asIfFixed`), o passo roda de novo inteiro assim e tem de passar: a quebra declarada
// não esconde outra no mesmo passo. Para ler cada tela como o leitor de tela lê:
// `JOURNEY_ARIA_DIR=<pasta>` grava o retrato de acessibilidade de cada passo.
const MOCK = `http://127.0.0.1:${Number(process.env.MOCK_PORT || 8796)}`;
const WIDTH = 375;

test.use({
  viewport: { width: WIDTH, height: 812 },
  hasTouch: true,
  isMobile: true,
  userAgent: devices["iPhone 13"].userAgent,
});

interface KnownBreak {
  journey: string;
  step: string;
  issue: number;
  /** A quebra declarada, vista na tela: sem ela, o passo quebrou por outro motivo. */
  reproduces: (page: Page) => Promise<void>;
  /** Roda `body` com o cenário como o conserto o deixa, e o devolve como estava. */
  asIfFixed?: (page: Page, body: () => Promise<void>) => Promise<void>;
}

const awaitingRow = (page: Page, ref: string) => page.locator(`[data-queue-awaiting-payment-row="${ref}"]`);

/** A fila diz "Aguardando Pix" para o pedido que espera o lote, sem cobrança (N8). */
async function queueReadsAsPix(page: Page) {
  await openAwaitingBand(page);
  await expect(awaitingRow(page, W1_REF)).toContainText("Aguardando Pix");
}

/** O servidor como a #5185 o deixa: o pedido na fila não espera Pix. O passo roda inteiro no Painel. */
async function asIfServerFixed(page: Page, body: () => Promise<void>) {
  await setQueuedAwaitsPix(page, false);
  try {
    await openNovos(page);
    await body();
  } finally {
    await setQueuedAwaitsPix(page, true);
    await openNovos(page);
  }
}

async function setQueuedAwaitsPix(page: Page, value: boolean) {
  expect((await page.request.post(`${MOCK}/e2e/journey/server?queued_awaits_pix=${value}`)).ok()).toBe(true);
}

/** A busca pelo código do Pix recolhido responde o vazio e some com a faixa (N7). */
async function searchHidesTheBand(page: Page) {
  await expect(page.getByRole("heading", { name: "Nenhum pedido para os filtros atuais" })).toBeVisible();
  await expect(page.locator("[data-queue-awaiting-payment-toggle]")).toHaveCount(0);
}

const KNOWN: readonly KnownBreak[] = [
  { journey: "W1", step: "na fila, o cartão está em Novos com o selo, sem dizer que espera o Pix", issue: 5185, reproduces: queueReadsAsPix, asIfFixed: asIfServerFixed },
  { journey: "W1", step: "a vez é da cliente, o selo diz que o pedido espera ela, sem dizer que espera o Pix", issue: 5185, reproduces: queueReadsAsPix, asIfFixed: asIfServerFixed },
  { journey: "N7", step: "a lupa busca o código e mostra o pedido, não o vazio", issue: 5189, reproduces: searchHidesTheBand },
];

async function step(page: Page, journey: string, name: string, body: () => Promise<void>) {
  const known = KNOWN.find((entry) => entry.journey === journey && entry.step === name);
  let failure: unknown = null;
  try {
    await body();
  } catch (error) {
    failure = error;
  }
  await ariaEvidence(page, journey, name);
  if (!known) {
    if (failure) throw failure;
    return;
  }
  if (!failure)
    throw new Error(`${journey}, "${name}": a quebra declarada (#${known.issue}) não aconteceu. Tire a entrada do KNOWN.`);
  try {
    await known.reproduces(page);
  } catch (proof) {
    throw new Error(
      `${journey}, "${name}": o passo quebrou, mas não pela quebra declarada (#${known.issue}).\n` +
        `Passo: ${String(failure)}\nProva da quebra: ${String(proof)}`,
    );
  }
  if (known.asIfFixed) {
    try {
      await known.asIfFixed(page, body);
    } catch (rest) {
      throw new Error(
        `${journey}, "${name}": com a quebra declarada (#${known.issue}) consertada no cenário, o passo ainda quebra.\n` +
          `Outra quebra no mesmo passo: ${String(rest)}`,
      );
    }
  }
  test.info().annotations.push({ type: "known", description: `#${known.issue} ${journey}: ${name}` });
}

async function ariaEvidence(page: Page, journey: string, name: string) {
  const dir = process.env.JOURNEY_ARIA_DIR;
  if (!dir) return;
  mkdirSync(dir, { recursive: true });
  const file = `${journey}-${name}`.replace(/[^\w-]+/g, "-").slice(0, 120);
  const snapshot = await page.locator("body").ariaSnapshot().catch((error) => `sem retrato: ${String(error)}`);
  writeFileSync(join(dir, `${file}.yml`), `# ${page.url()}\n${snapshot}\n`);
}

async function useJourney(page: Page, baseURL: string, ns: string) {
  await page.context().addCookies([
    { name: "e2e_journey", value: "on", url: baseURL },
    { name: "e2e_ns", value: `journey-${ns}`, url: baseURL },
  ]);
  await page.request.delete(`${MOCK}/e2e/journey/`);
}

async function journeyState(page: Page): Promise<{ w1: string; rejected: boolean; posts: { path: string; body: Record<string, unknown> }[] }> {
  return await (await page.request.get(`${MOCK}/e2e/journey/`)).json();
}

/** O que acontece fora do Gestor: o lote sai na Produção, a cliente confirma e paga. */
async function outsideGestor(page: Page, stage: "confirming" | "confirmed") {
  expect((await page.request.post(`${MOCK}/e2e/journey/w1?stage=${stage}`)).ok()).toBe(true);
}

async function settled(page: Page) {
  await page.waitForLoadState("networkidle");
}

/** O convite de instalar o app sobe sobre a barra de baixo; quem opera o dispensa uma vez. */
async function dismissInstallInvite(page: Page) {
  const later = page.locator("[data-operator-pwa-install]").getByRole("button", { name: "Agora não" });
  if (await later.isVisible().catch(() => false)) await later.tap();
  await expect(later).toHaveCount(0);
}

/** Abre a tela e dispensa o convite de instalar. */
async function open(page: Page, path: string) {
  await page.goto(path);
  await settled(page);
  await dismissInstallInvite(page);
}

/** O Painel do celular, na aba Novos. */
async function openNovos(page: Page) {
  await open(page, "/");
  await page.getByRole("tab", { name: /^Novos/ }).tap();
}

async function openAwaitingBand(page: Page) {
  const toggle = page.locator("[data-queue-awaiting-payment-toggle]").first();
  await expect(toggle).toBeVisible();
  if ((await toggle.getAttribute("aria-expanded")) !== "true") await toggle.tap();
}

const orderCard = (page: Page, ref: string): Locator =>
  page.getByRole("article").filter({ has: page.getByRole("link", { name: `Abrir pedido ${ref}`, exact: true }) });

/** A lupa abre a busca da tela; o termo vale com Enter. */
async function searchFor(page: Page, button: string, term: string) {
  await page.getByRole("button", { name: button, exact: true }).tap();
  const field = page.getByRole("dialog").getByRole("textbox").first();
  await expect(field).toBeVisible();
  await field.fill(term);
  await field.press("Enter");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await settled(page);
}

/** O menu do operador: o selo do app abre as seções. */
async function openSection(page: Page, section: string) {
  await page.getByRole("button", { name: /trocar de seção ou de app/ }).first().tap();
  await page.getByRole("region", { name: /^Seções:/ }).getByRole("button", { name: section, exact: true }).tap();
}

const anaFerreira = (page: Page) => page.getByRole("main").getByText("Ana Ferreira").filter({ visible: true }).first();

async function noHorizontalScroll(page: Page) {
  const width = await page.evaluate(() => document.scrollingElement?.scrollWidth ?? 0);
  expect(width, "nada passa da largura do celular").toBeLessThanOrEqual(WIDTH);
}

/** O pedido da fila em Novos, com o selo e o aceite desligado; nada dele diz que espera o Pix. */
async function queuedCard(page: Page, badge: string) {
  const card = orderCard(page, W1_REF);
  await expect(card).toBeVisible();
  await expect(card.locator("[data-waitlist-badge]").first()).toHaveText(badge);
  await expect(card.getByRole("button", { name: "Aceitar", exact: true })).toBeDisabled();
  await expect(card).not.toContainText("Aguardando Pix");
  await expect(awaitingRow(page, W1_REF)).toHaveCount(0);
}

test("W1: a fila do lote de hoje até a vaga paga, no celular do Caixa", async ({ page, baseURL }) => {
  test.setTimeout(120_000);
  await useJourney(page, baseURL!, "w1");

  await openNovos(page);
  await step(page, "W1", "na fila, o cartão está em Novos com o selo, sem dizer que espera o Pix", async () => {
    await queuedCard(page, "Na fila de espera");
    await expect(orderCard(page, W1_REF)).toContainText("Kuro Pan");
  });

  await outsideGestor(page, "confirming");
  await openNovos(page);
  await step(page, "W1", "a vez é da cliente, o selo diz que o pedido espera ela, sem dizer que espera o Pix", async () => {
    await queuedCard(page, "Aguardando o cliente confirmar");
  });

  await outsideGestor(page, "confirmed");
  await openNovos(page);
  await step(page, "W1", "a cliente pagou, o pedido pede o aceite em Novos", async () => {
    const card = orderCard(page, W1_REF);
    await expect(card).toBeVisible();
    await expect(card.getByRole("button", { name: "Aceitar", exact: true })).toBeEnabled();
    await expect(awaitingRow(page, W1_REF)).toHaveCount(0);
    await noHorizontalScroll(page);
  });

  await step(page, "W1", "o Caixa aceita pelo toque", async () => {
    await orderCard(page, W1_REF).getByRole("button", { name: "Aceitar", exact: true }).tap();
    await expect.poll(async () => (await journeyState(page)).w1).toBe("accepted");
    await expect(orderCard(page, W1_REF).getByRole("button", { name: "Aceitar", exact: true })).toHaveCount(0);
  });
});

test("J2: recusar com motivo pelo detalhe, lendo o destino do dinheiro", async ({ page, baseURL }) => {
  test.setTimeout(120_000);
  await useJourney(page, baseURL!, "j2");

  await openNovos(page);
  await step(page, "J2", "o Caixa abre o pedido pelo cartão", async () => {
    await orderCard(page, J2_REF).getByRole("link", { name: `Abrir pedido ${J2_REF}`, exact: true }).first().tap();
    await expect(page).toHaveURL(new RegExp(`/${J2_REF}$`));
    await settled(page);
  });

  const dialog = page.getByRole("dialog").filter({ has: page.getByRole("button", { name: "Recusar pedido", exact: true }) });
  await step(page, "J2", "a recusa diz o destino do dinheiro antes de confirmar", async () => {
    await page.getByRole("button", { name: "Recusar", exact: true }).last().tap();
    await expect(dialog).toBeVisible();
    await expect(dialog).toContainText("R$ 37,40 voltam ao Pix do cliente.");
    await dialog.getByRole("radio", { name: "Acabou um item" }).tap();
    await expect(dialog.getByRole("button", { name: "Recusar pedido", exact: true })).toBeInViewport();
  });

  await step(page, "J2", "a recusa é gravada com o motivo", async () => {
    await dialog.getByRole("button", { name: "Recusar pedido", exact: true }).tap();
    await expect.poll(async () => (await journeyState(page)).rejected).toBe(true);
    const post = (await journeyState(page)).posts.find((entry) => entry.path === `${J2_REF}/reject`);
    expect(JSON.stringify(post?.body ?? {})).toContain("out_of_stock");
    await expect(dialog).toBeHidden();
  });
});

test("N7: a lupa acha o pedido recolhido em Aguardando pagamento", async ({ page, baseURL }) => {
  test.setTimeout(120_000);
  await useJourney(page, baseURL!, "n7");

  await openNovos(page);
  await step(page, "N7", "o Pix por pagar está recolhido na faixa", async () => {
    await openAwaitingBand(page);
    await expect(awaitingRow(page, P1_REF)).toContainText("Aguardando Pix");
  });

  // O que não depende da quebra declarada fica fora do passo dela, e reprova sozinho.
  await step(page, "N7", "a lupa leva o código para a busca do Painel", async () => {
    await searchFor(page, "Buscar por código, cliente ou item", "P19");
    await expect(page).toHaveURL(/[?&]q=P19/);
  });

  // A tela não tem como responder "consertada" no mock: o passo guarda só o que a #5189 quebra.
  await step(page, "N7", "a lupa busca o código e mostra o pedido, não o vazio", async () => {
    await expect(page.getByRole("heading", { name: "Nenhum pedido para os filtros atuais" })).toHaveCount(0);
    await openAwaitingBand(page);
    await expect(awaitingRow(page, P1_REF)).toContainText("Aguardando Pix");
  });
});

test("J7: achar no Histórico o pedido de ontem, ampliando o período", async ({ page, baseURL }) => {
  test.setTimeout(120_000);
  await useJourney(page, baseURL!, "j7");

  await open(page, "/");
  await step(page, "J7", "a Gerente chega ao Histórico pelo menu do operador", async () => {
    await openSection(page, "Histórico");
    await expect(page).toHaveURL(/\/history/);
    await settled(page);
  });

  await step(page, "J7", "busca pelo nome e amplia o período", async () => {
    await searchFor(page, "Buscar", "Ana Ferreira");
    await expect(page).toHaveURL(/[?&]q=Ana\+Ferreira/);
    await expect(page.getByRole("heading", { name: "Nenhum pedido fechado hoje." })).toBeVisible();
    await page.getByRole("button", { name: "Buscar nos últimos 28 dias" }).tap();
    await settled(page);
    await expect(anaFerreira(page)).toBeVisible();
    await noHorizontalScroll(page);
  });

  await step(page, "J7", "abre o pedido de ontem", async () => {
    await anaFerreira(page).tap();
    await expect(page).toHaveURL(new RegExp(`/${J7_REF}\\?from=history$`));
    await settled(page);
    await expect(anaFerreira(page)).toBeVisible();
    await expect(page.getByText("Concluído").first()).toBeVisible();
  });
});

test("Postos: pelo menu do operador e pelo formulário visível", async ({ page, baseURL }) => {
  test.setTimeout(120_000);
  await useJourney(page, baseURL!, "postos");

  await open(page, "/");
  await step(page, "Postos", "a Gerente chega aos Postos pelo menu do operador", async () => {
    await openSection(page, "Postos");
    await expect(page).toHaveURL(/\/workstations/);
    await settled(page);
    await expect(page.getByText("PDV principal").first()).toBeVisible();
  });

  await step(page, "Postos", "cria o posto pelo formulário visível", async () => {
    const name = page.getByRole("textbox", { name: "Nome do posto" });
    await name.scrollIntoViewIfNeeded();
    await name.fill("Gestor do balcão");
    await page.getByRole("combobox", { name: "Tipo" }).first().tap();
    await page.getByRole("option", { name: "Escritório", exact: true }).tap();
    await page.getByRole("button", { name: "Criar posto" }).tap();
    await expect(page.getByText("Gestor do balcão", { exact: true }).first()).toBeVisible();
    const post = (await journeyState(page)).posts.find((entry) => entry.path === "workstations");
    expect(post?.body).toEqual({ label: "Gestor do balcão", kind: "office" });
    await noHorizontalScroll(page);
  });
});
