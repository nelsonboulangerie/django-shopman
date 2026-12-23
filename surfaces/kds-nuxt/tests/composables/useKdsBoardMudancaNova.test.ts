import { describe, expect, it } from "vitest";
import { kdsChangeDecision } from "~/composables/useKdsBoard";
import type { KDSBoardView } from "~/presentation/board";

// Uma mudança NOVA no mesmo ticket toca de novo depois da ciência da anterior
// (DEV-2026-1562). O id da mudança era o ticket, os cancelados e a CONTAGEM: a segunda
// observação ("Sem tomate" depois de "Sem cebola") repetia o id que a memória do
// dispositivo já guardava, e entrava calada.

function viewWith(changes: { kind: string; text: string }[]): KDSBoardView {
  return {
    cards: [{ pk: 1, seen: true, changes, change_ticket_pks: [] }],
    cancelled: [],
    finishingPks: new Set<number>(),
  } as unknown as KDSBoardView;
}

describe("KDS: a mudança nova no mesmo ticket", () => {
  it("a segunda observação, com a mesma contagem, toca depois da ciência da primeira", () => {
    const first = kdsChangeDecision(viewWith([{ kind: "note", text: "Sem cebola" }]), new Set());
    expect(first.shouldAlert).toBe(true);
    const heard = new Set(first.signature.split("|"));

    // A ciência limpa a mudança; a memória do dispositivo guarda o que já tocou.
    expect(kdsChangeDecision(viewWith([]), heard).shouldStop).toBe(true);

    const second = kdsChangeDecision(viewWith([{ kind: "note", text: "Sem tomate" }]), heard);
    expect(second.shouldAlert).toBe(true);

    // A mesma mudança relida (SSE, poll, recarga) não toca de novo.
    expect(kdsChangeDecision(viewWith([{ kind: "note", text: "Sem cebola" }]), heard).shouldAlert).toBe(false);
  });

  it("observações que diferem só num emoji são mudanças diferentes", () => {
    const first = kdsChangeDecision(viewWith([{ kind: "note", text: "Observação nova em Pão: sem 🧄" }]), new Set());
    const heard = new Set(first.signature.split("|"));
    const second = kdsChangeDecision(viewWith([{ kind: "note", text: "Observação nova em Pão: sem 🧅" }]), heard);
    expect(second.shouldAlert).toBe(true);
  });
});
