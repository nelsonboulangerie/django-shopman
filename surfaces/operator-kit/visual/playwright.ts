import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import type { Locator, Page, PlaywrightTestConfig, TestInfo } from "@playwright/test";

import { selectedOperatorViewports, type OperatorVisualViewport } from "./matrix";
import {
  OPERATOR_LABEL_FINDINGS,
  OPERATOR_OVERLAP_FINDINGS,
  scanOperatorGeometry,
  type OperatorGeometryFinding,
} from "./scanner";

const visualRoot = dirname(fileURLToPath(import.meta.url));

export interface OperatorVisualConfigOptions {
  app: string;
  testDir: string;
  outputDir?: string;
  snapshotPathTemplate?: string;
  webServer?: PlaywrightTestConfig["webServer"];
  testIgnore?: PlaywrightTestConfig["testIgnore"];
  use?: PlaywrightTestConfig["use"];
  matrix?: boolean;
}

export interface OperatorEvidenceIdentity {
  app: string;
  surface: string;
  route: string;
  scenario: string;
  state: string;
  theme?: "light" | "dark";
  viewport: OperatorVisualViewport;
}

export function defineOperatorVisualConfig(options: OperatorVisualConfigOptions): PlaywrightTestConfig {
  const matrix = options.matrix === false ? null : selectedOperatorViewports();
  return {
    testDir: options.testDir,
    testMatch: "**/*.spec.ts",
    ...(options.testIgnore ? { testIgnore: options.testIgnore } : {}),
    outputDir: options.outputDir ?? "./test-results/operator-visual",
    snapshotPathTemplate: options.snapshotPathTemplate ?? "{testDir}/baselines/{arg}{ext}",
    fullyParallel: false,
    forbidOnly: true,
    retries: 0,
    workers: 1,
    // O primeiro navegador de cada servidor de dev paga a compilação lazy do
    // bundle; 60s de teste / 10s de asserção reprovavam por frio, não por bug.
    timeout: 90_000,
    globalSetup: join(visualRoot, "globalSetup.ts"),
    reporter: [["list"], [join(visualRoot, "reporter.ts")]],
    expect: {
      timeout: 45_000,
      toHaveScreenshot: { animations: "disabled", caret: "hide", maxDiffPixelRatio: 0.001, threshold: 0.2 },
    },
    ...(options.webServer ? { webServer: options.webServer } : {}),
    ...(matrix
      ? {
          projects: matrix.map((viewport) => ({
            name: viewport.id,
            metadata: { operatorViewport: viewport, operatorApp: options.app },
            use: {
              viewport: {
                width: Math.round(viewport.width / (viewport.zoom ?? 1)),
                height: Math.round(viewport.height / (viewport.zoom ?? 1)),
              },
              hasTouch: viewport.touch,
              isMobile: viewport.profile === "mobile-touch",
              deviceScaleFactor: viewport.zoom ?? 1,
            },
          })),
        }
      : {}),
    use: {
      browserName: "chromium",
      headless: true,
      colorScheme: "light",
      locale: "pt-BR",
      reducedMotion: "reduce",
      serviceWorkers: "block",
      timezoneId: "America/Sao_Paulo",
      trace: "retain-on-failure",
      ...options.use,
    },
  };
}

export function operatorScenarioSelected(identity: Pick<OperatorEvidenceIdentity, "app" | "route" | "scenario">): boolean {
  const selections = {
    app: process.env.OPERATOR_VISUAL_APP,
    route: process.env.OPERATOR_VISUAL_ROUTE,
    scenario: process.env.OPERATOR_VISUAL_SCENARIO,
  };
  return Object.entries(selections).every(([key, value]) => !value || identity[key as keyof typeof identity] === value);
}

export async function captureOperatorEvidence(
  page: Page,
  testInfo: TestInfo,
  identity: OperatorEvidenceIdentity,
  options: { fullPage?: boolean; scan?: boolean; allowedFindings?: readonly OperatorGeometryFinding["kind"][] } = {},
) {
  await page.evaluate(() => document.fonts.ready);
  const findings = options.scan === false ? [] : await scanOperatorGeometry(page, { touch: identity.viewport.touch });
  const allowed = new Set(options.allowedFindings ?? []);
  const blocking = findings.filter((finding) => !allowed.has(finding.kind));
  const slug = [identity.app, identity.surface, identity.scenario, identity.state, identity.viewport.id, identity.theme ?? "light"].join("__");
  const screenshot = testInfo.outputPath(`${slug}.png`);
  await page.screenshot({ path: screenshot, fullPage: options.fullPage ?? true, animations: "disabled", caret: "hide" });
  testInfo.annotations.push({ type: "operator-evidence", description: JSON.stringify({ ...identity, findings }) });
  await testInfo.attach(`operator-evidence:${slug}`, { path: screenshot, contentType: "image/png" });
  if (blocking.length) {
    throw new Error(blocking.map((finding) => `${finding.kind} ${finding.selector}: ${finding.message}`).join("\n"));
  }
  return { screenshot, findings };
}

/**
 * Espera as animações finitas da tela terminarem antes de medir.
 *
 * O Modal do Nuxt UI entra com `scale-in` (200 ms, opacidade 0 → 1), e o gate de login
 * vive dentro dele. O axe mede o contraste com a opacidade do momento: no WebKit ele
 * chegou a rodar com o diálogo a ~94% e leu o latão do Entrar (#8b6b2e, 4,95:1 com o
 * texto branco) como #92743a a 4,35:1 (fila do #2145, 06/11/2026). Medir no meio de uma
 * entrada é medir uma cor que a tela não tem. Animação infinita (spinner, anel de
 * timer) fica de fora: ela não termina e não é de entrada.
 */
export async function waitForAnimationsToSettle(page: Page) {
  await page.evaluate(async () => {
    const finite = document
      .getAnimations()
      .filter((animation) => {
        const end = Number(animation.effect?.getComputedTiming().endTime);
        // Só a que está rodando: pausada nunca resolve `finished` e prenderia o teste.
        return animation.playState === "running" && Number.isFinite(end);
      });
    // `allSettled`: animação cancelada (o Vue desmontou o nó) também conta como acabada.
    await Promise.allSettled(finite.map((animation) => animation.finished));
    await new Promise<void>((resolve) =>
      requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
    );
  });
}

/**
 * Barreira comum entre "a página hidratou" e "a cena está pronta para ser
 * avaliada". O marcador pertence ao app e só muda para `ready` depois dos dados
 * que definem a cena; `subject` protege uma interação (por exemplo um diálogo)
 * contra uma remontagem tardia durante a estabilização de fontes/layout.
 */
export async function waitForOperatorScene(
  page: Page,
  ready: Locator,
  subject?: Locator,
) {
  await ready.waitFor({ state: "visible" });
  if (subject) await subject.waitFor({ state: "visible" });
  await page.evaluate(() => document.fonts.ready);
  await page.evaluate(
    () => new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))),
  );
  await ready.waitFor({ state: "visible" });
  if (subject) await subject.waitFor({ state: "visible" });
}

/**
 * A trava do rótulo que cabe para as matrizes que ainda não passam a varredura de
 * geometria inteira (Marketing, Produção, Cozinha): só texto de controle que vaza ou
 * corta, controles sobrepostos e texto de peça fixa. Reprova com a lista do que achou.
 */
export async function expectOperatorLabelsFit(page: Page, context = "") {
  await page.evaluate(() => document.fonts.ready);
  const findings = await scanOperatorGeometry(page, { only: OPERATOR_LABEL_FINDINGS });
  if (findings.length) {
    throw new Error(
      `${context ? `${context}: ` : ""}rótulo que não cabe\n` +
        findings.map((finding) => `${finding.kind} ${finding.selector}: ${finding.message}`).join("\n"),
    );
  }
}

/**
 * A trava da sobreposição (dono, 07/11/2026: "parece coisa de amador; não pode
 * acontecer, nem nessa tela nem em nenhuma"). Nada visível se desenha por cima de
 * outra coisa visível na mesma camada: controle sobre controle e texto solto (título,
 * selo, hora, contagem) sobre controle ou sobre outro texto. Reprova com a lista.
 * Camada empilhada de propósito se declara com `data-operator-overlap-allowed`.
 */
export async function expectNoOperatorOverlap(page: Page, context = "") {
  await page.evaluate(() => document.fonts.ready);
  const findings = await scanOperatorGeometry(page, { only: OPERATOR_OVERLAP_FINDINGS, contentOverlap: true });
  if (findings.length) {
    throw new Error(
      `${context ? `${context}: ` : ""}peças sobrepostas\n` +
        findings.map((finding) => `${finding.kind} ${finding.selector}: ${finding.message}`).join("\n"),
    );
  }
}
