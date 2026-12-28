import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const kit = fileURLToPath(new URL("..", import.meta.url));

/** O que o `npm test` do kit roda de verdade, arquivo por arquivo. */
function collected(): string[] {
  const run = spawnSync("node_modules/.bin/vitest", ["list", "--filesOnly"], { cwd: kit, encoding: "utf8" });
  return run.stdout.split("\n");
}

describe("travas dos apps irmãos que leem o kit", () => {
  it("rodam no job do kit, que todo PR de superfície roda (#6068)", () => {
    const files = collected();
    for (const lock of [
      "orders-nuxt/tests/canonicalPilot.guardrails.test.ts",
      "orders-nuxt/tests/selectEmptyValue.guardrails.test.ts",
      "purchase-nuxt/tests/v6-conformidade.test.ts",
    ]) {
      expect(files.some((line) => line.includes(lock)), `${lock} não roda no job do kit`).toBe(true);
    }
    // Teste que monta tela pede o app instalado: fica no job do app.
    expect(files.filter((line) => /-nuxt\/tests\/(?:components|composables)\//.test(line))).toEqual([]);
  }, 60_000);
});
