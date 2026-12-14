import { writeFileSync } from "node:fs";

import { expect, test } from "@playwright/test";

// #4592 (origem #3669): no quadro de lotes, "21,6 kg" nunca se separa entre o número e a
// unidade. É geometria, não retrato: em 1024 e em 375 px, cada quantidade em kg do quadro
// ocupa uma linha só na tela, e continua numa linha só quando o espaço some (a mesma
// fonte, numa caixa de 1 px). A segunda medida é a que reprova se o espaço não separável
// do formatador comum (`joinQty`) voltar a ser um espaço comum, mesmo numa coluna folgada.
//
// As capturas das duas larguras ficam no artefato de evidência do job.
//
// O spec define as próprias larguras, então roda num project só; os demais o pulam.
const PROJECT = "chromium-desktop";
const VIEWPORTS = [
  { width: 1024, height: 768 },
  { width: 375, height: 812 },
] as const;

type Measured = { text: string; lines: number; squeezedLines: number };

test.beforeEach(({}, testInfo) => {
  test.skip(
    testInfo.project.name !== PROJECT,
    `a trava roda as próprias larguras em ${PROJECT}`,
  );
});

for (const viewport of VIEWPORTS) {
  test.describe(`${viewport.width} px`, () => {
    test.use({ viewport });

    test("número e unidade em kg ficam numa linha só no quadro de lotes", async ({
      context,
      page,
    }, testInfo) => {
      await context.addCookies([
        {
          name: "e2e_session",
          value: "authed",
          domain: "127.0.0.1",
          path: "/",
        },
        {
          name: "e2e_scenario",
          value: "populated-kg",
          domain: "127.0.0.1",
          path: "/",
        },
      ]);
      await page.goto("/");
      await page.locator('[data-open-row][data-sku="MASSA-FOLHADA"]').waitFor();
      await page.waitForLoadState("networkidle");
      await page.evaluate(() => document.fonts.ready);

      const measured = await page
        .locator("[data-open-table]")
        .evaluate((table): Measured[] => {
          // `\s` casa o espaço comum e o não separável: a medida acha a quantidade nos dois casos.
          const quantity = /\d[\d.,]*\s+kg(?!\p{L})/u;
          const lineCount = (range: Range) =>
            new Set(
              Array.from(range.getClientRects())
                .filter((rect) => rect.width > 0)
                .map((rect) => Math.round(rect.top)),
            ).size;
          const out: Measured[] = [];
          const walker = document.createTreeWalker(table, NodeFilter.SHOW_TEXT);
          for (let node = walker.nextNode(); node; node = walker.nextNode()) {
            const parent = node.parentElement;
            const match = quantity.exec(node.textContent ?? "");
            if (!parent || !match || !parent.checkVisibility()) continue;

            const onScreen = document.createRange();
            onScreen.setStart(node, match.index);
            onScreen.setEnd(node, match.index + match[0].length);

            const probe = document.createElement("span");
            probe.textContent = match[0];
            probe.style.cssText =
              "position:absolute;left:0;top:0;display:block;width:1px;white-space:normal;visibility:hidden";
            probe.style.font = getComputedStyle(parent).font;
            document.body.append(probe);
            const squeezed = document.createRange();
            squeezed.selectNodeContents(probe);
            const squeezedLines = lineCount(squeezed);
            probe.remove();

            out.push({
              text: match[0].replace(/\s/g, " "),
              lines: lineCount(onScreen),
              squeezedLines,
            });
          }
          return out;
        });

      await page.screenshot({
        path: testInfo.outputPath(`quadro-de-lotes-kg-${viewport.width}.png`),
        fullPage: true,
      });
      // Em arquivo, para sair no artefato também quando passa.
      const measurePath = testInfo.outputPath(`medida-kg-${viewport.width}.json`);
      writeFileSync(measurePath, JSON.stringify({ viewport, measured }, null, 2));
      await testInfo.attach(`medida-kg-${viewport.width}.json`, {
        path: measurePath,
        contentType: "application/json",
      });

      // O planejado (dois lotes de 21,6) e o previsto (o lote em produção) da massa em kg.
      expect(measured.map((item) => item.text)).toEqual(
        expect.arrayContaining(["43,2 kg", "21,6 kg"]),
      );
      expect(
        measured.filter((item) => item.lines !== 1),
        "quantidade em kg quebrada entre o número e a unidade na tela",
      ).toEqual([]);
      expect(
        measured.filter((item) => item.squeezedLines !== 1),
        "número e unidade separáveis: falta o espaço não separável entre eles",
      ).toEqual([]);
    });
  });
}
