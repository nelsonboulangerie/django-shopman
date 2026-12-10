import { expect, test, type Page } from "@playwright/test";

import {
  captureOperatorEvidence,
  expectOperatorLabelsFit,
  waitForOperatorScene,
} from "../../../operator-kit/visual/playwright";
import { MARKETING_FORM_LABELS } from "../../app/presentation/formLabels";

type Viewport = { width: number; height: number; label: string };
type Theme = "light" | "dark";

const V320: Viewport = { width: 320, height: 568, label: "320x568" };
const V375: Viewport = { width: 375, height: 812, label: "375x812" };
const V390: Viewport = { width: 390, height: 844, label: "390x844" };
const V768: Viewport = { width: 768, height: 1024, label: "768x1024" };
const V1024: Viewport = { width: 1024, height: 768, label: "1024x768" };
const V1280: Viewport = { width: 1280, height: 800, label: "1280x800" };
const V1440: Viewport = { width: 1440, height: 900, label: "1440x900" };

// Mesmo instante que `FIXED_NOW` do mock hermético (2026-09-10T10:30:00-03:00),
// para que a tela e o backend contem a mesma hora.
const VISUAL_NOW = new Date("2026-09-10T13:30:00Z");

// Assinaturas deliberadas: uma por marco visual da experiência. As outras cenas
// continuam protegidas por asserções semânticas, acessibilidade e geometria; não
// duplicam esses contratos em dezenas de goldens sensíveis à rasterização.
const SIGNATURE_VIEWS = new Set([
  "login__anonymous",
  "panel__normal",
  "fire-campaign__review-handoff",
  "settings__offers",
  "simulated-preview__feed",
]);

async function openScenario(
  page: Page,
  scenario: string,
  path: string,
  viewport: Viewport,
  theme: Theme = "light",
) {
  await page.setViewportSize(viewport);
  await page.context().addCookies([
    {
      name: "visual_scenario",
      value: scenario,
      domain: "127.0.0.1",
      path: "/",
    },
  ]);
  // O relógio do navegador é congelado no mesmo instante que o backend hermético
  // declara em FIXED_NOW. Tem que ser `clock.setFixedTime`, não `Date.now = ...`:
  // trocar só `Date.now` deixa `new Date()` lendo o relógio da máquina, e qualquer
  // tela que formate hora absoluta (o aviso de throttle é a nossa) entra no retrato
  // com a hora em que o teste rodou — baseline que nasce vencida e derruba a fila
  // de merge no dia seguinte. `setFixedTime` cobre construtor e `Date.now`, e
  // deixa os timers correndo (o "Contando…" continua chegando por conta própria).
  await page.clock.setFixedTime(VISUAL_NOW);
  await page.addInitScript(
    ({ selectedTheme }) => {
      localStorage.setItem("marketing-nuxt-color-mode", selectedTheme);
    },
    { selectedTheme: theme },
  );
  await page.emulateMedia({
    colorScheme: theme,
    reducedMotion: "reduce",
  });
  await page.goto(path, { waitUntil: "domcontentloaded" });
  // Dev assets can compile on first request while another worktree is using the
  // local CPU. The visual assertion remains exact; only bootstrap gets room to
  // finish instead of turning machine contention into a false UI regression.
  await expect(page.getByRole("main")).toBeVisible({ timeout: 30_000 });
  await page.waitForFunction(() =>
    document.querySelector("#__nuxt")?.hasAttribute("data-v-app"),
  );
}

async function expectStableScreenshot(
  page: Page,
  name: string,
  viewport: Viewport,
  theme: Theme = "light",
  options: {
    fullPage?: boolean;
    maxDiffPixels?: number;
    maxDiffPixelRatio?: number;
  } = {},
) {
  // O rótulo que cabe (dono, 10/10/2026): nenhum texto de botão vaza ou corta.
  await expectOperatorLabelsFit(page, `${name} ${viewport.label} ${theme}`);
  if (SIGNATURE_VIEWS.has(name)) {
    await expect(page).toHaveScreenshot(
      [`${name}__${viewport.label}__${theme}.png`],
      {
        fullPage: options.fullPage ?? true,
        ...(options.maxDiffPixels === undefined
          ? {}
          : { maxDiffPixels: options.maxDiffPixels }),
        ...(options.maxDiffPixelRatio === undefined
          ? {}
          : { maxDiffPixelRatio: options.maxDiffPixelRatio }),
      },
    );
  }
  const width = await page.evaluate(() => ({
    client: document.documentElement.clientWidth,
    scroll: document.documentElement.scrollWidth,
  }));
  expect(width.scroll, `${name}: overflow horizontal`).toBeLessThanOrEqual(
    width.client + 1,
  );
}

// O rótulo de cada aba da prévia simulada, como o operador lê. A divisão é por
// FORMATO: Story e Feed do mesmo Instagram são dois retratos, e não um.
const SCENE_TABS = {
  story: "Story no Instagram",
  feed: "Feed no Facebook",
  google_update: "Atualização do Google",
  whatsapp_message: "Mensagem no WhatsApp",
} as const;

async function waitForFaithfulPreview(page: Page) {
  const toggle = page.getByRole("button", {
    name: "Ver como fica em cada plataforma",
  });
  if ((await toggle.count()) > 0) {
    if ((await toggle.getAttribute("aria-expanded")) !== "true")
      await toggle.click();
  }
  await expect(
    // ⚠️ Espera o RÓTULO da procedência, não o nome do produto: o nome aparece no
    // corpo do anúncio antes de a prévia chegar, e esperar por ele deixaria o retrato
    // passar com a prévia ainda em "Atualizando…". "Exemplo com:" só existe no rodapé
    // da prévia, e só depois que ela responde.
    page.getByText("Exemplo com:").first(),
  ).toHaveCount(1);
}

async function openCampaignStep(
  page: Page,
  label: "Destinos" | "Conteúdo" | "Público e momento" | "Revisar",
) {
  const dialog = page.getByRole("dialog").last();
  const target = dialog.getByRole("button", {
    name: new RegExp(`^\\d+\\. ${label}$`),
  });
  await expect(target).toBeEnabled();
  await target.click();
}

// NuxtSelect não é `<select>`: abre a lista e escolhe a opção pelo nome.
async function chooseOption(
  page: Page,
  trigger: ReturnType<Page["getByLabel"]>,
  option: string,
) {
  const target = page.getByRole("option", { name: option, exact: true });
  // O diálogo que acabou de abrir ainda leva o foco para dentro dele; um clique nesse
  // instante abre a lista e o foco a fecha. Repete até a lista ficar de pé.
  await expect(async () => {
    if ((await trigger.getAttribute("aria-expanded")) !== "true") {
      // Pelo teclado (Enter abre a lista do Reka): a matriz roda com toque ligado, e o
      // clique sintético nem sempre vira o `pointerdown` de mouse que abre a lista.
      await trigger.focus();
      await page.keyboard.press("Enter");
    }
    await expect(target).toBeVisible({ timeout: 1_000 });
  }).toPass({ timeout: 15_000, intervals: [250, 500, 1_000] });
  await target.click();
}

// A edição mora no ⋯ da linha (a linha inteira abre também, mas o ⋯ tem nome).
async function openCampaignEdit(page: Page, name: string) {
  await page.getByRole("button", { name: `Mais ações de ${name}` }).click();
  await page.getByRole("menuitem", { name: "Editar" }).click();
}

async function prepareNewCampaignForMoment(page: Page) {
  const dialog = page.getByRole("dialog").last();
  await dialog.getByLabel(MARKETING_FORM_LABELS.campaignName).fill("Campanha visual");
  await openCampaignStep(page, "Destinos");
  await dialog.getByRole("checkbox", { name: /Instagram/ }).click();
  await openCampaignStep(page, "Público e momento");
}

async function seedDraft(
  page: Page,
  resource: string,
  baseVersion: string,
  base: Record<string, unknown>,
  payload: Record<string, unknown>,
) {
  await page.addInitScript(
    ({ draftResource, version, draftBase, draftPayload, now }) => {
      const owner = "operator:7";
      const key = `shopman.marketing.draft.v1:${encodeURIComponent(owner)}:${encodeURIComponent(draftResource)}`;
      localStorage.setItem(
        key,
        JSON.stringify({
          schema: 1,
          owner,
          resource: draftResource,
          baseVersion: version,
          base: draftBase,
          payload: draftPayload,
          savedAt: now - 60_000,
          expiresAt: now + 7 * 24 * 60 * 60 * 1_000,
        }),
      );
    },
    {
      draftResource: resource,
      version: baseVersion,
      draftBase: base,
      draftPayload: payload,
      now: Date.parse("2026-09-10T13:30:00Z"),
    },
  );
}

test.describe("gate global", () => {
  test("entrada anônima e erro de credenciais em 320", async ({ page }) => {
    await openScenario(page, "login-invalid", "/", V320);
    await expect(
      page.getByRole("heading", { name: "Entre para operar" }),
    ).toBeVisible();
    await page.getByLabel("Usuário").fill("operadora-visual");
    await page.getByLabel("Senha").fill("senha-incorreta");
    await page.getByRole("button", { name: "Entrar" }).click();
    // O erro do login do kit é o NuxtAlert oficial numa região viva assertiva
    // (OperatorLoginForm), sem papel ARIA recriado sobre ele.
    await expect(page.locator("[data-operator-login-error]")).toContainText(
      "Usuário ou senha incorretos",
    );
    await expectStableScreenshot(page, "login__anonymous-invalid", V320);
  });

  test("entrada anônima em desktop", async ({ page }) => {
    await openScenario(page, "login-anonymous", "/", V1280);
    await expectStableScreenshot(page, "login__anonymous", V1280);
  });

  test("acesso proibido não recomenda novo login", async ({ page }) => {
    await openScenario(page, "login-forbidden", "/", V1280);
    await expect(
      page.getByRole("heading", { name: "Seu acesso não inclui o Marketing" }),
    ).toBeVisible();
    // O fato que este teste protege é que a tela NÃO manda entrar de novo, e diz a
    // quem pedir. A frase mudou no 21adc94c8 e a asserção ficou para trás; o fato, não.
    await expect(page.getByText("Entrar de novo não resolve")).toBeVisible();
    await expect(page.getByText("peça o acesso a um gerente")).toBeVisible();
    // E a tela tem saída (beta 05/11, CEN-04): trocar operador e voltar à Central.
    await expect(page.getByRole("button", { name: "Trocar operador" })).toBeVisible();
    await expect(page.getByRole("link", { name: "Voltar ao Shopman" })).toBeVisible();
    await expectStableScreenshot(page, "login__forbidden", V1280);
  });

  test("falha de sessão mantém o app fechado", async ({ page }) => {
    await openScenario(page, "login-offline", "/", V390);
    await expect(
      page.getByText("nenhum dado de Marketing foi carregado"),
    ).toBeVisible();
    await expectStableScreenshot(page, "login__offline", V390);
  });

  test("teclado mantém foco e ação visíveis", async ({ page }) => {
    await openScenario(page, "login-anonymous", "/", V390);
    await page.getByLabel("Senha").focus();
    await expect(page.getByLabel("Senha")).toBeFocused();
    await expectStableScreenshot(page, "login__keyboard-focus", V390);
  });

  test("limite de tentativas dá espera acionável", async ({ page }) => {
    await openScenario(page, "login-rate-limited", "/", V390);
    await page.getByLabel("Usuário").fill("operadora-visual");
    await page.getByLabel("Senha").fill("senha-incorreta");
    await page.getByRole("button", { name: "Entrar" }).click();
    await expect(page.locator("[data-operator-login-error]")).toContainText(
      "Aguarde um minuto",
    );
    await expectStableScreenshot(page, "login__rate-limited", V390);
  });

  test("sessão expirada explica que o rascunho foi preservado", async ({
    page,
  }) => {
    await seedDraft(
      page,
      "announcement:41",
      "2",
      { body: "Texto anterior" },
      { body: "Rascunho preservado" },
    );
    await openScenario(page, "login-expired", "/", V1280);
    await expect(
      page.getByRole("heading", { name: "Sua sessão terminou" }),
    ).toBeVisible();
    // A frase é a descrição do diálogo (DialogDescription) e também o texto visível.
    await expect(
      page.getByRole("dialog", { name: "Sua sessão terminou" }),
    ).toHaveAccessibleDescription(/rascunho.*preservados/i);
    await expectStableScreenshot(page, "login__expired-with-draft", V1280);
  });
});

test.describe("painel", () => {
  for (const [scenario, state, viewport] of [
    ["board-pending", "pending", V320],
    ["board-degraded", "degraded", V390],
    ["board-empty", "empty", V768],
    ["board-normal", "normal", V1280],
  ] as const) {
    test(`${state} em ${viewport.label}`, async ({ page }) => {
      await openScenario(page, scenario, "/__visual_board", viewport);
      // Com o trocador, abaixo do lg o lugar está no selo e o <h1> fica só para o
      // leitor de tela: confere-se a presença dele, não a vista.
      await expect(
        page.getByRole("heading", { level: 1, name: "Painel" }),
      ).toBeAttached();
      if (scenario === "board-pending") {
        await expect(
          page.getByRole("group", { name: MARKETING_FORM_LABELS.dispatchVia }),
        ).toBeVisible();
        // O "quando" é campo (Imediato | Agendado) e a decisão é binária: o botão que
        // leva à caixa se chama "Continuar", porque daqui nada dispara.
        await expect(
          page.getByRole("group", { name: "Disparo" }),
        ).toBeVisible();
        await expect(
          page.getByRole("button", { name: "Continuar", exact: true }),
        ).toBeVisible();
        await expect(
          page.getByRole("button", { name: "Recusar", exact: true }),
        ).toBeVisible();
        // O rodapé mandava "Aprovar" num card sem botão "Aprovar"; agora ele descreve
        // o que a PRÓXIMA tela mostra, que é o que o "Continuar" abre.
        await expect(
          page.getByText(
            "O texto que você conferir na próxima tela é o que vai: agora, ou na hora que você marcar.",
            {
              exact: false,
            },
          ),
        ).toBeVisible();
        await expect(
          page.getByText("Publicar em", { exact: true }),
        ).toHaveCount(0);
      }
      await expectStableScreenshot(
        page,
        `panel__${state}`,
        viewport,
        "light",
        scenario === "board-pending"
          ? {
              // A mesma árvore macOS/Chromium variou 112 pixels nos ícones.
              // 128 preserva essa margem sem esconder a copy (659 pixels).
              maxDiffPixels: 128,
            }
          : {},
      );
    });
  }
});

// A casa do Marketing (UX-M1, decisão do dono de 03/10/2026). O sino deixou de ter
// lista própria: os retratos "alertas pessoais" e "SSE desconectado na caixa"
// foram removidos junto com o painel que fotografavam.
test.describe("fila de decisões", () => {
  for (const [scenario, state, viewport] of [
    ["board-pending", "pending", V390],
    ["board-pending", "pending", V1280],
    ["board-empty", "empty", V390],
  ] as const) {
    test(`${state} em ${viewport.label}`, async ({ page }) => {
      await openScenario(page, scenario, "/", viewport);
      await expect(
        page.getByRole("heading", { level: 1, name: "Decisões" }),
      ).toBeVisible();
      await expectStableScreenshot(page, `decisions__${state}`, viewport);
    });
  }

  test("agendados no celular", async ({ page }) => {
    await openScenario(page, "board-pending", "/scheduled", V390);
    await expect(
      page.getByRole("heading", { level: 1, name: "Agendados" }),
    ).toBeVisible();
    await expectStableScreenshot(page, "scheduled__list", V390);
  });
});

test.describe("Ajustes, uma rota por lugar", () => {
  test("campanhas em lista no mobile", async ({ page }) => {
    await openScenario(page, "board-normal", "/settings/campaigns", V390);
    await expect(
      page.getByRole("heading", { level: 1, name: "Campanhas" }),
    ).toBeAttached();
    const prepareButton = page
      .getByRole("button", {
        name: /Campanha Fornada artesanal 01/,
      })
      .filter({ has: page.locator("svg") })
      .last();
    const disabledReason = page
      .locator("[data-campaign-disabled-reasons]")
      .first();
    const [prepareBox, reasonBox] = await Promise.all([
      prepareButton.boundingBox(),
      disabledReason.boundingBox(),
    ]);
    expect(prepareBox).not.toBeNull();
    expect(reasonBox).not.toBeNull();
    expect(reasonBox!.y - (prepareBox!.y + prepareBox!.height)).toBeGreaterThanOrEqual(
      12,
    );
    await expectStableScreenshot(page, "settings__campaigns", V390);
  });

  test("plataformas distinguem prontidão e catálogo no desktop", async ({
    page,
  }) => {
    await openScenario(page, "board-normal", "/settings/platforms", V1280);
    await expect(
      page.getByRole("heading", { level: 1, name: "Plataformas" }),
    ).toBeAttached();
    await expectStableScreenshot(page, "settings__platforms", V1280);
  });

  test("ofertas e cupons ficam legíveis no desktop", async ({ page }) => {
    await openScenario(page, "board-normal", "/settings/offers", V1280);
    await expect(
      page.getByRole("heading", { level: 1, name: "Ofertas e cupons" }),
    ).toBeAttached();
    await expect(page.getByText("Hibisco Primavera")).toBeVisible();
    await expectStableScreenshot(page, "settings__offers", V1280);
  });

  test("nova oferta não comprime datas nem múltiplas escolhas no desktop", async ({
    page,
  }, testInfo) => {
    await openScenario(page, "board-normal", "/settings/offers", V1280);
    await page.getByRole("button", { name: "Criar oferta" }).click();
    const dialog = page.getByRole("dialog", { name: "Nova oferta" });
    await expect(dialog.getByRole("group", { name: MARKETING_FORM_LABELS.offerProducts })).toBeVisible();
    await expect(
      dialog.getByRole("group", { name: MARKETING_FORM_LABELS.offerValidityPeriod, exact: true }),
    ).toBeVisible();
    await waitForOperatorScene(
      page,
      page.locator('[data-surface-ready="offers:ready"]'),
      dialog,
    );
    await expectOperatorLabelsFit(page, "new offer dialog desktop");
    await captureOperatorEvidence(
      page,
      testInfo,
      {
        app: "marketing",
        surface: "settings-offers",
        route: "/settings/offers",
        scenario: "new-offer",
        state: "dialog-ready",
        viewport: {
          id: "desktop-1280",
          label: V1280.label,
          width: V1280.width,
          height: V1280.height,
          profile: "desktop-keyboard",
          touch: false,
        },
      },
      // O formulário é deliberadamente rolável; o scanner global considera
      // controles abaixo da dobra como `outside-viewport`. Aqui o contrato é a
      // presença dos grupos + rótulos íntegros, não caber o formulário inteiro.
      { fullPage: false, scan: false },
    );
    // A captura desliga animações e espera estabilidade. Se uma carga/remontagem
    // tardia fechar o diálogo (o flake que abriu este WP), o erro agora aponta a
    // quebra funcional diretamente em vez de aparecer só como 200 mil pixels.
    await expect(dialog).toBeVisible();
  });

  test("novo cupom preserva formulário no mobile", async ({ page }) => {
    await openScenario(page, "board-normal", "/settings/offers", V390);
    await page.getByRole("button", { name: "Mais ações de Ofertas e cupons" }).click();
    await page.getByRole("menuitem", { name: "Criar cupom" }).click();
    await expect(
      page.getByRole("dialog", { name: "Novo cupom" }),
    ).toBeVisible();
    await expect(page.getByLabel(MARKETING_FORM_LABELS.offerCouponCode)).toBeVisible();
    await expectStableScreenshot(page, "settings__coupon-form", V390, "light", {
      fullPage: false,
    });
  });
});

test.describe("cartão de anúncio", () => {
  test("edição longa não perde ações no menor mobile", async ({ page }) => {
    await openScenario(page, "board-pending", "/__visual_board", V320);
    const body = page.getByLabel(MARKETING_FORM_LABELS.announcementBody, { exact: true });
    await body.fill(
      "A fornada artesanal acabou de sair 👩🏽‍🍳🥖✨. أهلاً وسهلاً · ברוכים הבאים. " +
        "Reserve pelo site para retirar hoje: " +
        "https://example.invalid/produtos/pao-artesanal-com-um-caminho-muito-longo-sem-quebras-nem-rastreamento",
    );
    const hashtags = page.getByLabel(MARKETING_FORM_LABELS.announcementHashtags);
    await hashtags.fill(
      "#padaria #fornada #artesanal #bairro #hoje #quentinho #pao #familia #local #novidade",
    );
    await body.evaluate((element) => {
      const field = element as HTMLTextAreaElement;
      field.setSelectionRange(0, 0);
      field.scrollTop = 0;
      field.blur();
    });
    await hashtags.evaluate((element) => {
      const field = element as HTMLInputElement;
      field.setSelectionRange(0, 0);
      field.scrollLeft = 0;
      field.blur();
    });
    // A prévia da v4 fica recolhida. O estado assentado visível é o rascunho salvo;
    // abri-la aqui faria o retrato voltar à anatomia anterior.
    await expect(
      page.getByText("Rascunho salvo neste dispositivo às 10h30."),
    ).toBeVisible();
    await expect(page.getByTestId("preview-status")).toHaveCount(0);
    await expectStableScreenshot(page, "announcement-card__long-edit", V320);
  });

  // O único retrato de caixa de confirmação que sobrou, porque é a única caixa que
  // sobrou: o disparo deixou de pedir cerimônia (ADR-031). Ela diz o efeito pelo nome.
  test("entregar agora abre confirmação factual", async ({ page }) => {
    await openScenario(page, "board-pending", "/__visual_board", V390);
    await page.getByRole("button", { name: "Continuar", exact: true }).click();
    await expect(page.getByRole("dialog")).toContainText("12");
    await expect(page.getByRole("dialog")).toContainText("Publicar e enviar");
    // A caixa mostra o texto que vai sair, não só para quem e onde.
    await expect(page.getByRole("dialog")).toContainText(
      "Pães de fermentação natural",
    );
    await expect(page.getByRole("dialog")).not.toContainText(
      "Confirmar consequência",
    );
    await expectStableScreenshot(
      page,
      "announcement-card__confirm-now",
      V390,
      "light",
      { fullPage: false },
    );
  });

  // V6-MKT (§15): acima do limiar o selo pede a segunda pessoa por push, e a frase
  // e a senha seguem como caminho quando o dispositivo não tem digital cadastrada.
  test("selo acima do limiar pede a segunda pessoa", async ({ page }) => {
    await openScenario(page, "seal-dual", "/__visual_board", V390);
    await page.getByRole("button", { name: "Continuar", exact: true }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog).toContainText(
      "Acima de 500 clientes, outra pessoa confirma",
    );
    await expect(
      dialog.getByRole("button", {
        name: "Pedir a confirmação de outra pessoa",
      }),
    ).toBeVisible();
    await expectStableScreenshot(
      page,
      "announcement-card__seal-dual",
      V390,
      "light",
      {
        fullPage: false,
      },
    );
  });

  test("conflito de rascunho compara as duas versões", async ({ page }) => {
    const base = {
      body: "Texto antigo do servidor",
      hashtags: ["padaria"],
      image_url: "",
      platforms: ["instagram", "whatsapp"],
      publish_at: "",
    };
    await seedDraft(page, "announcement:41", "2", base, {
      ...base,
      body: "Minha edição local para a fornada",
    });
    await openScenario(page, "board-pending", "/__visual_board", V768);
    await expect(
      page.getByText("Este conteúdo também mudou em outra sessão."),
    ).toBeVisible();
    await expect(
      page.getByText(/Compare somente os campos em conflito/),
    ).toBeVisible();
    await expectStableScreenshot(
      page,
      "announcement-card__draft-conflict",
      V768,
    );
  });

  // A prévia em tamanho real: um retrato por FORMATO, no lugar onde a pessoa vai ver.
  // Quatro fotos porque são quatro enquadramentos diferentes, e é pelo enquadramento
  // que o gestor decide. O `waitForFaithfulPreview` vem antes de abrir: a sobreposição
  // lê os artefatos que a prévia fiel trouxe, e fotografá-la antes deles chegarem já
  // deixou esta matriz instável uma vez.
  for (const [format, sceneKind, viewport] of [
    ["story", "story", V390],
    ["feed", "feed", V390],
    ["google-update", "google_update", V390],
    ["whatsapp-message", "whatsapp_message", V390],
  ] as const) {
    test(`prévia simulada de ${format}`, async ({ page }) => {
      await openScenario(
        page,
        "board-all-formats",
        "/__visual_board",
        viewport,
      );
      await waitForFaithfulPreview(page);
      await page
        .getByRole("button", { name: "Ver a prévia em tamanho real" })
        .click();
      const overlay = page.getByTestId("simulated-preview");
      await expect(overlay).toBeVisible();
      await overlay.getByRole("tab", { name: SCENE_TABS[sceneKind] }).click();
      await expect(
        overlay.locator(`[data-scene-kind="${sceneKind}"]`),
      ).toBeVisible();
      await expectStableScreenshot(
        page,
        `simulated-preview__${format}`,
        viewport,
        "light",
        { fullPage: false },
      );
    });
  }

  test("a prévia em tamanho real da confirmação sai do conteúdo congelado", async ({
    page,
  }) => {
    // No celular a folha deixa a própria revisão visível atrás dela. No tablet, onde
    // a caixa cobre a tela, o resumo e esta prévia acompanham a confirmação.
    await openScenario(page, "board-all-formats", "/__visual_board", V768);
    await waitForFaithfulPreview(page);
    await page
      .getByLabel(MARKETING_FORM_LABELS.announcementBody, { exact: true })
      .fill("Texto selado na decisão");
    await expect(page.getByTestId("preview-status")).toHaveCount(0);
    await waitForFaithfulPreview(page);
    await page.getByRole("button", { name: "Continuar", exact: true }).click();
    const dialog = page.getByRole("dialog").first();
    await dialog
      .getByRole("button", { name: "Ver a prévia em tamanho real" })
      .click();
    const overlay = page.getByTestId("simulated-preview");
    // O Story retrata só a imagem — é o contrato da plataforma. O texto selado se lê
    // no retrato que tem texto, e é ele que prova de onde o conteúdo saiu.
    await overlay
      .getByRole("tab", { name: SCENE_TABS.whatsapp_message })
      .click();
    await expect(overlay).toContainText("Texto selado na decisão");
    await expectStableScreenshot(
      page,
      "simulated-preview__from-frozen-command",
      V768,
      "light",
      { fullPage: false },
    );
  });

  test("prévia de plataforma permanece disponível sem tomar a decisão", async ({
    page,
  }) => {
    await openScenario(page, "board-pending", "/__visual_board", V1280);
    // Em uma rodada completa, a compilação do dev server e as 28 cenas anteriores
    // podem atrasar a primeira projeção sem que a interface tenha regredido. Espere
    // o cartão factual, não somente o shell já montado, antes de cobrar seu controle.
    await expect(page.locator("[data-announcement-review]")).toBeVisible({
      timeout: 30_000,
    });
    await expect(
      page.getByRole("button", { name: "Ver como fica em cada plataforma" }),
    ).toBeVisible();
    await expect(page.getByText("Exemplo com:")).toHaveCount(0);
    await expectStableScreenshot(
      page,
      "announcement-card__platform-preview",
      V1280,
    );
  });
});

test.describe("listas operacionais", () => {
  test("campanhas no menor mobile", async ({ page }) => {
    await openScenario(page, "campaigns-dense", "/settings/campaigns", V320);
    await expectStableScreenshot(page, "campaigns__list", V320);
  });

  test("campanhas com filtros persistidos", async ({ page }) => {
    await openScenario(
      page,
      "campaigns-filters",
      "/settings/campaigns?state=inactive&platform=facebook&q=artesanal",
      V390,
    );
    // Os recortes da tela primeiro: no celular a lupa abre a busca da suíte em tela
    // cheia (modal), e o que fica atrás dela sai da árvore de acessibilidade.
    // Abaixo de `sm` os recortes moram no painel de filtros da suíte (o ícone na linha,
    // com o número no canto superior direito, como o do sino) e os chips do cabeçalho
    // dizem quais estão ligados.
    const line = page.locator("[data-page-header-filter-line]");
    const trigger = line.locator("[data-operator-filter-panel-open]");
    await expect(trigger).toHaveAttribute("aria-label", "Filtros: 2 recortes ativos");
    await expect(trigger.locator("xpath=..").locator("[data-slot='base']")).toHaveText("2");
    await expect(line.locator("[data-operator-filter-panel-count]")).toHaveCount(0);
    await expect(page.locator("[data-page-header-active-filter]")).toHaveText([
      "Situação: Desligadas",
      "Plataforma: Facebook",
    ]);
    await trigger.click();
    const filters = page.getByRole("dialog", { name: "Filtros" });
    await expect(filters.getByRole("option", { name: /Plataforma/ })).toContainText("1 escolhido");
    await filters.getByRole("button", { name: "Pronto" }).click();
    await expect(filters).toBeHidden();
    // No celular a busca mora no ⋯ da barra do topo.
    await page.getByRole("button", { name: "Mais ações de Campanhas" }).click();
    await page.getByRole("menuitem", { name: /^Buscar/ }).click();
    const search = page.getByRole("dialog", { name: "Buscar campanha" });
    await expect(search.getByRole("textbox")).toHaveValue("artesanal");
    await expect(
      search.getByText(
        "A busca da suíte não respondeu. O filtro desta tela continua valendo.",
      ),
    ).toBeVisible();
    await expectStableScreenshot(page, "campaigns__filters", V390);
  });

  test("campanhas densas paginam sem ocultar estado", async ({ page }) => {
    await openScenario(page, "campaigns-dense", "/settings/campaigns", V1280);
    await expect(
      page.getByRole("navigation", { name: "Páginas de campanhas" }),
    ).toBeVisible();
    await expectStableScreenshot(page, "campaigns__dense-paginated", V1280);
  });

  test("lista de campanhas realmente vazia", async ({ page }) => {
    await openScenario(page, "campaigns-empty", "/settings/campaigns", V1440);
    await expectStableScreenshot(page, "campaigns__empty", V1440);
  });

  // ⚠️ A grade dos sete dias só tinha retrato a 768px, onde ela cabe numa linha e não
  // prova nada. O aperto mora a 320: sete chips de 44px não cabem lado a lado, e é por
  // isso que a grade reflui para quatro colunas. Mudança feita para o menor mobile
  // precisa de retrato no menor mobile.
  test("os sete dias cabem a 320 porque a grade reflui", async ({ page }) => {
    await openScenario(page, "campaigns-dense", "/settings/campaigns", V320);
    await page.getByRole("button", { name: "Nova campanha" }).click();
    const dialog = page.getByRole("dialog");
    await chooseOption(page, dialog.getByLabel(MARKETING_FORM_LABELS.campaignWhen), "Agendado");
    await prepareNewCampaignForMoment(page);
    await expect(dialog.getByText("Nos dias")).toBeVisible();
    await dialog
      .getByText("Nos dias")
      .evaluate((element) => element.scrollIntoView({ block: "start" }));
    // Os sete continuam alcançáveis, cada um com o alvo de toque inteiro.
    await expect(
      dialog.getByRole("checkbox", { name: "dom", exact: true }),
    ).toBeVisible();
    await expectStableScreenshot(
      page,
      "campaign-form__weekdays-320",
      V320,
      "light",
      { fullPage: false },
    );
  });

  test("nova campanha preserva formulário e CTA com foco", async ({ page }) => {
    await openScenario(page, "campaigns-dense", "/settings/campaigns", V320);
    await page.getByRole("button", { name: "Nova campanha" }).click();
    await page.getByLabel(MARKETING_FORM_LABELS.campaignName).focus();
    await expectStableScreenshot(
      page,
      "campaign-form__new-keyboard",
      V320,
      "light",
      { fullPage: false },
    );
  });

  // Destinos deixou de ser um conjunto de chips à mão: este retrato trava a anatomia
  // oficial do CheckboxGroup (fieldset, linhas inteiras e quadrados opacos sobre a
  // linha), justamente o detalhe que não aparecia em nenhum baseline anterior.
  test("destinos usam o grupo canônico no mobile", async ({ page }) => {
    await openScenario(page, "campaigns-dense", "/settings/campaigns", V390);
    await page.getByRole("button", { name: "Nova campanha" }).click();
    const dialog = page.getByRole("dialog").last();
    await dialog.getByLabel(MARKETING_FORM_LABELS.campaignName).fill("Campanha visual");
    await openCampaignStep(page, "Destinos");
    const group = dialog.getByRole("group", { name: MARKETING_FORM_LABELS.dispatchVia });
    await expect(group).toBeVisible();
    await group.getByRole("checkbox", { name: /Instagram/ }).click();
    // ⚠️ O aviso do rascunho entra depois do nome digitado e empurra o grupo; sem
    // esperá-lo o retrato saía com e sem ele (CI 37979530461).
    await expect(
      dialog.getByText("Rascunho salvo neste dispositivo às 10h30."),
    ).toBeVisible();
    await group.evaluate((element) => element.scrollIntoView({ block: "start" }));
    await expectStableScreenshot(
      page,
      "campaign-form__destinations",
      V390,
      "light",
      { fullPage: false },
    );
  });

  test("edição longa mostra schema completo", async ({ page }) => {
    await openScenario(page, "campaigns-dense", "/settings/campaigns", V390);
    await openCampaignEdit(page, "Fornada artesanal 01");
    await openCampaignStep(page, "Público e momento");
    await expect(page.getByRole("dialog")).toContainText("Público alvo");
    // ⚠️ Sem esta espera o retrato era cara ou coroa: às vezes a prévia fiel ainda
    // dizia "Atualizando todas as plataformas…", às vezes já tinha chegado, e o
    // baseline guardava o que a máquina daquele dia decidiu. O estado assentado é um só.
    await waitForFaithfulPreview(page);
    await expectStableScreenshot(
      page,
      "campaign-form__long-rules",
      V390,
      "light",
      { fullPage: false },
    );
  });

  test("período recorrente usa o campo canônico único", async ({ page }) => {
    await openScenario(page, "campaigns-dense", "/settings/campaigns", V768);
    await page.getByRole("button", { name: "Nova campanha" }).click();
    await chooseOption(page, page.getByLabel(MARKETING_FORM_LABELS.campaignWhen), "Agendado");
    await prepareNewCampaignForMoment(page);
    await expect(page.getByText("Período de veiculação (opcional)")).toBeVisible();
    const period = page.getByRole("group", { name: "Período de veiculação da recorrência" });
    await expect(period).toBeVisible();
    await expect(period.getByRole("spinbutton")).toHaveCount(6);
    await expect(page.locator("input[type='date']:not([aria-hidden='true'])")).toHaveCount(0);
    await expect(
      page.getByText("Rascunho salvo neste dispositivo às 10h30."),
    ).toBeVisible();
  });

  // ⚠️ Os sete checkboxes de público ficam ABAIXO da dobra do diálogo: os retratos que
  // já existiam afirmavam "Público alvo" pelo DOM e nunca mostraram um só deles. Sete
  // controles trocados e nenhum olho em cima é como a deriva de desenho volta.
  test("as escolhas de público são as peças do kit", async ({ page }) => {
    await openScenario(page, "campaigns-dense", "/settings/campaigns", V390);
    await openCampaignEdit(page, "Fornada artesanal 01");
    await openCampaignStep(page, "Público e momento");
    // A prévia fiel chega DEPOIS e empurra o conteúdo; rolar antes dela assentar
    // retrataria o topo do diálogo, que é o que este retrato não quer.
    await waitForFaithfulPreview(page);
    // ⚠️ `scrollIntoView({block:"start"})`, não `scrollIntoViewIfNeeded()`: o segundo
    // rola O MÍNIMO, e o mínimo depende de onde o conteúdo estava quando ele rodou —
    // duas rodadas param em lugares diferentes e o retrato inteiro sai deslocado. Foi
    // o que derrubou os quatro retratos do painel de disparo. "Começa no topo" é um
    // lugar só.
    await page
      .getByRole("dialog")
      .getByText("Público alvo")
      .evaluate((element) => element.scrollIntoView({ block: "start" }));
    await expect(
      page.getByRole("checkbox", { name: "Quem favoritou o produto" }),
    ).toBeInViewport();
    await expectStableScreenshot(
      page,
      "campaign-form__audience-choices",
      V390,
      "light",
      { fullPage: false },
    );
  });

  test("edição completa em desktop", async ({ page }) => {
    await openScenario(page, "campaigns-dense", "/settings/campaigns", V1280);
    await openCampaignEdit(page, "Fornada artesanal 01");
    await waitForFaithfulPreview(page);
    await openCampaignStep(page, "Revisar");
    await expectStableScreenshot(
      page,
      "campaign-form__edit-full",
      V1280,
      "light",
      { fullPage: false },
    );
  });

  test("conflito de campanha mostra diff antes de decidir", async ({
    page,
  }) => {
    const base = {
      name: "Nome anterior",
      trigger: "production_finished",
      template_id: 1,
      platforms: ["instagram", "whatsapp"],
      requires_approval: true,
      expires_after_minutes: 90,
      promotion_ref: "",
      is_active: true,
      audience_rules: { tags: ["clientes-da-casa"] },
    };
    await seedDraft(page, "campaign:1", "2026-09-09T09:40:00-03:00", base, {
      ...base,
      name: "Minha campanha local",
    });
    await openScenario(page, "campaigns-dense", "/settings/campaigns", V1440);
    await openCampaignEdit(page, "Fornada artesanal 01");
    await expect(
      page.getByText("Este conteúdo também mudou em outra sessão."),
    ).toBeVisible();
    await waitForFaithfulPreview(page);
    await expectStableScreenshot(
      page,
      "campaign-form__conflict-diff",
      V1440,
      "light",
      { fullPage: false },
    );
  });

  test("falha de modelos não parece lista vazia", async ({ page }) => {
    await openScenario(page, "templates-outage", "/settings/templates", V390);
    await expect(page.getByRole("alert")).toContainText(
      "não significa que ela esteja vazia",
    );
    await expectStableScreenshot(page, "templates__outage", V390);
  });

  test("modelo mostra dependências antes de apagar", async ({ page }) => {
    await openScenario(page, "templates-dependency", "/settings/templates", V1280);
    await page
      .getByRole("button", { name: "Apagar o modelo Novidades da padaria" })
      .click();
    await expect(page.getByRole("dialog")).toContainText("está em uso");
    await expectStableScreenshot(
      page,
      "templates__dependency-blocked",
      V1280,
      "light",
      { fullPage: false },
    );
  });

  test("edição de modelo cabe no menor mobile", async ({ page }) => {
    await openScenario(page, "templates-list", "/settings/templates", V320);
    await page.locator("main ul li").first().locator("button").first().click();
    await expectStableScreenshot(page, "templates__edit", V320, "light", {
      fullPage: false,
    });
  });

  test("documentação de variável fica no contexto", async ({ page }) => {
    await openScenario(page, "templates-list", "/settings/templates", V390);
    await page.getByRole("button", { name: "Novo modelo" }).click();
    await expect(page.getByText("Variáveis disponíveis")).toBeVisible();
    await expectStableScreenshot(
      page,
      "templates__placeholder-help",
      V390,
      "light",
      { fullPage: false },
    );
  });

  test("variantes reais aparecem no formulário", async ({ page }) => {
    await openScenario(page, "templates-list", "/settings/templates", V768);
    await page.locator("main ul li").first().locator("button").first().click();
    const google = page.getByTestId("composition-google_business");
    await google.locator("[data-composition-toggle]").click();
    // ⚠️ Rolar só depois de o Collapsible abrir por inteiro: rolando no meio da
    // abertura, o corpo do modal ainda é curto e o cartão para mais abaixo (o retrato
    // virava cara ou coroa, CI 37978128873).
    await expect(google.getByText("Tipo de postagem", { exact: true })).toBeVisible();
    await expect
      .poll(() =>
        google.evaluate((element) => {
          element.scrollIntoView({ block: "start" });
          const card = element.getBoundingClientRect().top;
          const body = element.closest('[data-slot="body"]')?.getBoundingClientRect().top ?? 0;
          return Math.round(card - body);
        }),
      )
      .toBeLessThan(40);
    await expect(
      google.getByText("Tipo de postagem", { exact: true }),
    ).toBeInViewport();
    await expectStableScreenshot(
      page,
      "templates__platform-variant",
      V768,
      "light",
      { fullPage: false },
    );
  });

  test("lista de modelos realmente vazia", async ({ page }) => {
    await openScenario(page, "templates-empty", "/settings/templates", V1440);
    await expectStableScreenshot(page, "templates__empty", V1440);
  });

  test("falha de plataformas não parece ausência de configuração", async ({
    page,
  }) => {
    await openScenario(page, "platforms-outage", "/settings/platforms", V390);
    await expect(page.getByRole("alert")).toContainText(
      "não significa que nenhuma plataforma esteja configurada",
    );
    await expectStableScreenshot(page, "platforms__outage", V390);
  });

  test("plataforma pronta em desktop", async ({ page }) => {
    await openScenario(page, "platforms-ready", "/settings/platforms", V1280);
    await expectStableScreenshot(page, "platforms__ready", V1280);
  });

  test("plataforma bloqueada explica reparo no mobile", async ({ page }) => {
    await openScenario(page, "platforms-blocked", "/settings/platforms", V320);
    await page.locator("[data-marketing-platform]").first().click();
    await expect(page.getByRole("dialog").last()).toBeVisible();
    await expectStableScreenshot(page, "platforms__blocked", V320, "light", {
      fullPage: false,
    });
  });

  test("teste sandbox preserva comprovante", async ({ page }) => {
    await openScenario(page, "platforms-ready", "/settings/platforms", V768);
    await page.locator('[data-marketing-platform="whatsapp"]').click();
    await page.getByRole("button", { name: "Enviar teste" }).click();
    await expect(
      page.getByText(/Comprovante visual-test-receipt/),
    ).toBeVisible();
    await expectStableScreenshot(
      page,
      "platforms__test-receipt",
      V768,
      "light",
      { fullPage: false },
    );
  });

  test("conflito de configuração mantém consequência visível", async ({
    page,
  }) => {
    await openScenario(page, "platforms-conflict", "/settings/platforms", V1440);
    await page.locator('[data-marketing-platform="whatsapp"]').click();
    // O modelo aprovado virou UMA linha com lista (`UiSelect`): abre e escolhe,
    // em vez de um cartão por modelo.
    await page.getByRole("button", { name: /Modelo aprovado/ }).click();
    await page
      .getByRole("option", { name: /Aviso de fornada — versão revisada/ })
      .click();
    // O código é o NuxtPinInput: uma casa por dígito.
    const code = page.getByRole("dialog").last().locator('input[data-slot="base"]');
    await expect(code).toHaveCount(6);
    for (const [index, digit] of Array.from("123456").entries()) {
      await code.nth(index).fill(digit);
    }
    await page.getByRole("button", { name: "Salvar configuração" }).click();
    await expect(page.getByText(/mudou em outra sessão/)).toBeVisible();
    await expectStableScreenshot(
      page,
      "platforms__configuration-conflict",
      V1440,
      "light",
      { fullPage: false },
    );
  });
});

test.describe("disparo manual seguro", () => {
  for (const [scenario, state, viewport] of [
    ["fire-zero", "zero-audience", V320],
    ["fire-normal", "confirmation-readiness", V390],
    ["fire-degraded", "degraded-audience", V768],
    ["fire-large", "large-audience", V1280],
  ] as const) {
    test(`${state}`, async ({ page }) => {
      await openScenario(page, scenario, "/settings/campaigns", viewport);
      await page
        .getByRole("button", {
          name: /Preparar o disparo da campanha Fornada artesanal 01/,
        })
        .click();
      await expect(page.getByRole("dialog")).toBeVisible();
      await page.waitForTimeout(450);
      if (scenario === "fire-large") {
        await expect(
          page.getByRole("dialog").getByText("1.999", { exact: true }),
        ).toBeVisible();
      }
      // ⚠️ A contagem chega depois e MUDA A ALTURA do painel. Rolar antes dela assentar
      // deixa o retrato numa posição que ninguém decidiu — e `scrollIntoViewIfNeeded`
      // rola o mínimo, então o offset final depende de quando a altura parou de mexer.
      await expect(page.getByText("Contando…")).toHaveCount(0);
      // Rolagem CRAVADA no fim, em vez de "o mínimo necessário": o que este retrato
      // quer provar é o CTA e o texto acima dele, e o fim do painel é um lugar só.
      await page
        .getByRole("dialog")
        .evaluate((element) => element.scrollTo(0, element.scrollHeight));
      await expectStableScreenshot(
        page,
        `fire-campaign__${state}`,
        viewport,
        "light",
        { fullPage: false },
      );
    });
  }

  test("contagem em andamento mantém o CTA bloqueado", async ({ page }) => {
    await openScenario(page, "fire-loading", "/settings/campaigns", V390);
    await page
      .getByRole("button", {
        name: /Preparar o disparo da campanha Fornada artesanal 01/,
      })
      .click();
    await page.waitForTimeout(400);
    await expect(page.getByText("Contando…")).toBeVisible();
    await expect(
      page.getByRole("dialog").locator('button[type="submit"]'),
    ).toBeDisabled();
    await expectStableScreenshot(
      page,
      "fire-campaign__count-loading",
      V390,
      "light",
      { fullPage: false },
    );
  });

  test("throttle explica a espera sem perder o painel", async ({ page }) => {
    await openScenario(page, "fire-throttled", "/settings/campaigns", V768);
    await page
      .getByRole("button", {
        name: /Preparar o disparo da campanha Fornada artesanal 01/,
      })
      .click();
    await page.waitForTimeout(450);
    await page.getByRole("button", { name: "Revisar anúncio" }).click();
    await expect(page.getByRole("alert")).toContainText(
      "em cerca de 20 minutos",
    );
    await expect(page.getByRole("alert")).toContainText("Nada foi criado");
    await expectStableScreenshot(
      page,
      "fire-campaign__throttled",
      V768,
      "light",
      { fullPage: false },
    );
  });

  test("conflito atualiza a versão e mantém recuperação inline", async ({
    page,
  }) => {
    await openScenario(page, "fire-conflict", "/settings/campaigns", V1024);
    await page
      .getByRole("button", {
        name: /Preparar o disparo da campanha Fornada artesanal 01/,
      })
      .click();
    await page.waitForTimeout(450);
    await page.getByRole("button", { name: "Revisar anúncio" }).click();
    await expect(
      page.getByLabel("Definir público").getByRole("alert"),
    ).toContainText("mudou em outra sessão");
    // ⚠️ O conflito manda recontar o público. Sem esperar o número assentado, o retrato
    // guardava "Contando…" num dia e o total no outro — cara ou coroa decidida pela
    // velocidade da máquina, não pela tela.
    await expect(page.getByText("Contando…")).toHaveCount(0);
    await expectStableScreenshot(
      page,
      "fire-campaign__conflict",
      V1024,
      "light",
      { fullPage: false },
    );
  });

  // ⚠️ O seletor de produto NÃO tinha retrato nenhum: ele só aparece quando o modelo
  // depende do catálogo, e nenhum cenário do harness declarava isso. Sete meses de
  // matriz verde e o controle que o dono reclamou nunca esteve numa imagem.
  test("o produto da ocorrência se escolhe com busca, não rolando a lista", async ({
    page,
  }) => {
    await openScenario(page, "fire-product", "/settings/campaigns", V390);
    await page
      .getByRole("button", {
        name: /Preparar o disparo da campanha Fornada artesanal 01/,
      })
      .click();
    await expect(page.getByText("Produto desta ocorrência")).toBeVisible();
    // NuxtSelectMenu: o gatilho leva o nome do campo.
    await page.getByRole("button", { name: "Produto desta ocorrência" }).click();
    // Acima de doze opções o primitivo abre a busca — é o que separa escolher de rolar.
    await expect(page.getByPlaceholder("Buscar produto")).toBeVisible();
    // "artesanal 1" casa com o 10 ao 14 (a busca do NuxtSelectMenu é por trecho do
    // nome): cinco de catorze.
    await page.getByPlaceholder("Buscar produto").fill("artesanal 1");
    await expect(page.getByRole("option")).toHaveCount(5);
    await expectStableScreenshot(
      page,
      "fire-campaign__product-search",
      V390,
      "light",
      { fullPage: false },
    );
  });

  test("aceite leva direto à revisão, dizendo que nada foi disparado", async ({
    page,
  }) => {
    await openScenario(page, "fire-accepted", "/settings/campaigns", V1440);
    await page
      .getByRole("button", {
        name: /Preparar o disparo da campanha Fornada artesanal 01/,
      })
      .click();
    await page.waitForTimeout(450);
    await page.getByRole("button", { name: "Revisar anúncio" }).click();
    // Sem senha e sem frase digitada: o servidor declara o disparo dispensado de
    // cerimônia (ADR-031) e o navegador consome o token sozinho. O toque em "Disparar
    // agora" é a última coisa que o gestor faz antes de estar na revisão.
    await expect(page).toHaveURL(/\/announcements\/\d+\?dispatch=new#review/);
    await expect(
      page.getByText("Este anúncio acabou de ser criado pelo seu disparo"),
    ).toBeVisible();
    await expect(page.getByText(/Nada foi disparado ainda/)).toBeVisible();
    // Na v4 a prévia fica recolhida até o operador pedir. O retrato protege a revisão
    // no estado em que ela abre, sem reintroduzir conteúdo secundário na decisão.
    // ⚠️ A âncora `#review` rola a página, e o alvo dela AINDA CRESCE enquanto a prévia
    // carrega: o navegador parava em 15px numa rodada e 12px na outra, e o retrato
    // inteiro saía três pixels deslocado. Medido: 3 falhas em 5 rodadas, com e sem as
    // mudanças desta frente. A URL acima já prova que a tela chegou na revisão; o
    // retrato quer o conteúdo, não a posição de rolagem que ninguém decidiu.
    await page.evaluate(() => window.scrollTo(0, 0));
    await expectStableScreenshot(
      page,
      "fire-campaign__review-handoff",
      V1440,
      "light",
      { fullPage: false },
    );
  });
});

test.describe("resultado e histórico", () => {
  for (const [scenario, state, viewport] of [
    ["detail-403", "forbidden", V320],
    ["detail-expired", "expired", V390],
    ["detail-partial", "partial", V768],
    ["detail-pending", "pending", V1280],
    ["detail-unknown", "unknown-reconcile", V1440],
  ] as const) {
    test(`detalhe ${state}`, async ({ page }) => {
      await openScenario(page, scenario, "/announcements/41", viewport);
      await expectStableScreenshot(page, `announcement__${state}`, viewport);
    });
  }

  for (const [scenario, state, viewport] of [
    ["history-filters", "filters", V320],
    ["history-partial", "partial", V390],
    ["history-pagination", "pagination", V768],
    ["history-normal", "normal", V1280],
    ["history-unknown", "unknown", V1440],
  ] as const) {
    test(`histórico ${state}`, async ({ page }) => {
      await openScenario(page, scenario, "/history", viewport);
      await expectStableScreenshot(page, `history__${state}`, viewport);
    });
  }
});

test.describe("erros globais", () => {
  test("offline em 320", async ({ page, context }) => {
    await openScenario(page, "board-normal", "/__visual_error/500", V320);
    await context.setOffline(true);
    await page.evaluate(() => window.dispatchEvent(new Event("offline")));
    await expect(
      page.getByRole("heading", { name: "Você está sem conexão" }),
    ).toBeVisible();
    await expectStableScreenshot(page, "global-error__offline", V320, "light", {
      fullPage: false,
    });
  });

  test("404 verdadeiro em 390", async ({ page }) => {
    await openScenario(page, "board-normal", "/__visual_error/404", V390);
    await expect(
      page.getByRole("heading", { name: "Esta página não existe" }),
    ).toBeVisible();
    await expectStableScreenshot(page, "global-error__404", V390, "light", {
      fullPage: false,
    });
  });

  test("500 preserva referência segura em 1280", async ({ page }) => {
    await openScenario(page, "board-normal", "/__visual_error/500", V1280);
    await expect(page.getByText("visual-mkt046-request")).toBeVisible();
    await expectStableScreenshot(page, "global-error__500", V1280, "light", {
      fullPage: false,
    });
  });

  test("manutenção se distingue de falha genérica", async ({ page }) => {
    await openScenario(page, "board-normal", "/__visual_error/503", V1024);
    await expect(
      page.getByRole("heading", {
        name: "Marketing temporariamente indisponível",
      }),
    ).toBeVisible();
    await expectStableScreenshot(
      page,
      "global-error__maintenance",
      V1024,
      "light",
      { fullPage: false },
    );
  });

  test("contrato incompatível não recomenda novo login", async ({ page }) => {
    await openScenario(page, "board-normal", "/__visual_error/426", V375);
    await expect(
      page.getByRole("heading", { name: "Esta versão precisa ser atualizada" }),
    ).toBeVisible();
    await expectStableScreenshot(
      page,
      "global-error__unsupported-contract",
      V375,
      "light",
      { fullPage: false },
    );
  });
});

test.describe("modos transversais", () => {
  test("tema escuro", async ({ page }) => {
    await openScenario(page, "board-normal", "/__visual_board", V390, "dark");
    await expect(page.locator("html")).toHaveClass(/dark/);
    await expectStableScreenshot(page, "panel__normal", V390, "dark");
  });

  test("equivalente a zoom 200% sem perder ação", async ({ page }) => {
    const zoom = { width: 640, height: 800, label: "zoom-200" };
    await openScenario(page, "platforms-blocked", "/settings/platforms", zoom);
    await expectStableScreenshot(page, "platforms__blocked", zoom, "light", {
      fullPage: false,
      // Chromium rasteriza texto ampliado com uma pequena variação entre
      // processos; limite o ruído à tipografia sem ocultar mudança de layout.
      maxDiffPixels: 1_500,
      maxDiffPixelRatio: 0.004,
    });
  });

  test("foco visível com cores forçadas", async ({ page }) => {
    // A barra de baixo de uma tela do chão (Decisões): Decisões, Agendados e Enviados.
    await openScenario(page, "board-normal", "/", V390);
    await page.emulateMedia({
      forcedColors: "active",
      reducedMotion: "reduce",
    });
    const scheduled = page
      .getByRole("navigation", { name: "Seções do Marketing" })
      .getByRole("link", { name: "Agendados", exact: true });
    await scheduled.focus();
    await expect(scheduled).toBeFocused();
    await expectStableScreenshot(page, "panel__focus-forced-colors", V390);
  });

  test("espaçamento de texto WCAG preserva conteúdo e ações", async ({
    page,
  }) => {
    await openScenario(page, "board-pending", "/__visual_board", V1024);
    await page.addStyleTag({
      content: `
        * { line-height: 1.5 !important; letter-spacing: .12em !important; word-spacing: .16em !important; }
        p { margin-bottom: 2em !important; }
      `,
    });
    await expect(
      page.getByRole("button", { name: "Continuar", exact: true }),
    ).toBeVisible();
    await expectStableScreenshot(page, "panel__text-spacing", V1024);
  });
});
