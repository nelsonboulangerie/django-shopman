import { test, type Page } from "@playwright/test";

import { expectNoUndeclaredClippedText, type KnownClippedText } from "../../../operator-kit/visual/clippedText";
import { waitForAnimationsToSettle } from "../../../operator-kit/visual/playwright";
// @ts-expect-error — módulo JS puro, serializado e injetado na página como está.
import { findClippedText, violatesHouseRule } from "../../../operator-kit/tests/support/clippedText.js";

// A sonda de texto cortado no Gestor (#2377). Em cada tela, nas larguras do contrato
// (375, o celular da gerente; 1024, o tablet deitado), nenhum texto fica cortado sem
// intenção declarada: aviso e título nunca se cortam, coluna esmagada nunca passa, e o
// resto só passa cortado com o texto inteiro no `title`. É geometria, não retrato.
//
// O que corta hoje fica em KNOWN, cada entrada com a issue que o conserta. Achado novo
// reprova; entrada que deixou de cortar também, até sair da lista.
const WIDTHS = [375, 1024] as const;

const ROUTES = [
  "/",
  "/?view=board",
  "/?view=queue",
  "/WEB-20260625-0007",
  "/WEB-20260625-0008",
  "/history",
  "/catalog",
  "/customers",
  "/customers/groups",
  "/customers/merges",
  "/feeds",
  "/workstations",
  "/settings",
] as const;

const KNOWN: readonly KnownClippedText[] = [];

async function settle(page: Page) {
  await page.waitForLoadState("networkidle");
  await page.evaluate(() => document.fonts.ready);
  await waitForAnimationsToSettle(page);
}

for (const width of WIDTHS) {
  test.describe(`${width} px`, () => {
    test.use({ viewport: { width, height: width < 768 ? 812 : 768 } });

    for (const route of ROUTES) {
      test(`a tela ${route}`, async ({ page }, testInfo) => {
        await page.goto(route);
        await settle(page);
        await expectNoUndeclaredClippedText(page, testInfo, {
          app: "orders",
          route,
          width,
          probe: { find: findClippedText, violates: violatesHouseRule },
          known: KNOWN,
        });
      });
    }
  });
}
