// O3 (Omotenashi-first, Constituição §0, ADR-053): nenhum fluxo termina em beco. Aceite
// do trilho rápido (esquema §3.8): lê a fonte do estado de tela, sem runtime Nuxt, porque
// a prova vermelho-verde roda o aceite também no main de antes.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const fonte = readFileSync(
  fileURLToPath(new URL("../app/components/OperatorScreenState.vue", import.meta.url)),
  "utf8",
);

describe("OperatorScreenState: a saída é obrigatória e funciona", () => {
  it("o retry só desenha com @retry declarado, e o vazio/sem permissão têm saída ou calm", () => {
    // O listener é lido do vnode: um emit que sempre existe desenharia o botão inerte.
    expect(fonte).toContain("instance?.vnode.props?.onRetry");
    expect(fonte).toContain("watchEffect");
    // A saída e a declaração de vazio sem gesto são props do estado.
    expect(fonte).toContain("screenExitUsable");
    expect(fonte).toContain('data-screen-state-calm');
    expect(fonte).toContain(':to="saida.to"');
    expect(fonte).toContain('@click="saida.onSelect"');
  });
});
