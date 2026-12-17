import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

import { OFFLINE_SALE_OFF_REASON, OFFLINE_SALE_OFF_TITLE } from "~/presentation/offlineSales";

// A J8 ao vivo (#2566, sobra do laudo do PDV #2557): sem rede, com a venda sem conexão
// DESLIGADA na loja (o padrão, dono 03/11/2026), o balcão não cobra nem guarda venda, e
// na volta a mesma comanda fecha uma vez. Os specs do mock (`tests/e2e/offline-sale-off`)
// provam a tela; a jornada contra o Django semeado mora em
// `tests/e2e-live/j8-sem-conexao.live.spec.ts`, no harness do WP-E12
// (`scripts/run_pos_e2e_live.sh`), que não está em workflow nenhum. Este guarda confere,
// lendo arquivo, que o harness a pega pelo filtro padrão, que ela roda nos dois tamanhos
// sem passo pulado, e que espera na tela as MESMAS frases que o app escreve.

const appDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const repo = resolve(appDir, "..", "..");
const SPEC_NAME = "j8-sem-conexao.live.spec.ts";
const SPEC = join(appDir, "tests", "e2e-live", SPEC_NAME);
const RUNNER = join(repo, "scripts", "run_pos_e2e_live.sh");
const LIVE_CONFIG = join(appDir, "playwright.live.config.ts");

const read = (path: string) => (existsSync(path) ? readFileSync(path, "utf8") : "");

describe("J8 ao vivo: sem rede o balcão espera, e na volta a venda fecha uma vez", () => {
  it("o harness ao vivo pega a J8 pelo filtro padrão", () => {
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

  it("espera as frases que o app escreve: o aviso do cabeçalho e a razão sob o Pagamento", () => {
    const spec = read(SPEC);
    expect(spec).toContain(`getByText("${OFFLINE_SALE_OFF_TITLE}", { exact: true })`);
    expect(spec).toContain(`toHaveText("${OFFLINE_SALE_OFF_REASON}")`);
  });

  it("corta a rede com a comanda montada, não guarda nada, e na volta fecha uma vez", () => {
    const spec = read(SPEC);
    const off = spec.indexOf("setOffline(true)");
    const disabled = spec.indexOf("await expect(pay).toBeDisabled(");
    const f4 = spec.indexOf('page.keyboard.press("F4")');
    const nothingQueued = spec.indexOf("getByText(/venda esperando envio/)).toHaveCount(0)");
    const on = spec.indexOf("setOffline(false)");
    const once = spec.indexOf("toEqual([200]);");
    expect([off, disabled, f4, nothingQueued, on, once].every((at) => at > 0), "um passo da J8 sumiu").toBe(true);
    // A fila se lê no banco e na tabela que o app grava, e o fechamento conta quando SAI.
    const store = read(join(appDir, "app", "utils", "offlineSaleStore.ts"));
    const dbName = /const DB_NAME = "([^"]+)";/.exec(store)?.[1];
    const storeName = /const STORE = "([^"]+)";/.exec(store)?.[1];
    expect(dbName && storeName, "DB_NAME e STORE de utils/offlineSaleStore.ts").toBeTruthy();
    expect(spec).toContain(`indexedDB.open("${dbName}")`);
    expect(spec).toContain(`objectStore("${storeName}").count()`);
    expect(spec).not.toMatch(/onerror = \(\) => resolve\(/);
    expect(spec).toContain('page.on("request", (request) => {');
    expect(off < disabled && disabled < f4 && f4 < nothingQueued && nothingQueued < on && on < once, "os passos da J8 fora de ordem").toBe(true);
  });

  it("o gesto do kit espera o freio da identificação que a passada rápida aciona", () => {
    // A J8 é curta: na passada padrão, ela e a J0 desbloqueiam a mesma Caixa mais de 5
    // vezes por minuto, e o servidor freia ("Aguarde um minuto e tente de novo."). O gesto
    // do kit faz o que a tela pede, uma vez, com a frase que o servidor manda.
    const server = read(join(repo, "shopman", "backstage", "api", "operations.py"));
    const brake = /"detail": "(Muitas tentativas de identificação\. ([^"]+))"/.exec(server)?.[2];
    expect(brake, "a frase do freio em shopman/backstage/api/operations.py").toBeTruthy();
    const gesture = read(join(repo, "surfaces", "operator-kit", "tests", "support", "operatorGestures.ts"));
    expect(gesture).toContain(`page.getByText("${brake}")`);
    expect(gesture).toContain("await page.waitForTimeout(61_000);");
  });
});
