import { readFileSync } from "node:fs";

import { describe, expect, it } from "vitest";

import { cashCloseBlockedByQueue } from "../app/presentation/offlineSales";

// #2952 e #2953: o contrato que a prova vermelho-verde consegue rodar na árvore
// emprestada (o runtime do Nuxt não resolve no worktree base). Os testes de
// componente ao lado provam o gesto na tela; aqui ficam a frase e a fiação.
const read = (path: string) => readFileSync(new URL(`../app/${path}`, import.meta.url), "utf8");

describe("recusas do Fechar caixa (#2952, #2953)", () => {
  it("a fila pendente manda enviar, e a venda recusada manda abrir a lista", () => {
    expect(cashCloseBlockedByQueue(1)).toContain("Envie antes de fechar o caixa");
    const recusada = cashCloseBlockedByQueue(1, 1);
    expect(recusada).toContain("Uma delas não entrou");
    expect(recusada).toContain("abra a lista");
  });

  it("o fechamento não abre toast para a fila e deixa a saída no próprio gesto", () => {
    const composable = read("composables/usePosCashSession.ts");
    expect(composable).toContain('resolution: offlineSales.conflictCount.value > 0 ? "review_offline_sales" : "send_offline_sales"');
    expect(composable).not.toContain("toast.error(blocked)");
  });

  it("as duas telas exibem a ação da fila, e o corredor abre Quem autoriza", () => {
    const session = read("pages/session/index.vue");
    const closing = read("pages/session/closing.vue");
    expect(session).toContain("cashFailureActionLabel(cashFailure)");
    expect(session).toContain("PosOfflineSalesDialog");
    expect(closing).toContain("cashFailureActionLabel(cashFailure)");
    expect(closing).toContain('action="close_shift_review"');
    expect(closing).toContain("authorizeClose");
    expect(closing).toContain("data-closing-offline-review");
  });
});
