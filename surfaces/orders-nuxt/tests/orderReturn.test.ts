import { describe, expect, it } from "vitest";

import {
  clampReturnQty,
  lineRefundQ,
  returnLineHint,
  returnMoneySentence,
  returnRefundQ,
  returnSubmitItems,
  type OrderReturnPreview,
  type ReturnLine,
} from "../app/presentation/orderReturn";

// Registrar devolução (WP-G12): o diálogo soma o que o Gerente escolheu pela mesma
// regra do servidor e diz o valor e o destino do dinheiro ANTES de confirmar.

const croissant: ReturnLine = {
  line_id: "L1",
  sku: "CROIS",
  name: "Croissant",
  qty: "3",
  returned_qty: "1",
  returnable_qty: "2",
  unit_refund_q: 600,
  unit_refund_display: "R$ 6,00",
  line_total_q: 1200,
  returnable_q: 1200,
  by_weight: false,
};
const queijo: ReturnLine = {
  line_id: "L2",
  sku: "QUEIJO",
  name: "Queijo",
  qty: "0.5",
  returned_qty: "0",
  returnable_qty: "0.5",
  unit_refund_q: 8990,
  unit_refund_display: "R$ 89,90",
  line_total_q: 4495,
  returnable_q: 4495,
  by_weight: true,
};

function preview(overrides: Partial<OrderReturnPreview> = {}): OrderReturnPreview {
  return {
    ref: "P-1",
    allowed: true,
    block_reason: "",
    lines: [croissant, queijo],
    money_returns: true,
    money_destination: "serão estornados ao Pix do cliente.",
    managers: [],
    action: {} as OrderReturnPreview["action"],
    ...overrides,
  };
}

describe("orderReturn", () => {
  it("a quantidade nunca passa do que ainda pode voltar, e unidade não vira fração", () => {
    expect(clampReturnQty(croissant, 5)).toBe(2);
    expect(clampReturnQty(croissant, 1.7)).toBe(1);
    expect(clampReturnQty(croissant, -1)).toBe(0);
    expect(clampReturnQty(queijo, 0.35)).toBe(0.35);
  });

  it("o valor é a parte do que a venda cobrou, com o centavo arredondado como no servidor", () => {
    expect(lineRefundQ(croissant, 2)).toBe(1200);
    // 0,35 de 0,5 kg cobrado a R$ 44,95 = 31,465 → 3147 centavos (sem erro de ponto flutuante).
    expect(lineRefundQ(queijo, 0.35)).toBe(3147);
    expect(lineRefundQ(queijo, 0)).toBe(0);
    expect(returnRefundQ([croissant, queijo], { L1: 2, L2: 0.35 })).toBe(4347);
  });

  it("os pedaços somam o que a venda cobrou, e nenhum passa do que resta", () => {
    const cases: [number, number[]][] = [
      [687, [0.05, 0.05, 0.05, 0.05, 0.05, 0.05, 0.044, 0.001]], [3102, [0.115, 0.115, 0.115]], [3400, [1, 1, 1]],
    ];
    for (const [lineQ, pieces] of cases) {
      const qty = String(pieces.reduce((sum, piece) => Math.round((sum + piece) * 1000) / 1000, 0));
      let line: ReturnLine = { ...queijo, qty, returned_qty: "0", returnable_qty: qty, line_total_q: lineQ, returnable_q: lineQ };
      for (const piece of pieces) {
        const refundQ = lineRefundQ(line, piece);
        expect(refundQ).toBeLessThanOrEqual(line.returnable_q);
        const back = Math.round((Number(line.returned_qty) + piece) * 1000) / 1000;
        line = { ...line, returned_qty: String(back), returnable_q: line.returnable_q - refundQ };
      }
      expect(line.returnable_q).toBe(0);
    }
  });

  it("o corpo leva só o que volta", () => {
    expect(returnSubmitItems([croissant, queijo], { L1: 2, L2: 0 })).toEqual([
      { line_id: "L1", qty: "2" },
    ]);
  });

  it("a frase do dinheiro diz quanto e para onde", () => {
    // O Intl separa "R$" do valor com espaço rígido; a frase compara com espaço comum.
    expect(returnMoneySentence(preview(), 1200).replace(/\s/g, " ")).toBe(
      "R$ 12,00 serão estornados ao Pix do cliente.",
    );
    expect(returnMoneySentence(preview(), 0)).toBe("Escolha o que volta para ver o valor.");
    expect(returnMoneySentence(preview({ money_returns: false }), 1200)).toBe(
      "Nada foi cobrado deste pedido: nenhum dinheiro volta. O produto volta ao estoque.",
    );
  });

  it("a frase nunca promete mais do que resta do que o cliente pagou", () => {
    const plain = (text: string) => text.replace(/\s/g, " ");
    expect(plain(returnMoneySentence(preview({ money_left_q: 700 }), 1200))).toBe(
      "R$ 7,00 serão estornados ao Pix do cliente. É o que resta do que o cliente pagou.",
    );
    expect(plain(returnMoneySentence(preview({ money_left_q: 1200 }), 1200))).toBe(
      "R$ 12,00 serão estornados ao Pix do cliente.",
    );
    expect(returnMoneySentence(preview({ money_returns: false, money_already_back: true }), 1200)).toBe(
      "O que o cliente pagou já voltou inteiro: nenhum dinheiro volta agora. O produto volta ao estoque.",
    );
  });

  it("a linha diz o que ainda pode voltar e o que já voltou", () => {
    expect(returnLineHint(croissant)).toBe("Pode voltar 2 de 3 (1 já voltou)");
    expect(returnLineHint(queijo)).toBe("Pode voltar 0,5 kg de 0,5 kg");
  });
});


describe("venda mista com conta da casa: a dívida sai primeiro (#3151)", () => {
  // O `formatBRL` separa "R$" do número com espaço não separável.
  const plain = (text: string) => text.replace(/\u00a0/g, " ");
  const mixed = {
    ref: "PDV-9",
    allowed: true,
    block_reason: "",
    lines: [],
    money_returns: true,
    money_destination: "em dinheiro ficam a devolver no caixa do PDV.",
    account_debt_q: 1000,
    managers: [],
    action: {} as never,
  };

  it("até o valor da conta, só a conta", () => {
    expect(plain(returnMoneySentence(mixed, 800))).toBe("R$ 8,00 saem da conta do cliente.");
  });

  it("o que passa da conta volta pelo dinheiro", () => {
    expect(plain(returnMoneySentence(mixed, 1500))).toBe(
      "R$ 10,00 saem da conta do cliente, e R$ 5,00 em dinheiro ficam a devolver no caixa do PDV.",
    );
  });
});
