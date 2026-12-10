import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

// O3 (Omotenashi-first, Constituição §0, ADR-053): o erro da tabela só oferece o
// "Tentar de novo" que existe. A tabela repassava um `@retry` fixo ao
// `OperatorScreenState`, forjando o listener que o estado lê do vnode; sem listener
// no pai, o botão aparecia e não fazia nada.
//
// O aceite lê a FONTE (o runtime Nuxt não sobe na árvore da base emprestada pela
// prova vermelho-verde): a tabela repassa `onRetry` só quando o pai declarou, e o
// estado continua lendo o listener do vnode. O comportamento em si é coberto por
// `tests/components/OperatorTable.retry.test.ts`, no projeto Nuxt do PR.

const kitDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");

function source(path: string): string {
  return readFileSync(resolve(kitDir, path), "utf8");
}

describe("O3: o erro da tabela não forja o listener do retry", () => {
  it("a tabela repassa onRetry só quando o pai declarou o listener", () => {
    const table = source("app/components/OperatorTable.vue");
    expect(table).toContain("retryAvailable ? { onRetry: () => emit('retry') } : {}");
    expect(table).toContain("retryable && typeof instance?.vnode.props?.onRetry");
    expect(table).toContain("retryable?: boolean");
    expect(table).not.toContain('@retry="emit(\'retry\')"');
  });

  it("o estado de tela relê o listener do vnode quando o pai muda", () => {
    const state = source("app/components/OperatorScreenState.vue");
    expect(state).toContain("instance?.vnode.props?.onRetry");
    expect(state).toContain("onUpdated");
  });
});
