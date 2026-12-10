// Aceite da issue #2664, na forma que a prova vermelho-verde da CI roda: o chip da conexão
// do selo compacto é um controle que abre o estado em português, sem jargão, e diz o que
// fazer quando está ruim (O2). Este teste lê a fonte do componente, no project `node` (a
// prova da base não carrega o runtime Nuxt do project de componentes); a interação em si
// fica em `tests/components/OperatorCompactSealConn.test.ts`, que roda na CI da superfície.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const SOURCE = readFileSync(
  fileURLToPath(new URL("../app/components/OperatorCompactSeal.vue", import.meta.url)),
  "utf8",
);

describe("OperatorCompactSeal: o estado da conexão num toque", () => {
  it("o chip é um botão que abre o painel do estado, não um enfeite", () => {
    expect(SOURCE).toMatch(/<NuxtButton[^>]*data-conn-chip/s);
    expect(SOURCE).toContain("data-conn-state");
    expect(SOURCE).toContain("Abre o estado da conexão");
  });

  it("o estado é dito em português, sem jargão", () => {
    expect(SOURCE).toContain("Atualiza de tempos em tempos");
    expect(SOURCE).not.toMatch(/periódic/i);
  });

  it("quando está ruim, diz o que fazer (O2)", () => {
    expect(SOURCE).toContain("Confira a rede do dispositivo");
    expect(SOURCE).toContain("Se a leitura não voltar, confira a rede do dispositivo");
  });

  it("o texto do selo continua abrindo o trocador", () => {
    expect(SOURCE).toContain("data-compact-seal");
    expect(SOURCE).toContain("aria-haspopup=\"dialog\"");
  });
});
