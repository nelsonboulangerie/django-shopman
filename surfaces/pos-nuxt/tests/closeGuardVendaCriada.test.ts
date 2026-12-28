// #5504: o 409 com `order_created` é resposta do servidor, não "sem resposta". O aviso
// diz o pedido e a frase dele, e só oferece "Conferir agora" quando reenviar muda algo.
import { describe, expect, it } from "vitest";

import { closeGuardNotice, type CloseGuardInput } from "~/presentation/closeGuard";

const base: CloseGuardInput = {
  blocked: true,
  inFlightHere: false,
  pending: false,
  heldElsewhere: false,
  browserFailure: "",
  replayable: true,
  ordersUrl: "https://pedidos.boulangerie/",
};

const contextMissing = {
  orderRef: "PDV-261217-Z38",
  code: "sale_settlement_context_missing",
  message: "Venda PDV-261217-Z38 criada; o registro do pagamento ainda precisa ser conferido.",
  recovery: "Mantenha esta tentativa. Não refaça a venda; confira o pedido e o turno original no gestor.",
};

describe("closeGuard: a venda criada sem o pagamento registrado", () => {
  it("diz o pedido e a frase do servidor, nunca 'ficou sem resposta'", () => {
    const notice = closeGuardNotice({ ...base, committedSale: contextMissing });
    expect(notice?.situation).toBe("order_created");
    expect(notice?.title).toBe("Venda PDV-261217-Z38 criada sem o pagamento registrado");
    expect(notice?.body).toBe(`${contextMissing.message} ${contextMissing.recovery}`);
    expect(notice?.body).not.toContain("sem resposta");
    expect(notice?.orderRef).toBe("PDV-261217-Z38");
  });

  it("a saída é o próprio pedido no Gestor, e não um reenvio que devolve a mesma recusa", () => {
    const notice = closeGuardNotice({ ...base, committedSale: contextMissing });
    expect(notice?.canRecheck).toBe(false);
    expect(notice?.link).toEqual({
      href: "https://pedidos.boulangerie/PDV-261217-Z38",
      label: "Abrir o pedido no Gestor",
    });
    expect(notice?.canRelease).toBe(true);
  });

  it("a venda que o prazo já cancelou diz 'cancelada', nunca 'criada'", () => {
    const notice = closeGuardNotice({
      ...base,
      committedSale: { ...contextMissing, code: "sale_cancelled_uncharged",
        message: "Venda PDV-261217-Z38 cancelada: o Pix não foi pago. Nada foi cobrado.",
        recovery: "Se o cliente ainda quer levar, valide de novo para fazer outra venda." },
    });
    expect(notice?.title).toBe("Venda PDV-261217-Z38 cancelada");
    expect(notice?.body).not.toContain("Não refaça");
    expect(notice?.canRelease).toBe(true);
  });

  it("a cobrança em consulta é a única que se resolve sozinha: ali Conferir agora fica", () => {
    const notice = closeGuardNotice({
      ...base,
      committedSale: { ...contextMissing, code: "sale_payment_outcome_unknown",
        message: "Venda PDV-261217-Z38 criada; o Pix está sendo gerado agora.",
        recovery: "Espere alguns segundos e consulte de novo. Não refaça a venda." },
    });
    expect(notice?.situation).toBe("order_created");
    expect(notice?.canRecheck).toBe(true);
    // Sem o corpo guardado, não há o que reenviar.
    expect(closeGuardNotice({ ...base, replayable: false, committedSale: { ...contextMissing, code: "sale_payment_outcome_unknown" } })
      ?.canRecheck).toBe(false);
  });

  it("sem frase do servidor, a tela diz o que fazer com as próprias palavras", () => {
    const notice = closeGuardNotice({ ...base, committedSale: { ...contextMissing, message: "", recovery: "" } });
    expect(notice?.body).toBe("O pagamento desta venda ainda precisa ser conferido. Não refaça a venda: confira o pedido no Gestor.");
  });

  it("o fato que o navegador não guardou pede para anotar o pedido", () => {
    const notice = closeGuardNotice({ ...base, committedSale: { ...contextMissing, unsaved: true } });
    expect(notice?.body).toBe(`${contextMissing.message} ${contextMissing.recovery} `
      + "Este navegador não guardou este aviso: anote o pedido PDV-261217-Z38 antes de recarregar a página.");
  });

  it("outra aba cobrando continua mandando esperar", () => {
    expect(closeGuardNotice({ ...base, heldElsewhere: true, committedSale: contextMissing })?.situation)
      .toBe("other_tab_charging");
  });
});
