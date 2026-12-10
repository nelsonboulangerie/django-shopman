import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

import { OPERATOR_KIT_SURFACES } from "./support/surfaceRegistry";

// O3 (Omotenashi-first, Constituição §0, ADR-053): nenhum fluxo termina em beco sem saída.
//
// O `OperatorScreenState` é o estado único da suíte: vazio, erro e sem permissão. Um vazio
// sem `#actions`, `exit` ou `calm` deixa a pessoa sem gesto; um erro sem `@retry` desenha
// um "Tentar de novo" que não faz nada (era o `orders/delivery.vue:319`). A trava lê os
// `.vue` do kit e dos apps e exige a saída declarada. `state` dinâmico não passa: o AST
// de template não sabe o valor, então a tela declara dois usos estáticos.
//
// A declaração `calm` é lida na revisão: declarar o que não é verdade é defeito, não
// exceção. Quando a saída está fora do estado (o formulário acima, o botão do rodapé),
// `exit` aponta para ela; quando não há gesto, `calm` diz por quê.
//
// ⚠️ Lê os ARQUIVOS, não a branch: num worktree, verde só vale para o que está ali.

const kitDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const surfacesDir = resolve(kitDir, "..");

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

function openingTagEnd(source: string, start: number): number {
  let quote = "";
  for (let i = start; i < source.length; i += 1) {
    const char = source[i]!;
    if (quote) {
      if (char === quote) quote = "";
    } else if (char === '"' || char === "'") {
      quote = char;
    } else if (char === ">") {
      return i;
    }
  }
  return source.length;
}

export function screenStateWithoutExitProblems(source: string): string[] {
  const problems: string[] = [];
  const pattern = /<OperatorScreenState\b/g;
  for (let match = pattern.exec(source); match; match = pattern.exec(source)) {
    const end = openingTagEnd(source, match.index);
    const tag = source.slice(match.index, end + 1);
    const staticState = /\sstate="([^"]+)"/.exec(tag);
    const line = source.slice(0, match.index).split("\n").length;
    if (!staticState) {
      // `:state` dinâmico esconde o ramo: o guardrail não adivinha o valor. A tela que
      // precisa de dois estados declara dois usos estáticos, cada um com a sua saída.
      problems.push(
        `linha ${line}: ${/\s:state=/.test(tag) ? "estado dinâmico" : "estado ausente"} sem saída declarada`,
      );
      continue;
    }
    const state = [staticState[0], staticState[1]!] as const;
    if (!["empty", "error", "forbidden"].includes(state[1])) continue;
    let body = "";
    if (!tag.endsWith("/>")) {
      const close = source.indexOf("</OperatorScreenState>", end);
      body = source.slice(end + 1, close < 0 ? undefined : close);
    }
    // `#actions` vazio não é saída: o slot precisa de um controle de verdade.
    const actionsSlot = /<template[^>]*#actions[^>]*>([\s\S]*?)<\/template>/.exec(body);
    const hasActions = Boolean(actionsSlot && /<[A-Za-z][^>]*>/.test(actionsSlot[1]!));
    const hasExit = /\s(?::)?exit=/.test(tag);
    // `calm` vazio não declara nada; `:calm` é a frase da tela (dinâmica por natureza) e
    // passa quando a expressão não é vazia.
    const calm = /\scalm="([^"]*)"/.exec(tag);
    const boundCalm = /\s:calm="([^"]*)"/.exec(tag);
    const hasCalm = Boolean(
      (calm && calm[1]!.trim()) || (boundCalm && boundCalm[1]!.trim()),
    );
    if (state[1] === "error") {
      // `@retry` literal, ou a declaração O2 acima quando o wrapper escolhe o handler
      // em runtime (a tabela só o passa com `retryable`; o teste de comportamento prova).
      const declared = /<!--\s*O2:[^>]*-->\s*$/.test(source.slice(0, match.index));
      if (!/\s@retry=/.test(tag) && !declared) problems.push(`linha ${line}: erro sem @retry`);
      continue;
    }
    if (!hasActions && !hasExit && !hasCalm) {
      problems.push(`linha ${line}: ${state[1]} sem #actions, exit ou calm`);
    }
  }
  return problems;
}

describe("O3: o estado da tela tem saída", () => {
  it("a trava reconhece o certo e o errado", () => {
    expect(screenStateWithoutExitProblems(`<OperatorScreenState state="empty" />`)).toHaveLength(1);
    expect(
      screenStateWithoutExitProblems(
        `<OperatorScreenState state="empty"><template #actions><NuxtButton /></template></OperatorScreenState>`,
      ),
    ).toEqual([]);
    expect(
      screenStateWithoutExitProblems(`<OperatorScreenState state="empty"><template #actions /></OperatorScreenState>`),
    ).toHaveLength(1);
    expect(
      screenStateWithoutExitProblems(`<OperatorScreenState state="empty" :exit="{ label: 'Abrir', to: '/x' }" />`),
    ).toEqual([]);
    expect(screenStateWithoutExitProblems(`<OperatorScreenState state="empty" calm="Nada a fazer." />`)).toEqual([]);
    expect(screenStateWithoutExitProblems(`<OperatorScreenState state="empty" calm="" />`)).toHaveLength(1);
    expect(screenStateWithoutExitProblems(`<OperatorScreenState state="empty" calm="   " />`)).toHaveLength(1);
    expect(screenStateWithoutExitProblems(`<OperatorScreenState state="empty" :calm="motivo" />`)).toEqual([]);
    expect(screenStateWithoutExitProblems(`<OperatorScreenState state="empty" :calm=" " />`)).toHaveLength(1);
    expect(screenStateWithoutExitProblems(`<OperatorScreenState state="forbidden" />`)).toHaveLength(1);
    expect(screenStateWithoutExitProblems(`<OperatorScreenState state="error" @retry="refresh()" />`)).toEqual([]);
    expect(screenStateWithoutExitProblems(`<OperatorScreenState state="error" />`)).toHaveLength(1);
    expect(
      screenStateWithoutExitProblems(`<OperatorScreenState state="error" v-bind="{ onRetry: refresh }" />`),
    ).toHaveLength(1);
    expect(
      screenStateWithoutExitProblems(
        `<!-- O2: o retry só existe com retryable -->\n<OperatorScreenState state="error" v-bind="{ onRetry: refresh }" />`,
      ),
    ).toEqual([]);
    expect(screenStateWithoutExitProblems(`<OperatorScreenState state="offline" />`)).toEqual([]);
    expect(screenStateWithoutExitProblems(`<OperatorScreenState :state="state" />`)).toHaveLength(1);
  });

  it("o kit e os apps de operador seguem a regra", () => {
    const found: Record<string, string[]> = {};
    for (const dir of ["operator-kit", ...OPERATOR_KIT_SURFACES]) {
      for (const path of vueFiles(join(surfacesDir, dir, "app"))) {
        const problems = screenStateWithoutExitProblems(readFileSync(path, "utf8"));
        if (problems.length) found[relative(surfacesDir, path)] = problems;
      }
    }
    expect(found).toEqual({});
  });
});
