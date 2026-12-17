import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

// A J3 ao vivo (#2642, sobra do WP-E1 #2577): a assinatura do gerente vale para o que
// ele viu. A regra está provada por componente (`usePosSale.managerSignature.test.ts`);
// a jornada pela tela, contra o Django semeado, mora em
// `tests/e2e-live/j3-desconto-com-gerente.live.spec.ts` e roda no harness do WP-E12
// (`scripts/run_pos_e2e_live.sh`), que não está em workflow nenhum. Este guarda confere,
// lendo arquivo, que o harness a pega pelo filtro padrão, que ela roda nos dois
// tamanhos sem passo pulado, que prova a segunda assinatura e o silêncio do servidor
// sem ela, e que procura o carimbo onde o app grava (o IndexedDB da fila sem conexão).

const appDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const repo = resolve(appDir, "..", "..");
const SPEC_NAME = "j3-desconto-com-gerente.live.spec.ts";
const SPEC = join(appDir, "tests", "e2e-live", SPEC_NAME);
const RUNNER = join(repo, "scripts", "run_pos_e2e_live.sh");
const LIVE_CONFIG = join(appDir, "playwright.live.config.ts");
const STORE = join(appDir, "app", "utils", "offlineSaleStore.ts");

const read = (path: string) => (existsSync(path) ? readFileSync(path, "utf8") : "");

describe("J3 ao vivo: o desconto assinado vale só para o valor que o gerente viu", () => {
  it("o harness ao vivo pega a J3 pelo filtro padrão", () => {
    expect(existsSync(SPEC), `falta tests/e2e-live/${SPEC_NAME}`).toBe(true);
    const config = read(LIVE_CONFIG);
    expect(config).toContain('testDir: "./tests/e2e-live"');
    expect(config).toContain('testMatch: "**/*.live.spec.ts"');
    // O filtro padrão do script (sem argumento): a fumaça e toda `jN-*.live`.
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

  it("prova a segunda assinatura: R$ 30 pede o gerente de novo e nada fecha sem ela", () => {
    const spec = read(SPEC);
    const low = spec.indexOf('toContainText("R$ 6,00")');
    const back = spec.indexOf('getByRole("button", { name: "Voltar", exact: true })');
    const high = spec.indexOf('toContainText("R$ 30,00")');
    const silent = spec.indexOf('expect(closes, "fechar o diálogo sem assinar mandou a venda").toHaveLength(0);');
    const closed = spec.indexOf("toEqual([200]);");
    expect([low, back, high, silent, closed].every((at) => at > 0), "um passo da J3 sumiu").toBe(true);
    expect(low < back && back < high && high < silent && silent < closed, "os passos da J3 fora de ordem").toBe(true);
    // Conta o fechamento que SAI do navegador, não só o que volta com resposta.
    expect(spec).toContain('page.on("request", (request) => {');
    expect(spec).not.toContain('page.on("response"');
    // Duas assinaturas, a de R$ 6 e a de R$ 30, e a maquininha depois de cada uma.
    expect(spec.match(/await managerSigns\(page\);/g)?.length).toBe(2);
    expect(spec).toContain('name: "Cobre na maquininha"');
  });

  it("procura o PIN e o carimbo no localStorage e no IndexedDB que o app grava", () => {
    const dbName = /const DB_NAME = "([^"]+)";/.exec(read(STORE))?.[1];
    expect(dbName, "DB_NAME não achado em utils/offlineSaleStore.ts").toBeTruthy();
    const spec = read(SPEC);
    expect(spec).toContain(`indexedDB.open("${dbName}")`);
    expect(spec).toContain("Object.entries(localStorage)");
    expect(spec).toContain('.not.toContain("manager_approval")');
    expect(spec).toContain(".not.toContain('\"pin\"')");
    expect(spec).toContain(".not.toContain(JSON.stringify(cast.manager.pin))");
    // Não conseguir ler o banco reprova; nunca vira "nada guardado".
    expect(spec).not.toMatch(/onerror = \(\) => resolve\(/);
    // Em cada passo: antes de assinar, assinado, sem assinatura e com a venda fechada.
    expect(spec.match(/await nothingSignedOnDevice\(page, /g)?.length).toBe(4);
  });
});
