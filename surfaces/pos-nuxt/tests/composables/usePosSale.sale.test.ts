import { mockNuxtImport } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { toast } from "vue-sonner";
import { nextTick } from "vue";

import { makeProjection, makeSale } from "./_posSaleHarness";

const { fetchMock } = vi.hoisted(() => ({ fetchMock: vi.fn() }));
mockNuxtImport("$fetch", () => fetchMock);
afterEach(() => vi.unstubAllGlobals());
vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }));

let storageValues: Map<string, string>;

function stubWorkingStorage() {
  storageValues = new Map<string, string>();
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => storageValues.get(key) ?? null,
    setItem: (key: string, value: string) => storageValues.set(key, value),
    removeItem: (key: string) => storageValues.delete(key),
  });
}
beforeEach(stubWorkingStorage);

// A chave da loja LIGADA: a queda do link no fechamento leva a venda para a fila.
function freeCartProjection() {
  return makeProjection({
    offline_sale_enabled: true,
    checkout: {
      intent_version: 1,
      capabilities: { tab_lifecycle: { requires_open_tab_for_cart: false, requires_tab_before_save: false } },
    } as ReturnType<typeof makeProjection>["checkout"],
  });
}

// Router de action.call por caminho: review devolve um review; close devolve ok.
function saleRouter(closePayment: Record<string, unknown> | null = null) {
  return vi.fn().mockImplementation(async (path: string) => {
    if (String(path).includes("/sale/review/")) {
      return { review: { total_q: 1000, total_display: "R$ 10,00", subtotal_q: 1000 } };
    }
    if (String(path).includes("/sale/close/")) {
      return { ok: true, order_ref: "PED-1", payment: closePayment };
    }
    return {};
  });
}

function closeBodiesOf(actionCall: ReturnType<typeof vi.fn>) {
  return actionCall.mock.calls
    .filter((call) => String(call[0]).includes("/sale/close/"))
    .map((call) => (call[1] as { body: Record<string, unknown> }).body);
}

/** Carrinho pronto para checkout (2 pães = R$ 10,00, sem comanda). */
function saleReadyForCheckout(actionCall: ReturnType<typeof vi.fn>) {
  const h = makeSale({ projection: freeCartProjection(), actionCall });
  const pao = h.handles.posValue.value!.products[0]!;
  h.sale.addProduct(pao);
  h.sale.addProduct(pao);
  return h;
}

describe("usePosSale — submitSale (fluxo em etapas)", () => {
  beforeEach(() => {
    vi.mocked(toast.error).mockClear();
    vi.mocked(toast.warning).mockClear();
  });

  it("guarda de reentrância: não dispara nada enquanto busy", async () => {
    const actionCall = saleRouter();
    const h = saleReadyForCheckout(actionCall);
    h.sale.busy.value = true;
    await h.sale.submitSale();
    expect(actionCall).not.toHaveBeenCalled();
    h.handles.dispose();
  });

  it("primeiro clique prepara (review + checkoutMode), não fecha", async () => {
    const actionCall = saleRouter();
    const h = saleReadyForCheckout(actionCall);

    await h.sale.submitSale();

    expect(h.sale.checkoutMode.value).toBe(true);
    expect(h.sale.review.value?.total_q).toBe(1000);
    const closeCalls = actionCall.mock.calls.filter((c) => String(c[0]).includes("/sale/close/"));
    expect(closeCalls).toHaveLength(0);
    h.handles.dispose();
  });

  it("segundo clique fecha a venda, congela o recibo e limpa o carrinho", async () => {
    const actionCall = saleRouter(null);
    const h = saleReadyForCheckout(actionCall);

    await h.sale.submitSale(); // prepara
    await h.sale.submitSale(); // fecha

    expect(h.sale.result.value?.orderRef).toBe("PED-1");
    // Recibo congelado ANTES do reset: 1 linha (pão), total do review.
    expect(h.sale.result.value?.receipt.items).toHaveLength(1);
    expect(h.sale.result.value?.receipt.items[0]).toMatchObject({ qty: 2, list_price_q: 500, charged_price_q: 500 });
    expect(h.sale.result.value?.receipt.totalDisplay).toBe("R$ 10,00");
    // Carrinho zerado após finalizar.
    expect(h.sale.cart.items).toHaveLength(0);
    expect(h.handles.refresh).toHaveBeenCalled();
    h.handles.dispose();
  });

  it("review obsoleto (stale) volta a revisar em vez de fechar", async () => {
    const actionCall = saleRouter(null);
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale(); // checkoutMode + review
    h.sale.review.value = null; // simula dado de venda mudado → review invalidado

    await h.sale.submitSale();

    const closeCalls = actionCall.mock.calls.filter((c) => String(c[0]).includes("/sale/close/"));
    expect(closeCalls).toHaveLength(0); // re-revisou, não fechou
    h.handles.dispose();
  });

  it("falha no fechamento acende toast e preserva o carrinho", async () => {
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) return { review: { total_q: 1000, total_display: "R$ 10,00" } };
      if (String(path).includes("/sale/close/")) throw { data: { detail: "Caixa fechado" } };
      return {};
    });
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale(); // prepara
    await h.sale.submitSale(); // tenta fechar → erro

    expect(h.sale.result.value).toBeNull();
    expect(h.sale.busy.value).toBe(false);
    expect(vi.mocked(toast.error)).toHaveBeenCalledWith("Caixa fechado");
    expect(h.sale.cart.items).toHaveLength(1); // 1 linha (pão x2) — nada perdido
    expect(h.sale.cart.items[0]!.qty).toBe(2);
    h.handles.dispose();
  });

  it("pedido criado com liquidação incompleta conserva a intenção e mostra recuperação", async () => {
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) return { review: { total_q: 1000, total_display: "R$ 10,00" } };
      if (String(path).includes("/sale/close/")) throw { status: 409, data: {
        detail: "Venda PED-42 criada; pagamento em consulta.",
        error: { code: "sale_payment_outcome_unknown", order_created: true, order_ref: "PED-42",
          message: "Venda PED-42 criada; pagamento em consulta.", recovery: "Não crie outra cobrança.", focus: "payment" },
      } };
      return {};
    });
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale();
    const originalKey = h.sale.cart.clientRequestId;
    await h.sale.submitSale();
    const message = vi.mocked(toast.error).mock.calls.at(-1)?.[0];
    expect(message).toContain("PED-42");
    expect(message).toContain("Não crie outra cobrança");
    expect(message).not.toContain("não foi fechado");
    expect(originalKey).toBeTruthy();
    expect(h.sale.cart.clientRequestId).toBe(originalKey);
    expect(h.sale.cart.items).toHaveLength(1);
    expect(h.sale.result.value).toBeNull();
    await h.sale.submitSale(); // nova tentativa sem reconciliação não atravessa
    const attempts = actionCall.mock.calls.filter((call) => String(call[0]).includes("/sale/close/"));
    expect(attempts).toHaveLength(1);
    expect(h.sale.closeOutcomeUncertain.value).toBe(true);
    expect(await h.sale.acknowledgeUncertainClose()).toBe(true);
    await h.sale.submitSale();
    const reconciledAttempts = actionCall.mock.calls.filter((call) => String(call[0]).includes("/sale/close/"));
    expect(reconciledAttempts).toHaveLength(2);
    expect(reconciledAttempts[1]![1].body.client_request_id).toBe(reconciledAttempts[0]![1].body.client_request_id);
    h.handles.dispose();
  });

  it("resposta perdida de venda que espera (dinheiro): vai para a fila com a MESMA chave, sem travar", async () => {
    // O wi-fi está de pé (`navigator.onLine` verdadeiro) e o link caiu: o
    // navegador não sabe, e o PDV só descobre pela falta de resposta.
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) return { review: { total_q: 1000, total_display: "R$ 10,00" } };
      if (String(path).includes("/sale/close/")) throw new Error("network disconnected");
      return {};
    });
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale();
    const key = h.sale.cart.clientRequestId;
    await h.sale.submitSale();

    expect(globalThis.navigator.onLine).toBe(true);
    // Sem trava de resultado incerto: a dúvida passou para a fila.
    expect(h.sale.closeOutcomeUncertain.value).toBe(false);
    expect(storageValues.has("shopman:pos:close-outcome-uncertain")).toBe(false);
    expect(h.sale.result.value?.offline?.id).toBe(key);
    expect(h.sale.cart.items).toHaveLength(0);
    // E a PRÓXIMA venda já nasce sem conexão: não espera outro prazo esgotar.
    const pao = h.handles.posValue.value!.products[0]!;
    h.sale.dismissResult();
    h.sale.addProduct(pao);
    await h.sale.submitSale();
    expect(h.sale.review.value?.offline?.prices_at).toBeTruthy();
    expect(actionCall.mock.calls.filter((call) => String(call[0]).includes("/sale/")).length).toBe(2);
    h.handles.dispose();
  });

  it("o BFF sem o Django (502 upstream_unreachable) conta como link caído", async () => {
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) return { review: { total_q: 1000, total_display: "R$ 10,00" } };
      if (String(path).includes("/sale/close/")) throw {
        status: 502,
        data: { detail: "O servidor não respondeu.", error: { code: "upstream_unreachable" } },
      };
      return {};
    });
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale();
    await h.sale.submitSale();
    expect(h.sale.closeOutcomeUncertain.value).toBe(false);
    expect(h.sale.result.value?.offline).toBeTruthy();
    h.handles.dispose();
  });

  it("resposta perdida de venda que NÃO espera (Pix): trava, e Conferir agora reenvia o MESMO corpo e resolve", async () => {
    let answer: "lost" | "ok" = "lost";
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) return { review: { total_q: 1000, total_display: "R$ 10,00" } };
      if (String(path).includes("/sale/close/")) {
        if (answer === "lost") throw new Error("network disconnected");
        return { ok: true, order_ref: "PED-77", payment: null };
      }
      return {};
    });
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale();
    h.sale.addTender("pix");
    await h.sale.submitSale();

    expect(h.sale.closeOutcomeUncertain.value).toBe(true);
    expect(h.sale.closeGuardNotice.value?.canRecheck).toBe(true);
    expect(h.sale.closeGuardNotice.value?.body).toContain("Conferir agora");
    const [first] = closeBodiesOf(actionCall);

    answer = "ok";
    await expect(h.sale.recheckUncertainClose()).resolves.toBe("resolved");

    const bodies = closeBodiesOf(actionCall);
    expect(bodies).toHaveLength(2);
    expect(bodies[1]).toEqual(first);
    expect(bodies[1]!.client_request_id).toBe(first!.client_request_id);
    expect(h.sale.closeOutcomeUncertain.value).toBe(false);
    expect(storageValues.has("shopman:pos:close-outcome-uncertain")).toBe(false);
    expect(h.sale.result.value?.orderRef).toBe("PED-77");
    h.handles.dispose();
  });

  it("Conferir agora sobrevive a recarregar: o corpo guardado com a trava é o que vai", async () => {
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) return { review: { total_q: 1000, total_display: "R$ 10,00" } };
      if (String(path).includes("/sale/close/")) throw { status: 500, data: { detail: "Erro interno." } };
      return {};
    });
    const first = saleReadyForCheckout(actionCall);
    await first.sale.submitSale();
    await first.sale.submitSale();
    expect(first.sale.closeOutcomeUncertain.value).toBe(true);
    const [sent] = closeBodiesOf(actionCall);
    first.handles.dispose();

    const replay = vi.fn().mockResolvedValue({ ok: true, order_ref: "PED-88" });
    const afterReload = makeSale({ projection: freeCartProjection(), actionCall: replay });
    await afterReload.sale.restoreUncertainClose();
    expect(afterReload.sale.closeGuardNotice.value?.canRecheck).toBe(true);

    await expect(afterReload.sale.recheckUncertainClose()).resolves.toBe("resolved");
    expect(replay).toHaveBeenCalledTimes(1);
    expect((replay.mock.calls[0]![1] as { body: Record<string, unknown> }).body).toEqual(sent);
    expect(vi.mocked(toast.success)).toHaveBeenCalledWith("Venda confirmada: pedido PED-88.");
    expect(afterReload.sale.closeOutcomeUncertain.value).toBe(false);
    afterReload.handles.dispose();
  });

  it("Conferir agora sem resposta mantém a trava e não cobra de novo", async () => {
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) return { review: { total_q: 1000, total_display: "R$ 10,00" } };
      if (String(path).includes("/sale/close/")) throw { status: 500, data: { detail: "Erro interno." } };
      return {};
    });
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale();
    await h.sale.submitSale();
    actionCall.mockRejectedValueOnce(new Error("network disconnected"));

    await expect(h.sale.recheckUncertainClose()).resolves.toBe("unknown");
    expect(h.sale.closeOutcomeUncertain.value).toBe(true);
    expect(storageValues.has("shopman:pos:close-outcome-uncertain")).toBe(true);
    expect(h.sale.result.value).toBeNull();
    h.handles.dispose();
  });

  it("Conferir agora: nem um 4xx no reenvio solta a trava (a primeira pode ter fechado)", async () => {
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) return { review: { total_q: 1000, total_display: "R$ 10,00" } };
      if (String(path).includes("/sale/close/")) throw { status: 502, data: null };
      return {};
    });
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale();
    h.sale.addTender("pix");
    await h.sale.submitSale();
    expect(h.sale.closeOutcomeUncertain.value).toBe(true);
    actionCall.mockRejectedValueOnce({ status: 409, data: { detail: "O total mudou." } });

    await expect(h.sale.recheckUncertainClose()).resolves.toBe("unknown");
    expect(h.sale.closeOutcomeUncertain.value).toBe(true);
    h.handles.dispose();
  });

  it.each([{ ok: true }, null, undefined])("resposta 200 incompleta (%s) alerta e bloqueia repetição do fechamento", async (incompleteResponse) => {
    const actionCall = saleRouter();
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale(); // prepara e fixa a intenção idempotente
    const requestId = h.sale.cart.clientRequestId;
    actionCall.mockResolvedValueOnce(incompleteResponse); // contrato incompleto: faltou a prova ok + order_ref

    await h.sale.submitSale();
    await h.sale.submitSale(); // novo toque/Enter não atravessa a trava local

    const closeCalls = actionCall.mock.calls.filter((call) => String(call[0]).includes("/sale/close/"));
    expect(closeCalls).toHaveLength(1);
    expect(h.sale.cart.clientRequestId).toBe(requestId);
    expect(h.sale.cart.items[0]!.qty).toBe(2);
    expect(h.sale.result.value).toBeNull();
    expect(vi.mocked(toast.error)).toHaveBeenLastCalledWith(
      "Não foi possível confirmar o resultado desta venda. Confira o pedido e o pagamento antes de qualquer nova cobrança. Não repita esta venda.",
    );
    await h.sale.acknowledgeUncertainClose();
    await h.sale.submitSale();
    const retriedCloseCalls = actionCall.mock.calls.filter((call) => String(call[0]).includes("/sale/close/"));
    expect(retriedCloseCalls).toHaveLength(2);
    expect(retriedCloseCalls[1]![1].body.client_request_id).toBe(requestId);
    h.handles.dispose();
  });

  it("mantém a trava após recarregar e só a conferência explícita libera outra tentativa", async () => {
    const values = new Map<string, string>();
    vi.stubGlobal("localStorage", {
      getItem: (key: string) => values.get(key) ?? null,
      setItem: (key: string, value: string) => values.set(key, value),
      removeItem: (key: string) => values.delete(key),
    });

    const firstAction = saleRouter();
    const first = saleReadyForCheckout(firstAction);
    await first.sale.submitSale();
    firstAction.mockResolvedValueOnce(null);
    await first.sale.submitSale();
    expect(first.sale.closeOutcomeUncertain.value).toBe(true);
    expect(values.size).toBe(1);
    first.handles.dispose();

    const afterReloadAction = saleRouter();
    const afterReload = saleReadyForCheckout(afterReloadAction);
    afterReload.sale.restoreUncertainClose();
    expect(afterReload.sale.closeOutcomeUncertain.value).toBe(true);
    await afterReload.sale.submitSale();
    expect(afterReloadAction).not.toHaveBeenCalled();

    await afterReload.sale.acknowledgeUncertainClose();
    expect(afterReload.sale.closeOutcomeUncertain.value).toBe(false);
    expect(values.size).toBe(0);
    await afterReload.sale.submitSale();
    await afterReload.sale.submitSale();
    const closeCalls = afterReloadAction.mock.calls.filter((call) => String(call[0]).includes("/sale/close/"));
    expect(closeCalls).toHaveLength(1);
    afterReload.handles.dispose();
  });

  it("grava e verifica o PENDING antes do POST e o remove após resposta confirmada", async () => {
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) {
        return { review: { total_q: 1000, total_display: "R$ 10,00", subtotal_q: 1000 } };
      }
      if (String(path).includes("/sale/close/")) {
        expect(JSON.parse([...storageValues.values()][0]!)).toMatchObject({
          client_request_id: expect.any(String),
          owner_id: expect.any(String),
          state: "pending",
        });
        return { ok: true, order_ref: "PED-GUARD", payment: null };
      }
      return {};
    });
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale();
    await h.sale.submitSale();

    expect(h.sale.result.value?.orderRef).toBe("PED-GUARD");
    expect(storageValues.size).toBe(0);
    expect(h.sale.closeOutcomeUncertain.value).toBe(false);
    h.handles.dispose();
  });

  it("venda comum não acende o aviso de trava enquanto espera o servidor", async () => {
    // O defeito relatado: a faixa "Cobrança em processamento ou interrompida"
    // aparecia em TODA venda, durante o POST do fechamento — o marcador
    // "pending" é gravado antes da chamada e a tela o lia como alarme.
    const noticesDuringClose: unknown[] = [];
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) {
        return { review: { total_q: 1000, total_display: "R$ 10,00", subtotal_q: 1000 } };
      }
      if (String(path).includes("/sale/close/")) {
        expect(storageValues.size).toBe(1); // a proteção continua gravada
        noticesDuringClose.push(h.sale.closeGuardNotice.value);
        return { ok: true, order_ref: "PED-OK", payment: null };
      }
      return {};
    });
    // `h` é lido só quando o close roda, depois desta linha.
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale();
    await h.sale.submitSale();

    expect(noticesDuringClose).toEqual([null]);
    expect(h.sale.closeGuardNotice.value).toBeNull();
    expect(h.sale.result.value?.orderRef).toBe("PED-OK");
    h.handles.dispose();
  });

  it("recusa 4xx comum também não deixa aviso de trava", async () => {
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) return { review: { total_q: 1000, total_display: "R$ 10,00" } };
      if (String(path).includes("/sale/close/")) {
        throw { status: 400, data: { detail: "Estoque insuficiente." } };
      }
      return {};
    });
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale();
    await h.sale.submitSale();
    expect(h.sale.closeGuardNotice.value).toBeNull();
    expect(storageValues.size).toBe(0);
    h.handles.dispose();
  });

  it("marcador 'pending' sem ninguém segurando a trava vira 'venda interrompida', com liberação", async () => {
    storageValues.set("shopman:pos:close-outcome-uncertain", JSON.stringify({
      client_request_id: "req-caida", owner_id: "aba-que-fechou", state: "pending", recorded_at: "2026-09-21T10:00:00Z",
    }));
    const h = saleReadyForCheckout(saleRouter());
    await h.sale.restoreUncertainClose();
    expect(h.sale.closeGuardNotice.value).toMatchObject({
      situation: "interrupted",
      title: "A última venda foi interrompida antes da resposta",
      canRelease: true,
    });
    h.handles.dispose();
  });

  it("outra aba cobrando agora: o aviso manda esperar e não oferece liberar", async () => {
    let resolveFirstClose!: (value: unknown) => void;
    const firstAction = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) return { review: { total_q: 1000, total_display: "R$ 10,00" } };
      if (String(path).includes("/sale/close/")) return new Promise((resolve) => { resolveFirstClose = resolve; });
      return {};
    });
    const first = saleReadyForCheckout(firstAction);
    const second = saleReadyForCheckout(saleRouter());
    await first.sale.submitSale();
    const firstClose = first.sale.submitSale();
    await vi.waitFor(() => expect(resolveFirstClose).toBeTypeOf("function"));

    // A segunda aba recebe o evento `storage` e relê a trava.
    await second.sale.restoreUncertainClose();
    expect(first.sale.closeGuardNotice.value).toBeNull();
    expect(second.sale.closeGuardNotice.value).toMatchObject({
      situation: "other_tab_charging",
      canRelease: false,
    });

    resolveFirstClose({ ok: true, order_ref: "PED-ABA-1", payment: null });
    await firstClose;
    await second.sale.restoreUncertainClose();
    expect(second.sale.closeGuardNotice.value).toBeNull();
    first.handles.dispose();
    second.handles.dispose();
  });

  it("não inicia cobrança quando não consegue persistir e verificar a trava", async () => {
    vi.stubGlobal("localStorage", {
      getItem: () => null,
      setItem: () => { throw new DOMException("blocked", "SecurityError"); },
      removeItem: () => undefined,
    });
    const actionCall = saleRouter();
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale();
    await h.sale.submitSale();
    await h.sale.submitSale();

    const closeCalls = actionCall.mock.calls.filter((call) => String(call[0]).includes("/sale/close/"));
    expect(closeCalls).toHaveLength(0);
    expect(h.sale.closeOutcomeUncertain.value).toBe(true);
    expect(vi.mocked(toast.error).mock.calls.some(([message]) => String(message).includes("Nenhuma cobrança foi iniciada"))).toBe(true);
    h.handles.dispose();
  });

  it("não inicia cobrança quando setItem não conserva o marcador", async () => {
    vi.stubGlobal("localStorage", {
      getItem: () => null,
      setItem: () => undefined,
      removeItem: () => undefined,
    });
    const actionCall = saleRouter();
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale();
    await h.sale.submitSale();

    const closeCalls = actionCall.mock.calls.filter((call) => String(call[0]).includes("/sale/close/"));
    expect(closeCalls).toHaveLength(0);
    expect(h.sale.closeOutcomeUncertain.value).toBe(true);
    h.handles.dispose();
  });

  it("não inicia cobrança sem coordenação segura entre abas", async () => {
    const actionCall = saleRouter();
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale();
    vi.stubGlobal("navigator", {});
    await h.sale.submitSale();

    const closeCalls = actionCall.mock.calls.filter((call) => String(call[0]).includes("/sale/close/"));
    expect(closeCalls).toHaveLength(0);
    expect(h.sale.closeOutcomeUncertain.value).toBe(true);
    expect(vi.mocked(toast.error)).toHaveBeenLastCalledWith(expect.stringContaining("coordenação segura entre abas"));
    h.handles.dispose();
  });

  it("falha fechado quando a leitura do storage lança durante o restore", async () => {
    vi.stubGlobal("localStorage", {
      getItem: () => { throw new DOMException("blocked", "SecurityError"); },
      setItem: () => undefined,
      removeItem: () => undefined,
    });
    const actionCall = saleRouter();
    const h = saleReadyForCheckout(actionCall);
    h.sale.restoreUncertainClose();
    await nextTick();
    await h.sale.submitSale();

    expect(h.sale.closeOutcomeUncertain.value).toBe(true);
    expect(actionCall).not.toHaveBeenCalled();
    expect(vi.mocked(toast.error).mock.calls.some(([message]) => String(message).includes("proteção contra cobrança duplicada"))).toBe(true);
    h.handles.dispose();
  });

  it("não libera a estação se a confirmação não conseguir remover o marcador", async () => {
    const actionCall = saleRouter();
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale();
    actionCall.mockResolvedValueOnce(null);
    await h.sale.submitSale();
    expect(storageValues.size).toBe(1);

    vi.stubGlobal("localStorage", {
      getItem: (key: string) => storageValues.get(key) ?? null,
      setItem: (key: string, value: string) => storageValues.set(key, value),
      removeItem: () => { throw new DOMException("blocked", "SecurityError"); },
    });
    expect(await h.sale.acknowledgeUncertainClose()).toBe(false);
    await h.sale.submitSale();

    const closeCalls = actionCall.mock.calls.filter((call) => String(call[0]).includes("/sale/close/"));
    expect(closeCalls).toHaveLength(1);
    expect(storageValues.size).toBe(1);
    expect(h.sale.closeOutcomeUncertain.value).toBe(true);
    h.handles.dispose();
  });

  it("preserva o bloqueio para o próximo reload se a limpeza pós-sucesso falhar", async () => {
    vi.stubGlobal("localStorage", {
      getItem: (key: string) => storageValues.get(key) ?? null,
      setItem: (key: string, value: string) => storageValues.set(key, value),
      removeItem: () => { throw new DOMException("blocked", "SecurityError"); },
    });
    const firstAction = saleRouter();
    const first = saleReadyForCheckout(firstAction);
    await first.sale.submitSale();
    await first.sale.submitSale();
    expect(first.sale.result.value?.orderRef).toBe("PED-1");
    expect(storageValues.size).toBe(1);
    first.handles.dispose();

    const afterReloadAction = saleRouter();
    const afterReload = saleReadyForCheckout(afterReloadAction);
    afterReload.sale.restoreUncertainClose();
    await afterReload.sale.submitSale();
    expect(afterReload.sale.closeOutcomeUncertain.value).toBe(true);
    expect(afterReloadAction).not.toHaveBeenCalled();
    afterReload.handles.dispose();
  });

  it("uma resposta não remove marcador que pertença a outro owner", async () => {
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) return { review: { total_q: 1000, total_display: "R$ 10,00" } };
      if (String(path).includes("/sale/close/")) {
        const [key, encoded] = [...storageValues.entries()][0]!;
        const marker = JSON.parse(encoded);
        storageValues.set(key, JSON.stringify({ ...marker, owner_id: "other-owner" }));
        return { ok: true, order_ref: "PED-OWNER", payment: null };
      }
      return {};
    });
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale();
    await h.sale.submitSale();

    expect(h.sale.result.value?.orderRef).toBe("PED-OWNER");
    expect(JSON.parse([...storageValues.values()][0]!).owner_id).toBe("other-owner");
    h.handles.dispose();
  });

  it("mantém a trava para outcome_unknown mesmo se o servidor omitir order_created", async () => {
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) return { review: { total_q: 1000, total_display: "R$ 10,00" } };
      if (String(path).includes("/sale/close/")) throw {
        status: 409,
        data: { error: { code: "sale_payment_outcome_unknown", message: "Pagamento em consulta." } },
      };
      return {};
    });
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale();
    await h.sale.submitSale();
    await h.sale.submitSale();

    const closeCalls = actionCall.mock.calls.filter((call) => String(call[0]).includes("/sale/close/"));
    expect(closeCalls).toHaveLength(1);
    expect(h.sale.closeOutcomeUncertain.value).toBe(true);
    h.handles.dispose();
  });

  it.each([0, 500, 503])("retém PENDING em status %s mesmo com error.code", async (status) => {
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) return { review: { total_q: 1000, total_display: "R$ 10,00" } };
      if (String(path).includes("/sale/close/")) throw {
        status,
        data: { error: { code: "customer_conflict", message: "Envelope parcial." } },
      };
      return {};
    });
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale();
    await h.sale.submitSale();
    await h.sale.submitSale();

    const closeCalls = actionCall.mock.calls.filter((call) => String(call[0]).includes("/sale/close/"));
    expect(closeCalls).toHaveLength(1);
    expect(h.sale.closeOutcomeUncertain.value).toBe(true);
    expect(storageValues.size).toBe(1);
    h.handles.dispose();
  });

  it("limpa automaticamente só uma rejeição 4xx sem outcome incerto", async () => {
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) return { review: { total_q: 1000, total_display: "R$ 10,00" } };
      if (String(path).includes("/sale/close/")) throw {
        status: 422,
        data: { error: { code: "customer_required_for_scheduled", message: "Identifique o cliente." } },
      };
      return {};
    });
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale();
    await h.sale.submitSale();

    expect(h.sale.closeOutcomeUncertain.value).toBe(false);
    expect(storageValues.size).toBe(0);
    h.handles.dispose();
  });

  it("bloqueia uma segunda aba enquanto a primeira ainda fecha a venda", async () => {
    let resolveFirstClose!: (value: unknown) => void;
    const firstAction = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) return { review: { total_q: 1000, total_display: "R$ 10,00" } };
      if (String(path).includes("/sale/close/")) return new Promise((resolve) => { resolveFirstClose = resolve; });
      return {};
    });
    const secondAction = saleRouter();
    const first = saleReadyForCheckout(firstAction);
    const second = saleReadyForCheckout(secondAction);
    await first.sale.submitSale();
    await second.sale.submitSale();

    const firstClose = first.sale.submitSale();
    await second.sale.submitSale();
    const secondCloseCalls = secondAction.mock.calls.filter((call) => String(call[0]).includes("/sale/close/"));
    expect(secondCloseCalls).toHaveLength(0);
    expect(second.sale.closeOutcomeUncertain.value).toBe(true);
    expect(JSON.parse([...storageValues.values()][0]!).state).toBe("pending");
    expect(await second.sale.acknowledgeUncertainClose()).toBe(false);
    expect(storageValues.size).toBe(1);

    resolveFirstClose(null);
    await firstClose;
    expect(first.sale.result.value).toBeNull();
    expect(JSON.parse([...storageValues.values()][0]!).state).toBe("uncertain");
    expect(await second.sale.acknowledgeUncertainClose()).toBe(true);
    expect(storageValues.size).toBe(0);
    first.handles.dispose();
    second.handles.dispose();
  });

  it("falha de refresh depois do close preserva pedido e recibo e impede nova venda", async () => {
    const actionCall = saleRouter();
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale();
    h.handles.refresh.mockRejectedValueOnce(new Error("projection unavailable"));

    await h.sale.submitSale();
    await h.sale.submitSale(); // carrinho resetado: não há segundo close

    const closeCalls = actionCall.mock.calls.filter((call) => String(call[0]).includes("/sale/close/"));
    expect(closeCalls).toHaveLength(1);
    expect(h.sale.result.value?.orderRef).toBe("PED-1");
    expect(h.sale.result.value?.receipt.items[0]).toMatchObject({ qty: 2, list_price_q: 500, charged_price_q: 500 });
    expect(h.sale.cart.items).toHaveLength(0);
    expect(vi.mocked(toast.error)).not.toHaveBeenCalled();
    expect(vi.mocked(toast.warning)).toHaveBeenCalledWith(
      "Pedido PED-1 registrado. A atualização do balcão falhou; os dados podem estar desatualizados. Não repita esta venda.",
    );
    h.handles.dispose();
  });

  it("recusa com focus=customer (agendado sem cliente) pede a identificação na tela", async () => {
    // O servidor recusou com o erro tipado `customer_required_for_scheduled`:
    // além do toast com a recovery, o nonce sobe — é ele que faz a página abrir
    // o modal de Cliente. Motivo sem caminho de um toque é beco sem saída.
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) return { review: { total_q: 1000, total_display: "R$ 10,00" } };
      if (String(path).includes("/sale/close/")) {
        throw {
          data: {
            detail: "Pedido agendado precisa de um cliente identificado.",
            error: {
              code: "customer_required_for_scheduled",
              message: "Pedido agendado precisa de um cliente identificado.",
              field: "customer_phone",
              focus: "customer",
              recovery: "Identifique o cliente para agendar: é o contato se algo mudar até a data.",
            },
          },
        };
      }
      return {};
    });
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale(); // prepara
    expect(h.sale.customerFocusNonce.value).toBe(0);
    await h.sale.submitSale(); // tenta fechar → recusa tipada

    expect(h.sale.customerFocusNonce.value).toBe(1);
    expect(vi.mocked(toast.error)).toHaveBeenCalledWith(
      "Identifique o cliente para agendar: é o contato se algo mudar até a data.",
    );
    expect(h.sale.result.value).toBeNull();
    expect(h.sale.cart.items).toHaveLength(1); // carrinho preservado
    h.handles.dispose();
  });

  it("venda fechada aponta 'Abrir o pedido no Gestor' para o orders app (não o Django admin)", async () => {
    const actionCall = saleRouter(null);
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale(); // prepara
    await h.sale.submitSale(); // fecha
    expect(h.sale.result.value?.nextUrl).toBe("http://127.0.0.1:3004/PED-1");
    h.handles.dispose();
  });

  it("congela o troco no result — o resetCart apagaria o troco computado", async () => {
    const actionCall = saleRouter(null);
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale(); // prepara (review R$ 10,00)
    h.sale.tenderAdd(2000); // cliente entregou R$ 20,00 em dinheiro
    expect(h.sale.paymentChangeQ.value).toBe(1000);

    await h.sale.submitSale(); // fecha

    expect(h.sale.result.value?.changeQ).toBe(1000); // congelado no commit
    expect(h.sale.paymentChangeQ.value).toBe(0); // o cart já resetou por baixo
    h.handles.dispose();
  });

  it("venda exata não inventa troco no result", async () => {
    const actionCall = saleRouter(null);
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale();
    h.sale.tenderAdd(1000); // exato
    await h.sale.submitSale();
    expect(h.sale.result.value?.changeQ).toBe(0);
    h.handles.dispose();
  });
});

describe("usePosSale — checkout otimista (sem flash)", () => {
  beforeEach(() => {
    vi.mocked(toast.error).mockClear();
  });

  it("o shell de pagamento abre ANTES da review resolver", async () => {
    let resolveReview!: (value: unknown) => void;
    const actionCall = vi.fn().mockImplementation((path: string) => {
      if (String(path).includes("/sale/review/")) {
        return new Promise((resolve) => { resolveReview = resolve; });
      }
      return Promise.resolve({});
    });
    const h = saleReadyForCheckout(actionCall);

    const pending = h.sale.submitSale();
    expect(h.sale.checkoutMode.value).toBe(true); // shell já aberto, review por baixo
    expect(h.sale.review.value).toBeNull();

    resolveReview({ review: { total_q: 1000, total_display: "R$ 10,00" } });
    await pending;
    expect(h.sale.review.value?.total_q).toBe(1000);
    h.handles.dispose();
  });

  it("falha na review devolve o operador à venda (sem shell órfão)", async () => {
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) throw { data: { detail: "Sem preço" } };
      return {};
    });
    const h = saleReadyForCheckout(actionCall);

    await h.sale.submitSale();

    expect(h.sale.checkoutMode.value).toBe(false);
    // A causa do SERVIDOR sobrevive — ela é o que explica a recusa — e a saída
    // vem junto, porque `httpErrorMessage` troca o fallback pelo `detail` e
    // engoliria um gesto escrito lá dentro. Ver `tests/falhaComSaida.test.ts`.
    const aviso = String(vi.mocked(toast.error).mock.calls[0]?.[0] ?? "");
    expect(aviso).toContain("Sem preço");
    expect(aviso).toContain("Tente de novo.");
    h.handles.dispose();
  });

  it("entrada de pagamento digitada enquanto o total chega não é perdida", async () => {
    let resolveSave!: (value: unknown) => void;
    const actionCall = vi.fn().mockImplementation((path: string) => {
      const p = String(path);
      if (p.includes("/tabs/save/")) return new Promise((resolve) => { resolveSave = resolve; });
      if (p.includes("/sale/review/")) return Promise.resolve({ review: { total_q: 1000, total_display: "R$ 10,00" } });
      return Promise.resolve({});
    });
    const h = makeSale({ projection: freeCartProjection(), actionCall });
    Object.assign(h.sale.cart, { tabRef: "M1", tabDisplay: "M1", tabSessionKey: "sess-1" });
    const pao = h.handles.posValue.value!.products[0]!;
    h.sale.addProduct(pao);

    const pending = h.sale.submitSale(); // shell aberto, total a caminho
    expect(h.sale.checkoutMode.value).toBe(true);
    await vi.waitFor(() => {
      if (!resolveSave) throw new Error("salvar ainda não chamado");
    });
    // Operador já lança dinheiro + valor enquanto o total não chega.
    h.sale.cart.paymentMethod = "cash";
    h.sale.cart.paymentTenders.push({ method: "cash", amount_q: 2000 });
    h.sale.cart.tenderedAmountInput = "20,00";

    resolveSave({ revision: "r2", review: { total_q: 1000, total_display: "R$ 10,00" } });
    await pending;

    expect(h.sale.cart.paymentTenders).toHaveLength(1); // entrada preservada
    expect(h.sale.cart.tenderedAmountInput).toBe("20,00");
    expect(h.sale.cart.paymentMethod).toBe("cash");
    expect(h.sale.review.value?.total_q).toBe(1000);
    h.handles.dispose();
  });

  it("com comanda aberta, o total chega numa ida só: salvar com a revisão junto", async () => {
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      const p = String(path);
      if (p.includes("/tabs/save/")) return { revision: "r2", review: { total_q: 1000, total_display: "R$ 10,00" } };
      return {};
    });
    const h = makeSale({ projection: freeCartProjection(), actionCall });
    Object.assign(h.sale.cart, { tabRef: "M1", tabDisplay: "M1", tabSessionKey: "sess-1" });
    const pao = h.handles.posValue.value!.products[0]!;
    h.sale.addProduct(pao);
    const refreshesBefore = vi.mocked(h.handles.refresh).mock.calls.length;

    await h.sale.submitSale(); // prepara o Pagamento

    expect(h.sale.checkoutMode.value).toBe(true);
    expect(h.sale.review.value?.total_q).toBe(1000);
    // A trava de desempenho: o total não espera reabrir a comanda, nem reler a
    // projeção do terminal, nem uma segunda ida para revisar.
    const paths = actionCall.mock.calls.map((call) => String(call[0]));
    expect(paths).toEqual([expect.stringMatching(/\/tabs\/save\/\?review=1$/)]);
    expect(vi.mocked(h.handles.refresh).mock.calls.length).toBe(refreshesBefore);
    h.handles.dispose();
  });

  it("se a revisão não vem junto do salvar, o Pagamento revisa pelo caminho de sempre", async () => {
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      const p = String(path);
      if (p.includes("/tabs/save/")) return { revision: "r2", review_error: { status: 409, detail: "Abra o caixa." } };
      if (p.includes("/sale/review/")) return { review: { total_q: 1000, total_display: "R$ 10,00" } };
      return {};
    });
    const h = makeSale({ projection: freeCartProjection(), actionCall });
    Object.assign(h.sale.cart, { tabRef: "M1", tabDisplay: "M1", tabSessionKey: "sess-1" });
    h.sale.addProduct(h.handles.posValue.value!.products[0]!);

    await h.sale.submitSale();

    const paths = actionCall.mock.calls.map((call) => String(call[0]));
    expect(paths).toHaveLength(2);
    expect(paths[1]).toContain("/sale/review/");
    expect(h.sale.review.value?.total_q).toBe(1000);
    h.handles.dispose();
  });
});

describe("usePosSale — Pix polling pós-venda", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    fetchMock.mockReset();
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  const pixProof = { method: "pix", amount_q: 1000, amount_display: "R$ 10,00", qr_code: "QRDATA", status: "pending" };

  it("polling → 'paid' quando o status vira is_paid, e então para", async () => {
    fetchMock.mockResolvedValue({ is_paid: true });
    const actionCall = saleRouter(pixProof);
    const h = saleReadyForCheckout(actionCall);

    await h.sale.submitSale(); // prepara
    await h.sale.submitSale(); // fecha → inicia polling
    expect(h.sale.pixStatus.value).toBe("polling");

    await vi.advanceTimersByTimeAsync(2500); // 1º poll
    expect(fetchMock).toHaveBeenCalled();
    expect(String(fetchMock.mock.calls[0]![0])).toContain("/pos/payment/PED-1/status/");
    expect(h.sale.pixStatus.value).toBe("paid");

    // Confirmado → o polling parou (não chama mais).
    const callsAfter = fetchMock.mock.calls.length;
    await vi.advanceTimersByTimeAsync(5000);
    expect(fetchMock.mock.calls.length).toBe(callsAfter);
    h.handles.dispose();
  });

  it("estado terminal (cancelado/expirado) vira 'expired' — não mente 'aguardando'", async () => {
    fetchMock.mockResolvedValue({ is_terminal: true });
    const actionCall = saleRouter(pixProof);
    const h = saleReadyForCheckout(actionCall);

    await h.sale.submitSale();
    await h.sale.submitSale();
    await vi.advanceTimersByTimeAsync(2500);

    expect(h.sale.pixStatus.value).toBe("expired");
    const calls = fetchMock.mock.calls.length;
    await vi.advanceTimersByTimeAsync(5000);
    expect(fetchMock.mock.calls.length).toBe(calls); // parou
    h.handles.dispose();
  });

  it("o Pix sem pagar que cancelou a venda chega à tela como venda cancelada", async () => {
    fetchMock.mockResolvedValue({ is_terminal: true, is_cancelled: true });
    const h = saleReadyForCheckout(saleRouter(pixProof));

    await h.sale.submitSale();
    await h.sale.submitSale();
    await vi.advanceTimersByTimeAsync(2500);

    expect(h.sale.pixStatus.value).toBe("expired");
    expect(h.sale.result.value).toMatchObject({ saleCancelled: true, fiscalState: "not_issued" });
    h.handles.dispose();
  });

  it("vencido e ainda sem desfecho, a tela espera o servidor em vez de mandar receber no pedido", async () => {
    fetchMock.mockResolvedValue({ is_expired: true, is_terminal: false });
    const h = saleReadyForCheckout(saleRouter(pixProof));
    await h.sale.submitSale();
    await h.sale.submitSale();
    await vi.advanceTimersByTimeAsync(12 * 60 * 1000); // passou do teto da tela
    expect(h.sale.pixStatus.value).toBe("polling");

    fetchMock.mockResolvedValue({ is_expired: true, is_terminal: true, is_cancelled: true });
    await vi.advanceTimersByTimeAsync(2500);
    expect(h.sale.pixStatus.value).toBe("expired");
    expect(h.sale.result.value).toMatchObject({ saleCancelled: true });
    h.handles.dispose();
  });

  it("em outra venda, o Pix vencido avisa que o pedido foi cancelado", async () => {
    fetchMock.mockResolvedValue({ is_expired: true, is_terminal: false });
    vi.mocked(toast.warning).mockClear();
    const since = new Date(Date.now() - 11 * 60 * 1000).toISOString();
    storageValues.set("shopman:pos:pending-pix", JSON.stringify([{ orderRef: "PED-4", since }]));
    const h = makeSale({ projection: freeCartProjection(), actionCall: pixSaleRouter() });
    h.sale.restorePendingPix();
    await vi.advanceTimersByTimeAsync(2500);
    expect(vi.mocked(toast.warning)).not.toHaveBeenCalled();

    fetchMock.mockResolvedValue({ is_expired: true, is_terminal: true, is_cancelled: true });
    await vi.advanceTimersByTimeAsync(2500);
    expect(vi.mocked(toast.warning).mock.calls.at(-1)![0]).toBe(
      "O Pix do pedido PED-4 não foi pago e o pedido foi cancelado. Nada foi cobrado.",
    );
    h.handles.dispose();
  });

  it("o posto travou sozinho enquanto o Pix vencia: ao destravar, a tela diz que a venda caiu", async () => {
    // Jornada de 28/12: o PDV trava com 60 s sem toque, a leitura volta 403, e a tela desistia
    // no próprio relógio mandando receber por um pedido que o servidor já tinha cancelado.
    fetchMock.mockRejectedValue({ status: 403, data: { error: { code: "station_locked" } } });
    const h = saleReadyForCheckout(saleRouter(pixProof));
    await h.sale.submitSale();
    await h.sale.submitSale();
    await vi.advanceTimersByTimeAsync(20 * 60 * 1000);
    expect(h.sale.pixStatus.value).toBe("polling");

    fetchMock.mockResolvedValue({ is_expired: true, is_terminal: true, is_cancelled: true });
    await vi.advanceTimersByTimeAsync(2500);
    expect(h.sale.result.value).toMatchObject({ saleCancelled: true });
    h.handles.dispose();
  });

  it("o dispositivo dormiu até depois do prazo: pergunta antes de desistir", async () => {
    fetchMock.mockResolvedValue({ is_expired: true, is_terminal: true, is_cancelled: true });
    const h = saleReadyForCheckout(saleRouter(pixProof));
    await h.sale.submitSale();
    await h.sale.submitSale();
    vi.setSystemTime(Date.now() + 20 * 60 * 1000);
    await vi.advanceTimersByTimeAsync(2500);
    expect(h.sale.result.value).toMatchObject({ saleCancelled: true });
    h.handles.dispose();
  });

  it("cancelada depois de paga: nem 'paga', nem 'nada foi cobrado'", async () => {
    fetchMock.mockResolvedValue({ is_paid: true, is_terminal: true, is_cancelled: true, cancelled_after_payment: true });
    const h = saleReadyForCheckout(saleRouter(pixProof));
    await h.sale.submitSale();
    await h.sale.submitSale();
    await vi.advanceTimersByTimeAsync(2500);
    expect(h.sale.pixStatus.value).toBe("expired");
    expect(h.sale.result.value).toMatchObject({ saleCancelled: true, cancelledAfterPayment: true });
    h.handles.dispose();
  });

  it("o servidor nunca respondeu: a tela desiste e manda conferir, não receber", async () => {
    fetchMock.mockRejectedValue(new Error("sem rede"));
    const h = saleReadyForCheckout(saleRouter(pixProof));
    await h.sale.submitSale();
    await h.sale.submitSale();
    await vi.advanceTimersByTimeAsync(12 * 60 * 1000);
    expect(h.sale.pixStatus.value).toBe("expired");
    expect(h.sale.result.value).toMatchObject({ pixOutcomeUnknown: true });
    expect(h.sale.result.value?.saleCancelled).toBeUndefined();
    h.handles.dispose();
  });

  it("sem prazo dito pelo servidor, desiste no teto de reserva (~10 min)", async () => {
    fetchMock.mockResolvedValue({}); // nunca is_paid/is_terminal
    const actionCall = saleRouter(pixProof);
    const h = saleReadyForCheckout(actionCall);

    await h.sale.submitSale();
    await h.sale.submitSale();
    expect(h.sale.pixStatus.value).toBe("polling");

    await vi.advanceTimersByTimeAsync(10 * 60 * 1000 + 2500);
    expect(h.sale.pixStatus.value).toBe("expired");
    h.handles.dispose();
  });

  it("o prazo é o do servidor (expires_at): um Pix de 30 min não desiste aos 10", async () => {
    fetchMock.mockResolvedValue({}); // o servidor ainda não decidiu
    const expiresAt = new Date(Date.now() + 30 * 60 * 1000).toISOString();
    const actionCall = saleRouter({ ...pixProof, expires_at: expiresAt });
    const h = saleReadyForCheckout(actionCall);

    await h.sale.submitSale();
    await h.sale.submitSale();
    expect(JSON.parse(storageValues.get("shopman:pos:pending-pix")!)).toEqual([
      expect.objectContaining({ orderRef: "PED-1", expiresAt }),
    ]);

    await vi.advanceTimersByTimeAsync(15 * 60 * 1000);
    expect(h.sale.pixStatus.value).toBe("polling"); // o QR ainda vale

    // Passou do prazo e da folga do aviso do banco, sem o servidor responder.
    await vi.advanceTimersByTimeAsync(16 * 60 * 1000 + 2500);
    expect(h.sale.pixStatus.value).toBe("expired");
    h.handles.dispose();
  });

  it("sair da tela de resultado com Pix aguardando vira chip e o polling SEGUE", async () => {
    fetchMock.mockResolvedValue({}); // nunca resolve neste teste
    const actionCall = saleRouter(pixProof);
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale();
    await h.sale.submitSale();
    expect(h.sale.pixStatus.value).toBe("polling");

    h.sale.dismissResult(); // toque explícito no CTA

    expect(h.sale.result.value).toBeNull();
    expect(h.sale.pendingPixOrderRefs.value).toEqual(["PED-1"]); // prova não descartada
    const before = fetchMock.mock.calls.length;
    await vi.advanceTimersByTimeAsync(2500);
    expect(fetchMock.mock.calls.length).toBeGreaterThan(before); // polling vivo
    h.handles.dispose();
  });

  it("o selo do Pix reabre a tela com o QR, e o Pix pago some do selo e da reabertura (beta 07/11)", async () => {
    fetchMock.mockResolvedValue({});
    const actionCall = saleRouter(pixProof);
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale();
    await h.sale.submitSale();
    const qr = h.sale.result.value?.payment;
    h.sale.dismissResult(); // "Nova venda mesmo assim"
    expect(h.sale.reopenablePixOrderRefs.value).toEqual(["PED-1"]);

    expect(h.sale.reopenPendingPix("PED-1")).toBe(true);
    expect(h.sale.result.value?.orderRef).toBe("PED-1");
    expect(h.sale.result.value?.payment).toEqual(qr); // o mesmo QR volta à tela (e à Tela do cliente)
    expect(h.sale.pixStatus.value).toBe("polling");
    expect(h.sale.reopenablePixOrderRefs.value).toEqual([]); // está na tela, não no selo

    h.sale.dismissResult();
    fetchMock.mockResolvedValue({ is_paid: true });
    await vi.advanceTimersByTimeAsync(2500);
    expect(h.sale.reopenablePixOrderRefs.value).toEqual([]);
    expect(h.sale.reopenPendingPix("PED-1")).toBe(false);
    h.handles.dispose();
  });

  it("resposta Pix tardia não contamina um polling de venda mais nova", async () => {
    let releaseOld!: (value: unknown) => void;
    fetchMock.mockImplementationOnce(() => new Promise((resolve) => { releaseOld = resolve; }));
    fetchMock.mockResolvedValue({});
    let closes = 0;
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) {
        return { review: { total_q: 1000, total_display: "R$ 10,00", subtotal_q: 1000 } };
      }
      if (String(path).includes("/sale/close/")) {
        closes += 1;
        return { ok: true, order_ref: `PED-${closes}`, payment: pixProof };
      }
      return {};
    });
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale();
    await h.sale.submitSale();
    await vi.advanceTimersByTimeAsync(2500);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    h.sale.dismissResult();
    const pao = h.handles.posValue.value!.products[0]!;
    h.sale.addProduct(pao);
    h.sale.addProduct(pao);
    await h.sale.submitSale();
    await h.sale.submitSale();
    expect(h.sale.result.value?.orderRef).toBe("PED-2");
    expect(h.sale.pixStatus.value).toBe("polling");

    releaseOld({
      is_paid: true,
      payment_delivery: { status: "accepted", channel: "whatsapp", notice: "Venda antiga" },
    });
    await vi.runAllTicks();

    expect(h.sale.pixStatus.value).toBe("polling");
    expect(h.sale.result.value?.paymentDelivery).toBeNull();
    h.handles.dispose();
  });

  it("o chip pendente resolve em voz alta: confirmou → toast e chip sai", async () => {
    fetchMock.mockResolvedValue({ is_paid: true });
    const actionCall = saleRouter(pixProof);
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale();
    await h.sale.submitSale();
    h.sale.dismissResult();
    vi.mocked(toast.success).mockClear();

    await vi.advanceTimersByTimeAsync(2500);

    expect(h.sale.pendingPixOrderRefs.value).toEqual([]);
    expect(vi.mocked(toast.success)).toHaveBeenCalledWith("Pix do pedido PED-1 confirmado.");
    h.handles.dispose();
  });

  it("dismissResult sem Pix pendente encerra o polling e volta a 'idle'", async () => {
    fetchMock.mockResolvedValue({ is_paid: true });
    const actionCall = saleRouter(pixProof);
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale();
    await h.sale.submitSale();
    await vi.advanceTimersByTimeAsync(2500); // confirma antes de sair
    expect(h.sale.pixStatus.value).toBe("paid");

    h.sale.dismissResult();

    expect(h.sale.pendingPixOrderRefs.value).toEqual([]); // nada pendente
    expect(h.sale.pixStatus.value).toBe("idle");
    h.handles.dispose();
  });

  /** Close que devolve PED-1, PED-2, … com prova Pix, uma por venda. */
  function pixSaleRouter() {
    let closes = 0;
    return vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) {
        return { review: { total_q: 1000, total_display: "R$ 10,00", subtotal_q: 1000 } };
      }
      if (String(path).includes("/sale/close/")) {
        closes += 1;
        return { ok: true, order_ref: `PED-${closes}`, payment: pixProof };
      }
      return {};
    });
  }
  /** Status por pedido: o que estiver em `paid` responde pago; o resto, aguardando. */
  function statusByOrder(paid: Set<string>) {
    fetchMock.mockImplementation(async (url: string) => {
      const ref = /\/payment\/([^/]+)\/status\//.exec(String(url))?.[1] ?? "";
      return paid.has(decodeURIComponent(ref)) ? { is_paid: true } : {};
    });
  }
  function storedRefs(): string[] {
    const raw = storageValues.get("shopman:pos:pending-pix");
    return raw ? (JSON.parse(raw) as { orderRef: string }[]).map((entry) => entry.orderRef) : [];
  }

  it("a segunda venda Pix NÃO derruba a primeira: as duas seguem acompanhadas e guardadas", async () => {
    const paid = new Set<string>();
    statusByOrder(paid);
    const h = saleReadyForCheckout(pixSaleRouter());
    vi.mocked(toast.warning).mockClear();
    vi.mocked(toast.success).mockClear();

    // Cliente 1 ainda pagando; o operador sai da tela e atende o 2.
    await h.sale.submitSale();
    await h.sale.submitSale();
    expect(h.sale.result.value?.orderRef).toBe("PED-1");
    h.sale.dismissResult();
    const pao = h.handles.posValue.value!.products[0]!;
    h.sale.addProduct(pao);
    await h.sale.submitSale();
    await h.sale.submitSale();
    expect(h.sale.result.value?.orderRef).toBe("PED-2");

    // Nenhum aviso de desistência para o PED-1, e ele segue no selo.
    expect(vi.mocked(toast.warning)).not.toHaveBeenCalled();
    expect(h.sale.pendingPixOrderRefs.value).toEqual(["PED-1"]);
    expect(storedRefs()).toEqual(["PED-1", "PED-2"]);

    h.sale.dismissResult();
    expect(h.sale.pendingPixOrderRefs.value).toEqual(["PED-1", "PED-2"]);

    // O PED-1 confirma depois do PED-2 ter saído da tela: os dois são consultados.
    paid.add("PED-1");
    await vi.advanceTimersByTimeAsync(2500);
    const asked = fetchMock.mock.calls.map((call) => String(call[0]));
    expect(asked.some((url) => url.includes("/payment/PED-1/status/"))).toBe(true);
    expect(asked.some((url) => url.includes("/payment/PED-2/status/"))).toBe(true);
    expect(vi.mocked(toast.success)).toHaveBeenCalledWith("Pix do pedido PED-1 confirmado.");
    expect(h.sale.pendingPixOrderRefs.value).toEqual(["PED-2"]);
    expect(storedRefs()).toEqual(["PED-2"]);

    paid.add("PED-2");
    await vi.advanceTimersByTimeAsync(2500);
    expect(vi.mocked(toast.success)).toHaveBeenCalledWith("Pix do pedido PED-2 confirmado.");
    expect(h.sale.pendingPixOrderRefs.value).toEqual([]);
    expect(storageValues.has("shopman:pos:pending-pix")).toBe(false);

    // Lista vazia: o acompanhamento de fundo para.
    const calls = fetchMock.mock.calls.length;
    await vi.advanceTimersByTimeAsync(10_000);
    expect(fetchMock.mock.calls.length).toBe(calls);
    h.handles.dispose();
  });

  it("recarregar a página não esquece o Pix pendente: volta ao selo e ao acompanhamento", async () => {
    const paid = new Set<string>();
    statusByOrder(paid);
    const before = saleReadyForCheckout(pixSaleRouter());
    await before.sale.submitSale();
    await before.sale.submitSale();
    before.sale.dismissResult();
    before.handles.dispose(); // a aba recarrega: memória perdida, storage fica
    expect(storedRefs()).toEqual(["PED-1"]);

    fetchMock.mockClear();
    vi.mocked(toast.success).mockClear();
    const after = makeSale({ projection: freeCartProjection(), actionCall: pixSaleRouter() });
    expect(after.sale.pendingPixOrderRefs.value).toEqual([]); // hydration: nada ainda
    after.sale.restorePendingPix(); // mounted da página
    expect(after.sale.pendingPixOrderRefs.value).toEqual(["PED-1"]);

    await vi.advanceTimersByTimeAsync(2500);
    expect(String(fetchMock.mock.calls[0]![0])).toContain("/payment/PED-1/status/");

    paid.add("PED-1");
    await vi.advanceTimersByTimeAsync(2500);
    expect(vi.mocked(toast.success)).toHaveBeenCalledWith("Pix do pedido PED-1 confirmado.");
    expect(after.sale.pendingPixOrderRefs.value).toEqual([]);
    after.handles.dispose();
  });

  it("Pix guardado que passou do teto desiste em voz alta, mesmo depois de recarregar", async () => {
    fetchMock.mockResolvedValue({});
    vi.mocked(toast.warning).mockClear();
    const since = new Date(Date.now() - 11 * 60 * 1000).toISOString();
    storageValues.set("shopman:pos:pending-pix", JSON.stringify([{ orderRef: "PED-9", since }]));

    const h = makeSale({ projection: freeCartProjection(), actionCall: pixSaleRouter() });
    h.sale.restorePendingPix();
    await vi.advanceTimersByTimeAsync(2500);

    expect(vi.mocked(toast.warning)).toHaveBeenCalledWith(
      "O Pix do pedido PED-9 não foi confirmado.",
      expect.objectContaining({ action: expect.objectContaining({ label: "Abrir o pedido no Gestor" }) }),
    );
    expect(h.sale.pendingPixOrderRefs.value).toEqual([]);
    expect(storageValues.has("shopman:pos:pending-pix")).toBe(false);
    h.handles.dispose();
  });

  it("Pix cancelado no servidor sai da lista com aviso", async () => {
    fetchMock.mockResolvedValue({ is_terminal: true });
    vi.mocked(toast.warning).mockClear();
    storageValues.set("shopman:pos:pending-pix", JSON.stringify([{ orderRef: "PED-3", since: new Date().toISOString() }]));
    const h = makeSale({ projection: freeCartProjection(), actionCall: pixSaleRouter() });
    h.sale.restorePendingPix();
    await vi.advanceTimersByTimeAsync(2500);
    expect(vi.mocked(toast.warning)).toHaveBeenCalledWith(
      "O Pix do pedido PED-3 não foi confirmado.",
      expect.objectContaining({ action: expect.objectContaining({ label: "Abrir o pedido no Gestor" }) }),
    );
    // O botão leva àquele pedido no Gestor (na aba, a mesma janela), nunca a um caminho escrito.
    const options = vi.mocked(toast.warning).mock.calls.at(-1)![1] as { action: { onClick: () => void } };
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    options.action.onClick();
    expect(open).toHaveBeenCalledWith("http://127.0.0.1:3004/PED-3", "_self", undefined);
    open.mockRestore();
    expect(h.sale.pendingPixOrderRefs.value).toEqual([]);
    h.handles.dispose();
  });

  it("métodos sem prova (dinheiro) não iniciam polling → 'idle'", async () => {
    const actionCall = saleRouter(null); // sem payment proof
    const h = saleReadyForCheckout(actionCall);
    await h.sale.submitSale();
    await h.sale.submitSale();
    await vi.advanceTimersByTimeAsync(5000);
    expect(fetchMock).not.toHaveBeenCalled();
    expect(h.sale.pixStatus.value).toBe("idle");
    h.handles.dispose();
  });
});

// ── Gaveta na venda em dinheiro ──────────────────────────────────────────

const AGENT_DRAWER = {
  adapter: "agent",
  can_kick: true,
  open_on_cash_sale: true,
  agent_url: "http://127.0.0.1:47811",
  token: "token-do-balcao",
  pulse: { pin: 0, on_ms: 50, off_ms: 500 },
};

/** Carrinho pronto para checkout num balcão com o agente local instalado. */
async function saleWithDrawer(actionCall: ReturnType<typeof vi.fn>, drawer = AGENT_DRAWER) {
  const projection = makeProjection({
    checkout: {
      intent_version: 1,
      capabilities: { tab_lifecycle: { requires_open_tab_for_cart: false, requires_tab_before_save: false } },
    } as ReturnType<typeof makeProjection>["checkout"],
    cash_drawer: drawer as ReturnType<typeof makeProjection>["cash_drawer"],
  });
  const h = makeSale({ projection, actionCall });
  const pao = h.handles.posValue.value!.products[0]!;
  // ⚠️ `await`: com agente no balcão, o PRIMEIRO item de uma venda sem comanda
  // passa pela trava da gaveta (é o "iniciar a venda" deste fluxo), e a leitura
  // do sensor é assíncrona. Sem esperar, o carrinho ainda está vazio aqui.
  h.sale.addProduct(pao);
  await flushDrawerRead();
  return h;
}

/** Dá tempo à leitura do sensor (loopback) antes de seguir. */
async function flushDrawerRead(): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, 0));
}

describe("usePosSale — a gaveta na venda em dinheiro", () => {
  let kicks: string[];

  beforeEach(() => {
    kicks = [];
    vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => {
      // A leitura da gaveta (`GET /drawer`) atravessa o mesmo agente desde que a
      // trava passou a morder no primeiro item da venda sem comanda. Ela não é
      // um chute: responder aqui mantém `kicks` sendo só o que ABRE a gaveta.
      // A sonda de saúde diz "este dispositivo É o Balcão" (o agente responde
      // aqui). Sem ela, a tela age como tablet e não abre sozinha.
      if (String(url).endsWith("/health")) {
        return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ ok: true, queue: "balcao" }) });
      }
      if (String(url).endsWith("/drawer")) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: () => Promise.resolve({ known: true, calibrated: true, open: false, raw: "0x16" }),
        });
      }
      kicks.push(JSON.parse(init!.body as string).reason);
      return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ ok: true }) });
    }));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("venda em dinheiro abre a gaveta — o momento mais comum de dar troco", async () => {
    const h = await saleWithDrawer(saleRouter());
    h.sale.cart.paymentMethod = "cash";
    h.sale.tenderAdd(1000);

    await h.sale.submitSale(); // prepara
    await h.sale.submitSale(); // fecha
    await flushDrawerRead();

    expect(kicks).toEqual(["cash_sale"]);
    h.handles.dispose();
  });

  it("no TABLET (o agente não responde aqui) a venda em dinheiro NÃO abre a gaveta: vira o cartão", async () => {
    vi.stubGlobal("fetch", vi.fn((url: string) => {
      if (String(url).endsWith("/kick")) kicks.push("kick");
      return Promise.reject(new TypeError("Failed to fetch"));
    }));
    const h = await saleWithDrawer(saleRouter());
    h.handles.posValue.value = {
      ...h.handles.posValue.value!,
      drawer_relay: { available: true, online: true, terminal_label: "Balcão", reason: "" },
    };
    h.sale.cart.paymentMethod = "cash";
    h.sale.tenderAdd(1000);

    await h.sale.submitSale();
    await h.sale.submitSale();
    await flushDrawerRead();

    expect(kicks).toEqual([]);
    expect(h.sale.drawerOpening.pendingCash.value).toHaveLength(1);
    h.handles.dispose();
  });

  it("venda sem dinheiro NÃO abre a gaveta", async () => {
    const h = await saleWithDrawer(saleRouter());
    h.sale.cart.paymentMethod = "pix";

    await h.sale.submitSale();
    await h.sale.submitSale();

    expect(kicks).toEqual([]);
    h.handles.dispose();
  });

  it("o dono pode desligar a abertura automática sem perder o botão manual", async () => {
    const h = await saleWithDrawer(saleRouter(), { ...AGENT_DRAWER, open_on_cash_sale: false });
    h.sale.cart.paymentMethod = "cash";
    h.sale.tenderAdd(1000);

    await h.sale.submitSale();
    await h.sale.submitSale();

    expect(kicks).toEqual([]);
    h.handles.dispose();
  });

  it("balcão de gaveta com chave não bate no agente", async () => {
    const h = await saleWithDrawer(saleRouter(), {
      adapter: "manual", can_kick: false, open_on_cash_sale: false,
    } as typeof AGENT_DRAWER);
    h.sale.cart.paymentMethod = "cash";
    h.sale.tenderAdd(1000);

    await h.sale.submitSale();
    await h.sale.submitSale();

    expect(kicks).toEqual([]);
    h.handles.dispose();
  });
});


// ── A trava tem que morder na venda que ESTE balcão faz ───────────────────
//
// A trava nasceu presa ao `openTab`, descrito como "o único portão de entrada
// na venda". Era verdade com comanda obrigatória e deixou de ser: este balcão
// roda `requires_open_tab_for_cart: false`, então a venda comum (toca o
// produto, cobra, entrega) nunca passa por `openTab`. A trava existia e não
// agia justamente na venda que mais acontece — deixar a gaveta aberta não
// custava nada. O trap certo é o PRIMEIRO item de uma venda nova sem comanda.

describe("usePosSale — a trava da gaveta na venda SEM comanda", () => {
  function drawerAnswering(open: boolean) {
    vi.stubGlobal("fetch", vi.fn((url: string) => {
      if (String(url).endsWith("/drawer")) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: () => Promise.resolve({ known: true, calibrated: true, open, raw: open ? "0x12" : "0x16" }),
        });
      }
      return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ ok: true }) });
    }));
  }

  function makeTabless() {
    const projection = makeProjection({
      checkout: {
        intent_version: 1,
        capabilities: { tab_lifecycle: { requires_open_tab_for_cart: false, requires_tab_before_save: false } },
      } as ReturnType<typeof makeProjection>["checkout"],
      cash_drawer: AGENT_DRAWER as ReturnType<typeof makeProjection>["cash_drawer"],
    });
    return makeSale({ projection, actionCall: saleRouter() });
  }

  afterEach(() => vi.unstubAllGlobals());

  it("gaveta ABERTA: o primeiro item não entra e o diálogo aparece", async () => {
    drawerAnswering(true);
    const h = makeTabless();

    h.sale.addProduct(h.handles.posValue.value!.products[0]!);
    await flushDrawerRead();

    expect(h.sale.cart.items).toHaveLength(0);
    expect(h.sale.drawerLock.open.value).toBe(true);
    h.handles.dispose();
  });

  it("gaveta FECHADA: o primeiro item entra normalmente", async () => {
    drawerAnswering(false);
    const h = makeTabless();

    h.sale.addProduct(h.handles.posValue.value!.products[0]!);
    await flushDrawerRead();

    expect(h.sale.cart.items).toHaveLength(1);
    expect(h.sale.drawerLock.open.value).toBe(false);
    h.handles.dispose();
  });

  it("venda JÁ começada não vira refém: o 2º item entra com a gaveta aberta", async () => {
    drawerAnswering(false);
    const h = makeTabless();
    h.sale.addProduct(h.handles.posValue.value!.products[0]!);
    await flushDrawerRead();

    drawerAnswering(true); // abriram a gaveta no meio da venda
    h.sale.addProduct(h.handles.posValue.value!.products[1]!);
    await flushDrawerRead();

    expect(h.sale.cart.items).toHaveLength(2);
    expect(h.sale.drawerLock.open.value).toBe(false);
    h.handles.dispose();
  });
});

describe("mudança da oferta de recebimento", () => {
  it("exige nova escolha se entrega deixa de estar disponível", async () => {
    const h = makeSale({ projection: freeCartProjection() });
    h.sale.setSalesMode("order");
    h.sale.cart.fulfillmentType = "delivery";
    h.sale.cart.fulfillmentConfirmed = true;
    h.handles.posValue.value = makeProjection({
      fulfillment_options: [{ ref: "pickup", label: "Retirada", description: "Na loja" }],
    });
    await nextTick();
    expect(h.sale.cart.fulfillmentType).toBe("pickup");
    expect(h.sale.cart.fulfillmentConfirmed).toBe(false);
    h.handles.dispose();
  });
});
