// Tela de resultado pós-venda — a decisão de avanço (auto-avanço e Enter), o
// título e o troco são presentation PURA: o comportamento da tela se prova aqui.
import { describe, expect, it } from "vitest";

import type { PaymentProofView } from "~/presentation/payment";
import {
  AUTO_ADVANCE_SECONDS,
  autoAdvanceSeconds,
  changeDisplay,
  courierChangeLine,
  danfeOffer,
  danfePaperLine,
  receiptPaperLine,
  enterAdvances,
  fiscalStateLabel,
  nextActionLabel,
  orderReadback,
  orderTicketLabel,
  pendingPixBadge,
  pixAwaiting,
  pixUnpaid,
  saleResultBarTitle,
  resolveFiscalState,
  saleResultTitle,
  saleResultTone,
} from "~/presentation/saleResult";
import { formatBRL } from "~/utils/posIntent";

function pixProof(overrides: Partial<PaymentProofView> = {}): PaymentProofView {
  return {
    method: "pix",
    icon: "lucide:qr-code",
    amountDisplay: "R$ 10,00",
    status: "pending",
    tone: "info",
    message: "",
    qrCodeSrc: "data:image/png;base64,abc",
    copyPaste: "000201...",
    checkoutUrl: "",
    isPix: true,
    isCard: false,
    hasProof: true,
    ...overrides,
  };
}

function cardProof(): PaymentProofView {
  return pixProof({
    method: "card",
    isPix: false,
    isCard: true,
    qrCodeSrc: "",
    copyPaste: "",
    checkoutUrl: "https://checkout.example/abc",
  });
}

describe("saleResultTitle — o obrigado é nominal quando há cliente", () => {
  it("com cliente vinculado, chama pelo primeiro nome (frase completa, com ponto)", () => {
    expect(saleResultTitle("Maria da Silva")).toBe("Venda concluída. Obrigado, Maria!");
  });
  it("sem cliente, a confirmação seca", () => {
    expect(saleResultTitle("")).toBe("Venda concluída");
    expect(saleResultTitle("   ")).toBe("Venda concluída");
  });
});

describe("Pix pendente NÃO veste cara de venda concluída", () => {
  // ⚠️ O defeito: `paymentFailed` só era verdadeiro com "error"/"unavailable",
  // e o Pix PENDENTE — QR na tela, polling vivo, dinheiro nenhum na conta —
  // passava por sucesso: check verde, "Venda concluída" em corpo 3xl e o nome
  // do cliente no vocativo, enquanto o CTA da mesma tela já dizia "Nova venda
  // mesmo assim". O operador entregava o pão e ia atender o próximo.
  it("com o polling vivo, o título espera — e não agradece", () => {
    expect(saleResultTitle("Maria da Silva", pixProof(), "polling")).toBe("Aguardando Pix");
    expect(saleResultTitle("", pixProof(), "polling")).toBe("Aguardando Pix");
  });

  it("confirmado, a MESMA tela assenta e o obrigado nominal entra", () => {
    expect(saleResultTitle("Maria da Silva", pixProof(), "paid")).toBe("Venda concluída. Obrigado, Maria!");
  });

  it("o selo verde é afirmação sobre o dinheiro: três estados, um verde só", () => {
    expect(saleResultTone(pixProof(), "polling")).toBe("awaiting");
    expect(saleResultTone(pixProof(), "paid")).toBe("settled");
    expect(saleResultTone(null, "idle")).toBe("settled");
    expect(saleResultTone({ ...pixProof(), status: "error" }, "idle")).toBe("failed");
  });

  it("cartão com prova não espera Pix nenhum", () => {
    expect(saleResultTone(cardProof(), "polling")).toBe("settled");
    expect(saleResultTitle("Ana", cardProof(), "polling")).toBe("Venda concluída. Obrigado, Ana!");
  });
});

describe("changeDisplay — troco pronto para o palco", () => {
  it("formata quando há troco", () => {
    expect(changeDisplay(3370)).toBe(formatBRL(3370));
  });
  it("vazio quando não há", () => {
    expect(changeDisplay(0)).toBe("");
  });
});

describe("pixAwaiting — prova pendente na tela", () => {
  it("Pix com prova + polling = aguardando", () => {
    expect(pixAwaiting(pixProof(), "polling")).toBe(true);
  });
  it("confirmado, expirado ou sem prova não é aguardando", () => {
    expect(pixAwaiting(pixProof(), "paid")).toBe(false);
    expect(pixAwaiting(pixProof(), "expired")).toBe(false);
    expect(pixAwaiting(null, "polling")).toBe(false);
    expect(pixAwaiting(cardProof(), "polling")).toBe(false);
  });
});

describe("autoAdvanceSeconds — a tela nunca some sozinha em cima de um gesto", () => {
  const base = { changeQ: 0, payment: null, pixStatus: "idle" as const, reducedMotion: false };

  it("pagamento exato em dinheiro: contagem curta", () => {
    expect(autoAdvanceSeconds(base)).toBe(AUTO_ADVANCE_SECONDS);
  });
  it("cartão (link do checkout): contagem curta e cancelável", () => {
    expect(autoAdvanceSeconds({ ...base, payment: cardProof() })).toBe(AUTO_ADVANCE_SECONDS);
  });
  it("Pix confirmado avança", () => {
    expect(autoAdvanceSeconds({ ...base, payment: pixProof(), pixStatus: "paid" })).toBe(AUTO_ADVANCE_SECONDS);
  });
  it("troco a conferir NUNCA auto-avança", () => {
    expect(autoAdvanceSeconds({ ...base, changeQ: 500 })).toBe(0);
  });
  it("Pix aguardando NUNCA auto-avança (sair é gesto explícito)", () => {
    expect(autoAdvanceSeconds({ ...base, payment: pixProof(), pixStatus: "polling" })).toBe(0);
  });
  it("Pix expirado não some sozinho (prova não resolvida)", () => {
    expect(autoAdvanceSeconds({ ...base, payment: pixProof(), pixStatus: "expired" })).toBe(0);
  });
  it("prefers-reduced-motion desliga a contagem", () => {
    expect(autoAdvanceSeconds({ ...base, reducedMotion: true })).toBe(0);
  });
});

describe("enterAdvances — o Enter que validou não engole a tela do troco", () => {
  it("sem troco e sem Pix pendente, Enter avança", () => {
    expect(enterAdvances({ changeQ: 0, payment: null, pixStatus: "idle" })).toBe(true);
  });
  it("com troco, Enter não avança (confirmação explícita)", () => {
    expect(enterAdvances({ changeQ: 1000, payment: null, pixStatus: "idle" })).toBe(false);
  });
  it("Pix aguardando: só o toque deliberado sai", () => {
    expect(enterAdvances({ changeQ: 0, payment: pixProof(), pixStatus: "polling" })).toBe(false);
  });
  it("Pix confirmado libera o Enter", () => {
    expect(enterAdvances({ changeQ: 0, payment: pixProof(), pixStatus: "paid" })).toBe(true);
  });
  it("Pix vencido: o Enter não passa por cima do aviso", () => {
    expect(enterAdvances({ changeQ: 0, payment: pixProof(), pixStatus: "expired" })).toBe(false);
  });
});

describe("Pix vencido sem pagar NÃO veste cara de venda concluída", () => {
  // Auditoria do #2918: o Pix vencia, o QR morto seguia na tela e o título
  // acendia o verde de "Venda concluída" sobre um dinheiro que não entrou.
  it("o título só registra a venda, sem agradecer", () => {
    expect(saleResultTitle("Maria da Silva", pixProof(), "expired")).toBe("Venda registrada");
  });
  it("o selo não é verde", () => {
    expect(saleResultTone(pixProof(), "expired")).toBe("failed");
  });
  it("pixUnpaid só vale para o Pix com prova que venceu", () => {
    expect(pixUnpaid(pixProof(), "expired")).toBe(true);
    expect(pixUnpaid(pixProof(), "polling")).toBe(false);
    expect(pixUnpaid(pixProof(), "paid")).toBe(false);
    expect(pixUnpaid(null, "expired")).toBe(false);
  });
});

describe("a tela do LINK não some sozinha", () => {
  // ⚠️ Era este o defeito que fazia o fluxo do link "morrer": a venda fechava, a
  // URL aparecia — e cinco segundos depois a tela se fechava sozinha, antes de o
  // operador copiar. O pedido ficava aguardando um pagamento que ninguém pediu,
  // e recuperar a URL exigia ir ao gestor.
  const comLink = { isPix: false, isLink: true, hasProof: true } as never;

  it("o auto-avanço não conta com um link na tela", () => {
    expect(autoAdvanceSeconds({ changeQ: 0, payment: comLink, pixStatus: "idle", reducedMotion: false })).toBe(0);
  });

  it("nem o Enter engole a tela do link", () => {
    expect(enterAdvances({ changeQ: 0, payment: comLink, pixStatus: "idle" })).toBe(false);
  });

  it("sem prova para entregar, a venda comum continua avançando sozinha", () => {
    const semProva = { isPix: false, isLink: false, hasProof: false } as never;
    expect(autoAdvanceSeconds({ changeQ: 0, payment: semProva, pixStatus: "idle", reducedMotion: false }))
      .toBeGreaterThan(0);
    expect(enterAdvances({ changeQ: 0, payment: semProva, pixStatus: "idle" })).toBe(true);
  });
});

describe("cobrança que falhou não veste cara de venda concluída", () => {
  // ⚠️ O defeito real, reproduzido no balcão: o Pix voltou `403 Forbidden` do
  // gateway, a resposta trouxe `status: "error"` — e a tela mostrou o check
  // verde de "Venda concluída" e se fechou sozinha em 5 s. O pedido existia, a
  // linha do livro-caixa existia, e ninguém tinha cobrado R$ 12,00.
  const falhou = { isPix: true, isLink: false, hasProof: false, status: "error" } as never;
  const semDado = { isPix: true, isLink: false, hasProof: false, status: "unavailable" } as never;

  it("a tela não se fecha sozinha em cima de uma venda sem cobrança", () => {
    expect(autoAdvanceSeconds({ changeQ: 0, payment: falhou, pixStatus: "idle", reducedMotion: false })).toBe(0);
    expect(autoAdvanceSeconds({ changeQ: 0, payment: semDado, pixStatus: "idle", reducedMotion: false })).toBe(0);
  });

  it("nem o Enter que validou a venda passa por cima do aviso", () => {
    expect(enterAdvances({ changeQ: 0, payment: falhou, pixStatus: "idle" })).toBe(false);
  });

  it("o título diz o que aconteceu, e não agradece", () => {
    expect(saleResultTitle("Ana Maria", falhou)).toBe("Venda registrada, cobrança não criada");
    expect(saleResultTitle("Ana Maria", null)).toBe("Venda concluída. Obrigado, Ana!");
  });
});

describe("orderReadback — a leitura de volta da encomenda", () => {
  it("balcão não lê nada de volta: o pedido já foi entregue na mão", () => {
    expect(orderReadback({ salesMode: "counter", fulfillmentLabel: "Retirada", scheduleLabel: "Hoje" })).toBeNull();
    expect(orderReadback({ salesMode: undefined, fulfillmentLabel: "Retirada" })).toBeNull();
  });

  it("encomenda devolve como e quando, aparados", () => {
    expect(orderReadback({ salesMode: "order", fulfillmentLabel: " Entrega · Centro ", scheduleLabel: "sáb, 20/09, 10:00 às 10:30" }))
      .toEqual({ fulfillment: "Entrega · Centro", schedule: "sáb, 20/09, 10:00 às 10:30" });
  });

  it("encomenda sem nenhum dos dois não inventa bloco vazio", () => {
    expect(orderReadback({ salesMode: "order", fulfillmentLabel: "", scheduleLabel: "  " })).toBeNull();
  });
});

describe("enterAdvances — a encomenda não é dispensada por hábito", () => {
  it("no modo encomenda, Enter NÃO avança (a tela é a leitura de volta ao cliente)", () => {
    expect(enterAdvances({ changeQ: 0, payment: null, pixStatus: "idle", salesMode: "order" })).toBe(false);
  });
  it("no balcão, o mesmo estado avança", () => {
    expect(enterAdvances({ changeQ: 0, payment: null, pixStatus: "idle", salesMode: "counter" })).toBe(true);
    expect(enterAdvances({ changeQ: 0, payment: null, pixStatus: "idle" })).toBe(true);
  });
});

describe("courierChangeLine — o troco que sai com o entregador é linha, não herói", () => {
  it("formata quando há troco a separar", () => {
    expect(courierChangeLine(5800)).toBe(`Troco a separar: ${formatBRL(5800)}`);
  });
  it("vazio sem troco, zero ou ausente", () => {
    expect(courierChangeLine(0)).toBe("");
    expect(courierChangeLine(undefined)).toBe("");
  });
});

describe("resolveFiscalState — o estado do close, ou a derivação da previsão", () => {
  it("o `fiscal_state` do servidor vence a previsão", () => {
    expect(resolveFiscalState({ fiscal_state: "awaiting_payment", fiscal_expected: true })).toBe("awaiting_payment");
    expect(resolveFiscalState({ fiscal_state: "failed", fiscal_expected: false })).toBe("failed");
  });
  it("sem `fiscal_state`: esperada = na fila; não esperada = sem nota", () => {
    expect(resolveFiscalState({ fiscal_expected: true })).toBe("queued");
    expect(resolveFiscalState({ fiscal_expected: false })).toBe("not_expected");
    expect(resolveFiscalState({})).toBe("not_expected");
  });
});

describe("danfeOffer — a DANFE por existência da nota, não por previsão", () => {
  it("só `authorized` ganha o botão vivo", () => {
    expect(danfeOffer("authorized")).toEqual({ kind: "print", label: "Imprimir DANFE" });
  });
  it("na fila: botão desabilitado com a espera nomeada", () => {
    expect(danfeOffer("queued")).toEqual({ kind: "queued", label: "NFC-e em emissão…" });
  });
  it("aguardando pagamento e falha dizem o próximo passo; sem nota, nada", () => {
    expect(danfeOffer("awaiting_payment")).toEqual({ kind: "awaiting_payment", label: "NFC-e sai quando o pagamento confirmar" });
    expect(danfeOffer("failed")).toEqual({ kind: "failed", label: "NFC-e não autorizada. Em Últimas vendas, toque em Reprocessar NFC-e." });
    expect(danfeOffer("not_expected")).toBeNull();
  });
  it("o chip das Últimas vendas fala os mesmos estados", () => {
    expect(fiscalStateLabel("authorized")).toBe("NFC-e autorizada");
    expect(fiscalStateLabel("queued")).toBe("NFC-e em emissão");
    expect(fiscalStateLabel("awaiting_payment")).toBe("NFC-e sai quando o pagamento confirmar");
    expect(fiscalStateLabel("failed")).toBe("NFC-e não autorizada");
    expect(fiscalStateLabel("not_expected")).toBe("NFC-e não solicitada");
  });
  it("encomenda paga antes: a nota sai na saída da mercadoria, e a tela diz qual", () => {
    expect(danfeOffer("awaiting_pickup")).toEqual({ kind: "awaiting_handoff", label: "NFC-e sai na retirada" });
    expect(danfeOffer("awaiting_delivery")).toEqual({ kind: "awaiting_handoff", label: "NFC-e sai na entrega" });
    expect(fiscalStateLabel("awaiting_pickup")).toBe("NFC-e sai na retirada");
    expect(fiscalStateLabel("awaiting_delivery")).toBe("NFC-e sai na entrega");
  });
  it("venda cancelada sem tentativa de emissão diz o fato, sem DANFE a esperar (#3130)", () => {
    expect(fiscalStateLabel("not_issued")).toBe("Sem NFC-e: o pedido foi cancelado");
    expect(danfeOffer("not_issued")).toBeNull();
  });
});

describe("P2-31: a próxima ação da tela de resultado", () => {
  it("encomenda puxa outra encomenda; venda puxa outra venda", () => {
    expect(nextActionLabel("order", false)).toBe("Nova encomenda");
    expect(nextActionLabel("counter", false)).toBe("Nova venda");
    expect(nextActionLabel(undefined, false)).toBe("Nova venda");
  });

  it("com o Pix aguardando, a saída é gesto deliberado nos dois modos", () => {
    expect(nextActionLabel("order", true)).toBe("Nova encomenda mesmo assim");
    expect(nextActionLabel("counter", true)).toBe("Nova venda mesmo assim");
  });

  it("o papel da encomenda tem o verbo inteiro, como no detalhe", () => {
    expect(orderTicketLabel(false)).toBe("Imprimir Via Pedido");
    expect(orderTicketLabel(true)).toBe("Imprimindo…");
  });
});

describe("selo dos Pix abertos fora da tela", () => {
  it("nenhum Pix aberto: nenhum selo", () => {
    expect(pendingPixBadge([])).toBeNull();
  });
  it("um Pix: diz o pedido", () => {
    expect(pendingPixBadge(["PED-1"])).toEqual({
      label: "Pix aguardando · PED-1",
      title: "Pix do pedido PED-1 aguardando confirmação",
    });
  });
  it("vários: um selo só, com a contagem, e os pedidos inteiros no title", () => {
    expect(pendingPixBadge(["PED-1", "PED-2"])).toEqual({
      label: "2 Pix aguardando",
      title: "Pix aguardando confirmação nos pedidos PED-1, PED-2",
    });
  });
});

describe("saleResultBarTitle — a barra do topo não discorda da tela", () => {
  // Auditoria do #2918: com o Pix vencido, a barra a 375 px dizia "Venda
  // concluída" em cima de "Venda registrada".
  it("Pix vencido: a barra diz o mesmo que a tela", () => {
    expect(saleResultBarTitle("counter", pixProof(), "expired")).toBe("Venda registrada");
    expect(saleResultBarTitle("counter", pixProof(), "expired")).toBe(saleResultTitle("Maria", pixProof(), "expired"));
  });
  it("Pix aguardando e confirmado acompanham a tela, sem o obrigado nominal", () => {
    expect(saleResultBarTitle("counter", pixProof(), "polling")).toBe("Aguardando Pix");
    expect(saleResultBarTitle("counter", pixProof(), "paid")).toBe("Venda concluída");
    expect(saleResultBarTitle("counter", null, "idle")).toBe("Venda concluída");
  });
  it("cobrança não criada e encomenda mantêm o rótulo curto da barra", () => {
    expect(saleResultBarTitle("counter", { ...pixProof(), status: "error" }, "idle")).toBe("Cobrança não criada");
    expect(saleResultBarTitle("order", pixProof(), "polling")).toBe("Encomenda registrada");
  });
  it("a página do PDV usa esta regra para a barra, e nenhuma outra", async () => {
    const { readFileSync } = await import("node:fs");
    const { fileURLToPath } = await import("node:url");
    const page = readFileSync(fileURLToPath(new URL("../app/pages/index.vue", import.meta.url)), "utf8");
    expect(page).toContain("saleResultBarTitle(result.value.salesMode, result.value.payment, pixStatus.value, result.value.saleCancelled)");
    expect(page).not.toContain('"Venda concluída"');
  });
});

describe("danfePaperLine: o papel pedido aparece na tela, nunca calado (DEV-2026-1487)", () => {
  it("a falha é uma linha com o motivo; o envio sem confirmação é atenção com o gesto, nunca impressa", () => {
    expect(danfePaperLine({ kind: "failed", reason: "O agente local não respondeu." })).toEqual({
      text: "A DANFE não saiu na impressora: O agente local não respondeu.",
      tone: "failed",
    });
    expect(danfePaperLine({ kind: "failed", reason: "impressora sem papel" })?.text).toBe(
      "A DANFE não saiu na impressora: impressora sem papel.",
    );
    expect(danfePaperLine({ kind: "sent", confirmed: true })).toEqual({ text: "DANFE impressa.", tone: "ok" });
    expect(danfePaperLine({ kind: "sent", confirmed: false })).toEqual({
      text: "DANFE enviada à impressora, sem confirmação de papel. Confira se o papel saiu; se não saiu, toque em Imprimir de novo.",
      tone: "check",
    });
    expect(danfePaperLine({ kind: "printing" })?.tone).toBe("info");
    expect(danfePaperLine({ kind: "waiting" })).toBeNull();
    expect(danfePaperLine(null)).toBeNull();
  });
});

describe("receiptPaperLine: a Via Recibo tem o mesmo tratamento do papel da DANFE (#5638)", () => {
  it("impresso só com papel confirmado; sem confirmação, atenção com o gesto", () => {
    expect(receiptPaperLine({ confirmed: true })).toEqual({ text: "Recibo impresso.", tone: "ok" });
    expect(receiptPaperLine({ confirmed: false })).toEqual({
      text: "Recibo enviado à impressora, sem confirmação de papel. Confira se o papel saiu; se não saiu, toque em Imprimir de novo.",
      tone: "check",
    });
    expect(receiptPaperLine(null)).toBeNull();
  });
});
