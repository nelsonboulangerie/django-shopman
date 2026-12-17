import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

import { tabCardBadge } from "~/presentation/tabBoard";

// A J4 da Cozinha ao vivo (#5458, sobra do #2566): o balcão manda o café, a Cozinha
// (outro dispositivo, o app kds-nuxt) inicia e marca Pronto, e a comanda acende no quadro
// do PDV sem ninguém tocar nele. A jornada mora em
// `tests/e2e-live/j4-cafe-na-cozinha.live.spec.ts`, no harness do WP-E12
// (`scripts/run_pos_e2e_live.sh`), que não está em workflow nenhum. Este guarda confere,
// lendo arquivo, que o harness a pega pelo filtro padrão, que ela roda nos dois tamanhos
// sem passo pulado, que abre a Cozinha de verdade e que espera as MESMAS palavras que os
// dois apps escrevem.

const appDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const repo = resolve(appDir, "..", "..");
const SPEC_NAME = "j4-cafe-na-cozinha.live.spec.ts";
const SPEC = join(appDir, "tests", "e2e-live", SPEC_NAME);
const RUNNER = join(repo, "scripts", "run_pos_e2e_live.sh");
const LIVE_CONFIG = join(appDir, "playwright.live.config.ts");
const KDS = join(repo, "surfaces", "kds-nuxt", "app");

const read = (path: string) => (existsSync(path) ? readFileSync(path, "utf8") : "");
const view = { kitchenReady: false, isUnpaid: false, pendingKitchen: false, isInUse: true, statusLabel: "" };

describe("J4 da Cozinha ao vivo: o café vai, a Cozinha marca Pronto, a comanda acende", () => {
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
    expect(spec).toContain("{ cashierAtCounter: page, browser }");
    expect(spec).not.toMatch(/(test|describe)\.(skip|fixme|only|fail)\(/);
    expect(spec).not.toMatch(/expect\.soft\(/);
  });

  it("abre a Cozinha num segundo dispositivo, com a Gerente, e acha o ticket como o app o nomeia", () => {
    const spec = read(SPEC);
    expect(spec).toContain("newDevice(browser, \"counter\", stack.kitchen)");
    expect(spec).toContain("await managerSignsIn(kitchen);");
    const card = read(join(KDS, "components", "KdsTicketCard.vue"));
    expect(card).toContain(":aria-label=\"`Ver o detalhe do pedido ${code}`\"");
    expect(spec).toContain("`Ver o detalhe do pedido ${tabNumber}`");
    expect(read(join(KDS, "pages", "[ref].vue"))).toContain("data-kds-rest");
    expect(spec).toContain('kitchen.locator("[data-kds-rest]")');
    const board = read(join(KDS, "presentation", "board.ts"));
    expect(board).toContain('label: "Iniciar preparo"');
    expect(board).toContain('label: "Pronto"');
  });

  it("espera no quadro as palavras do PDV: Não pago depois do envio, Tudo pronto depois da Cozinha", () => {
    const spec = read(SPEC);
    expect(tabCardBadge({ ...view, isUnpaid: true } as never).label).toBe("Não pago");
    expect(tabCardBadge({ ...view, kitchenReady: true, isUnpaid: true } as never).label).toBe("Tudo pronto");
    expect(spec).toContain('toHaveAttribute("aria-label", /Não pago/');
    expect(spec).toContain('toHaveAttribute("aria-label", /Tudo pronto/');
  });

  it("os passos estão na ordem e a comanda fecha com um fechamento só, aceito", () => {
    const spec = read(SPEC);
    const steps = [
      "{ name: /Enviar à cozinha/ }",
      '"a cozinha aceitou o envio"',
      "/Não pago/",
      'name: "Usar sem vincular"',
      'toContainText("Iniciar preparo")',
      'toContainText("Pronto"',
      "/Tudo pronto/",
      "/^Dinheiro/",
      ".toEqual([200]);",
    ];
    const positions = steps.map((step) => spec.indexOf(step));
    positions.forEach((position, i) => expect(position, `passo ausente: ${steps[i]}`).toBeGreaterThan(-1));
    expect([...positions].sort((a, b) => a - b)).toEqual(positions);
    expect(spec).toContain('page.on("request"');
    expect(spec).not.toContain('page.on("response"');
  });
});
