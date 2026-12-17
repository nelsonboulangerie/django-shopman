import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

import { nextActionFirst } from "~/presentation/preorders";

// A J5 ao vivo pelo cartão (#2579, WP-E10): a Fran faz a encomenda de Retirada para o
// próximo dia aberto, ela aparece no dia dela em Encomendas, e hoje abre pela pronta.
// A jornada mora em `tests/e2e-live/j5-encomenda-de-amanha.live.spec.ts`, no harness do
// WP-E12 (`scripts/run_pos_e2e_live.sh`), que não está em workflow nenhum. Este guarda
// confere, lendo arquivo, que o harness a pega pelo filtro padrão, que ela roda nos dois
// tamanhos sem passo pulado, que os passos estão na ordem e que a regra que ela prova
// pela tela (a pronta primeiro, `nextActionFirst`) é a do app.

const appDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const repo = resolve(appDir, "..", "..");
const SPEC_NAME = "j5-encomenda-de-amanha.live.spec.ts";
const SPEC = join(appDir, "tests", "e2e-live", SPEC_NAME);
const RUNNER = join(repo, "scripts", "run_pos_e2e_live.sh");
const LIVE_CONFIG = join(appDir, "playwright.live.config.ts");

const read = (path: string) => (existsSync(path) ? readFileSync(path, "utf8") : "");

describe("J5 ao vivo: a encomenda de amanhã pelo cartão, e hoje abre pela pronta", () => {
  it("o harness ao vivo pega a jornada pelo filtro padrão", () => {
    expect(existsSync(SPEC), `falta tests/e2e-live/${SPEC_NAME}`).toBe(true);
    const config = read(LIVE_CONFIG);
    expect(config).toContain('testDir: "./tests/e2e-live"');
    expect(config).toContain('testMatch: "**/*.live.spec.ts"');
    const filter = /set -- "operador\\\.live" "([^"]+)"/.exec(read(RUNNER))?.[1];
    expect(filter, "o filtro padrão de scripts/run_pos_e2e_live.sh").toBeTruthy();
    expect(new RegExp(filter!).test(`tests/e2e-live/${SPEC_NAME}`)).toBe(true);
  });

  it("roda no celular e no balcão, a partir da Caixa no quadro, sem passo pulado", () => {
    const spec = read(SPEC);
    expect(spec).toContain('for (const device of ["phone", "counter"] as const)');
    expect(spec).toContain("{ cashierAtCounter: page }");
    expect(spec).not.toMatch(/(test|describe)\.(skip|fixme|only|fail)\(/);
    expect(spec).not.toMatch(/expect\.soft\(/);
  });

  it("os passos estão na ordem: Retirada no próximo dia aberto, fecha, hoje pela pronta, a nova no dia dela, devolve", () => {
    const spec = read(SPEC);
    const steps = [
      "await schedulesNextOpenDayPickup(page);",
      "{ name: /^Validar/ }",
      '.toBe(200);',
      'await page.goto("/preorders");',
      'toContainText("Pronto"',
      "[data-preorder-card=\"${ref}\"]",
      'toContainText("Retirada")',
      "await cancelsPaidPreorder(page, ref);",
    ];
    const positions = steps.map((step) => spec.indexOf(step));
    positions.forEach((position, i) => expect(position, `passo ausente: ${steps[i]}`).toBeGreaterThan(-1));
    expect([...positions].sort((a, b) => a - b)).toEqual(positions);
  });

  it("a regra que a tela prova é a do app: na mesma janela, a pronta vem primeiro", () => {
    const cards = [
      { ref: "A", situation: "new", window_label: "A combinar" },
      { ref: "B", situation: "to_pay", window_label: "A combinar" },
      { ref: "C", situation: "ready", window_label: "A combinar" },
    ] as const;
    expect(nextActionFirst(cards as never).map((card: { ref: string }) => card.ref)).toEqual(["C", "A", "B"]);
    expect(read(join(appDir, "app", "components", "PosPreorderRow.vue"))).toContain(':data-preorder-card="card.ref"');
  });
});
