import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

// A sonda de TEXTO CORTADO roda na CI do Gestor, da Cozinha e da Produção (#2377).
//
// Até aqui a medida no navegador (`tests/support/clippedText.js`) só rodava ao vivo, no
// PDV, fora de todo workflow. Este guarda confere, lendo arquivo, que cada um dos três
// apps tem o spec da sonda na suíte de navegador que o Surfaces Gate já roda
// (`capabilities.browser` ou `browserSuite` em `surfaces/contracts.json`), nas larguras
// do contrato (375 e 1024), com a régua da casa, e que todo corte conhecido cita a issue
// que o conserta.

const surfacesDir = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");
const APPS = ["orders-nuxt", "kds-nuxt", "production-nuxt"] as const;
const SPEC = join("tests", "e2e", "clippedText.spec.ts");

const contracts = JSON.parse(readFileSync(join(surfacesDir, "contracts.json"), "utf8")) as {
  surfaces: Record<string, { dir: string; capabilities?: Record<string, unknown> }>;
};

function read(app: string) {
  const path = join(surfacesDir, app, SPEC);
  return existsSync(path) ? readFileSync(path, "utf8") : "";
}

describe.each(APPS)("sonda de texto cortado na CI: %s", (app) => {
  it("tem o spec da sonda na suíte de navegador do app", () => {
    expect(existsSync(join(surfacesDir, app, SPEC)), `${app}/${SPEC} não existe`).toBe(true);
  });

  it("a suíte de navegador do app roda no Surfaces Gate e coleta o spec", () => {
    const surface = Object.values(contracts.surfaces).find((entry) => entry.dir === app);
    const phase = surface?.capabilities?.browser ?? surface?.capabilities?.browserSuite;
    expect(phase, `${app} sem fase de navegador em contracts.json`).toBe("test:e2e");
    const scripts = JSON.parse(readFileSync(join(surfacesDir, app, "package.json"), "utf8")).scripts;
    expect(scripts["test:e2e"]).toBe("playwright test");
    const config = readFileSync(join(surfacesDir, app, "playwright.config.ts"), "utf8");
    expect(config).toContain('testDir: "./tests/e2e"');
    expect(config).toContain('testMatch: "**/*.spec.ts"');
  });

  it("mede com a sonda e a régua da casa, nas larguras do contrato", () => {
    const spec = read(app);
    expect(spec).toMatch(/import \{ findClippedText, violatesHouseRule \} from "[./]+\/operator-kit\/tests\/support\/clippedText\.js"/);
    expect(spec).toContain("expectNoUndeclaredClippedText(");
    expect(spec).toContain("probe: { find: findClippedText, violates: violatesHouseRule }");
    expect(spec).toMatch(/const WIDTHS = \[375, 1024\] as const;/);
  });

  it("a sonda não se desliga: nada de skip, fixme, only ou fail", () => {
    // O único skip que vale é o da Produção, que roda as próprias larguras num project
    // só; e esse project tem de existir na configuração, ou o skip pularia tudo.
    const projectOnly = /test\.skip\(testInfo\.project\.name !== PROBE_PROJECT, [^\n]*\);\n/;
    const spec = read(app);
    if (projectOnly.test(spec)) {
      const project = /const PROBE_PROJECT = "([^"]+)";/.exec(spec)?.[1];
      const config = readFileSync(join(surfacesDir, app, "playwright.config.ts"), "utf8");
      expect(project, `${app}: PROBE_PROJECT não foi achado`).toBeTruthy();
      expect(config).toContain(`name: "${project}"`);
    }
    expect(spec.replace(projectOnly, "")).not.toMatch(/test\.(skip|fixme|only|fail)\(|describe\.(skip|fixme|only|fail)\(/);
  });

  it("todo corte conhecido cita a issue que o conserta", () => {
    const spec = read(app);
    const block = /const KNOWN: readonly KnownClippedText\[\] = \[([\s\S]*?)\];/.exec(spec);
    expect(block, `${app}: a lista KNOWN não foi achada`).not.toBeNull();
    const entries = (block?.[1] ?? "").split("\n").filter((line) => line.trim().startsWith("{"));
    for (const entry of entries) {
      expect(entry, "entrada de KNOWN sem issue").toMatch(/\{ issue: \d+, route: "[^"]+", width: (375|1024), /);
    }
  });
});
