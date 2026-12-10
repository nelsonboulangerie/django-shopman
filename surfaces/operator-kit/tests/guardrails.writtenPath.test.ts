import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

import { OPERATOR_KIT_SURFACES } from "./support/surfaceRegistry";

// O2 (Omotenashi-first, Constituição §0, ADR-053): o caminho escrito "no Admin" tem o
// botão que leva lá. O operador não adivinha qual tela do Admin resolve o aviso.
//
// A trava lê os `.vue` do kit e dos apps. A ocorrência passa quando a mesma linha ou as
// três seguintes (ou as duas anteriores, para o texto dentro de um link) trazem `to`,
// `href`, `:actions`, `:items`, `exit`, `@click` ou um `<a>`. Comentário não conta: é
// declaração de quem escreveu, não texto visível.
//
// A dívida que sobra é o vazio do `OperatorManagerAuth`: o gestor é chamado com o crachá
// na mesma tela, e o Admin não é a saída do operador. Ela só cai.
//
// ⚠️ Lê os ARQUIVOS, não a branch: num worktree, verde só vale para o que está ali.

const kitDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const surfacesDir = resolve(kitDir, "..");

const WRITTEN = /[Nn]o Admin/;
const COMMENT = /^\s*(\/\/|\*|\/\*|<!--)/;
const EXIT = /(?:\s|^)(?::)?(?:to|href|actions|items|exit)[=:]|@click=|<a\b/;
const ADMIN = /admin/i;

const KNOWN_DEBT: Readonly<Record<string, number>> = {
  "operator-kit/app/components/OperatorManagerAuth.vue": 1,
};

function vueFiles(dir: string): string[] {
  if (!existsSync(dir)) return [];
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) {
      return entry.name === "node_modules" || entry.name.startsWith(".") ? [] : vueFiles(path);
    }
    return entry.name.endsWith(".vue") ? [path] : [];
  });
}

export function writtenPathProblems(source: string): number {
  const lines = source.split("\n");
  let problems = 0;
  lines.forEach((line, index) => {
    if (!WRITTEN.test(line) || COMMENT.test(line)) return;
    const exits = [
      line,
      ...lines.slice(Math.max(0, index - 8), index),
      ...lines.slice(index + 1, index + 4),
    ].filter((candidate) => EXIT.test(candidate) && !COMMENT.test(candidate));
    if (!exits.some((line) => ADMIN.test(line))) problems += 1;
  });
  return problems;
}

describe("O2: o caminho escrito no Admin tem o botão que leva lá", () => {
  it("a trava reconhece o certo e o errado", () => {
    expect(writtenPathProblems(`<p>Cadastre o terminal no Admin.</p>`)).toBe(1);
    expect(
      writtenPathProblems(`<p>Cadastre o terminal no Admin.</p>\n<NuxtButton :to="adminUrl" label="Abrir" />`),
    ).toBe(0);
    expect(
      writtenPathProblems(`<a :href="adminUrl"\n  >Abrir no Admin</a>`),
    ).toBe(0);
    expect(writtenPathProblems(`// a configuração fica no Admin\n<p>texto</p>`)).toBe(0);
    expect(
      writtenPathProblems(`<NuxtButton to="/ajuda" label="Ajuda" />\n<p>Configure no Admin.</p>`),
    ).toBe(1);
  });

  it("o kit e os apps de operador seguem a regra (dívida só encolhe)", () => {
    const found: Record<string, number> = {};
    for (const dir of ["operator-kit", ...OPERATOR_KIT_SURFACES]) {
      for (const path of vueFiles(join(surfacesDir, dir, "app"))) {
        const count = writtenPathProblems(readFileSync(path, "utf8"));
        if (count) found[relative(surfacesDir, path)] = count;
      }
    }
    const beyondDebt = Object.fromEntries(
      Object.entries(found).filter(([path, count]) => count > (KNOWN_DEBT[path] ?? 0)),
    );
    expect(beyondDebt).toEqual({});
    const paid = Object.keys(KNOWN_DEBT).filter((path) => (found[path] ?? 0) < KNOWN_DEBT[path]!);
    expect(paid).toEqual([]);
  });
});
