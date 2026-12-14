import { existsSync, readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

// Aceite da DEV-2026-1181 (#4806 item 1). A sonda de clique pedia os apps no ar e só
// rodava à mão, na máquina de quem lembrava. Aqui: um script sobe o Gestor e a Produção
// contra o backend hermético de cada um, e um workflow roda a sonda toda madrugada, a
// pedido e no push de `click-probe/<nome>`. A reprovação da sonda reprova a rodada.

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..", "..");
const read = (path: string): string => {
  expect(existsSync(resolve(root, path)), `${path} existe`).toBe(true);
  return readFileSync(resolve(root, path), "utf8");
};

describe("sonda de clique na CI", () => {
  it("o script sobe os dois apps contra o backend hermético e devolve a reprovação", () => {
    const script = read("scripts/run_click_probe.sh");
    expect(script).toContain("set -euo pipefail");
    expect(script).toContain("orders-nuxt tests/visual/mockBackend.mjs");
    expect(script).toContain("production-nuxt tests/e2e/mockBackend.mjs");
    expect(script).toContain('node scripts/click-probe.mjs "${app}"');
    // Um app que reprova não esconde o outro, e a saída diz que reprovou.
    expect(script.match(/\|\| failed=1/g)).toHaveLength(2);
    expect(script.trimEnd().endsWith('exit "${failed}"')).toBe(true);
    // Só derruba o que subiu.
    expect(script).not.toMatch(/\b(pkill|killall)\b/);
  });

  it("o workflow roda a sonda de madrugada, a pedido e no branch de prova, sem tolerar falha", () => {
    const workflow = read(".github/workflows/click-probe.yml");
    expect(workflow).toContain("schedule:");
    expect(workflow).toContain('- cron: "');
    expect(workflow).toContain("workflow_dispatch:");
    expect(workflow).toContain('- "click-probe/**"');
    expect(workflow).toContain("run: bash scripts/run_click_probe.sh");
    expect(workflow).not.toContain("continue-on-error");
    expect(workflow).not.toContain("pull_request");
    expect(workflow).not.toContain("merge_group");
    // O navegador entra pelo caminho único (#4883) e o relatório sobe mesmo na falha.
    expect(workflow).toContain("install_playwright_browsers.mjs chromium --with-deps");
    expect(workflow).toContain("if: always()\n        uses: actions/upload-artifact@");
  });
});
