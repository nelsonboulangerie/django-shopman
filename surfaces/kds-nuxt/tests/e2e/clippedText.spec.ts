import { test, type Page } from "@playwright/test";

import { expectNoUndeclaredClippedText, type KnownClippedText } from "../../../operator-kit/visual/clippedText";
import { waitForAnimationsToSettle } from "../../../operator-kit/visual/playwright";
// @ts-expect-error — módulo JS puro, serializado e injetado na página como está.
import { findClippedText, violatesHouseRule } from "../../../operator-kit/tests/support/clippedText.js";

// A sonda de texto cortado na Cozinha (#2377). Em cada tela, nas larguras do contrato
// (375, o celular; 1024, o tablet deitado da bancada), nenhum texto fica cortado sem
// intenção declarada: aviso e título nunca se cortam, coluna esmagada nunca passa, e o
// resto só passa cortado com o texto inteiro no `title`. É geometria, não retrato.
//
// As estações cheias vêm dos quadros da prévia (cookie `e2e_kds=preview`), como na
// trava da sobreposição. O que corta hoje fica em KNOWN, cada entrada com a issue que o
// conserta. Achado novo reprova; entrada que deixou de cortar também, até sair da lista.
const WIDTHS = [375, 1024] as const;

const authed = { name: "e2e_session", value: "authed", domain: "127.0.0.1", path: "/" };
const preview = { name: "e2e_kds", value: "preview", domain: "127.0.0.1", path: "/" };

const SCREENS = [
  { route: "/", cookies: [authed, preview] },
  { route: "/bancada", cookies: [authed, preview] },
  { route: "/cafes", cookies: [authed, preview] },
  { route: "/lanches", cookies: [authed, preview] },
  { route: "/picking", cookies: [authed, preview] },
  { route: "/saida", cookies: [authed, preview] },
  { route: "/bancada (sem ticket)", path: "/bancada", cookies: [authed] },
  { route: "/ (sem sessão)", path: "/", cookies: [] },
  { route: "/pickup", cookies: [] },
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

    for (const screen of SCREENS) {
      test(`a tela ${screen.route}`, async ({ page, context }, testInfo) => {
        await context.addCookies([...screen.cookies]);
        await page.goto("path" in screen ? screen.path : screen.route);
        await settle(page);
        await expectNoUndeclaredClippedText(page, testInfo, {
          app: "kds",
          route: screen.route,
          width,
          probe: { find: findClippedText, violates: violatesHouseRule },
          known: KNOWN,
        });
      });
    }
  });
}
