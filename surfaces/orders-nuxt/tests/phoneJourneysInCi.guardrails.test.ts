import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

// As jornadas do Gestor no celular rodam na fila (#3825).
//
// A verificação de 01/12/2026 repetiu à mão, em 375 px, as jornadas que os roteiros da
// mesa fazem, e a fila do lote até a vaga paga; nada disso se repetia sozinho. Este
// guarda confere, lendo arquivo, que o spec delas está na suíte de navegador que o
// Surfaces Gate roda para o Gestor (`capabilities.browser` em `surfaces/contracts.json`),
// em 375 px com toque, com as cinco jornadas e as etapas da fila, sem passo pulado, e
// que toda quebra declarada cita a issue que a conserta e a prova de que é ela.

const appDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const SPEC = join(appDir, "tests", "e2e", "phoneJourneys.spec.ts");
const MOCK = join(appDir, "tests", "e2e", "mockJourneys.mjs");

const read = (path: string) => (existsSync(path) ? readFileSync(path, "utf8") : "");

describe("as jornadas do Gestor no celular, na fila", () => {
  it("o spec está na suíte de navegador que o Surfaces Gate roda para o Gestor", () => {
    expect(existsSync(SPEC), "tests/e2e/phoneJourneys.spec.ts não existe").toBe(true);
    const contracts = JSON.parse(readFileSync(join(appDir, "..", "contracts.json"), "utf8")) as {
      surfaces: Record<string, { dir: string; capabilities?: Record<string, unknown> }>;
    };
    const orders = Object.values(contracts.surfaces).find((entry) => entry.dir === "orders-nuxt");
    expect(orders?.capabilities?.browser).toBe("test:e2e");
    const scripts = JSON.parse(readFileSync(join(appDir, "package.json"), "utf8")).scripts;
    expect(scripts["test:e2e"]).toBe("playwright test");
    const config = readFileSync(join(appDir, "playwright.config.ts"), "utf8");
    expect(config).toContain('testDir: "./tests/e2e"');
    expect(config).toContain('testMatch: "**/*.spec.ts"');
  });

  it("mede em 375 px, com toque", () => {
    const spec = read(SPEC);
    expect(spec).toContain("const WIDTH = 375;");
    expect(spec).toMatch(/viewport: \{ width: WIDTH, height: \d+ \}/);
    expect(spec).toContain("hasTouch: true");
    expect(spec).toContain("isMobile: true");
  });

  it("repete as cinco jornadas do laudo pelos controles do celular", () => {
    const spec = read(SPEC);
    for (const journey of ["W1", "J2", "N7", "J7", "Postos"])
      expect(spec, `falta a jornada ${journey}`).toMatch(new RegExp(`^test\\("${journey}: `, "m"));
    // O menu do operador e o formulário visível, não o título e os seletores da mesa.
    expect(spec).toContain("a Gerente chega aos Postos pelo menu do operador");
    expect(spec).toContain("a Gerente chega ao Histórico pelo menu do operador");
    expect(spec).not.toMatch(/name: "Postos", level: 1/);
  });

  it("a fila anda etapa por etapa, até o aceite", () => {
    const spec = read(SPEC);
    const mock = read(MOCK);
    expect(mock).toContain('const W1_STAGES = ["fermata", "confirming", "confirmed", "accepted"];');
    expect(spec).toContain('await outsideGestor(page, "confirming");');
    expect(spec).toContain('await outsideGestor(page, "confirmed");');
    expect(spec).toContain('toBe("accepted")');
    const mockBackend = read(join(appDir, "tests", "e2e", "mockBackend.mjs"));
    expect(mockBackend).toContain('import { journeyRoute } from "./mockJourneys.mjs";');
  });

  it("nenhuma jornada se desliga: nada de skip, fixme, only ou fail", () => {
    expect(read(SPEC)).not.toMatch(/test\.(skip|fixme|only|fail)\(|describe\.(skip|fixme|only|fail)\(/);
  });

  it("toda quebra declarada cita a issue e a prova de que é ela", () => {
    const spec = read(SPEC);
    const block = /const KNOWN: readonly KnownBreak\[\] = \[([\s\S]*?)\n\];/.exec(spec);
    expect(block, "a lista KNOWN não foi achada").not.toBeNull();
    const entries = (block?.[1] ?? "").split("\n").filter((line) => line.trim().startsWith("{"));
    for (const entry of entries) {
      expect(entry, entry).toMatch(/issue: \d+,/);
      expect(entry, entry).toMatch(/reproduces: \w+/);
    }
    // A régua do passo: declarado e não visto reprova, e o que deixou de quebrar também.
    expect(spec).toContain("a quebra declarada (#${known.issue}) não aconteceu");
    expect(spec).toContain("o passo quebrou, mas não pela quebra declarada");
  });
});
