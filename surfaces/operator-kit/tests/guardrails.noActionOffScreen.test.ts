import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

import { OPERATOR_KIT_SURFACES } from "./support/surfaceRegistry";

// O `noAction` de um aviso (`screenNoAction`, "sem gesto: ...") é a declaração da revisão:
// por que aquele aviso não tem saída. Não é texto de tela. O #4874 colou a declaração na
// descrição do aviso, e toda tela de operador passou a mostrar "sem gesto: a causa é da
// operação; ..." para quem opera (DEV-2026-1494).
//
// A trava lê o código das telas (o `app/` e o `catalog/` do kit e dos apps de operador):
// nenhum arquivo lê o `noAction` de um aviso para desenhar, e nenhum texto entre aspas
// carrega "sem gesto". A única exceção é a fábrica, que monta a declaração.
// ⚠️ Lê os ARQUIVOS, não a branch: num worktree, verde só vale para o que está ali.

const kitDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const surfacesDir = resolve(kitDir, "..");
const FACTORY = "operator-kit/app/presentation/screenState.ts";

function sourceFiles(dir: string): string[] {
  if (!existsSync(dir)) return [];
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) {
      return entry.name === "node_modules" || entry.name.startsWith(".") ? [] : sourceFiles(path);
    }
    return /\.(vue|ts)$/.test(entry.name) ? [path] : [];
  });
}

/** As linhas de código, sem comentário (o `<!-- O2: sem gesto: ... -->` é da revisão). */
function codeLines(source: string): Array<[number, string]> {
  const out: Array<[number, string]> = [];
  // O fechamento do comentário em curso (`-->` ou `*/`), ou vazio fora de comentário.
  let closer = "";
  source.split("\n").forEach((line, index) => {
    let text = "";
    let i = 0;
    while (i < line.length) {
      if (closer) {
        const end = line.indexOf(closer, i);
        if (end < 0) break;
        i = end + closer.length;
        closer = "";
      } else if (line.startsWith("<!--", i)) {
        closer = "-->";
        i += 4;
      } else if (line.startsWith("/*", i)) {
        closer = "*/";
        i += 2;
      } else if (line.startsWith("//", i) && (i === 0 || /\s/.test(line[i - 1]!))) {
        break;
      } else {
        text += line[i];
        i += 1;
      }
    }
    if (text.trim()) out.push([index + 1, text]);
  });
  return out;
}

/**
 * Onde a declaração da revisão vira texto de tela: o `noAction` lido (ponto, colchete,
 * desestruturação, `in`) ou "sem gesto" entre aspas. Fora da fábrica, o único uso
 * permitido do nome é declarar o aviso: `noAction: screenNoAction("...")`.
 */
export function noActionOnScreenProblems(source: string): string[] {
  const problems: string[] = [];
  for (const [line, text] of codeLines(source)) {
    const uses = [...text.matchAll(/\bnoAction\b/g)];
    if (uses.some((use) => !/^noAction\s*:\s*screenNoAction\(/.test(text.slice(use.index))))
      problems.push(`${line}: lê o noAction`);
    if (/["'`][^"'`]*sem gesto/i.test(text)) problems.push(`${line}: "sem gesto" num texto`);
  }
  return problems;
}

describe("guardrail: a declaração do aviso sem gesto nunca vai à tela", () => {
  it("a regra pega a leitura do noAction e o texto com 'sem gesto'", () => {
    expect(noActionOnScreenProblems(`:description="[alert.description, alert.noAction].join(' ')"`)).toHaveLength(1);
    expect(noActionOnScreenProblems(`const d = alert["noAction"];`)).toHaveLength(1);
    expect(noActionOnScreenProblems(`const { noAction: description } = alert;`)).toHaveLength(1);
    expect(noActionOnScreenProblems(`const text = ({ noAction }: OperatorScreenAlert) => noAction;`)).toHaveLength(1);
    expect(noActionOnScreenProblems(`if ("noAction" in alert) show(alert);`)).toHaveLength(1);
    expect(noActionOnScreenProblems(`return { ...head, noAction: screenNoAction("o prazo muda sozinho") };`)).toEqual([]);
    expect(noActionOnScreenProblems(`description: "sem gesto: a gerência fecha",`)).toHaveLength(1);
    expect(noActionOnScreenProblems(`noAction: screenNoAction("fechar o caixa é da gerência"),`)).toEqual([]);
    expect(noActionOnScreenProblems(`<!-- O2: sem gesto: o status muda sozinho -->`)).toEqual([]);
    expect(noActionOnScreenProblems(`// sem gesto: com o som bloqueado, \`soundBlocked\` acende`)).toEqual([]);
    expect(noActionOnScreenProblems(`/**\n * Começa com "sem gesto:" para a revisão.\n */`)).toEqual([]);
  });

  it("o kit e os apps de operador não desenham a declaração", () => {
    const found: Record<string, string[]> = {};
    for (const dir of ["operator-kit", ...OPERATOR_KIT_SURFACES]) {
      for (const sub of ["app", "catalog"]) {
        for (const path of sourceFiles(join(surfacesDir, dir, sub))) {
          const name = relative(surfacesDir, path);
          if (name === FACTORY) continue;
          const problems = noActionOnScreenProblems(readFileSync(path, "utf8"));
          if (problems.length) found[name] = problems;
        }
      }
    }
    expect(found).toEqual({});
  });
});
