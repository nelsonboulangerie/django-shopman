// Depois do recarregamento sozinho do quiosque, o navegador só libera o som com um toque
// na tela (DEV-2026-1269). O aviso que pede esse toque não pode ficar escondido em "e mais
// N" atrás do pedido novo, e o pedido novo não pode dizer que toca numa tela muda.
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
    expect(board.attentionLine(true)).toBe("Toca nesta estação até alguém dar Visto.");
    expect(board.attentionLine(false)).toBe("Esta tela está sem som. O aviso fica aqui até alguém dar Visto.");
    expect(board.attentionLine(false)).not.toMatch(/toca/i);
  });
});
