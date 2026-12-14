// Aceite da DEV-2026-1176 (#4592): a prova de navegador de que "21,6 kg" fica numa linha só
// no quadro de lotes é uma trava versionada, coletada pela suíte que a fila roda
// (`browserSuite` do contrato das superfícies), e não uma captura avulsa.
import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const at = (path: string) => fileURLToPath(new URL(path, import.meta.url));
const SPEC = at("./e2e/quantityOneLine.spec.ts");

describe("trava de navegador da quantidade em kg (#4592)", () => {
  it("o spec existe e mede 1024 e 375 px no cenário com kg", () => {
    expect(existsSync(SPEC), "tests/e2e/quantityOneLine.spec.ts existe").toBe(
      true,
    );
    const spec = readFileSync(SPEC, "utf8");
    expect(spec).toContain("width: 1024");
    expect(spec).toContain("width: 375");
    expect(spec).toContain('value: "populated-kg"');
    expect(spec).toContain("getClientRects");
    expect(spec).not.toContain("toHaveScreenshot");
  });

  it("o mock serve uma linha em kg com lote em produção", () => {
    const mock = readFileSync(at("./e2e/mockBackend.mjs"), "utf8");
    expect(mock).toContain('cookie.includes("e2e_scenario=populated-kg")');
    expect(mock).toContain('output_unit: "kg"');
  });

  it("a fila roda o spec: a suíte de navegador da Produção coleta tests/e2e inteiro", () => {
    const contract = JSON.parse(
      readFileSync(at("../../contracts.json"), "utf8"),
    );
    const pkg = JSON.parse(readFileSync(at("../package.json"), "utf8"));
    const config = readFileSync(at("../playwright.config.ts"), "utf8");
    expect(contract.surfaces.production.capabilities.browserSuite).toBe(
      "test:e2e",
    );
    expect(pkg.scripts["test:e2e"]).toBe("playwright test");
    expect(config).toContain('testDir: "./tests/e2e"');
    expect(config).toContain('testMatch: "**/*.spec.ts"');
  });
});
