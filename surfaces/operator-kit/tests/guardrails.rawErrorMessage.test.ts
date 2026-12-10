import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

import { OPERATOR_KIT_SURFACES } from "./support/surfaceRegistry";

// O2 (Omotenashi-first, Constituição §0, ADR-053): o texto técnico do erro não chega ao
// operador. `error instanceof Error ? error.message` entrega "Failed to fetch" e o corpo
// do ofetch; a saída é `ownErrorMessage` (só o erro nosso, `name === "Error"`) ou
// `httpErrorMessage` (o `detail` do servidor com fallback).
//
// A trava lê os `.ts` e `.vue` do kit e dos apps. O próprio `httpError.ts` e o repórter de
// erro do navegador ficam de fora: o primeiro é o helper, o segundo manda o texto para a
// telemetria, não para a tela.
//
// ⚠️ Lê os ARQUIVOS, não a branch: num worktree, verde só vale para o que está ali.

const kitDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const surfacesDir = resolve(kitDir, "..");

const ALLOWED = new Set([
  "operator-kit/app/utils/httpError.ts",
  "operator-kit/app/plugins/errorReporter.client.ts",
  "operator-kit/app/utils/clientErrorReport.ts",
  "marketing-nuxt/app/components/MarketingOfferForm.vue",
  "pos-nuxt/app/presentation/offlineSales.ts",
]);

function sourceFiles(dir: string): string[] {
  if (!existsSync(dir)) return [];
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) {
      return entry.name === "node_modules" || entry.name.startsWith(".") ? [] : sourceFiles(path);
    }
    return /\.(ts|vue)$/.test(entry.name) ? [path] : [];
  });
}

const BARE =
  /(?<!\.)\berror\??\.message\b|String\(\s*(?:error|err|e)\s*\)|\berror\s+as\s+Error\s*\)?\.message/g;

/** O código sem as linhas de comentário: a trava julga o que a tela executa. */
function withoutComments(source: string): string {
  return source
    .split("\n")
    .filter((line) => !/^\s*(\/\/|\*|\/\*|<!--)/.test(line))
    .join("\n");
}

export function rawErrorMessageProblems(source: string): number[] {
  const code = withoutComments(source);
  const problems = new Set<number>();
  const lineOf = (index: number) => code.slice(0, index).split("\n").length;
  for (const match of code.matchAll(/instanceof\s+Error/g)) {
    const window = code.slice(match.index, match.index + 160);
    if (!/\.message\b/.test(window)) continue;
    // O padrão do próprio erro: `name === "Error"` é a mesma régua do `ownErrorMessage`.
    if (/name\s*===\s*"Error"/.test(window)) continue;
    problems.add(lineOf(match.index));
  }
  for (const match of code.matchAll(BARE)) {
    const before = code.slice(Math.max(0, match.index - 120), match.index);
    if (/name\s*===\s*"Error"/.test(before)) continue;
    problems.add(lineOf(match.index));
  }
  return [...problems].sort((a, b) => a - b);
}

describe("O2: o e.message cru não chega à tela", () => {
  it("a trava reconhece o certo e o errado", () => {
    expect(rawErrorMessageProblems(`const m = error instanceof Error ? error.message : "";`)).toHaveLength(1);
    expect(
      rawErrorMessageProblems(`const m = error instanceof Error && error.name === "Error" ? error.message : "";`),
    ).toEqual([]);
    expect(rawErrorMessageProblems(`const m = httpErrorMessage(error, "Falhou.");`)).toEqual([]);
    expect(rawErrorMessageProblems(`const m = String(error);`)).toHaveLength(1);
    expect(rawErrorMessageProblems(`const m = (error as Error).message;`)).toHaveLength(1);
    expect(rawErrorMessageProblems(`const m = error?.message;`)).toHaveLength(1);
    expect(rawErrorMessageProblems(`const m = error.name === "Error" ? error.message : "";`)).toEqual([]);
    expect(rawErrorMessageProblems(`const m = courier.error?.message;`)).toEqual([]);
  });

  it("o kit e os apps de operador seguem a regra", () => {
    const found: Record<string, number[]> = {};
    for (const dir of ["operator-kit", ...OPERATOR_KIT_SURFACES]) {
      for (const path of sourceFiles(join(surfacesDir, dir, "app"))) {
        const rel = relative(surfacesDir, path);
        if (ALLOWED.has(rel)) continue;
        const problems = rawErrorMessageProblems(readFileSync(path, "utf8"));
        if (problems.length) found[rel] = problems;
      }
    }
    expect(found).toEqual({});
  });
});
