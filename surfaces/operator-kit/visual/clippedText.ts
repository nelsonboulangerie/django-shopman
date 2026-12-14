import { AssertionError } from "node:assert";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";

import type { Page, TestInfo } from "@playwright/test";

// A sonda de TEXTO CORTADO como trava de CI (#2377). A medida é a de
// `tests/support/clippedText.js` (`findClippedText`, que roda dentro da página) e a régua
// é a da casa (`violatesHouseRule`): aviso e título nunca se cortam, coluna esmagada
// nunca passa, e o resto só passa cortado com o texto inteiro no `title`.
//
// O spec de cada app importa a sonda e a entrega aqui: este arquivo não importa o `.js`,
// para valer igual no vitest do kit (a triagem é função pura) e no Playwright dos apps.
//
// O que já corta hoje não se esconde: fica em `known`, cada entrada com a issue que o
// conserta. A lista só encolhe: entrada que deixou de cortar reprova até sair dela.

export interface ClippedTextFinding {
  mark: number;
  kind: string;
  role: string;
  titled: boolean;
  text: string;
  width: number;
  needed: number;
  height: number;
  neededHeight: number;
  selector: string;
}

/** Um corte conhecido: onde (tela e largura), qual texto, e a issue que o conserta. */
export interface KnownClippedText {
  issue: number;
  route: string;
  width: number;
  /** O texto do achado: igual, ou o padrão quando ele leva hora ou contagem que muda. */
  text: string | RegExp;
  kind?: string;
  /**
   * O corte pode não aparecer numa rodada: depende de conteúdo que muda (os dígitos da
   * hora) ou está na fronteira do pixel (a fonte de outra plataforma desenha 2 px a menos).
   */
  varies?: true;
}

export interface ClippedTextTriage {
  /** Corta e ninguém declarou: reprova. */
  undeclared: ClippedTextFinding[];
  /** Corta e está na lista, com issue. */
  declared: Array<ClippedTextFinding & { issue: number }>;
  /** Está na lista e já não corta: a lista encolhe. */
  stale: KnownClippedText[];
}

function matches(finding: ClippedTextFinding, known: KnownClippedText) {
  if (known.kind && known.kind !== finding.kind) return false;
  return typeof known.text === "string" ? known.text === finding.text : known.text.test(finding.text);
}

/**
 * Separa o que viola a régua, numa tela e largura, entre o declarado, o novo e o que já
 * saiu. Cada entrada da lista cobre UM achado: o segundo elemento que corta o mesmo texto
 * é corte novo, não carona na entrada do primeiro.
 */
export function triageClippedText(
  violations: readonly ClippedTextFinding[],
  known: readonly KnownClippedText[],
  where: { route: string; width: number },
): ClippedTextTriage {
  const here = known.filter((entry) => entry.route === where.route && entry.width === where.width);
  const undeclared: ClippedTextFinding[] = [];
  const declared: Array<ClippedTextFinding & { issue: number }> = [];
  const used = new Set<KnownClippedText>();
  for (const finding of violations) {
    const entry = here.find((candidate) => !used.has(candidate) && matches(finding, candidate));
    if (entry) {
      used.add(entry);
      declared.push({ ...finding, issue: entry.issue });
    } else {
      undeclared.push(finding);
    }
  }
  return { undeclared, declared, stale: here.filter((entry) => !used.has(entry) && !entry.varies) };
}

export function describeClippedText(finding: ClippedTextFinding) {
  return (
    `${finding.kind} (${finding.role}) "${finding.text}" ` +
    `${finding.width}x${finding.height} px, pede ${finding.needed}x${finding.neededHeight} | ${finding.selector}`
  );
}

export interface ClippedTextProbe {
  find: (options: { mark: boolean }) => ClippedTextFinding[];
  violates: (finding: ClippedTextFinding) => boolean;
}

/**
 * Mede a tela aberta e reprova em texto cortado que ninguém declarou, ou em entrada da
 * lista que já não corta. Anexa ao relatório a captura da tela e a lista medida. Com
 * `CLIPPED_TEXT_EVIDENCE=<pasta>`, grava também o recorte de cada achado (a captura
 * que vai para a issue) e não reprova: é o modo de levantar a lista.
 */
export async function expectNoUndeclaredClippedText(
  page: Page,
  testInfo: TestInfo,
  options: { app: string; route: string; width: number; probe: ClippedTextProbe; known: readonly KnownClippedText[] },
) {
  const { app, route, width, probe, known } = options;
  await page.evaluate(() => document.fonts.ready);
  const found = (await page.evaluate(probe.find, { mark: true })) as ClippedTextFinding[];
  const violations = found.filter((finding) => probe.violates(finding));
  const triage = triageClippedText(violations, known, { route, width });

  const slug = `${app}__${route.replace(/[^a-z0-9]+/gi, "_") || "_"}__${width}`;
  await testInfo.attach(`clipped-text:${slug}.json`, {
    body: JSON.stringify({ app, route, width, ...triage }, null, 2),
    contentType: "application/json",
  });

  const evidence = process.env.CLIPPED_TEXT_EVIDENCE;
  if (evidence) {
    if (!violations.length) return triage;
    mkdirSync(evidence, { recursive: true });
    writeFileSync(join(evidence, `${slug}.json`), JSON.stringify({ app, route, width, violations }, null, 2));
    const viewport = page.viewportSize() ?? { width, height: 900 };
    for (const finding of violations) {
      const target = page.locator(`[data-clipped-text="${finding.mark}"]`).first();
      await target.scrollIntoViewIfNeeded();
      const box = await target.boundingBox();
      if (!box) continue;
      const x = Math.max(0, Math.floor(box.x - 48));
      const y = Math.max(0, Math.floor(box.y - 48));
      const clip = {
        x,
        y,
        width: Math.max(1, Math.min(viewport.width - x, Math.ceil(box.width + 96))),
        height: Math.max(1, Math.min(viewport.height - y, Math.ceil(box.height + 96))),
      };
      await page.screenshot({ path: join(evidence, `${slug}__${finding.mark}.png`), clip });
    }
    return triage;
  }

  if (triage.undeclared.length || triage.stale.length) {
    await testInfo.attach(`clipped-text:${slug}.png`, {
      body: await page.screenshot({ animations: "disabled", caret: "hide" }),
      contentType: "image/png",
    });
    const lines = [
      ...triage.undeclared.map((finding) => `texto cortado: ${describeClippedText(finding)}`),
      ...triage.stale.map((entry) => `já não corta, tire da lista (#${entry.issue}): ${String(entry.text)}`),
    ];
    // Falha de asserção, não erro de ambiente: é a tela que não passou na régua.
    throw new AssertionError({ message: `${app} ${route} a ${width} px\n${lines.join("\n")}`, actual: lines, expected: [] });
  }
  return triage;
}
