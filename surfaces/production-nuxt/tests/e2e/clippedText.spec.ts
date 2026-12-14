import { test, type Page } from "@playwright/test";

import { expectNoUndeclaredClippedText, type KnownClippedText } from "../../../operator-kit/visual/clippedText";
import { waitForAnimationsToSettle } from "../../../operator-kit/visual/playwright";
// @ts-expect-error — módulo JS puro, serializado e injetado na página como está.
import { findClippedText, violatesHouseRule } from "../../../operator-kit/tests/support/clippedText.js";

// A sonda de texto cortado na Produção (#2377). Em cada tela, nas larguras do contrato
// (375, o celular da gerente; 1024, o tablet deitado do chão), nenhum texto fica cortado
// sem intenção declarada: aviso e título nunca se cortam, coluna esmagada nunca passa, e
// o resto só passa cortado com o texto inteiro no `title`. É geometria, não retrato.
//
// O spec define as próprias larguras, então roda num project só (chromium-desktop), como
// a trava da sobreposição; as telas abrem no cenário povoado do mock. O que corta hoje
// fica em KNOWN, cada entrada com a issue que o conserta. Achado novo reprova; entrada
// que deixou de cortar também, até sair da lista.
const WIDTHS = [375, 1024] as const;

const PROBE_PROJECT = "chromium-desktop";

const ROUTES: ReadonlyArray<{ path: string; scenario: string }> = [
  { path: "/", scenario: "populated" },
  { path: "/plan", scenario: "populated" },
  { path: "/mise-en-place", scenario: "populated" },
  { path: "/timers", scenario: "populated" },
  { path: "/close", scenario: "populated" },
  { path: "/close?lot=104", scenario: "populated" },
  { path: "/quality", scenario: "populated" },
  { path: "/board", scenario: "populated" },
  { path: "/reports", scenario: "reports-populated" },
  { path: "/recipes", scenario: "populated" },
  { path: "/recipes/review", scenario: "populated" },
  { path: "/recipes/new", scenario: "populated" },
  { path: "/recipes/compare", scenario: "populated" },
  { path: "/recipes/pao-frances", scenario: "populated" },
  { path: "/recipes/pao-frances/edit", scenario: "populated" },
];

const KNOWN: readonly KnownClippedText[] = [
  // O selo de leitura corta a hora em 1024 px ("12h…"). Depende dos dígitos do relógio.
  { issue: 5147, route: "/", width: 1024, text: /^\d{2}h\d{2}$/, varies: true },
  { issue: 5147, route: "/plan", width: 1024, text: /^\d{2}h\d{2}$/, varies: true },
  { issue: 5147, route: "/mise-en-place", width: 1024, text: /^\d{2}h\d{2}$/, varies: true },
  { issue: 5147, route: "/timers", width: 1024, text: /^\d{2}h\d{2}$/, varies: true },
  { issue: 5147, route: "/close", width: 1024, text: /^\d{2}h\d{2}$/, varies: true },
  { issue: 5147, route: "/close?lot=104", width: 1024, text: /^\d{2}h\d{2}$/, varies: true },
  { issue: 5147, route: "/quality", width: 1024, text: /^\d{2}h\d{2}$/, varies: true },
  { issue: 5147, route: "/reports", width: 1024, text: /^\d{2}h\d{2}$/, varies: true },
  // Receitas: o nome da ficha trunca sem o texto inteiro na dica.
  { issue: 5147, route: "/recipes", width: 375, text: "Croissant de manteiga", kind: "ellipsis" },
  { issue: 5147, route: "/recipes", width: 375, text: "Pão de campanha (levain)", kind: "ellipsis" },
  { issue: 5147, route: "/recipes", width: 1024, text: "Croissant de manteiga", kind: "ellipsis" },
  // Timers: o nome do produto trunca no botão, sem a dica. Faltam 2 px no navegador da
  // CI; na fonte do macOS ele cabe.
  { issue: 5147, route: "/timers", width: 375, text: "Pain au chocolat", kind: "ellipsis", varies: true },
  // Relatórios: a coluna "Ficha técnica" tem 69 px (a régua pede 72).
  { issue: 5147, route: "/reports", width: 375, text: "Ficha técnica", kind: "crushed" },
  { issue: 5147, route: "/reports", width: 1024, text: "Ficha técnica", kind: "crushed" },
];

async function settle(page: Page) {
  await page.waitForLoadState("networkidle");
  await page.evaluate(() => document.fonts.ready);
  await waitForAnimationsToSettle(page);
}

test.beforeEach(({}, testInfo) => {
  test.skip(testInfo.project.name !== PROBE_PROJECT, `a sonda roda as próprias larguras em ${PROBE_PROJECT}`);
});

for (const width of WIDTHS) {
  test.describe(`${width} px`, () => {
    test.use({ viewport: { width, height: width < 768 ? 812 : 768 } });

    for (const route of ROUTES) {
      test(`a tela ${route.path}`, async ({ context, page }, testInfo) => {
        await context.addCookies([
          { name: "e2e_session", value: "authed", domain: "127.0.0.1", path: "/" },
          { name: "e2e_scenario", value: route.scenario, domain: "127.0.0.1", path: "/" },
        ]);
        await page.goto(route.path);
        await settle(page);
        await expectNoUndeclaredClippedText(page, testInfo, {
          app: "production",
          route: route.path,
          width,
          probe: { find: findClippedText, violates: violatesHouseRule },
          known: KNOWN,
        });
      });
    }
  });
}
