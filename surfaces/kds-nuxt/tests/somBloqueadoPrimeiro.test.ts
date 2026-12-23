// Depois do recarregamento sozinho do quiosque, o navegador só libera o som com um toque
// na tela (DEV-2026-1269). O aviso que pede esse toque não pode ficar escondido em "e mais
// N" atrás do pedido novo, e o pedido novo não pode dizer que toca numa tela muda.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

import * as board from "../app/presentation/board";

describe("avisos da estação com o som bloqueado", () => {
  it("o aviso do som bloqueado vem antes do pedido novo", () => {
    expect(typeof board.stationAlertOrder).toBe("function");
    expect(board.stationAlertOrder({ attention: true, soundBlocked: true, followFailed: true })).toEqual([
      "sound-blocked",
      "attention",
      "follow-failed",
    ]);
  });

  it("com o som funcionando, o pedido novo segue primeiro", () => {
    expect(typeof board.stationAlertOrder).toBe("function");
    expect(board.stationAlertOrder({ attention: true, soundBlocked: false, followFailed: true })).toEqual([
      "attention",
      "follow-failed",
    ]);
    expect(board.stationAlertOrder({ attention: false, soundBlocked: false, followFailed: false })).toEqual([]);
  });

  it("o pedido novo só promete som quando a tela toca", () => {
    expect(typeof board.attentionLine).toBe("function");
    expect(board.attentionLine(true)).toBe("Toca algumas vezes e fica em destaque até alguém dar Visto.");
    expect(board.attentionLine(false)).toBe("Esta tela está sem som. O aviso fica aqui até alguém dar Visto.");
    expect(board.attentionLine(false)).not.toMatch(/toca/i);
  });
});

// O som da estação toca um ciclo curto e para (`useAlertSound`, `maxRepeats`), e a faixa
// fica até o Visto (L208, 23/12: 6 toques em ~40 s, a faixa seguia). A frase dizia que
// tocava até o Visto: promessa que o som não cumpre (DEV-2026-1568).
describe("a faixa do pedido novo diz a verdade sobre o som", () => {
  it("não promete tocar até o Visto; quem fica até o Visto é o destaque", () => {
    const line = board.attentionLine(true);
    expect(line, "a frase amarrava o som ao Visto").not.toMatch(/^Toca nesta estação até/);
    expect(line).toBe("Toca algumas vezes e fica em destaque até alguém dar Visto.");
    expect(line).not.toMatch(/[—–]/);
  });

  it("o botão e o ajuste do som também não prometem tocar até o Visto", () => {
    for (const file of ["KdsStationControls.vue", "KdsSettingsDialog.vue"]) {
      const source = readFileSync(new URL(`../app/components/${file}`, import.meta.url), "utf8");
      expect(source, file).not.toMatch(/toca até alguém/);
    }
  });
});
