import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

import { OPERATOR_KIT_SURFACES } from "./support/surfaceRegistry";

// O2 (Omotenashi-first, Constituição §0, ADR-053): falha de gesto pede "Tentar de novo".
// O plano mediu 202 toasts `error`/`warning`; esta frente cria o teto por app, que só cai:
// um toast novo de erro não pode nascer sem a saída, e o número de cada app nunca sobe.
//
// O teto conta o toast SEM ação (`action:` no mesmo chamado); o toast que já traz o gesto
// não entra na dívida. O número mora em `tests/support/toastCeiling.json` e é atualizado
// no PR que conserta um toast (o número só desce). App novo nasce com zero.
//
// ⚠️ Lê os ARQUIVOS, não a branch: num worktree, verde só vale para o que está ali.

const kitDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const surfacesDir = resolve(kitDir, "..");
const CEILING_PATH = new URL("./support/toastCeiling.json", import.meta.url);
// A árvore da base emprestada pela prova vermelho-verde não traz o support: sem ele, o
// teto é zero e o guardrail reprova qualquer toast sem ação, como deve.
const CEILING = (existsSync(CEILING_PATH) ? JSON.parse(readFileSync(CEILING_PATH, "utf8")) : {}) as Record<string, number>;

const TOAST = /\b(?:useSonner|toast|useToast\(\))\.(?:error|warning)\(/g;
// O teto não pode ser burlado por `const notify = useSonner; notify.error(...)`.
const ALIAS = /\b(?:const|let|var)\s+(\w+)\s*=\s*(?:useSonner|useToast|toast)\b/g;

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

/** O chamado inteiro do toast, do `(` até o `)` que o fecha (strings e template contam). */
function toastCall(source: string, open: number): string {
  let depth = 0;
  let quote = "";
  for (let i = open; i < source.length; i += 1) {
    const char = source[i]!;
    if (quote) {
      if (char === "\\") i += 1;
      else if (char === quote) quote = "";
    } else if (char === '"' || char === "'" || char === "`") {
      quote = char;
    } else if (char === "(") {
      depth += 1;
    } else if (char === ")") {
      depth -= 1;
      if (depth === 0) return source.slice(open, i + 1);
    }
  }
  return source.slice(open);
}

/** Os toasts de erro/aviso que NÃO declaram a ação que os resolve. */
export function toastWithoutActionCount(source: string): number {
  let count = 0;
  for (const match of source.matchAll(TOAST)) {
    const open = match.index + match[0].length - 1;
    if (!/\baction\s*:/.test(toastCall(source, open))) count += 1;
  }
  return count;
}

export function toastAliasProblems(source: string): number[] {
  return [...source.matchAll(ALIAS)]
    .filter((match) => match[1] !== "toast")
    .map((match) => source.slice(0, match.index).split("\n").length);
}

describe("O2: o teto de toasts de erro e aviso só cai", () => {
  it("a trava conta só o toast sem ação", () => {
    expect(toastWithoutActionCount(`useSonner.error("Falhou.");`)).toBe(1);
    expect(
      toastWithoutActionCount(
        `useSonner.error("Falhou.", { action: { label: "Tentar de novo", onClick() {} } });`,
      ),
    ).toBe(0);
    expect(toastWithoutActionCount(`toast.warning("Atenção."); toast.error("Falhou.");`)).toBe(2);
    expect(toastWithoutActionCount(`useSonner.success("Deu certo.");`)).toBe(0);
    expect(toastWithoutActionCount(`useSonner.error(httpErrorMessage(err, "Falhou."));`)).toBe(1);
    expect(toastAliasProblems(`const notify = useSonner; notify.error("Falhou.");`)).toHaveLength(1);
    expect(toastAliasProblems(`const toast = useToast(); toast.error("Falhou.");`)).toEqual([]);
    expect(toastAliasProblems(`useSonner.error("Falhou.");`)).toEqual([]);
  });

  it("cada app cabe no teto e o teto não sobe", () => {
    expect(existsSync(CEILING_PATH), "o teto mora em tests/support/toastCeiling.json").toBe(true);
    const found: Record<string, number> = {};
    for (const dir of ["operator-kit", ...OPERATOR_KIT_SURFACES]) {
      let count = 0;
      for (const path of sourceFiles(join(surfacesDir, dir, "app"))) {
        count += toastWithoutActionCount(readFileSync(path, "utf8"));
      }
      if (count) found[dir] = count;
    }
    const beyond = Object.fromEntries(
      Object.entries(found).filter(([app, count]) => count > (CEILING[app] ?? 0)),
    );
    expect(beyond).toEqual({});
    const paid = Object.keys(CEILING).filter((app) => (found[app] ?? 0) < CEILING[app]!);
    expect(paid, "baixe o teto em tests/support/toastCeiling.json").toEqual([]);
    const aliases: Record<string, number[]> = {};
    for (const dir of ["operator-kit", ...OPERATOR_KIT_SURFACES]) {
      for (const path of sourceFiles(join(surfacesDir, dir, "app"))) {
        const problems = toastAliasProblems(readFileSync(path, "utf8"));
        if (problems.length) aliases[relative(surfacesDir, path)] = problems;
      }
    }
    expect(aliases, "use useSonner/toast direto: alias esconde o teto").toEqual({});
  });
});
