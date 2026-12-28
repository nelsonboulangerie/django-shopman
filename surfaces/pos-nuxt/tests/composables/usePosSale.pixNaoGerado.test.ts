// O Pix sozinho que o gateway não gerou: a venda nasceu, nada foi cobrado, e a
// tela diz isto com as duas saídas (gerar o Pix de novo, receber de outra forma),
// em vez de "Resultado da cobrança não confirmado" sem saída.
import { mockNuxtImport } from "@nuxt/test-utils/runtime";
import { toast } from "vue-sonner";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { makeProjection, makeSale } from "./_posSaleHarness";

const { fetchMock } = vi.hoisted(() => ({ fetchMock: vi.fn() }));
mockNuxtImport("$fetch", () => fetchMock);
afterEach(() => vi.unstubAllGlobals());
vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }));

let storageValues: Map<string, string>;
beforeEach(() => {
  storageValues = new Map<string, string>();
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => storageValues.get(key) ?? null,
    setItem: (key: string, value: string) => storageValues.set(key, value),
    removeItem: (key: string) => storageValues.delete(key),
  });
});

const CHARGE_NOT_CREATED = {
  status: 409,
  data: {
    detail: "O Pix da venda PED-PIX não foi gerado. Nada foi cobrado.",
    error: {
      code: "sale_charge_not_created", order_created: true, order_ref: "PED-PIX", focus: "payment",
      message: "O Pix da venda PED-PIX não foi gerado. Nada foi cobrado.",
      recovery: "Gere o Pix de novo ou receba de outra forma. Não refaça a venda.",
    },
  },
};

function router(closeOutcomes: Array<"charge_not_created" | "ok">) {
  return vi.fn().mockImplementation(async (path: string) => {
    if (String(path).includes("/sale/review/")) {
      return { review: { total_q: 1000, total_display: "R$ 10,00", subtotal_q: 1000 } };
    }
    if (String(path).includes("/sale/close/")) {
      const next = closeOutcomes.shift() ?? "ok";
      if (next === "charge_not_created") throw CHARGE_NOT_CREATED;
      return { ok: true, order_ref: "PED-PIX", payment: null };
    }
    return { ok: true, order_ref: "PED-PIX" };
  });
}

function pixSale(actionCall: ReturnType<typeof vi.fn>) {
  const h = makeSale({
    projection: makeProjection({
      checkout: {
        intent_version: 1,
        capabilities: { tab_lifecycle: { requires_open_tab_for_cart: false, requires_tab_before_save: false } },
      } as ReturnType<typeof makeProjection>["checkout"],
    }),
    actionCall,
  });
  const pao = h.handles.posValue.value!.products[0]!;
  h.sale.addProduct(pao);
  h.sale.addProduct(pao);
  h.sale.cart.paymentTenders = [{ method: "pix", amount_q: 1000, collection: "terminal" }];
  return h;
}

async function closeWithoutPix(h: ReturnType<typeof pixSale>) {
  await h.sale.submitSale(); // abre o pagamento
  await h.sale.submitSale(); // revisa
  await h.sale.submitSale(); // valida
}

function closeBodies(actionCall: ReturnType<typeof vi.fn>) {
  return actionCall.mock.calls
    .filter((call) => String(call[0]).includes("/sale/close/"))
    .map((call) => (call[1] as { body: Record<string, unknown> }).body);
}

describe("usePosSale — o Pix que não foi gerado", () => {
  it("o aviso diz que o Pix não foi gerado e que nada foi cobrado, com as duas saídas", async () => {
    const h = pixSale(router(["charge_not_created"]));
    await closeWithoutPix(h);

    const notice = h.sale.closeGuardNotice.value;
    expect(notice?.situation).toBe("charge_not_created");
    expect(notice?.title).toBe("O Pix não foi gerado");
    expect(notice?.body).toContain("PED-PIX");
    expect(notice?.body).toContain("nada foi cobrado");
    expect(notice?.canRecheck).toBe(true);
    expect(notice?.canPayAnotherWay).toBe(true);
    // A trava contra cobrança dupla segue de pé: validar de novo não fecha outra venda.
    await h.sale.submitSale();
    expect(closeBodies(h.handles.actionCall)).toHaveLength(1);
    // Recarregar a página não apaga o fato.
    expect(JSON.parse([...storageValues.values()][0]!).charge_not_created_order_ref).toBe("PED-PIX");
    h.handles.dispose();
  });

  it("gerar o Pix de novo é o reenvio da mesma venda, com a mesma chave", async () => {
    const actionCall = router(["charge_not_created", "charge_not_created"]);
    const h = pixSale(actionCall);
    await closeWithoutPix(h);

    expect(await h.sale.recheckUncertainClose()).toBe("charge_not_created");

    const [first, again] = closeBodies(actionCall);
    expect(again?.client_request_id).toBe(first?.client_request_id);
    expect(h.sale.closeGuardNotice.value?.situation).toBe("charge_not_created");
    h.handles.dispose();
  });

  it("a venda interrompida que a conferência acha sem Pix troca o 'interrompida' pelo fato, até depois de recarregar", async () => {
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) {
        return { review: { total_q: 1000, total_display: "R$ 10,00", subtotal_q: 1000 } };
      }
      if (String(path).includes("/sale/close/")) {
        const closes = actionCall.mock.calls.filter((call) => String(call[0]).includes("/sale/close/")).length;
        // A primeira resposta se perde (a aba caiu no meio); a conferência acha a venda sem o Pix.
        if (closes === 1) throw { status: 0, data: null };
        throw CHARGE_NOT_CREATED;
      }
      return {};
    });
    const h = pixSale(actionCall);
    await closeWithoutPix(h);
    // A aba morreu com o pedido no ar: o marcador ficou "pendente".
    const [key, encoded] = [...storageValues.entries()][0]!;
    storageValues.set(key, JSON.stringify({ ...JSON.parse(encoded), state: "pending" }));

    // Recarregar: outra instância lê o marcador pendente.
    const reloaded = pixSale(actionCall);
    reloaded.sale.restoreUncertainClose();
    expect(reloaded.sale.closeGuardNotice.value?.situation).toBe("interrupted");

    expect(await reloaded.sale.recheckUncertainClose()).toBe("charge_not_created");
    expect(reloaded.sale.closeGuardNotice.value?.situation).toBe("charge_not_created");
    expect(reloaded.sale.closeGuardNotice.value?.canPayAnotherWay).toBe(true);
    const stored = JSON.parse([...storageValues.values()][0]!);
    expect(stored.state).toBe("uncertain");
    expect(stored.charge_not_created_order_ref).toBe("PED-PIX");
    h.handles.dispose();
    reloaded.handles.dispose();
  });

  it("receber de outra forma solta a venda e a trava, e a próxima validação é outra venda sem o Pix", async () => {
    const actionCall = router(["charge_not_created", "ok"]);
    const h = pixSale(actionCall);
    await closeWithoutPix(h);
    const firstKey = closeBodies(actionCall)[0]?.client_request_id;

    expect(typeof h.sale.payAnotherWay, "a tela não tem a saída Receber de outra forma").toBe("function");
    expect(await h.sale.payAnotherWay()).toBe(true);

    expect(actionCall.mock.calls.some((call) => String(call[0]).includes("/pos/orders/PED-PIX/pay-another-way/"))).toBe(true);
    expect(h.sale.closeOutcomeUncertain.value).toBe(false);
    expect(h.sale.closeGuardNotice.value).toBeNull();
    expect(storageValues.size).toBe(0);
    expect(h.sale.cart.paymentTenders.some((tender) => tender.method === "pix")).toBe(false);
    expect(h.sale.cart.items.length).toBeGreaterThan(0);
    h.sale.cart.paymentTenders = [{ method: "cash", amount_q: 1000, collection: "terminal" }];
    await h.sale.submitSale();
    await h.sale.submitSale();
    const bodies = closeBodies(actionCall);
    expect(bodies.at(-1)?.client_request_id).toBeTruthy();
    expect(bodies.at(-1)?.client_request_id).not.toBe(firstKey);
    h.handles.dispose();
  });

  it("o prazo já cancelou a venda: gerar de novo solta a trava e manda vender de novo, nunca 'não refaça'", async () => {
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) {
        return { review: { total_q: 1000, total_display: "R$ 10,00", subtotal_q: 1000 } };
      }
      if (!String(path).includes("/sale/close/")) return {};
      const closes = closeBodies(actionCall).length;
      if (closes === 1) throw CHARGE_NOT_CREATED;
      if (closes === 2) {
        throw { status: 409, data: { error: {
          code: "sale_cancelled_uncharged", order_created: true, order_ref: "PED-PIX", focus: "payment",
          message: "Venda PED-PIX cancelada: o Pix não foi pago. Nada foi cobrado.",
          recovery: "Se o cliente ainda quer levar, valide de novo para fazer outra venda.",
        } } };
      }
      return { ok: true, order_ref: "PED-NOVO", payment: null };
    });
    const h = pixSale(actionCall);
    await closeWithoutPix(h);

    expect(await h.sale.recheckUncertainClose()).toBe("resolved");

    expect(h.sale.closeGuardNotice.value).toBeNull();
    expect(storageValues.size).toBe(0);
    expect(vi.mocked(toast.info).mock.calls.at(-1)![0]).toBe(
      "Venda PED-PIX cancelada: o Pix não foi pago. Nada foi cobrado. Se o cliente ainda quer levar, valide de novo para fazer outra venda.",
    );
    expect(h.sale.cart.items.length).toBeGreaterThan(0);
    h.sale.cart.paymentTenders = [{ method: "cash", amount_q: 1000, collection: "terminal" }];
    await h.sale.submitSale();
    await h.sale.submitSale();
    const keys = closeBodies(actionCall).map((body) => body.client_request_id);
    expect(keys).toHaveLength(3);
    expect(keys[2]).not.toBe(keys[0]);
    h.handles.dispose();
  });

  it("cancelada já no primeiro Validar: a trava sai, e o próximo Validar é outra venda, não a mesma recusa", async () => {
    const actionCall = vi.fn().mockImplementation(async (path: string) => {
      if (String(path).includes("/sale/review/")) {
        return { review: { total_q: 1000, total_display: "R$ 10,00", subtotal_q: 1000 } };
      }
      if (!String(path).includes("/sale/close/")) return {};
      if (closeBodies(actionCall).length > 1) return { ok: true, order_ref: "PED-NOVO", payment: null };
      throw { status: 409, data: { error: {
        code: "sale_cancelled_uncharged", order_created: true, order_ref: "PED-PIX", focus: "payment",
        message: "Venda PED-PIX cancelada: o Pix não foi pago. Nada foi cobrado.",
        recovery: "Se o cliente ainda quer levar, valide de novo para fazer outra venda.",
      } } };
    });
    const h = pixSale(actionCall);
    await closeWithoutPix(h);

    expect(h.sale.closeGuardNotice.value).toBeNull();
    expect(storageValues.size).toBe(0);
    expect(vi.mocked(toast.info).mock.calls.at(-1)![0]).toContain("valide de novo para fazer outra venda.");
    h.sale.cart.paymentTenders = [{ method: "cash", amount_q: 1000, collection: "terminal" }];
    await h.sale.submitSale();
    await h.sale.submitSale();
    const keys = closeBodies(actionCall).map((body) => body.client_request_id);
    expect(keys).toHaveLength(2);
    expect(keys[1]).not.toBe(keys[0]);
    h.handles.dispose();
  });

  it("a recusa de receber de outra forma diz o fato e o próximo passo, e a trava fica", async () => {
    const refusal = {
      status: 409,
      data: {
        detail: "Esta venda não está esperando o Pix.",
        error: {
          code: "charge_not_created_release_refused",
          message: "Esta venda não está esperando o Pix.",
          recovery: "Confira a venda nas Últimas vendas. Para desfazer, use Cancelar com o gerente.",
        },
      },
    };
    const base = router(["charge_not_created"]);
    const actionCall = vi.fn().mockImplementation(async (path: string, options: unknown) => {
      if (String(path).includes("/pay-another-way/")) throw refusal;
      return base(path, options);
    });
    const h = pixSale(actionCall);
    await closeWithoutPix(h);

    expect(typeof h.sale.payAnotherWay, "a tela não tem a saída Receber de outra forma").toBe("function");
    expect(await h.sale.payAnotherWay()).toBe(false);

    await Promise.resolve();
    const shown = vi.mocked(toast.error).mock.calls.map((call) => String(call[0])).at(-1) ?? "";
    expect(shown).toContain("Esta venda não está esperando o Pix.");
    expect(shown).toContain("Para desfazer, use Cancelar com o gerente.");
    expect(h.sale.closeOutcomeUncertain.value).toBe(true);
    expect(storageValues.size).toBeGreaterThan(0);
    h.handles.dispose();
  });

  it("sem a confirmação do servidor, receber de outra forma não solta a trava", async () => {
    const base = router(["charge_not_created"]);
    const actionCall = vi.fn().mockImplementation(async (path: string, options: unknown) => {
      if (String(path).includes("/pay-another-way/")) return { ok: false, order_ref: "PED-PIX" };
      return base(path, options);
    });
    const h = pixSale(actionCall);
    await closeWithoutPix(h);

    expect(typeof h.sale.payAnotherWay, "a tela não tem a saída Receber de outra forma").toBe("function");
    expect(await h.sale.payAnotherWay()).toBe(false);

    expect(h.sale.closeOutcomeUncertain.value).toBe(true);
    expect(h.sale.cart.paymentTenders.some((tender) => tender.method === "pix")).toBe(true);
    expect(storageValues.size).toBeGreaterThan(0);
    await Promise.resolve();
    const shown = vi.mocked(toast.error).mock.calls.map((call) => String(call[0])).at(-1) ?? "";
    expect(shown).toContain("Confira nas Últimas vendas");
    h.handles.dispose();
  });
});
