// Tela de resultado — o palco do troco e o CTA "Nova venda". O comportamento
// decidido em presentation (auto-avanço, Enter) tem prova própria; aqui se
// prova o que a TELA faz com ele: herói do troco, contagem visível/cancelável
// e a saída explícita com Pix pendente.
import { describe, expect, it, vi } from "vitest";
import { mountSuspended } from "@nuxt/test-utils/runtime";

import PosSaleResult from "~/components/PosSaleResult.vue";
import type { PaymentProofView } from "~/presentation/payment";
import type { PosSaleResultSnapshot } from "~/presentation/saleResult";
import { formatBRL } from "~/utils/posIntent";

function result(overrides: Partial<PosSaleResultSnapshot> = {}): PosSaleResultSnapshot {
  return {
    salesMode: "counter",
    orderRef: "PDV-042",
    nextUrl: "http://gestor.test/PDV-042",
    payment: null,
    receipt: {
      orderRef: "PDV-042",
      tabDisplay: "1007",
      customerName: "",
      items: [],
      totalDisplay: "R$ 10,00",
      payments: [],
      fulfillmentLabel: "Retirada",
      printedAtMs: 0,
    },
    fiscalExpected: false,
    fiscalState: "not_expected",
    changeQ: 0,
    ...overrides,
  };
}

function pixProof(): PaymentProofView {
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
    isLink: false,
    hasProof: true,
    expiresDisplay: "",
  };
}

function props(overrides: Record<string, unknown> = {}) {
  return {
    result: result(),
    pixStatus: "idle" as const,
    canCancel: true,
    danfeScreenUrl: "",
    printingReceipt: false,
    printingDanfe: false,
    ...overrides,
  };
}

describe("PosSaleResult — o palco pós-venda", () => {
  it("com troco: herói gigante com aria-live e SEM contagem de auto-avanço", async () => {
    const wrapper = await mountSuspended(PosSaleResult, {
      props: props({ result: result({ changeQ: 3370 }) }),
    });
    const text = wrapper.text();
    expect(text).toContain("Troco");
    expect(text).toContain(formatBRL(3370));
    expect(wrapper.find('[aria-live="polite"]').exists()).toBe(true);
    expect(text).not.toContain("Nova venda em"); // a tela nunca some sozinha
  });

  it("com cliente vinculado, o título agradece pelo primeiro nome", async () => {
    const wrapper = await mountSuspended(PosSaleResult, {
      props: props({ result: result({ receipt: { ...result().receipt, customerName: "Maria da Silva" } }) }),
    });
    expect(wrapper.text()).toContain("Venda concluída. Obrigado, Maria!");
  });

  it("pagamento exato: contagem visível e cancelável por qualquer toque", async () => {
    const wrapper = await mountSuspended(PosSaleResult, { props: props() });
    expect(wrapper.text()).toContain("Nova venda em 5s");
    await wrapper.find("[data-sale-result]").trigger("pointerdown");
    expect(wrapper.text()).not.toContain("Nova venda em");
  });

  it("encomenda permanece para conferência e impressão, mesmo paga", async () => {
    const wrapper = await mountSuspended(PosSaleResult, {
      props: props({ result: result({ salesMode: "order" }) }),
    });
    expect(wrapper.text()).toContain("Encomenda registrada");
    expect(wrapper.text()).not.toContain("Venda concluída");
    expect(wrapper.text()).not.toContain("Nova venda em");
    expect(wrapper.find(`a[href="http://gestor.test/PDV-042"]`).exists()).toBe(true);
  });

  it("encomenda lê de volta como e quando; balcão não", async () => {
    const order = await mountSuspended(PosSaleResult, {
      props: props({ result: result({ salesMode: "order", fulfillmentLabel: "Entrega · Centro", scheduleLabel: "sáb, 20/09, 10:00 às 10:30" }) }),
    });
    const readback = order.find("[data-order-readback]");
    expect(readback.exists()).toBe(true);
    expect(readback.text()).toContain("Confirme com o cliente");
    expect(readback.text()).toContain("Entrega · Centro");
    expect(readback.text()).toContain("sáb, 20/09, 10:00 às 10:30");
    order.unmount();

    const counter = await mountSuspended(PosSaleResult, {
      props: props({ result: result({ salesMode: "counter", fulfillmentLabel: "Retirada", scheduleLabel: "Hoje" }) }),
    });
    expect(counter.find("[data-order-readback]").exists()).toBe(false);
    counter.unmount();
  });

  it("a ficha do pedido fica na fileira de saídas de papel, só na encomenda", async () => {
    const order = await mountSuspended(PosSaleResult, { props: props({ result: result({ salesMode: "order" }), printingTicket: false }) });
    const button = order.findAll("button").find((b) => b.text().includes("Via Pedido"));
    expect(button).toBeDefined();
    await button!.trigger("click");
    expect(order.emitted("printTicket")).toHaveLength(1);
    await order.setProps({ printingTicket: true });
    expect(order.text()).toContain("Imprimindo…");
    order.unmount();

    const counter = await mountSuspended(PosSaleResult, { props: props({ result: result({ salesMode: "counter" }) }) });
    expect(counter.text()).not.toContain("ficha do pedido");
    counter.unmount();
  });

  // COBRANÇA NA ENTREGA/RETIRADA: o dinheiro ainda não entrou. A tela anunciava
  // "TROCO R$ 58 · Confira o troco" e travava Enter e auto-avanço por um
  // dinheiro que só o entregador vai ver.
  it("cobrança na entrega: 'Troco a separar' discreto, sem herói e sem travar", async () => {
    const wrapper = await mountSuspended(PosSaleResult, {
      props: props({ result: result({ changeQ: 0, courierChangeQ: 5800 }) }),
    });
    const text = wrapper.text();
    expect(wrapper.find("[data-courier-change]").text()).toBe(`Troco a separar: ${formatBRL(5800)}`);
    expect(text).not.toContain("Confira o troco");
    expect(wrapper.find('[aria-live="polite"]').exists()).toBe(false);
    // auto-avanço e Enter seguem vivos: não há dinheiro na gaveta a conferir
    expect(text).toContain("Nova venda em 5s");
  });

  it("encomenda: Enter não dispensa a leitura de volta", async () => {
    const wrapper = await mountSuspended(PosSaleResult, {
      props: props({ result: result({ salesMode: "order", fulfillmentLabel: "Retirada", scheduleLabel: "Hoje, a partir das 9h" }) }),
    });
    expect(wrapper.text()).not.toContain("Enter também avança.");
  });

  it("P2-31: encomenda registrada oferece a próxima ação pronta: Nova encomenda e Imprimir Via Pedido", async () => {
    const wrapper = await mountSuspended(PosSaleResult, { props: props({ result: result({ salesMode: "order" }) }) });
    const cta = wrapper.find("[data-sale-result-next]");
    expect(cta.text()).toContain("Nova encomenda");
    expect(cta.text()).not.toContain("F2");
    await cta.trigger("click");
    expect(wrapper.emitted("newOrder")).toHaveLength(1);
    expect(wrapper.emitted("newSale")).toBeUndefined();

    // O papel da encomenda vem primeiro, com o verbo inteiro (o rótulo do detalhe).
    const paper = wrapper.find("[data-sale-result-ticket]");
    expect(paper.text()).toBe("Imprimir Via Pedido");
    expect(paper.element.parentElement!.firstElementChild).toBe(paper.element);

    // A volta às comandas segue no F2, dita na tela.
    const toTabs = wrapper.find("[data-sale-result-to-tabs]");
    expect(toTabs.text()).toContain("Voltar às comandas");
    expect(toTabs.text()).toContain("F2");
    await toTabs.trigger("click");
    expect(wrapper.emitted("toTabs")).toHaveLength(1);
    expect(wrapper.emitted("newSale")).toBeUndefined();
  });

  it("o fim da contagem volta ao quadro (toTabs), não abre comanda: ninguém tocou", async () => {
    vi.useFakeTimers();
    try {
      const wrapper = await mountSuspended(PosSaleResult, { props: props() });
      expect(wrapper.text()).toContain("Nova venda em");
      await vi.advanceTimersByTimeAsync(30_000);
      expect(wrapper.emitted("toTabs")).toHaveLength(1);
      expect(wrapper.emitted("newSale")).toBeUndefined();
      wrapper.unmount();
    } finally {
      vi.useRealTimers();
    }
  });

  it("P2-7: na encomenda registrada o gesto é 'Cancelar encomenda', e o Gestor abre o pedido (#3192, #2403)", async () => {
    const order = await mountSuspended(PosSaleResult, { props: props({ result: result({ salesMode: "order" }) }) });
    const labels = order.findAll("button, a").map((el) => el.text());
    expect(labels.some((label) => label.includes("Cancelar encomenda"))).toBe(true);
    expect(labels.some((label) => label.includes("Cancelar venda"))).toBe(false);
    const gestor = order.findAll("a").find((el) => el.text().includes("Abrir o pedido no Gestor"));
    expect(gestor?.attributes("href")).toBe("http://gestor.test/PDV-042");
    order.unmount();

    const sale = await mountSuspended(PosSaleResult, { props: props() });
    expect(sale.findAll("button").some((el) => el.text().includes("Cancelar venda"))).toBe(true);
    sale.unmount();
  });

  it("o CTA emite newSale", async () => {
    const wrapper = await mountSuspended(PosSaleResult, { props: props() });
    const cta = wrapper.findAll("button").find((b) => b.text().includes("Nova venda"));
    await cta!.trigger("click");
    expect(wrapper.emitted("newSale")).toHaveLength(1);
  });

  it("Pix aguardando: sem contagem, saída nomeada como gesto deliberado", async () => {
    const wrapper = await mountSuspended(PosSaleResult, {
      props: props({ result: result({ payment: pixProof() }), pixStatus: "polling" }),
    });
    const text = wrapper.text();
    expect(text).not.toContain("Nova venda em");
    expect(text).toContain("Nova venda mesmo assim");
    expect(text).toContain("vira um aviso no topo");
  });

  it("Pix vencido: um aviso só, com o botão que leva ao pedido no Gestor, e nada de verde", async () => {
    const wrapper = await mountSuspended(PosSaleResult, {
      props: props({ result: result({ payment: pixProof() }), pixStatus: "expired" }),
    });
    const text = wrapper.text();
    expect(wrapper.find("h2").text()).toBe("Venda registrada");
    expect(text).not.toContain("Venda concluída");
    expect(text.match(/não foi confirmado/g)).toHaveLength(1);
    expect(text).not.toMatch(/Confira no gestor/i);
    expect(text).not.toContain("PIX");
    expect(wrapper.find('img[alt^="QR Code"]').exists()).toBe(false);
    const alert = wrapper.find("[data-sale-result-pix-expired]");
    expect(alert.attributes("role")).toBe("alert");
    const link = alert.find("a");
    expect(link.text()).toContain("Abrir o pedido no Gestor");
    expect(link.attributes("href")).toBe("http://gestor.test/PDV-042");
    expect(text).not.toContain("Nova venda em");
  });

  it("Pix sem pagar com a venda cancelada manda refazer a venda, nunca receber no pedido", async () => {
    const wrapper = await mountSuspended(PosSaleResult, {
      props: props({ result: result({ payment: pixProof(), saleCancelled: true, fiscalState: "not_issued" }), pixStatus: "expired" }),
    });
    const text = wrapper.text();
    expect(text).toContain("O Pix não foi pago e a venda foi cancelada.");
    expect(text).toContain("Nada foi cobrado. Se o cliente ainda quer levar, faça a venda de novo.");
    expect(text).toContain("Venda cancelada");
    expect(text).not.toContain("segue em aberto");
    expect(text).not.toContain("Venda registrada");
    expect(text).not.toContain("NFC-e sai quando");
    expect(wrapper.findAll("button").some((b) => b.text().includes("Cancelar venda"))).toBe(false);
  });

  it("venda cancelada depois de paga não diz que nada foi cobrado", async () => {
    const wrapper = await mountSuspended(PosSaleResult, {
      props: props({
        result: result({ payment: pixProof(), saleCancelled: true, cancelledAfterPayment: true, fiscalState: "not_issued" }),
        pixStatus: "expired",
      }),
    });
    const text = wrapper.text();
    expect(text).toContain("A venda foi cancelada depois de paga.");
    expect(text).toContain("Confira a devolução");
    expect(text).not.toContain("Nada foi cobrado");
  });

  it("Pix sem resposta do servidor manda conferir antes de receber, nunca receber às cegas", async () => {
    const wrapper = await mountSuspended(PosSaleResult, {
      props: props({ result: result({ payment: pixProof(), pixOutcomeUnknown: true }), pixStatus: "expired" }),
    });
    const text = wrapper.text();
    expect(text).toContain("Confira o pedido no Gestor antes de receber");
    expect(text).not.toContain("Receba de outra forma");
  });

  it("Pix aguardando não ganha o aviso de vencido", async () => {
    const wrapper = await mountSuspended(PosSaleResult, {
      props: props({ result: result({ payment: pixProof() }), pixStatus: "polling" }),
    });
    expect(wrapper.find("[data-sale-result-pix-expired]").exists()).toBe(false);
  });

  it("verbos secundários emitem os handlers de sempre", async () => {
    const wrapper = await mountSuspended(PosSaleResult, {
      props: props({ result: result({ fiscalExpected: true, fiscalState: "authorized" }) }),
    });
    const buttons = wrapper.findAll("button");
    await buttons.find((b) => b.text().includes("Via Recibo"))!.trigger("click");
    await buttons.find((b) => b.text().includes("DANFE"))!.trigger("click");
    await buttons.find((b) => b.text().includes("Cancelar venda"))!.trigger("click");
    expect(wrapper.emitted("printReceipt")).toHaveLength(1);
    expect(wrapper.emitted("printDanfe")).toHaveLength(1);
    expect(wrapper.emitted("cancelSale")).toHaveLength(1);
    expect(wrapper.find(`a[href="http://gestor.test/PDV-042"]`).exists()).toBe(false);
  });
});

// A DANFE por EXISTÊNCIA da nota, não por previsão: o botão aparecia por
// `fiscalExpected` e o endpoint respondia 409 até a SEFAZ autorizar — no Pix,
// durante toda a espera.
describe("PosSaleResult — a DANFE obedece ao estado da nota", () => {
  const danfeButton = (w: Awaited<ReturnType<typeof mountSuspended>>) => w.find("[data-danfe-action]");

  it("authorized: 'Imprimir DANFE' vivo, e 'Ver a nota' para quem tem acesso", async () => {
    const wrapper = await mountSuspended(PosSaleResult, {
      props: props({ result: result({ fiscalExpected: true, fiscalState: "authorized" }), danfeScreenUrl: "http://api.test/fiscal/danfe/PDV-042/" }),
    });
    const button = danfeButton(wrapper);
    expect(button.text()).toContain("Imprimir DANFE");
    expect(button.attributes("disabled")).toBeUndefined();
    await button.trigger("click");
    expect(wrapper.emitted("printDanfe")).toHaveLength(1);
    expect(wrapper.text()).toContain("Ver a nota");
  });

  it("queued: botão desabilitado 'NFC-e em emissão…', sem 'Ver a nota'", async () => {
    const wrapper = await mountSuspended(PosSaleResult, {
      props: props({ result: result({ fiscalExpected: true, fiscalState: "queued" }), danfeScreenUrl: "http://api.test/fiscal/danfe/PDV-042/" }),
    });
    const button = danfeButton(wrapper);
    expect(button.text()).toContain("NFC-e em emissão…");
    expect(button.attributes("disabled")).toBeDefined();
    expect(wrapper.text()).not.toContain("Ver a nota");
    // e a promoção (o 409 virou 200) troca o botão sem remontar
    await wrapper.setProps({ result: result({ fiscalExpected: true, fiscalState: "authorized" }) });
    expect(danfeButton(wrapper).text()).toContain("Imprimir DANFE");
    expect(danfeButton(wrapper).attributes("disabled")).toBeUndefined();
  });

  it("awaiting_payment: a frase diz o quando, sem botão", async () => {
    const wrapper = await mountSuspended(PosSaleResult, {
      props: props({ result: result({ fiscalExpected: true, fiscalState: "awaiting_payment" }) }),
    });
    expect(danfeButton(wrapper).exists()).toBe(false);
    expect(wrapper.find("[data-danfe-awaiting]").text()).toContain("NFC-e sai quando o pagamento confirmar");
  });

  it("encomenda paga antes: sem DANFE, a frase diz que a nota sai na retirada", async () => {
    const wrapper = await mountSuspended(PosSaleResult, {
      props: props({ result: result({ fiscalExpected: true, fiscalState: "awaiting_pickup" }) }),
    });
    expect(danfeButton(wrapper).exists()).toBe(false);
    expect(wrapper.find("[data-danfe-awaiting]").text()).toContain("NFC-e sai na retirada");
  });

  it("failed: alerta apontando as Últimas vendas, sem botão", async () => {
    const wrapper = await mountSuspended(PosSaleResult, {
      props: props({ result: result({ fiscalExpected: true, fiscalState: "failed" }) }),
    });
    expect(danfeButton(wrapper).exists()).toBe(false);
    const alert = wrapper.find("[data-fiscal-failed]");
    expect(alert.attributes("role")).toBe("alert");
    expect(alert.text()).toContain("NFC-e não autorizada. Em Últimas vendas, toque em Reprocessar NFC-e.");
  });

  it("not_expected: nada sobre a DANFE, mesmo com URL da nota", async () => {
    const wrapper = await mountSuspended(PosSaleResult, {
      props: props({ result: result({ fiscalExpected: false, fiscalState: "not_expected" }), danfeScreenUrl: "http://api.test/fiscal/danfe/PDV-042/" }),
    });
    expect(danfeButton(wrapper).exists()).toBe(false);
    expect(wrapper.text()).not.toContain("DANFE");
    expect(wrapper.text()).not.toContain("NFC-e");
    expect(wrapper.text()).not.toContain("Ver a nota");
  });
});

// DEV-2026-1499 (#5638): a Via Recibo entregue sem confirmação de papel terminava
// calada. O mesmo tratamento do papel da DANFE (#5639): atenção, o gesto e o Imprimir
// de novo, na linha da tela do pedido, e só ali.
describe("PosSaleResult: a Via Recibo sem confirmação de papel diz o gesto", () => {
  const UNCONFIRMED =
    "Recibo enviado à impressora, sem confirmação de papel. Confira se o papel saiu; se não saiu, toque em Imprimir de novo.";

  it("sem confirmação: atenção, a frase com o gesto e o Imprimir de novo, num lugar só", async () => {
    const wrapper = await mountSuspended(PosSaleResult, { props: props({ receiptPaper: { confirmed: false } }) });
    const line = wrapper.find("[data-receipt-paper]");
    expect(line.exists()).toBe(true);
    expect(line.attributes("data-receipt-paper")).toBe("check");
    expect(line.attributes("role")).toBe("status");
    expect(line.text()).toContain(UNCONFIRMED);
    expect(wrapper.text().split(UNCONFIRMED)).toHaveLength(2);
    const reprint = line.findAll("button").find((button) => button.text() === "Imprimir de novo");
    expect(reprint).toBeDefined();
    await reprint!.trigger("click");
    expect(wrapper.emitted("printReceipt")).toHaveLength(1);
    expect(wrapper.emitted("printDanfe")).toBeUndefined();
  });

  it("papel confirmado: 'Recibo impresso.', sem gesto", async () => {
    const wrapper = await mountSuspended(PosSaleResult, { props: props({ receiptPaper: { confirmed: true } }) });
    const line = wrapper.find("[data-receipt-paper]");
    expect(line.exists()).toBe(true);
    expect(line.attributes("data-receipt-paper")).toBe("ok");
    expect(line.text()).toBe("Recibo impresso.");
    expect(line.find("button").exists()).toBe(false);
  });

  it("recibo e DANFE sem confirmação: cada linha reimprime a sua via", async () => {
    const wrapper = await mountSuspended(PosSaleResult, {
      props: props({ receiptPaper: { confirmed: false }, danfePaper: { kind: "sent", confirmed: false } }),
    });
    const receipt = wrapper.find("[data-receipt-paper]");
    const danfe = wrapper.find("[data-danfe-paper]");
    expect(receipt.exists() && danfe.exists()).toBe(true);
    await danfe.find("button").trigger("click");
    await receipt.find("button").trigger("click");
    expect(wrapper.emitted("printDanfe")).toHaveLength(1);
    expect(wrapper.emitted("printReceipt")).toHaveLength(1);
  });
});
